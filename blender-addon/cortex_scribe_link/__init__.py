# Cortex Scribe link for Blender: shows this Blender scene live in a Blender window inside Cortex Scribe, and lets
# that window change the scene (select, move, turn, resize, add, delete, colour, cameras, the view, the animation
# frame, rendering, undo). Install: Blender → Edit → Preferences → Add-ons → Install from Disk… → this zip; then the
# “Cortex Scribe” tab in the 3D View's sidebar (press N) shows the code to type into Cortex Scribe.
#
# How it works: a small WebSocket server on this computer only (127.0.0.1, the first free port from 3480 to 3489, so
# several Blenders can be linked at once; CS_BLENDER_PORT changes where it starts).
# Cortex Scribe connects and says hello with the 6-digit code (kept in ~/.cortex-scribe/blender-code.txt;
# CS_BLENDER_CODE sets it). The network runs in its own threads; everything that touches Blender runs in a timer on
# Blender's main thread (tick). Coordinates are sent the way Cortex Scribe's 3D windows use them (three.js: Y up,
# metres), so Blender's Z-up scene is turned on the way out and back on the way in (see to_three / to_blender).
# The message format is described in Cortex Scribe's ARCHITECTURE.md, section 2f.
# The portal: each Blender window in Cortex Scribe asks for its view (size and camera); while Blender's 3D View draws
# itself, the add-on draws those views too, with Blender's own drawing (gpu.offscreen draw_view3d: the 3D View's
# shading, overlays, grid and outlines), and sends each as a PNG in a binary message. Only when something changed,
# and the next picture of a window only after Cortex Scribe got the last one.
bl_info = {
    "name": "Cortex Scribe link",
    "author": "Kawi (STORM8957)",
    "version": (1, 3, 0),
    "blender": (3, 3, 0),
    "location": "3D View > Sidebar (N) > Cortex Scribe",
    "description": "Show this scene live in Cortex Scribe (Blender draws the windows) and change it from there",
    "category": "3D View",
}

import base64, hashlib, json, math, os, queue, random, socket, struct, sys, tempfile, threading, time, traceback, zlib

import bpy
from mathutils import Matrix, Quaternion, Vector

try:
    import numpy as np
except Exception:  # Blender ships numpy; without it big meshes are just slower
    np = None

PORT = int(os.environ.get("CS_BLENDER_PORT", "3480") or 3480)
MAX_TRIS = 400000          # per object; a bigger mesh is sent as its bounding box only
MAX_MSG = 64 * 1024 * 1024
ORIGINS_OK = ("null", "file://", "tauri://localhost", "http://tauri.localhost", "https://tauri.localhost")

# ---------------------------------------------------------------- coordinates
# Blender: Z up. Cortex Scribe (three.js): Y up. A point (x, y, z) in Blender is (x, z, -y) there.
C = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1)))
CI = C.inverted()


def to_three(m):
    """a Blender world matrix → three.js column-major list of 16"""
    t = C @ m @ CI
    return [round(t[r][c], 6) for c in range(4) for r in range(4)]


def to_blender(a):
    """three.js column-major list of 16 → a Blender world matrix"""
    t = Matrix([[a[c * 4 + r] for c in range(4)] for r in range(4)])
    return CI @ t @ C


def p3(v):
    return [v[0], v[2], -v[1]]


def pb(v):
    return Vector((v[0], -v[2], v[1]))


def orbit_from_view(loc, rot, dist):
    """Blender's viewport (view_location, view_rotation, view_distance) → Cortex Scribe's orbit camera
    { th, ph, dist, tgt } (the camera sits at tgt + dist·(sin ph sin th, cos ph, sin ph cos th))"""
    eye = loc + rot @ Vector((0, 0, dist))
    t, e = p3(loc), p3(eye)
    off = [e[i] - t[i] for i in range(3)]
    d = math.sqrt(sum(x * x for x in off)) or 1e-6
    return {"th": round(math.atan2(off[0], off[2]), 5), "ph": round(math.acos(max(-1, min(1, off[1] / d))), 5),
            "dist": round(d, 5), "tgt": [round(x, 5) for x in t]}


def view_from_orbit(o):
    """the other way: { th, ph, dist, tgt } → (view_location, view_rotation, view_distance)"""
    th, ph, dist = float(o["th"]), float(o["ph"]), max(0.01, float(o["dist"]))
    tgt = o["tgt"]
    off3 = [dist * math.sin(ph) * math.sin(th), dist * math.cos(ph), dist * math.sin(ph) * math.cos(th)]
    loc = pb(tgt)
    look = -pb(off3)        # from the eye to the target, in Blender's axes
    rot = look.to_track_quat("-Z", "Y")
    return loc, rot, dist


# ---------------------------------------------------------------- colours (Blender's nodes are linear)
def lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def srgb(c):
    c = max(0.0, min(1.0, c))
    return c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def hex_of(rgb):
    return "#" + "".join("%02x" % int(round(srgb(v) * 255)) for v in rgb[:3])


def rgb_of(hx):
    hx = hx.lstrip("#")
    return [lin(int(hx[i:i + 2], 16) / 255) for i in (0, 2, 4)]


def principled(mat):
    if not mat or not getattr(mat, "use_nodes", False) or not mat.node_tree:
        return None
    for n in mat.node_tree.nodes:
        if n.type == "BSDF_PRINCIPLED":
            return n
    return None


def mat_info(mat):
    if not mat:
        return {"c": "#cccccc", "metal": 0.0, "rough": 0.5, "op": 1.0}
    n = principled(mat)
    if n:
        g = lambda k, d: n.inputs[k].default_value if k in n.inputs else d
        col = g("Base Color", (0.8, 0.8, 0.8, 1))
        out = {"c": hex_of(col), "metal": round(float(g("Metallic", 0)), 3), "rough": round(float(g("Roughness", 0.5)), 3), "op": round(float(g("Alpha", 1)), 3)}
        if "Base Color" in n.inputs and n.inputs["Base Color"].is_linked:
            out["tex"] = True      # a texture: Cortex Scribe shows its plain colour
        return out
    return {"c": hex_of(mat.diffuse_color), "metal": round(float(mat.metallic), 3), "rough": round(float(mat.roughness), 3), "op": round(float(mat.diffuse_color[3]), 3)}


def set_color(ob, hx):
    if ob.type not in {"MESH", "CURVE", "SURFACE", "META", "FONT"} or not hasattr(ob.data, "materials"):
        return
    mat = ob.active_material
    if mat is None:
        mat = bpy.data.materials.new(ob.name + " colour")
        mat.use_nodes = True
        if ob.material_slots:
            ob.material_slots[ob.active_material_index].material = mat
        else:
            ob.data.materials.append(mat)
    elif mat.users > 1:        # shared with other objects: this object gets its own copy
        mat = mat.copy()
        ob.material_slots[ob.active_material_index].material = mat
    rgb = rgb_of(hx)
    n = principled(mat)
    if n and "Base Color" in n.inputs:
        n.inputs["Base Color"].default_value = (rgb[0], rgb[1], rgb[2], 1)
    mat.diffuse_color = (rgb[0], rgb[1], rgb[2], 1)


# ---------------------------------------------------------------- the scene as Cortex Scribe sees it
SHAPED = {"MESH", "CURVE", "SURFACE", "META", "FONT"}


def b64(arr):
    return base64.b64encode(arr.tobytes() if np is not None else bytes(arr)).decode("ascii")


def mesh_of(ob, dg):
    """the evaluated shape of an object (modifiers applied) as triangles in its own space: positions and normals
    per corner (Float32, base64), groups [start, count, material] and the materials"""
    ev = ob.evaluated_get(dg)
    try:
        me = ev.to_mesh()
    except Exception:
        return None
    if me is None:
        return None
    try:
        me.calc_loop_triangles()
        n = len(me.loop_triangles)
        mats = [mat_info(s.material) for s in ob.material_slots] or [mat_info(None)]
        if n > MAX_TRIS or n == 0:
            if n == 0:
                return {"p": "", "nm": "", "g": [], "mats": mats, "tris": 0}
            bb = [p3(Vector(c)) for c in ob.bound_box]
            return {"big": True, "tris": n, "bb": bb, "mats": mats}
        if np is not None:
            co = np.empty(len(me.vertices) * 3, "f4"); me.vertices.foreach_get("co", co); co = co.reshape(-1, 3)
            tv = np.empty(n * 3, "i4"); me.loop_triangles.foreach_get("vertices", tv)
            tl = np.empty(n * 3, "i4"); me.loop_triangles.foreach_get("loops", tl)
            mi = np.empty(n, "i4"); me.loop_triangles.foreach_get("material_index", mi)
            if hasattr(me, "corner_normals") and len(me.corner_normals) == len(me.loops):
                ln = np.empty(len(me.loops) * 3, "f4"); me.corner_normals.foreach_get("vector", ln)
            else:
                me.calc_normals_split(); ln = np.empty(len(me.loops) * 3, "f4"); me.loops.foreach_get("normal", ln)
            ln = ln.reshape(-1, 3)
            order = np.argsort(mi, kind="stable")
            tv = tv.reshape(-1, 3)[order].reshape(-1); tl = tl.reshape(-1, 3)[order].reshape(-1); mi = mi[order]
            pos = co[tv]; nor = ln[tl]
            pos = np.stack([pos[:, 0], pos[:, 2], -pos[:, 1]], 1).astype("<f4")
            nor = np.stack([nor[:, 0], nor[:, 2], -nor[:, 1]], 1).astype("<f4")
            groups = []
            if n:
                cuts = np.flatnonzero(np.diff(mi)) + 1
                starts = np.concatenate([[0], cuts]); ends = np.concatenate([cuts, [n]])
                groups = [[int(s) * 3, int(e - s) * 3, int(min(max(mi[s], 0), len(mats) - 1))] for s, e in zip(starts, ends)]
            return {"p": b64(pos), "nm": b64(nor), "g": groups, "mats": mats, "tris": n}
        import array
        pos, nor, groups = array.array("f"), array.array("f"), []
        tris = sorted(me.loop_triangles, key=lambda t: t.material_index)
        cn = me.corner_normals if hasattr(me, "corner_normals") else None
        for i, t in enumerate(tris):
            if not groups or groups[-1][2] != t.material_index:
                groups.append([i * 3, 0, min(t.material_index, len(mats) - 1)])
            groups[-1][1] += 3
            for k in range(3):
                v = me.vertices[t.vertices[k]].co
                nn = cn[t.loops[k]].vector if cn else me.loops[t.loops[k]].normal
                pos.extend((v[0], v[2], -v[1])); nor.extend((nn[0], nn[2], -nn[1]))
        return {"p": base64.b64encode(pos.tobytes()).decode(), "nm": base64.b64encode(nor.tobytes()).decode(), "g": groups, "mats": mats, "tris": n}
    finally:
        try:
            ev.to_mesh_clear()
        except Exception:
            pass


def obj_entry(ob, dg, geo=True):
    e = {"n": ob.name, "t": ob.type, "m": to_three(ob.matrix_world), "vis": visible(ob), "sel": ob.select_get()}
    if ob.type == "CAMERA":
        cam = ob.data
        e["cam"] = {"fovy": round(math.degrees(cam_fovy(cam)), 3), "ortho": cam.type == "ORTHO",       # ax, ay, fit: for windows of any shape
                    "ax": round(cam.angle_x, 6), "ay": round(cam.angle_y, 6), "fit": cam.sensor_fit, "os": round(cam.ortho_scale, 5)}
    elif ob.type == "LIGHT":
        e["light"] = {"k": ob.data.type, "c": hex_of(ob.data.color), "e": round(float(ob.data.energy), 3)}
    if geo and ob.type in SHAPED:
        e["geo"] = mesh_of(ob, dg)
    return e


def cam_fovy(cam):
    sc = bpy.context.scene.render
    w, h = sc.resolution_x * sc.pixel_aspect_x, sc.resolution_y * sc.pixel_aspect_y
    fit = cam.sensor_fit
    if fit == "AUTO":           # Auto fits the sensor's width to the longer side
        if w < h:
            return cam.angle_x
        fit = "HORIZONTAL"
    if fit == "VERTICAL":
        return cam.angle_y
    return 2 * math.atan(math.tan(cam.angle_x / 2) * h / max(1, w))


def visible(ob):
    try:
        return bool(ob.visible_get())
    except Exception:
        return not ob.hide_get()


def scene_objects():
    vl = bpy.context.view_layer
    return [ob for ob in vl.objects] if vl else list(bpy.context.scene.objects)


# ---------------------------------------------------------------- the viewport (only with Blender's window open)
def view_msg(found):
    """Blender's 3D View as Cortex Scribe sees it: the orbit, perspective / flat / camera, the lens and the scene's camera"""
    r3, sp = found[3], found[2]
    o = orbit_from_view(r3.view_location.copy(), r3.view_rotation.copy(), r3.view_distance)
    cam = bpy.context.scene.camera
    o.update(persp=r3.view_perspective, lens=round(sp.lens, 3), camera=cam.name if cam else None, shading=sp.shading.type)
    return o


def view3d():
    wm = bpy.context.window_manager
    for win in (wm.windows if wm else []):
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                sp = area.spaces.active
                if sp and getattr(sp, "region_3d", None):
                    return win, area, sp, sp.region_3d
    return None


# ---------------------------------------------------------------- WebSocket server (this computer only)
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Client:
    def __init__(self, sock, addr):
        self.sock, self.addr = sock, addr
        self.ok = False            # said hello with the right code
        self.out = queue.Queue()
        self.alive = True
        self.need_scene = False
        self.pan = None            # Blender's panels open in this app: { tab, open, shut, last, t, tick }
        self.pan_ops = set()       # the buttons those panels showed (only these can be pressed)

    def send(self, obj):
        if self.alive:
            self.out.put(json.dumps(obj, separators=(",", ":")))

    def send_bin(self, data):
        if self.alive:
            self.out.put(("bin", data))

    def finish(self):
        """close once what is queued has gone out (a refusal must reach the app before the line drops)"""
        self.out.put("__close__")

    def close(self):
        self.alive = False
        self.out.put(None)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def frame(payload, op=1):
    n = len(payload)
    head = bytes([0x80 | op])
    if n < 126:
        head += bytes([n])
    elif n < 65536:
        head += bytes([126]) + struct.pack(">H", n)
    else:
        head += bytes([127]) + struct.pack(">Q", n)
    return head + payload


def unmask(data, mask):
    if not data:
        return data
    if np is not None:
        a = np.frombuffer(data, np.uint8)
        m = np.resize(np.frombuffer(mask, np.uint8), len(a))
        return (a ^ m).tobytes()
    n = len(data)
    k = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(k, "big")).to_bytes(n, "big")


class Server:
    def __init__(self, port, code):
        self.port, self.code = port, code
        self.inbox = queue.Queue()
        self.clients = []
        self.lock = threading.Lock()
        self.sock = None
        self.fails = {}
        self.error = ""

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if sys.platform == "win32":     # on Windows SO_REUSEADDR lets a second Blender take the same port: be exclusive
            s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", self.port))
        s.listen(8)
        self.sock = s
        threading.Thread(target=self._accept, daemon=True).start()

    def stop(self):
        try:
            self.sock.close()
        except Exception:
            pass
        for c in list(self.clients):
            c.close()
        self.clients = []

    def _accept(self):
        while True:
            try:
                sock, addr = self.sock.accept()
            except Exception:
                return
            threading.Thread(target=self._serve, args=(sock, addr), daemon=True).start()

    def _serve(self, sock, addr):
        sock.settimeout(None)
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = sock.recv(4096)
                if not chunk or len(data) > 16384:
                    sock.close(); return
                data += chunk
            head = data.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
            hdr = {}
            for line in head[1:]:
                if ":" in line:
                    k, v = line.split(":", 1); hdr[k.strip().lower()] = v.strip()
            origin = hdr.get("origin", "")
            okorigin = (not origin) or origin in ORIGINS_OK or origin.startswith(("http://localhost", "http://127.0.0.1", "https://localhost", "file:"))
            if "websocket" not in hdr.get("upgrade", "").lower() or not okorigin:
                sock.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n"); sock.close()
                return
            acc = base64.b64encode(hashlib.sha1((hdr.get("sec-websocket-key", "") + GUID).encode()).digest()).decode()
            sock.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + acc + "\r\n\r\n").encode())
        except Exception:
            try:
                sock.close()
            except Exception:
                pass
            return
        c = Client(sock, addr)
        with self.lock:
            self.clients.append(c)
        threading.Thread(target=self._writer, args=(c,), daemon=True).start()
        buf, parts = b"", []

        def need(n):
            nonlocal buf
            while len(buf) < n:
                chunk = sock.recv(max(65536, n - len(buf)))
                if not chunk:
                    raise EOFError
                buf += chunk
            out, buf = buf[:n], buf[n:]
            return out
        try:
            while c.alive:
                b1, b2 = need(2)
                fin, op, masked, ln = b1 & 0x80, b1 & 0x0F, b2 & 0x80, b2 & 0x7F
                if ln == 126:
                    ln = struct.unpack(">H", need(2))[0]
                elif ln == 127:
                    ln = struct.unpack(">Q", need(8))[0]
                if ln > MAX_MSG:
                    break
                mask = need(4) if masked else b""
                data = need(ln)
                if masked:
                    data = unmask(data, mask)
                if op == 8:
                    break
                if op == 9:
                    c.out.put(("pong", data)); continue
                if op == 10:
                    continue
                parts.append(data)
                if fin:
                    msg = b"".join(parts); parts = []
                    try:
                        obj = json.loads(msg.decode("utf-8"))
                    except Exception:
                        continue
                    if isinstance(obj, dict):
                        self.inbox.put((c, obj))
        except Exception:
            pass
        c.close()
        with self.lock:
            if c in self.clients:
                self.clients.remove(c)
        self.inbox.put((c, {"type": "_gone"}))

    def _writer(self, c):
        while True:
            m = c.out.get()
            if m is None or not c.alive:
                return
            if m == "__close__":
                try:
                    c.sock.sendall(frame(b"", 8))
                except Exception:
                    pass
                c.close(); return
            try:
                if isinstance(m, tuple):
                    c.sock.sendall(frame(m[1], 2 if m[0] == "bin" else 10))
                else:
                    c.sock.sendall(frame(m.encode("utf-8")))
            except Exception:
                c.close(); return

    def authed(self):
        with self.lock:
            return [c for c in self.clients if c.ok and c.alive]

    def broadcast(self, obj):
        for c in self.authed():
            c.send(obj)


# ---------------------------------------------------------------- the link: what goes back and forth
def code_file():
    return os.path.join(os.path.expanduser("~"), ".cortex-scribe", "blender-code.txt")


def load_code():
    env = os.environ.get("CS_BLENDER_CODE", "")
    if len(env) == 6 and env.isdigit():
        return env
    try:
        with open(code_file()) as f:
            v = f.read().strip()
            if len(v) == 6 and v.isdigit():
                return v
    except Exception:
        pass
    v = "%06d" % random.SystemRandom().randint(0, 999999)
    try:
        os.makedirs(os.path.dirname(code_file()), exist_ok=True)
        with open(code_file(), "w") as f:
            f.write(v)
    except Exception:
        pass
    return v


class Link:
    def __init__(self):
        self.srv = None
        self.known = {}            # name → { m, vis, sel }
        self.dirty = set()         # objects whose shape or materials changed
        self.all_dirty = True
        self.sid = 0               # counts up for every new file / scene, so Cortex Scribe refits its view once
        self.last_view = None
        self.view_hold = 0.0       # after the view was set from Cortex Scribe, don't send it straight back
        self.playing = False
        self.play_t = 0.0
        self.geo_t = {}
        self.state = ""
        self.views = {}            # the portal: (client, window id) → View
        self.scene_tick = 0        # counts every change in the scene (the views are drawn again)
        self.portal_area = 0       # the 3D View (and its region) the portal draws in
        self.portal_region = 0
        self.offs = {}             # (w, h) → GPUOffScreen

    # -- starting and stopping
    def start(self, port=None):
        if self.srv:
            return True
        port = port or PORT
        srv, err = None, None
        for p in range(port, port + 10):     # another Blender may have the first port: take the next free one
            srv = Server(p, load_code())
            try:
                srv.start()
                break
            except OSError as e:
                srv, err = None, e
        if srv is None:
            self.state = "Ports %d to %d are all busy (%s)." % (port, port + 9, getattr(err, "strerror", None) or err)
            return False
        self.srv = srv
        self.state = ""
        self.sid += 1
        self.all_dirty = True
        return True

    def stop(self):
        if self.srv:
            self.srv.stop()
        self.srv = None

    @property
    def running(self):
        return self.srv is not None

    def apps(self):
        return len(self.srv.authed()) if self.srv else 0

    # -- the main-thread work, about 20 times a second
    def tick(self):
        if not self.srv:
            return
        t0 = time.time()
        while time.time() - t0 < 0.04:
            try:
                c, m = self.srv.inbox.get_nowait()
            except queue.Empty:
                break
            try:
                self.handle(c, m)
            except Exception as e:
                traceback.print_exc()
                if m.get("id") is not None:
                    c.send({"type": "done", "id": m.get("id"), "ok": False, "msg": str(e)[:400]})
        if not self.srv.authed():
            return
        if self.playing:
            self.step_play()
        self.push_changes()
        self.portal_kick()
        self.panels_tick()

    def info(self):
        sc = bpy.context.scene
        return {"blender": bpy.app.version_string, "file": os.path.basename(bpy.data.filepath) or "Untitled", "scene": sc.name,
                "port": self.srv.port if self.srv else 0, "portal": portal_ok(),
                "camera": sc.camera.name if sc.camera else None, "lens": round(view3d()[2].lens, 3) if view3d() else 50,
                "shading": view3d()[2].shading.type if view3d() else "SOLID",
                "mode": bpy.context.mode, "selmode": list(bpy.context.tool_settings.mesh_select_mode), "edit": True,
                "addon": ".".join(str(x) for x in bl_info["version"]), "update": True,
                "frame": sc.frame_current, "fstart": sc.frame_start, "fend": sc.frame_end, "fps": sc.render.fps / max(1e-6, sc.render.fps_base), "anim": has_anim(sc),
                "playing": self.playing, "scripts": allow_scripts(), "sid": self.sid}

    def full_scene(self):
        dg = bpy.context.evaluated_depsgraph_get()
        objs = []
        for ob in scene_objects():
            objs.append(obj_entry(ob, dg))
            self.known[ob.name] = {"m": objs[-1]["m"], "vis": objs[-1]["vis"], "sel": objs[-1]["sel"]}
        act = bpy.context.view_layer.objects.active
        return dict(self.info(), type="scene", objects=objs, act=act.name if act else None)

    def push_changes(self):
        if self.all_dirty:
            self.all_dirty = False
            self.dirty.clear()
            self.known = {}
            self.srv.broadcast(self.full_scene())
            self.last_view = None
            return
        for c in self.srv.authed():
            if c.need_scene:
                c.need_scene = False
                c.send(self.full_scene())
        dg = bpy.context.evaluated_depsgraph_get()
        obs = scene_objects()
        names = set()
        added, xf, vis, now = [], [], [], time.time()
        for ob in obs:
            names.add(ob.name)
            k = self.known.get(ob.name)
            if k is None:
                e = obj_entry(ob, dg); added.append(e)
                self.known[ob.name] = {"m": e["m"], "vis": e["vis"], "sel": e["sel"]}
                self.dirty.discard(ob.name)
                continue
            m = to_three(ob.matrix_world)
            if m != k["m"]:
                k["m"] = m; xf.append([ob.name, m])
            v = visible(ob)
            if v != k["vis"]:
                k["vis"] = v; vis.append([ob.name, v])
        gone = [n for n in list(self.known) if n not in names]
        for n in gone:
            del self.known[n]; self.dirty.discard(n)
        if added:
            self.srv.broadcast({"type": "add", "objects": added})
        if gone:
            self.srv.broadcast({"type": "del", "names": gone})
        if xf:
            self.srv.broadcast({"type": "xf", "objs": xf})
            self.scene_tick += 1
        if vis:
            self.srv.broadcast({"type": "vis", "objs": vis})
        # changed shapes and materials, at most 4 times a second per object
        geo = []
        for n in list(self.dirty):
            ob = bpy.data.objects.get(n)
            if not ob or n not in names:
                self.dirty.discard(n); continue
            if now - self.geo_t.get(n, 0) < 0.25:
                continue
            self.geo_t[n] = now; self.dirty.discard(n)
            if ob.type in SHAPED:
                geo.append({"n": n, "geo": mesh_of(ob, dg)})
        for g in geo:
            self.srv.broadcast(dict(g, type="geo"))
        # selection
        sel = sorted(ob.name for ob in obs if ob.select_get())
        act = bpy.context.view_layer.objects.active
        sk = (tuple(sel), act.name if act else None)
        if sk != getattr(self, "_sel", None):
            self._sel = sk
            self.scene_tick += 1
            self.srv.broadcast({"type": "sel", "sel": sel, "act": sk[1]})
        sc = bpy.context.scene
        pk = (bpy.data.filepath, sc.name)
        if pk != getattr(self, "_path", None):
            if getattr(self, "_path", None) is not None:
                self.srv.broadcast(dict(self.info(), type="info"))
            self._path = pk
        mk = (bpy.context.mode, tuple(bpy.context.tool_settings.mesh_select_mode))
        if mk != getattr(self, "_mode", None):            # Object / Edit Mode, and points / edges / faces
            self._mode = mk
            self.scene_tick += 1
            self.srv.broadcast({"type": "mode", "mode": mk[0], "selmode": list(mk[1])})
        if now - getattr(self, "_anim_t", 0) > 1:          # does the scene have animation? (looked at once a second)
            self._anim_t, self._anim = now, has_anim(sc)
        fk = (sc.frame_current, sc.frame_start, sc.frame_end, self.playing, getattr(self, "_anim", False))
        if fk != getattr(self, "_frame", None):
            self._frame = fk
            self.scene_tick += 1
            self.srv.broadcast({"type": "frame", "frame": fk[0], "fstart": fk[1], "fend": fk[2], "playing": self.playing, "anim": fk[4]})
        # the viewport
        if now > self.view_hold:
            v = view3d()
            if v:
                o = view_msg(v)
                if o != self.last_view:
                    self.last_view = o
                    self.srv.broadcast(dict(o, type="view"))

    # -- Blender's panels: sent again when something changed (at most about 6 times a second, and every 1.5 s anyway)
    def panels_soon(self):
        for c in self.srv.authed() if self.srv else []:
            if c.pan:
                c.pan["t"] = 0.0

    def panels_tick(self, force=False):
        now = time.time()
        for c in self.srv.authed():
            p = c.pan
            if not p:
                continue
            if not force and (now - p["t"] < 0.16 or (p["tick"] == self.scene_tick and now - p["t"] < 1.5)):
                continue
            p["t"], p["tick"] = now, self.scene_tick
            ob = bpy.context.view_layer.objects.active
            tabs = panel_tabs(ob)
            tab = p["tab"] if any(x[0] == p["tab"] for x in tabs) else (tabs[0][0] if tabs else "scene")
            ops = set()
            try:
                panels = build_tab(tab, ob, p["open"], p["shut"], ops)
            except Exception as e:
                traceback.print_exc()
                panels = [{"id": "cs_err", "n": "Problem", "c": [{"k": "l", "n": "Blender's panels couldn't be read: " + str(e)[:200]}]}]
            msg = {"type": "panels", "tab": tab, "tabs": tabs, "obj": ob.name if ob else None, "otype": ob.type if ob else None, "panels": panels}
            js = json.dumps(msg, separators=(",", ":"), default=str)
            if js != p["last"]:
                p["last"] = js
                c.pan_ops = ops
                c.out.put(js)

    # -- the portal
    def pending(self, v, now):
        if v.inflight and now - v.sent_t <= 1.5:
            return False
        if v.dirty or v.tick != self.scene_tick:
            return now - v.last_t >= 1 / 30
        return v.refine > 0 and now - v.last_t >= 1 / 12

    def portal_kick(self):
        """some window needs a new picture: ask the 3D View to draw (the picture is made while it draws)"""
        if not self.views or not portal_ok():
            return
        found = view3d()
        if not found:
            return
        area, sp = found[1], found[2]
        try:     # Blender's own 3D View changed its look (shading, overlays): draw the windows again
            sh, ov = sp.shading, sp.overlay
            look = (sh.type, sh.light, sh.color_type, sh.show_xray, sh.studio_light, ov.show_overlays, ov.show_floor, sp.clip_start, sp.clip_end)
        except Exception:
            look = None
        if look != getattr(self, "_look", None):
            self._look = look
            self.scene_tick += 1
        now = time.time()
        if not any(self.pending(v, now) for v in self.views.values()):
            return
        reg = max((r for r in area.regions if r.type == "WINDOW"), key=lambda r: r.width * r.height, default=None)
        if not reg:
            return
        self.portal_area, self.portal_region = area.as_pointer(), reg.as_pointer()
        area.tag_redraw()
        if not getattr(self, "kick_t", 0):
            self.kick_t = now
        # Blender's window isn't drawing (minimised, or behind a full-screen app): draw the windows from here instead
        if now - self.kick_t > 0.5 and now - getattr(self, "drawn_t", 0) > 0.5:
            try:
                with bpy.context.temp_override(window=found[0], area=area, region=reg):
                    self.portal_draw(forced=True)
                self.kick_t = 0
            except Exception:
                traceback.print_exc()
                self.kick_t = now

    def render_view(self, ctx, v):
        import gpu
        key = (id(v.c), v.win)
        off = self.offs.get(key)
        if off is not None and (off.width, off.height) != (v.w, v.h):
            try:
                off.free()
            except Exception:
                pass
            off = None
        if off is None:
            live = set((id(k[0]), k[1]) for k in self.views)
            for k in [k for k in self.offs if k not in live]:      # windows that are gone
                try:
                    self.offs.pop(k).free()
                except Exception:
                    pass
            off = gpu.types.GPUOffScreen(v.w, v.h, format="RGBA8")
            self.offs[key] = off
        sp = ctx.space_data
        cam = bpy.data.objects.get(v.blcam) if v.blcam else None
        view, proj = win_matrices(v.cam, v.blcam, v.w, v.h, sp, ctx.evaluated_depsgraph_get())
        ov, sh = sp.overlay, sp.shading
        hide = cam is not None and cam.type == "CAMERA" and ov.show_extras     # through a camera: don't draw the camera itself
        xray = v.xray and not sh.show_xray                                     # the window's X-ray: Blender's own
        if hide:
            ov.show_extras = False
        if xray:
            sh.show_xray = True
        try:
            off.draw_view3d(ctx.scene, ctx.view_layer, sp, ctx.region, view, proj, do_color_management=True)
        finally:
            if hide:
                ov.show_extras = True
            if xray:
                sh.show_xray = False
        buf = off.texture_color.read()
        buf.dimensions = v.w * v.h * 4
        px = np.asarray(buf, np.uint8).reshape(v.h, v.w, 4)[::-1, :, :3]
        return png_rgb(np.ascontiguousarray(px), v.w, v.h)

    def portal_draw(self, forced=False):
        ctx = bpy.context
        if not self.views or not ctx.area or ctx.area.as_pointer() != self.portal_area or not ctx.region or ctx.region.as_pointer() != self.portal_region:
            return
        self.drawn_t = time.time()
        t0 = time.time()
        for v in list(self.views.values()):
            if not self.pending(v, time.time()):
                continue
            if time.time() - t0 > 0.08:          # the rest at the next redraw, so Blender stays smooth
                break
            changed = v.dirty or v.tick != self.scene_tick
            v.dirty, v.tick = False, self.scene_tick
            shade = ctx.space_data.shading.type if ctx.space_data else "SOLID"
            v.refine = (16 if changed else v.refine - 1) if shade in ("MATERIAL", "RENDERED") else 0
            try:
                data = self.render_view(ctx, v)
            except Exception:
                traceback.print_exc()
                continue
            head = json.dumps({"type": "pic", "win": v.win, "n": v.n, "key": v.key, "w": v.w, "h": v.h}).encode()
            v.sent_n, v.inflight, v.sent_t, v.last_t = v.n, True, time.time(), time.time()
            self.kick_t = 0
            v.c.send_bin(b"CSF1" + struct.pack(">I", len(head)) + head + data)

    def step_play(self):
        sc = bpy.context.scene
        fps = sc.render.fps / max(1e-6, sc.render.fps_base)
        now = time.time()
        if now - self.play_t < 1.0 / fps:
            return
        self.play_t = now
        f = sc.frame_current + 1
        if f > sc.frame_end:
            f = sc.frame_start
        sc.frame_set(f)

    # -- what Cortex Scribe asks for
    def handle(self, c, m):
        t = m.get("type")
        if t == "_gone":
            for k in [k for k in self.views if k[0] is c]:
                del self.views[k]
            return
        if t == "hello":
            if not c.ok:
                ip = c.addr[0]
                fl = self.srv.fails.get(ip, [0, 0])
                if fl[0] >= 5 and time.time() - fl[1] < 60:
                    c.send({"type": "error", "why": "wait", "msg": "Too many wrong codes. Wait a minute."}); c.finish(); return
                if str(m.get("code", "")) != self.srv.code:
                    self.srv.fails[ip] = [fl[0] + 1, time.time()]
                    c.send({"type": "error", "why": "code", "msg": "That code doesn't match the one in Blender (N panel → Cortex Scribe)."}); c.finish(); return
                c.ok = True
            c.send(dict(self.info(), type="welcome"))
            c.need_scene = True
            return
        if not c.ok:
            c.close(); return
        rid = m.get("id")
        res = {}
        if t == "scene":
            c.need_scene = True
        elif t == "select":
            names = m.get("names") or []
            mode = m.get("mode", "set")
            if mode == "set":
                for ob in scene_objects():
                    ob.select_set(False)
            for n in names:
                ob = bpy.data.objects.get(n)
                if ob and ob.name in bpy.context.view_layer.objects:
                    ob.select_set(not ob.select_get() if mode == "toggle" else True)
            if names:
                ob = bpy.data.objects.get(names[-1])
                if ob and ob.name in bpy.context.view_layer.objects:
                    bpy.context.view_layer.objects.active = ob
        elif t == "xform":
            for n, a in m.get("objs") or []:
                ob = bpy.data.objects.get(n)
                if ob and isinstance(a, list) and len(a) == 16:
                    ob.matrix_world = to_blender([float(x) for x in a])
                    k = self.known.get(n)
                    if k:
                        k["m"] = to_three(ob.matrix_world)     # no echo of what Cortex Scribe just did
            if m.get("undo"):
                undo_push("Move in Cortex Scribe")
        elif t == "add":
            res["name"] = add_object(m.get("kind", "cube"), m.get("at"), m)
            undo_push("Add from Cortex Scribe")
        elif t == "delete":
            for n in m.get("names") or []:
                ob = bpy.data.objects.get(n)
                if ob:
                    bpy.data.objects.remove(ob, do_unlink=True)
            undo_push("Delete from Cortex Scribe")
        elif t == "duplicate":
            new = []
            for n in m.get("names") or []:
                ob = bpy.data.objects.get(n)
                if not ob:
                    continue
                cp = ob.copy()
                if ob.data is not None:
                    cp.data = ob.data.copy()
                for col in ob.users_collection:
                    col.objects.link(cp)
                cp.location = ob.location + Vector((0.5, 0.5, 0))
                new.append(cp.name)
            if new:
                for ob in scene_objects():
                    ob.select_set(False)
                for n in new:
                    bpy.data.objects[n].select_set(True)
                bpy.context.view_layer.objects.active = bpy.data.objects[new[-1]]
            res["names"] = new
            undo_push("Duplicate from Cortex Scribe")
        elif t == "color":
            hx = str(m.get("c", ""))
            if len(hx) == 7 and hx.startswith("#"):
                for n in m.get("names") or []:
                    ob = bpy.data.objects.get(n)
                    if ob:
                        set_color(ob, hx); self.dirty.add(ob.name)
                undo_push("Colour from Cortex Scribe")
        elif t == "hide":
            for n in m.get("names") or []:
                ob = bpy.data.objects.get(n)
                if ob:
                    ob.hide_set(bool(m.get("on", True)))
        elif t == "showall":
            for ob in scene_objects():
                if ob.hide_get():
                    ob.hide_set(False)
        elif t == "rename":
            ob = bpy.data.objects.get(m.get("name", ""))
            if ob and m.get("to"):
                ob.name = str(m["to"])[:60]
                res["name"] = ob.name
        elif t == "view":
            v = view3d()
            if v:
                loc, rot, dist = view_from_orbit(m)
                r3 = v[3]
                r3.view_location = loc; r3.view_rotation = rot; r3.view_distance = dist
                if r3.view_perspective == "CAMERA":
                    r3.view_perspective = "PERSP"
                if m.get("persp") in ("PERSP", "ORTHO"):
                    r3.view_perspective = m["persp"]
                v[2].lock_camera = False
                v[1].tag_redraw()
                self.last_view = view_msg(v)
                self.view_hold = time.time() + 0.35
                res["viewport"] = True
            else:
                res["viewport"] = False
        elif t == "frame":
            sc = bpy.context.scene
            sc.frame_set(int(max(sc.frame_start, min(sc.frame_end, int(m.get("frame", sc.frame_current))))))
        elif t == "play":
            self.playing = bool(m.get("on"))
            self.play_t = 0
        elif t in ("undo", "redo"):
            res["ok"] = run_op("ed." + t)
            self.all_dirty = True
        elif t == "render":
            res.update(render_png(m.get("quality", "quick")))
        elif t == "run":
            if not allow_scripts():
                raise RuntimeError("Running scripts from Cortex Scribe is switched off in Blender (N panel → Cortex Scribe).")
            undo_push("Before a script from Cortex Scribe")
            ns = {"bpy": bpy, "C": bpy.context, "D": bpy.data, "math": math, "Vector": Vector, "Matrix": Matrix, "Quaternion": Quaternion}
            try:
                import mathutils
                ns["mathutils"] = mathutils
            except Exception:
                pass
            exec(compile(str(m.get("code", "")), "<Cortex Scribe>", "exec"), ns)
            undo_push("Script from Cortex Scribe")
            self.all_dirty = True
        elif t == "import":
            res["names"] = import_meshes(m)
            undo_push("Model from Cortex Scribe")
        elif t == "portal":    # the portal: a window's view (size and camera)
            set_view(self, c, m)
            return
        elif t == "unportal":
            self.views.pop((c, str(m.get("win", ""))), None)
            return
        elif t == "portals":   # the windows still shown in Cortex Scribe: the others are forgotten
            keep = set(str(w) for w in (m.get("wins") or []))
            for k in [k for k in self.views if k[0] is c and k[1] not in keep]:
                del self.views[k]
            return
        elif t == "ack":       # Cortex Scribe has a window's last picture: the next one may come
            v = self.views.get((c, str(m.get("win", ""))))
            if v and v.sent_n == m.get("n"):
                v.inflight = False
            return
        elif t == "emode":     # Object Mode ↔ Edit Mode (the active object)
            res["mode"] = set_mode("EDIT" if m.get("to") == "EDIT" else "OBJECT")
            undo_push("Edit Mode (Cortex Scribe)")
        elif t == "eselmode":  # points, edges or faces
            kind = {"vert": "VERT", "edge": "EDGE", "face": "FACE"}.get(m.get("what"), "VERT")
            run_bl_op("mesh.select_mode", {"type": kind, "use_extend": bool(m.get("extend"))})
        elif t == "epick":     # a click in the window in Edit Mode
            res.update(edit_pick(m))
            undo_push("Loop cut (Cortex Scribe)" if res.get("loopcut") else "Select (Cortex Scribe)")
        elif t == "ebox":      # a box dragged in the window in Edit Mode
            res.update(edit_box(m))
            undo_push("Box select (Cortex Scribe)")
        elif t == "edrag":     # Move / Turn / Size / pull of the chosen points
            ph = m.get("phase")
            if ph == "start":
                self.edrag = EditDrag(m)
                res["pivot"] = list(self.edrag.pivot)
            elif ph in ("move", "end") and getattr(self, "edrag", None):
                self.edrag.apply(float(m.get("dx", 0)), float(m.get("dy", 0)))
                if ph == "end":
                    undo_push({"move": "Move", "turn": "Turn", "size": "Size", "normal": "Extrude"}.get(self.edrag.tool, "Move") + " (Cortex Scribe)")
                    self.edrag = None
            elif ph == "cancel" and getattr(self, "edrag", None):
                self.edrag.cancel()
                self.edrag = None
        elif t == "eop":       # a mesh tool (extrude, subdivide, merge, delete…)
            res.update(edit_op(str(m.get("op", "")), m.get("args")))
            undo_push(str(m.get("op", "")).replace("_", " ").capitalize() + " (Cortex Scribe)")
        elif t == "eadj":      # an amount being set (inset, bevel, subdivide, loop cut…): Blender undoes the last try and does it again
            ph = m.get("phase")
            if ph == "start":
                undo_push("Before %s (Cortex Scribe)" % m.get("op"))
                self.eadj = {"op": str(m.get("op", "")), "done": False}
                if m.get("w") and m.get("h"):      # how big one pixel of the window is at the chosen part (for amounts set by dragging)
                    try:
                        res["upp"] = EditDrag(dict(m, tool="move")).upp
                    except Exception:
                        pass
            elif ph == "value" and getattr(self, "eadj", None):
                if self.eadj["done"]:
                    with bpy.context.temp_override(**v3d_override()):
                        bpy.ops.ed.undo()
                try:
                    res.update(edit_op(self.eadj["op"], m.get("args")))
                    self.eadj["done"] = True
                finally:
                    undo_push(self.eadj["op"].capitalize() + " (Cortex Scribe)")
            elif ph == "redo":     # change the amount of what was just done (like Blender's Adjust Last Operation)
                with bpy.context.temp_override(**v3d_override()):
                    bpy.ops.ed.undo()
                res.update(edit_op(str(m.get("op", "")), m.get("args")))
                undo_push(str(m.get("op", "")).capitalize() + " (Cortex Scribe)")
            elif ph == "end":
                self.eadj = None
        elif t == "update":    # a newer add-on from Cortex Scribe (the one inside the app): written over this one, then reloaded
            if not allow_scripts():
                raise RuntimeError("Updating from Cortex Scribe is switched off in Blender (N panel → Cortex Scribe → Allow scripts).")
            py, toml = str(m.get("py", "")), str(m.get("toml", ""))
            if "bl_info" not in py or "def register" not in py or len(py) > 2_000_000:
                raise RuntimeError("That isn't the Cortex Scribe add-on")
            compile(py, "__init__.py", "exec")          # it must at least be valid Python
            here = os.path.dirname(os.path.abspath(__file__))
            for fname, text in (("__init__.py", py), ("blender_manifest.toml", toml)):
                if not text or (fname.endswith(".toml") and not os.path.exists(os.path.join(here, fname))):
                    continue
                tmp = os.path.join(here, fname + ".new")
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, os.path.join(here, fname))
            res["reload"] = True
            bpy.app.timers.register(_reload_self, first_interval=0.6)
        elif t == "menus":     # Blender's menus for the mode it is in
            ops = set()
            res["menus"] = blender_menus(ops)
            res["mode"] = bpy.context.mode
            c.menu_ops = ops
        elif t == "mop":       # a command from Blender's menus (only one they listed)
            op = str(m.get("op", ""))
            if op not in getattr(c, "menu_ops", set()):
                raise RuntimeError("That isn't in Blender's menus")
            kw = {k: (set(v) if isinstance(v, list) else v) for k, v in (m.get("pr") or {}).items() if isinstance(k, str) and v is not None}
            run_bl_op(op, kw)
            undo_push(_op_name(op) + " (Cortex Scribe)")
            res["name"] = _op_name(op)
        elif t == "shading":   # Blender's 3D View's shading (the windows show what it shows)
            found = view3d()
            if found and m.get("mode") in ("WIREFRAME", "SOLID", "MATERIAL", "RENDERED"):
                found[2].shading.type = m["mode"]
                found[1].tag_redraw()
        elif t == "panels":    # Blender's panels: which tab is open in the app (and which panels are open or closed)
            if not m.get("on", True):
                c.pan = None
                return
            c.pan = {"tab": str(m.get("tab") or "object"), "open": set(str(x) for x in (m.get("open") or [])[:300]),
                     "shut": set(str(x) for x in (m.get("shut") or [])[:300]), "last": None, "t": 0.0, "tick": -1}
            self.panels_tick(force=True)
            return
        elif t == "pset":      # a value changed in Blender's panels
            res["name"] = pset(m.get("a"), m.get("v"))
            if m.get("undo", True):
                undo_push("Change in Cortex Scribe")
            self.panels_soon()
        elif t == "pop":       # a button of Blender's panels
            op = str(m.get("op", ""))
            if op not in c.pan_ops or not (op.startswith("cs.") or _op_ok(op)):
                raise RuntimeError("That button isn't in the panels")
            res["name"] = panel_op(op, m.get("pr") if isinstance(m.get("pr"), dict) else {}, bpy.context.view_layer.objects.active)
            undo_push(res["name"] + " (Cortex Scribe)")
            self.panels_soon()
        elif t == "ping":
            pass
        else:
            raise RuntimeError("Blender doesn't know “%s” (update the Cortex Scribe add-on?)" % t)
        if rid is not None:
            c.send(dict(res, type="done", id=rid, ok=True))


# ---------------------------------------------------------------- Blender's panels in Cortex Scribe
# A Blender window can show Blender's own Properties panels (Render, Output, Scene, World, Object, Modifiers,
# Physics, Data, Material) for the active object: the add-on runs Blender's own panel code with a layout that only
# records what it would draw (properties, labels, buttons, rows and columns) and sends that as JSON. Values come
# back as "pset" (a property by its data path) and buttons as "pop" (only buttons a panel showed). Modifiers and
# the material's surface are drawn by Blender's C code, so they are listed here from Blender's data instead.
PANEL_TABS = [("object", "Object"), ("modifier", "Modifiers"), ("constraint", "Constraints"), ("data", "Data"), ("material", "Material"),
              ("particle", "Particles"), ("physics", "Physics"),
              ("scene", "Scene"), ("world", "World"), ("render", "Render"), ("output", "Output")]
ID_COLL = {"OBJECT": "objects", "SCENE": "scenes", "WORLD": "worlds", "MATERIAL": "materials", "MESH": "meshes", "CAMERA": "cameras",
           "LIGHT": "lights", "CURVE": "curves", "ARMATURE": "armatures", "LATTICE": "lattices", "META": "metaballs", "VOLUME": "volumes",
           "SPEAKER": "speakers", "LIGHT_PROBE": "lightprobes", "COLLECTION": "collections", "TEXTURE": "textures", "KEY": "shape_keys",
           "CURVES": "hair_curves", "POINTCLOUD": "pointclouds", "PARTICLE": "particles", "FONT": "fonts", "IMAGE": "images",
           "NODETREE": "node_groups", "LINESTYLE": "linestyles", "GREASEPENCIL": "grease_pencils", "GREASEPENCIL_V3": "grease_pencils_v3"}
RNA_COLL = {"Object": "objects", "Scene": "scenes", "World": "worlds", "Material": "materials", "Mesh": "meshes", "Camera": "cameras",
            "Light": "lights", "Curve": "curves", "Armature": "armatures", "Lattice": "lattices", "MetaBall": "metaballs", "Volume": "volumes",
            "Speaker": "speakers", "LightProbe": "lightprobes", "Collection": "collections", "Texture": "textures", "Key": "shape_keys",
            "Curves": "hair_curves", "PointCloud": "pointclouds", "ParticleSettings": "particles", "VectorFont": "fonts", "Image": "images",
            "NodeTree": "node_groups", "FreestyleLineStyle": "linestyles", "GreasePencil": "grease_pencils"}
COLLS = set(ID_COLL.values()) | set(RNA_COLL.values())


def id_coll(idd):
    """the bpy.data collection an ID is in (Blender 4.2+ says it with id_type; before, by its type: SunLight → Light)"""
    t = getattr(idd, "id_type", None)
    if t in ID_COLL:
        return ID_COLL[t]
    s = getattr(idd, "bl_rna", None)
    while s is not None:
        if s.identifier in RNA_COLL:
            return RNA_COLL[s.identifier]
        s = s.base
    return None


DATA_KEY = {"MESH": "mesh", "CAMERA": "camera", "LIGHT": "light", "CURVE": "curve", "SURFACE": "curve", "FONT": "curve", "ARMATURE": "armature",
            "LATTICE": "lattice", "META": "meta_ball", "SPEAKER": "speaker", "LIGHT_PROBE": "lightprobe", "VOLUME": "volume",
            "POINTCLOUD": "pointcloud", "CURVES": "curves", "GREASEPENCIL": "grease_pencil"}
PHYS_KEY = {"COLLISION": "collision", "CLOTH": "cloth", "SOFT_BODY": "soft_body", "FLUID": "fluid", "DYNAMIC_PAINT": "dynamic_paint"}
CTX_MEMBERS = sorted(set(DATA_KEY.values()) | set(PHYS_KEY.values()) | {"material", "material_slot", "world", "rigid_body", "rigid_body_constraint",
                     "particle_system", "particle_settings", "texture", "texture_slot", "bone", "edit_bone", "pose_bone", "line_style", "brush", "texture_user"})
OP_BLOCK = ("wm.", "script.", "preferences.", "screen.", "file.", "export_", "import_", "render.", "image.", "sound.", "text.", "ui.", "buttons.",
            "outliner.", "ed.", "console.", "info.", "cachefile.", "sequencer.", "clip.", "node.", "workspace.")
PANEL_SKIP = ("_PT_context_", "_PT_custom_props", "_PT_animation", "_PT_preview", "_presets")


class _OpRec:
    """the properties a panel sets on a button (op.type = 'CLOTH')"""
    def __init__(self):
        object.__setattr__(self, "_p", {})

    def __setattr__(self, k, v):
        self._p[k] = v

    def __getattr__(self, k):
        if k.startswith("_"):
            raise AttributeError(k)
        return self._p.get(k)


class _Rec:
    """a layout that records what Blender's panel code would draw"""
    def __init__(self, kind="col", **kw):
        d = self.__dict__
        d.update(kind=kind, items=[], kw=kw, use_property_split=False, use_property_decorate=True, active=True, enabled=True,
                 alignment="EXPAND", scale_x=1.0, scale_y=1.0, operator_context="INVOKE_DEFAULT", emboss="NORMAL", alert=False,
                 activate_init=False, ui_units_x=0, ui_units_y=0)

    def __setattr__(self, k, v):
        self.__dict__[k] = v

    def _sub(self, kind, **kw):
        r = _Rec(kind, **kw)
        r.use_property_split = self.use_property_split
        self.items.append(r)
        return r

    def row(self, align=False, heading="", **k): return self._sub("row", heading=heading)
    def column(self, align=False, heading="", **k): return self._sub("col", heading=heading)
    def box(self): return self._sub("box")
    def split(self, factor=0.0, align=False): return self._sub("row")
    def grid_flow(self, **k): return self._sub("col")
    def column_flow(self, columns=0, align=False): return self._sub("col")

    def panel(self, idname, default_closed=False):
        hd, body = _Rec("row"), _Rec("col")
        body.use_property_split = self.use_property_split
        self.items.append(("sub", str(idname), bool(default_closed), hd, body))
        return hd, body

    def panel_prop(self, data, prop):
        return self.panel(prop, getattr(data, prop, False) is False)

    def prop(self, data, property, text=None, index=-1, expand=False, slider=False, toggle=-1, icon_only=False, invert_checkbox=False, **k):
        self.items.append(("prop", data, property, text, index, expand, slider, icon_only, self.use_property_split))
    def props_enum(self, data, property): self.prop(data, property, expand=True)
    def prop_enum(self, data, property, value, text=None, **k): self.items.append(("penum", data, property, value, text))
    def prop_search(self, data, property, search_data, search_property, text=None, **k): self.prop(data, property, text=text)
    def prop_menu_enum(self, data, property, text=None, **k): self.prop(data, property, text=text)
    def prop_with_popover(self, data, property, text=None, **k): self.prop(data, property, text=text)
    def prop_with_menu(self, data, property, text=None, **k): self.prop(data, property, text=text)
    def template_ID(self, data, property, **k): self.prop(data, property, text="")
    def template_ID_preview(self, data, property, **k): self.prop(data, property, text="")
    def prop_decorator(self, *a, **k): pass
    def label(self, text="", **k): self.items.append(("label", str(text)))
    def separator(self, *a, **k): self.items.append(("sep",))
    def separator_spacer(self): pass
    def context_pointer_set(self, *a, **k): pass
    def context_string_set(self, *a, **k): pass
    def popover(self, *a, **k): pass

    def operator(self, operator, text=None, **k):
        op = _OpRec()
        self.items.append(("op", operator, text, op))
        return op

    def operator_menu_enum(self, operator, property, text=None, **k):
        op = _OpRec()
        self.items.append(("opm", operator, property, text, op))
        return op

    def operator_enum(self, operator, property, **k): self.operator_menu_enum(operator, property)
    def menu(self, menu, text=None, **k): self.items.append(("menu", str(menu), text))
    def menu_contents(self, menu): self.items.append(("menuc", str(menu)))

    def template_list(self, listtype_name, list_id="", dataptr=None, propname="", active_dataptr=None, active_propname="", *a, **k):
        self.items.append(("list", dataptr, propname, active_dataptr, active_propname))

    def template_shape_key_tree(self, *a, **k):          # Blender 5's shape keys (drawn in C): the same as a list
        ob = bpy.context.object
        key = getattr(getattr(ob, "data", None), "shape_keys", None)
        if key is not None:
            self.items.append(("list", key, "key_blocks", ob, "active_shape_key_index"))

    def __getattr__(self, name):           # templates drawn in C (lists, curves, node views): nothing to show
        def f(*a, **k):
            return _Rec("col")
        return f


class _Fake:
    """stands in for the panel while its draw() runs: its layout, and its own methods (draw_settings, …)"""
    def __init__(self, cls, layout):
        self._cls, self.layout = cls, layout

    def __getattr__(self, k):
        import inspect, types
        v = inspect.getattr_static(self._cls, k)
        if isinstance(v, (staticmethod, classmethod)):
            return getattr(self._cls, k)
        if isinstance(v, types.FunctionType):
            return types.MethodType(v, self)
        return getattr(self._cls, k)


def _all_panels():
    out, seen = [], set()
    def walk(c):
        for s in c.__subclasses__():
            if s not in seen:
                seen.add(s)
                out.append(s)
                walk(s)
    walk(bpy.types.Panel)
    return out


def panel_classes(tab):
    ps = [c for c in _all_panels() if getattr(c, "bl_space_type", "") == "PROPERTIES" and getattr(c, "bl_context", "") == tab
          and getattr(c, "bl_region_type", "WINDOW") == "WINDOW" and not any(s in c.__name__ for s in PANEL_SKIP)
          and "INSTANCED" not in getattr(c, "bl_options", set())]
    return sorted(ps, key=lambda c: getattr(c, "bl_order", 0))       # stable: Blender's own order otherwise


def panel_members(ob):
    sc = bpy.context.scene
    d = {k: None for k in CTX_MEMBERS}
    d.update(scene=sc, world=sc.world, object=ob, active_object=ob)
    if ob is not None:
        k = DATA_KEY.get(ob.type)
        if k:
            d[k] = ob.data
        d["material"] = ob.active_material
        if ob.material_slots and 0 <= ob.active_material_index < len(ob.material_slots):
            d["material_slot"] = ob.material_slots[ob.active_material_index]
        for md in ob.modifiers:
            if md.type in PHYS_KEY:
                d[PHYS_KEY[md.type]] = md
        d["rigid_body"] = getattr(ob, "rigid_body", None)
        d["rigid_body_constraint"] = getattr(ob, "rigid_body_constraint", None)
        ps = getattr(ob, "particle_systems", None)
        if ps and ps.active:
            d["particle_system"], d["particle_settings"] = ps.active, ps.active.settings
        d["selected_objects"], d["selected_editable_objects"] = [ob], [ob]
    return d


def embedded_owner(idd):
    for coll in ("materials", "worlds", "lights", "textures", "linestyles", "scenes"):
        for owner in getattr(bpy.data, coll, []):
            if getattr(owner, "node_tree", None) == idd:
                return coll, owner.name, "node_tree"
    return None


def data_addr(data):
    """where a struct lives: [bpy.data collection, the ID's name, the path inside it] (None: it can't be changed from here)"""
    idd = getattr(data, "id_data", None)
    if idd is None:
        return None
    try:
        path = "" if data == idd else data.path_from_id()
    except Exception:
        return None
    if getattr(idd, "is_embedded_data", False):
        own = embedded_owner(idd)
        if not own:
            return None
        coll, name, pre = own
        path = pre + ("." + path if path else "")
    else:
        coll = id_coll(idd)
        if not coll or getattr(idd, "library", None) is not None:
            return None
        name = idd.name
    return [coll, name, path]


def _hexa(c, linear):
    v = [srgb(x) if linear else max(0.0, min(1.0, x)) for x in list(c)[:3]]
    return "#%02x%02x%02x" % tuple(int(round(x * 255)) for x in v)


def prop_item(data, attr, text=None, index=-1, expand=False, slider=False, icon_only=False, split=False):
    if data is None or not isinstance(attr, str) or attr.startswith("["):
        return None
    try:
        rna = data.bl_rna.properties[attr]
        val = getattr(data, attr)
    except Exception:
        return None
    t, sub, n = rna.type, getattr(rna, "subtype", "NONE"), getattr(rna, "array_length", 0)
    if t == "COLLECTION":
        return None
    a = data_addr(data)
    label = text if text is not None else ("" if index >= 0 else rna.name)
    it = {"k": "p", "n": label, "d": (rna.description or "")[:200]}
    try:
        ro = data.is_property_readonly(attr)
    except Exception:
        ro = rna.is_readonly
    if a is None or ro:
        it["ro"] = 1
    if a is not None:
        it["a"] = a + [attr, index]
    if split:
        it["sp"] = 1
    if t == "BOOLEAN":
        it["t"] = "b"
        it["v"] = (bool(val[index]) if index >= 0 else [bool(x) for x in val]) if n else bool(val)
        if icon_only:
            it["ic"] = 1
    elif t in ("INT", "FLOAT"):
        if t == "FLOAT" and sub in ("COLOR", "COLOR_GAMMA") and n in (3, 4) and index < 0:
            it.update(t="c", v=_hexa(val, sub == "COLOR"), al=round(float(val[3]), 4) if n == 4 else None, lin=sub == "COLOR")
            return it
        deg = t == "FLOAT" and getattr(rna, "unit", "NONE") == "ROTATION"
        conv = (lambda x: round(math.degrees(x), 4)) if deg else ((lambda x: round(float(x), 6)) if t == "FLOAT" else int)
        it["t"] = "i" if t == "INT" else "f"
        it["v"] = (conv(val[index]) if index >= 0 else [conv(x) for x in val]) if n else conv(val)
        for k, src in (("mn", "hard_min"), ("mx", "hard_max"), ("smn", "soft_min"), ("smx", "soft_max")):
            x = getattr(rna, src, None)
            if x is not None and abs(x) < 1e30:
                it[k] = conv(x)
        if t == "FLOAT":
            it["pr"] = min(6, max(0, getattr(rna, "precision", 3)))
        u = getattr(rna, "unit", "NONE")
        it["u"] = "°" if deg else {"LENGTH": " m", "TIME": " s", "MASS": " kg", "CAMERA": " mm", "POWER": " W", "TEMPERATURE": " °C"}.get(u, "")
        if sub == "PERCENTAGE":
            it["u"] = " %"
        if slider or sub == "FACTOR":
            it["sl"] = 1
    elif t == "STRING":
        it.update(t="s", v=str(val)[:2000])
        if sub in ("FILE_PATH", "DIR_PATH", "FILE_NAME"):
            it["file"] = 1
    elif t == "ENUM":
        items = [[e.identifier, e.name] for e in rna.enum_items] if rna.enum_items else []
        if not items:
            try:
                items = [[x[0], x[1]] for x in rna.enum_items_static] or []
            except Exception:
                items = []
        if attr == "engine" and isinstance(data, bpy.types.RenderSettings):      # render engines: a list Blender makes on the fly
            ev = "BLENDER_EEVEE_NEXT" if (4, 2, 0) <= bpy.app.version < (5, 0, 0) else "BLENDER_EEVEE"
            items = [[ev, "EEVEE"], ["BLENDER_WORKBENCH", "Workbench"]] + [[e.bl_idname, e.bl_label] for e in bpy.types.RenderEngine.__subclasses__() if getattr(e, "bl_idname", "")]
        if not items and isinstance(val, str) and val:
            items = [[val, val.replace("_", " ").title()]]
        it.update(t="e", v=sorted(val) if isinstance(val, set) else val, it=items[:300])
        if rna.is_enum_flag:
            it["flag"] = 1
        if expand:
            it["ex"] = 1
    elif t == "POINTER":
        it["t"] = "ptr"
        it["v"] = val.name if (val is not None and hasattr(val, "name")) else None
        ft = getattr(rna, "fixed_type", None)
        coll = None
        if ft is not None and getattr(ft, "identifier", None):
            idt = {"Object": "objects", "Material": "materials", "World": "worlds", "Collection": "collections", "Camera": "cameras",
                   "Image": "images", "Texture": "textures", "NodeTree": "node_groups", "Mesh": "meshes", "Light": "lights"}.get(ft.identifier)
            coll = idt
        if coll and not it.get("ro"):
            it["opts"] = [x.name for x in getattr(bpy.data, coll)][:300]
        elif val is None or not hasattr(val, "name"):
            return None
        if not coll:
            it["ro"] = 1
    else:
        return None
    return it


def _op_ok(idname):
    if not isinstance(idname, str) or "." not in idname or idname.startswith(OP_BLOCK):
        return False
    mod, name = idname.split(".", 1)
    return hasattr(getattr(bpy.ops, mod, None), name)


def _op_name(idname):
    try:
        mod, name = idname.split(".", 1)
        return getattr(getattr(bpy.ops, mod), name).get_rna_type().name
    except Exception:
        return idname


def _jsonable(v):
    if isinstance(v, (bool, int, float, str)) or v is None:
        return v
    if isinstance(v, (set, list, tuple)):
        return [x for x in v if isinstance(x, (bool, int, float, str))]
    return None


def ser_layout(r, ops, budget):
    out = []
    for it in r.items:
        if budget[0] <= 0:
            break
        budget[0] -= 1
        if isinstance(it, _Rec):
            c = ser_layout(it, ops, budget)
            if c:
                node = {"k": "row" if it.kind == "row" else "box" if it.kind == "box" else "col", "c": c}
                if it.kw.get("heading"):
                    node["h"] = str(it.kw["heading"])
                if not it.enabled or not it.active:
                    node["off"] = 1
                out.append(node)
            continue
        k = it[0]
        if k == "prop":
            x = prop_item(it[1], it[2], it[3], it[4], it[5], it[6], it[7], it[8])
            if x:
                out.append(x)
        elif k == "penum":
            data, attr, value, text = it[1], it[2], it[3], it[4]
            a = data_addr(data) if data is not None else None
            try:
                rna = data.bl_rna.properties[attr]
                nm = text if text is not None else next((e.name for e in rna.enum_items if e.identifier == value), value)
                cur_v = getattr(data, attr)
            except Exception:
                continue
            out.append({"k": "pe", "n": nm, "val": value, "on": value in cur_v if isinstance(cur_v, set) else cur_v == value, "a": (a + [attr, -1]) if a else None})
        elif k == "label":
            if it[1]:
                out.append({"k": "l", "n": it[1]})
        elif k == "sep":
            if out and out[-1].get("k") != "sep":
                out.append({"k": "sep"})
        elif k == "op":
            if _op_ok(it[1]):
                ops.add(it[1])
                pr = {kk: _jsonable(vv) for kk, vv in it[3]._p.items()}
                out.append({"k": "op", "op": it[1], "n": it[2] or _op_name(it[1]), "pr": pr})      # an icon-only button (text "") gets its name
        elif k == "opm":
            if _op_ok(it[1]):
                try:
                    mod, name = it[1].split(".", 1)
                    rna = getattr(getattr(bpy.ops, mod), name).get_rna_type().properties[it[2]]
                    items = [[e.identifier, e.name] for e in rna.enum_items][:200]
                except Exception:
                    continue
                ops.add(it[1])
                out.append({"k": "opm", "op": it[1], "prop": it[2], "n": it[3] or _op_name(it[1]), "it": items, "pr": {kk: _jsonable(vv) for kk, vv in it[4]._p.items()}})
        elif k == "list":         # a list (vertex groups, shape keys, UV maps…): its items, which one is active
            x = list_item(it[1], it[2], it[3], it[4])
            if x:
                out.append(x)
        elif k == "sub":
            hd, body = ser_layout(it[3], ops, budget), ser_layout(it[4], ops, budget)
            title = next((x["n"] for x in hd if x.get("k") == "l"), it[1].replace("_", " ").title())
            if body:
                out.append({"k": "sub", "id": it[1], "n": title, "closed": 1 if it[2] else 0, "hd": [x for x in hd if x.get("k") != "l"], "c": body})
    return out


def list_item(data, prop, adata, aprop):
    try:
        coll = getattr(data, prop)
        act = int(getattr(adata, aprop)) if adata is not None and aprop else -1
    except Exception:
        return None
    rows = []
    for i, x in enumerate(list(coll)[:200]):
        nm = getattr(x, "name", None)
        if nm is None and hasattr(x, "material"):
            nm = x.material.name if x.material else "(empty)"
        row = {"n": str(nm if nm is not None else i)}
        if hasattr(x, "name") and isinstance(nm, str):
            a = data_addr(x)
            if not a:           # some items (vertex groups) can't say their own path: the list's path and the item's place
                base = data_addr(data)
                if base:
                    a = [base[0], base[1], (base[2] + "." if base[2] else "") + "%s[%d]" % (prop, i)]
            if a:
                row["a"] = a + ["name", -1]
        if hasattr(x, "value") and isinstance(getattr(x, "value"), float) and hasattr(x, "slider_min"):     # a shape key's value
            v = prop_item(x, "value", text="")
            if v:
                row["v"] = v
        rows.append(row)
    aa = data_addr(adata) if adata is not None else None
    return {"k": "list", "it": rows, "act": act, "aa": (aa + [aprop, -1]) if aa and aprop else None}


MOD_SKIP = {"rna_type", "name", "type", "show_expanded", "is_override_data_local", "persistent_uid", "is_active", "use_pin_to_last",
            "show_in_editmode", "show_on_cage", "execution_time", "use_apply_on_spline", "show_viewport", "show_render", "is_override_data"}


def modifier_panels(ob, ops):
    try:
        items = [[e.identifier, e.name] for e in bpy.ops.object.modifier_add.get_rna_type().properties["type"].enum_items]
    except Exception:
        items = []
    ops.update({"object.modifier_add", "object.modifier_remove", "object.modifier_apply", "object.modifier_move_up", "object.modifier_move_down"})
    head = {"id": "cs_mod_add", "n": "", "hide": 1, "c": [{"k": "opm", "op": "object.modifier_add", "prop": "type", "n": "Add Modifier", "it": items, "pr": {}}]}
    out = [head]
    for md in ob.modifiers:
        body = []
        for p in md.bl_rna.properties:
            if p.identifier in MOD_SKIP or p.type == "COLLECTION":
                continue
            x = prop_item(md, p.identifier, split=True)
            if x:
                body.append(x)
        if md.type == "NODES":
            body.extend(gn_inputs(md))
        body.append({"k": "row", "c": [{"k": "op", "op": "object.modifier_move_up", "n": "Move up", "pr": {"modifier": md.name}},
                                         {"k": "op", "op": "object.modifier_move_down", "n": "Move down", "pr": {"modifier": md.name}},
                                         {"k": "op", "op": "object.modifier_apply", "n": "Apply", "pr": {"modifier": md.name}},
                                         {"k": "op", "op": "object.modifier_remove", "n": "Remove", "pr": {"modifier": md.name}, "danger": 1}]})
        hd = [x for x in (prop_item(md, "name", text=""), prop_item(md, "show_viewport", text="", icon_only=True), prop_item(md, "show_render", text="", icon_only=True)) if x]
        out.append({"id": "cs_mod:" + md.name, "n": md.name, "hd": hd, "c": body})
    return out


def gn_inputs(md):
    """the inputs of a geometry-nodes modifier (its node group's inputs, kept as the modifier's own values)"""
    ng = md.node_group
    if ng is None:
        return []
    if hasattr(ng, "interface"):
        socks = [it for it in ng.interface.items_tree if getattr(it, "item_type", "") == "SOCKET" and it.in_out == "INPUT"]
    else:
        socks = list(getattr(ng, "inputs", []))
    a = data_addr(md)
    rows = [{"k": "l", "n": "Inputs of “%s”" % ng.name}]
    ins = getattr(getattr(md, "properties", None), "inputs", None)
    if ins is not None and hasattr(ins, "bl_rna"):        # Blender 5: the inputs are the modifier's own settings
        for it in socks:
            if it.identifier not in ins.bl_rna.properties:
                continue
            sock = getattr(ins, it.identifier, None)       # each input has its own value (and whether it comes from an attribute)
            if sock is None or not hasattr(sock, "bl_rna") or "value" not in sock.bl_rna.properties:
                continue
            x = prop_item(sock, "value", text=it.name, split=True)
            if not x:
                continue
            if a:            # Blender can't name this path itself: the modifier's path, then properties.inputs.<input>
                x["a"] = [a[0], a[1], (a[2] + "." if a[2] else "") + "properties.inputs." + it.identifier, "value", -1]
                if not sock.is_property_readonly("value"):
                    x.pop("ro", None)
            rows.append(x)
        return rows
    for it in socks:
        key = it.identifier
        if key not in md.keys():
            continue
        v = md[key]
        st = getattr(it, "socket_type", "") or getattr(it, "bl_socket_idname", "")
        x = {"k": "p", "n": it.name, "d": (getattr(it, "description", "") or "")[:200], "sp": 1}
        if a:
            x["a"] = a + ['["%s"]' % key, -1]
        else:
            x["ro"] = 1
        if isinstance(v, bool) or "Bool" in st:
            x.update(t="b", v=bool(v))
        elif isinstance(v, int) and "Menu" not in st:
            x.update(t="i", v=int(v))
        elif isinstance(v, float):
            x.update(t="f", v=round(v, 6), pr=3)
        elif isinstance(v, str):
            x.update(t="s", v=v)
        elif hasattr(v, "name") and isinstance(v, bpy.types.ID):
            coll = id_coll(v)
            x.update(t="ptr", v=v.name, opts=[o.name for o in getattr(bpy.data, coll)][:300] if coll else None)
        elif v is None and ("Object" in st or "Material" in st or "Collection" in st):
            coll = "objects" if "Object" in st else "materials" if "Material" in st else "collections"
            x.update(t="ptr", v=None, opts=[o.name for o in getattr(bpy.data, coll)][:300])
        else:
            try:
                arr = list(v)
            except Exception:
                continue
            if "Color" in st and len(arr) in (3, 4):
                x.update(t="c", v=_hexa(arr, True), al=round(float(arr[3]), 4) if len(arr) == 4 else None, lin=True)
            else:
                x.update(t="f", v=[round(float(y), 6) for y in arr], pr=3)
        for k2, src in (("mn", "min_value"), ("mx", "max_value")):
            y = getattr(it, src, None)
            if isinstance(y, (int, float)) and abs(y) < 1e30 and x.get("t") in ("f", "i"):
                x[k2] = y
        rows.append(x)
    return rows


CON_SKIP = {"rna_type", "name", "type", "show_expanded", "is_override_data_local", "is_valid", "active", "error_location", "error_rotation", "enabled", "mute"}


def constraint_panels(ob, ops):
    try:
        items = [[e.identifier, e.name] for e in bpy.types.Constraint.bl_rna.properties["type"].enum_items]
    except Exception:
        items = []
    ops.update({"cs.con_add", "cs.con_remove", "cs.con_move"})
    out = [{"id": "cs_con_add", "n": "", "hide": 1, "c": [{"k": "opm", "op": "cs.con_add", "prop": "type", "n": "Add Object Constraint", "it": items, "pr": {}}]}]
    for c in ob.constraints:
        body = [x for x in (prop_item(c, p.identifier, split=True) for p in c.bl_rna.properties if p.identifier not in CON_SKIP and p.type != "COLLECTION") if x]
        body.append({"k": "row", "c": [{"k": "op", "op": "cs.con_move", "n": "Move up", "pr": {"name": c.name, "d": -1}},
                                         {"k": "op", "op": "cs.con_move", "n": "Move down", "pr": {"name": c.name, "d": 1}},
                                         {"k": "op", "op": "cs.con_remove", "n": "Delete", "pr": {"name": c.name}, "danger": 1}]})
        on = "enabled" if "enabled" in c.bl_rna.properties else "mute"
        hd = [x for x in (prop_item(c, "name", text=""), prop_item(c, on, text="", icon_only=True)) if x]
        out.append({"id": "cs_con:" + c.name, "n": c.name, "hd": hd, "c": body})
    return out


def particle_head(ob, ops):
    ops.update({"object.particle_system_add", "object.particle_system_remove"})
    rows = []
    x = list_item(ob, "particle_systems", ob.particle_systems, "active_index")
    if x:
        rows.append(x)
    rows.append({"k": "row", "c": [{"k": "op", "op": "object.particle_system_add", "n": "Add", "pr": {}}, {"k": "op", "op": "object.particle_system_remove", "n": "Remove", "pr": {}}]})
    ps = ob.particle_systems.active
    if ps is not None:
        y = prop_item(ps, "settings", text="Settings")
        if y:
            rows.append(y)
    return {"id": "cs_part", "n": "Particle systems", "hide": 1, "c": rows}


# ---- Blender's menus (the 3D View's Select, Add, Object / Mesh…): recorded from Blender's own menu code like the panels
MENUS_OBJECT = [("VIEW3D_MT_view", "View"), ("VIEW3D_MT_select_object", "Select"), ("VIEW3D_MT_add", "Add"), ("VIEW3D_MT_object", "Object")]
MENUS_EDIT = [("VIEW3D_MT_view", "View"), ("VIEW3D_MT_select_edit_mesh", "Select"), ("VIEW3D_MT_mesh_add", "Add"), ("VIEW3D_MT_edit_mesh", "Mesh"),
              ("VIEW3D_MT_edit_mesh_vertices", "Vertex"), ("VIEW3D_MT_edit_mesh_edges", "Edge"), ("VIEW3D_MT_edit_mesh_faces", "Face"), ("VIEW3D_MT_uv_map", "UV")]
MENU_BLOCK = OP_BLOCK + ("transform.", "view3d.", "object.mode_set", "anim.", "paint.", "sculpt.", "gpencil.", "marker.", "pose.")


def menu_items(name, ctx, ops, depth, budget):
    cls = getattr(bpy.types, name, None)
    if cls is None or depth > 3 or budget[0] <= 0:
        return []
    try:
        if hasattr(cls, "poll") and not cls.poll(ctx):
            return []
    except Exception:
        return []
    r = _Rec("col")
    try:
        cls.draw(_Fake(cls, r), ctx)
    except Exception:
        pass
    out = []

    def walk(rec):
        for it in rec.items:
            if budget[0] <= 0:
                return
            budget[0] -= 1
            if isinstance(it, _Rec):
                walk(it)
                continue
            k = it[0]
            if k == "op" and isinstance(it[1], str) and not it[1].startswith(MENU_BLOCK) and _op_ok(it[1]):
                ops.add(it[1])
                out.append({"k": "op", "op": it[1], "n": it[2] if it[2] else _op_name(it[1]), "pr": {kk: _jsonable(vv) for kk, vv in it[3]._p.items()}})
            elif k == "opm" and isinstance(it[1], str) and not it[1].startswith(MENU_BLOCK) and _op_ok(it[1]):
                try:
                    mod, nm = it[1].split(".", 1)
                    rna = getattr(getattr(bpy.ops, mod), nm).get_rna_type().properties[it[2]]
                    its = [[e.identifier, e.name] for e in rna.enum_items][:100]
                except Exception:
                    continue
                ops.add(it[1])
                out.append({"k": "opm", "op": it[1], "prop": it[2], "n": it[3] or _op_name(it[1]), "it": its, "pr": {kk: _jsonable(vv) for kk, vv in it[4]._p.items()}})
            elif k == "menu":
                sub = menu_items(it[1], ctx, ops, depth + 1, budget)
                if sub:
                    sc = getattr(bpy.types, it[1], None)
                    out.append({"k": "sub", "n": it[2] or (getattr(sc, "bl_label", "") if sc else it[1]), "c": sub})
            elif k == "menuc":
                out.extend(menu_items(it[1], ctx, ops, depth + 1, budget))
            elif k == "prop":
                x = prop_item(it[1], it[2], it[3])
                if x and x.get("t") == "b" and not isinstance(x.get("v"), list):
                    out.append(x)
            elif k == "label" and it[1]:
                out.append({"k": "l", "n": it[1]})
            elif k == "sep" and out and out[-1].get("k") != "sep":
                out.append({"k": "sep"})
    walk(r)
    while out and out[-1].get("k") == "sep":
        out.pop()
    return out


def blender_menus(ops):
    edit = bpy.context.mode == "EDIT_MESH"
    budget = [2500]
    menus = []
    with bpy.context.temp_override(**v3d_override()):
        ctx = bpy.context
        for name, label in (MENUS_EDIT if edit else MENUS_OBJECT):
            items = menu_items(name, ctx, ops, 0, budget)
            if items:
                menus.append({"n": label, "c": items})
    return menus


def node_inputs(tree, out_type, socket="Surface"):
    """the inputs of the node behind the output's Surface (the Principled BSDF, Background, …)"""
    if tree is None:
        return []
    outs = [n for n in tree.nodes if n.type == out_type]
    node_out = next((n for n in outs if getattr(n, "is_active_output", False)), outs[0] if outs else None)
    if node_out is None or socket not in node_out.inputs or not node_out.inputs[socket].is_linked:
        return [{"k": "l", "n": "Nothing is connected to the " + socket.lower() + "."}]
    node = node_out.inputs[socket].links[0].from_node
    rows = [{"k": "l", "n": node.name}]
    for s in node.inputs:
        if not getattr(s, "enabled", True) or getattr(s, "hide_value", False) or not hasattr(s, "default_value"):
            continue
        if s.is_linked:
            rows.append({"k": "l", "n": s.name + ": " + s.links[0].from_node.name, "dim": 1})
            continue
        x = prop_item(s, "default_value", text=s.name, split=True)
        if x:
            rows.append(x)
    return rows


def material_slots(ob, ops):
    rows = []
    if not hasattr(ob, "material_slots"):
        return rows
    for i, sl in enumerate(ob.material_slots):
        rows.append({"k": "slot", "i": i, "n": sl.material.name if sl.material else "(empty)", "on": i == ob.active_material_index,
                     "a": data_addr(ob) + ["active_material_index", -1]})
    ops.update({"object.material_slot_add", "object.material_slot_remove", "cs.material_new"})
    rows.append({"k": "row", "c": [{"k": "op", "op": "object.material_slot_add", "n": "Add slot", "pr": {}},
                                    {"k": "op", "op": "object.material_slot_remove", "n": "Remove slot", "pr": {}},
                                    {"k": "op", "op": "cs.material_new", "n": "New material", "pr": {}}]})
    if ob.material_slots and 0 <= ob.active_material_index < len(ob.material_slots):
        x = prop_item(ob.material_slots[ob.active_material_index], "material", text="Material")
        if x:
            rows.append(x)
    return rows


def build_tab(tab, ob, opened, shut, ops):
    """the panels of one tab for the active object: [{ id, n, closed, hide, hd, c, sub }]"""
    if tab == "modifier":
        return modifier_panels(ob, ops) if ob is not None and hasattr(ob, "modifiers") else []
    if tab == "constraint":
        return constraint_panels(ob, ops) if ob is not None else []
    members = panel_members(ob)
    found = view3d()
    extra = {}
    if found:     # a Properties editor (or any area) for panels that look at it
        win = found[0]
        area = next((a for a in win.screen.areas if a.type == "PROPERTIES"), None)
        if area is not None:
            extra = {"window": win, "area": area}
    panels, byid = [], {}
    with bpy.context.temp_override(**extra, **members):
        ctx = bpy.context
        for cls in panel_classes(tab):
            pid = getattr(cls, "bl_idname", "") or cls.__name__
            try:
                if hasattr(cls, "poll") and not cls.poll(ctx):
                    continue
            except Exception:
                continue
            parent = getattr(cls, "bl_parent_id", "")
            if parent and parent not in byid:
                continue
            opts = getattr(cls, "bl_options", set())
            p = {"id": pid, "n": getattr(cls, "bl_label", pid), "closed": 1 if "DEFAULT_CLOSED" in opts else 0}
            if "HIDE_HEADER" in opts:
                p["hide"] = 1
            budget = [1500]
            if hasattr(cls, "draw_header"):
                r = _Rec("row")
                try:
                    cls.draw_header(_Fake(cls, r), ctx)
                    p["hd"] = ser_layout(r, ops, budget)
                except Exception:
                    pass
            show = pid in opened or (not p["closed"] and pid not in shut) or p.get("hide")
            if show:
                if pid.endswith("_MATERIAL_PT_surface") or pid == "MATERIAL_PT_surface":
                    p["c"] = node_inputs(ob.active_material.node_tree if ob is not None and ob.active_material and ob.active_material.use_nodes else None, "OUTPUT_MATERIAL")
                elif pid.endswith("_WORLD_PT_surface"):
                    w = bpy.context.scene.world
                    p["c"] = node_inputs(w.node_tree if w and w.use_nodes else None, "OUTPUT_WORLD")
                elif hasattr(cls, "draw"):
                    r = _Rec("col")
                    try:
                        cls.draw(_Fake(cls, r), ctx)
                    except Exception:
                        pass
                    p["c"] = ser_layout(r, ops, budget)
                if not p.get("c") and not p.get("hd") and not p.get("hide"):
                    if pid not in opened and not p["closed"]:
                        continue          # nothing to show at all
            byid[pid] = p
            if parent:
                byid[parent].setdefault("sub", []).append(p)
            else:
                panels.append(p)
    if tab == "material" and ob is not None:
        panels.insert(0, {"id": "cs_mat_slots", "n": "Material", "hide": 1, "c": material_slots(ob, ops)})
    if tab == "particle" and ob is not None:
        panels.insert(0, particle_head(ob, ops))
    return panels


def panel_tabs(ob):
    tabs = []
    for tab, label in PANEL_TABS:
        if tab in ("object", "modifier", "constraint", "physics", "material", "particle") and ob is None:
            continue
        if tab == "particle" and ob.type != "MESH":
            continue
        if tab == "modifier" and not hasattr(ob, "modifiers"):
            continue
        if tab == "material" and not hasattr(ob, "material_slots"):
            continue
        if tab == "data" and (ob is None or ob.type not in DATA_KEY):
            continue
        if tab == "physics" and (ob is None or ob.type not in ("MESH", "CURVE", "SURFACE", "FONT", "LATTICE", "EMPTY")):
            continue
        name = label
        if tab == "data" and ob is not None:
            name = {"MESH": "Mesh", "CAMERA": "Camera", "LIGHT": "Light", "CURVE": "Curve", "FONT": "Text", "ARMATURE": "Armature"}.get(ob.type, "Data")
        tabs.append([tab, name])
    return tabs


def resolve_addr(a):
    """[collection, ID name, path, attr, index] → (struct, attr, index, rna property)"""
    if not isinstance(a, list) or len(a) != 5:
        raise RuntimeError("Not a property")
    coll, name, path, attr, index = a
    if coll not in COLLS:
        raise RuntimeError("Can't change that from here")
    idd = getattr(bpy.data, coll).get(str(name))
    if idd is None:
        raise RuntimeError("“%s” isn't in Blender any more" % name)
    data = idd.path_resolve(str(path)) if path else idd
    rna = data.bl_rna.properties[str(attr)]
    return data, str(attr), int(index), rna


def pset(a, v):
    if isinstance(a, list) and len(a) == 5 and isinstance(a[3], str) and a[3].startswith('["'):      # a geometry-nodes input (an ID property)
        coll, name, path, attr, index = a
        if coll not in COLLS:
            raise RuntimeError("Can't change that from here")
        idd = getattr(bpy.data, coll).get(str(name))
        data = idd.path_resolve(str(path)) if (idd is not None and path) else idd
        key = attr[2:-2]
        if data is None or key not in data.keys():
            raise RuntimeError("That input isn't there any more")
        cur = data[key]
        if isinstance(v, dict) and "c" in v:
            hx = str(v.get("c", "#000000"))
            rgb = [lin(int(hx[i:i + 2], 16) / 255) for i in (1, 3, 5)]
            arr = list(cur)
            arr[:3] = rgb
            if len(arr) == 4 and v.get("al") is not None:
                arr[3] = float(v["al"])
            data[key] = arr
        elif isinstance(cur, bool):
            data[key] = bool(v)
        elif isinstance(cur, int):
            data[key] = int(round(float(v)))
        elif isinstance(cur, float):
            data[key] = float(v)
        elif isinstance(cur, str):
            data[key] = str(v)
        elif cur is None or isinstance(cur, bpy.types.ID):
            coll2 = id_coll(cur) if cur is not None else None
            found = None
            if v:
                for c2 in ([coll2] if coll2 else ["objects", "materials", "collections"]):
                    found = getattr(bpy.data, c2).get(str(v))
                    if found:
                        break
            data[key] = found
        else:
            arr = list(cur)
            if int(index) >= 0:
                arr[int(index)] = float(v)
            else:
                arr = [float(x) for x in list(v)[:len(arr)]]
            data[key] = arr
        ob = idd if isinstance(idd, bpy.types.Object) else None
        if ob is not None:
            ob.update_tag()
        return key
    data, attr, index, rna = resolve_addr(a)
    ro = data.is_property_readonly(attr) if hasattr(data, "is_property_readonly") else rna.is_readonly      # lists (vertex groups…) have only their RNA
    if ro:
        raise RuntimeError("Blender doesn't let that be changed")
    t = rna.type
    def conv(x):
        if t == "BOOLEAN":
            return bool(x)
        if t == "INT":
            return int(round(float(x)))
        if t == "FLOAT":
            x = float(x)
            return math.radians(x) if getattr(rna, "unit", "NONE") == "ROTATION" else x
        if t == "STRING":
            return str(x)[:5000]
        return x
    n = getattr(rna, "array_length", 0)
    if t == "FLOAT" and getattr(rna, "subtype", "") in ("COLOR", "COLOR_GAMMA") and isinstance(v, dict):
        hx = str(v.get("c", "#000000"))
        rgb = [int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        if rna.subtype == "COLOR":
            rgb = [lin(x) for x in rgb]
        cur = list(getattr(data, attr))
        cur[:3] = rgb
        if n == 4 and v.get("al") is not None:
            cur[3] = max(0.0, min(1.0, float(v["al"])))
        setattr(data, attr, cur)
    elif t == "ENUM":
        setattr(data, attr, set(v) if rna.is_enum_flag else str(v))
    elif t == "POINTER":
        ft = rna.fixed_type.identifier if rna.fixed_type else ""
        coll = {"Object": "objects", "Material": "materials", "World": "worlds", "Collection": "collections", "Camera": "cameras",
                "Image": "images", "Texture": "textures", "NodeTree": "node_groups", "Mesh": "meshes", "Light": "lights"}.get(ft)
        if not coll:
            raise RuntimeError("Can't choose that from here")
        setattr(data, attr, getattr(bpy.data, coll).get(str(v)) if v else None)
    elif n and index >= 0:
        cur = list(getattr(data, attr))
        cur[index] = conv(v)
        setattr(data, attr, cur)
    elif n:
        setattr(data, attr, [conv(x) for x in list(v)[:n]])
    else:
        setattr(data, attr, conv(v))
    return rna.name


def panel_op(idname, props, ob):
    if idname.startswith("cs.con_"):
        if ob is None:
            raise RuntimeError("Choose an object first")
        if idname == "cs.con_add":
            c = ob.constraints.new(str(props.get("type") or "COPY_LOCATION"))
            return c.name
        c = ob.constraints.get(str(props.get("name") or ""))
        if c is None:
            raise RuntimeError("That constraint isn't there any more")
        if idname == "cs.con_remove":
            ob.constraints.remove(c)
            return "Deleted"
        i = list(ob.constraints).index(c)
        j = max(0, min(len(ob.constraints) - 1, i + (1 if int(props.get("d") or 0) > 0 else -1)))
        ob.constraints.move(i, j)
        return "Moved"
    if idname == "cs.material_new":
        if ob is None or not hasattr(ob, "material_slots"):
            raise RuntimeError("Choose an object first")
        mat = bpy.data.materials.new(ob.name + " material")
        mat.use_nodes = True
        if ob.material_slots and 0 <= ob.active_material_index < len(ob.material_slots):
            ob.material_slots[ob.active_material_index].material = mat
        else:
            ob.data.materials.append(mat)
        return mat.name
    mod, name = idname.split(".", 1)
    op = getattr(getattr(bpy.ops, mod), name)
    kw = {k: (set(v) if isinstance(v, list) else v) for k, v in (props or {}).items() if isinstance(k, str) and v is not None}
    members = panel_members(ob)
    found = view3d()
    extra = {"window": found[0], "area": found[1]} if found else {}
    with bpy.context.temp_override(**extra, **members):
        r = op("EXEC_DEFAULT", **kw)
    if "FINISHED" not in r:
        raise RuntimeError("Blender couldn't do that here (%s)" % _op_name(idname))
    return _op_name(idname)


# ---------------------------------------------------------------- Edit Mode from Cortex Scribe
# A Blender window can switch Blender into Edit Mode and edit the mesh: Blender's own picture shows the points,
# edges and faces; a click in the window is turned into a ray with the window's own camera and Blender finds the
# point, edge or face under it (hidden ones only with X-ray), a dragged box chooses all visible ones in it, and
# Move / Turn / Size / pull along the normal move the chosen points from the window's drag. The mesh tools are
# Blender's own operators (extrude, inset, bevel, loop cut, subdivide, merge, fill, delete…), run with Blender's 3D
# View as their place; an amount set by dragging (or typed afterwards) is applied again on Blender's undo, like
# Blender's “Adjust last operation”.
import bmesh  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

EDIT_OPS = {     # what the app may ask for → Blender's operator and the values it may set
    "extrude": ("mesh.extrude_region_move", {}), "inset": ("mesh.inset", {"thickness", "depth", "use_individual"}),
    "bevel": ("mesh.bevel", {"offset", "segments", "affect"}), "subdivide": ("mesh.subdivide", {"number_cuts", "smoothness"}),
    "loopcut": ("mesh.loopcut_slide", {"number_cuts", "edge_index", "object_index"}), "delete": ("mesh.delete", {"type"}),
    "dissolve_verts": ("mesh.dissolve_verts", set()), "dissolve_edges": ("mesh.dissolve_edges", set()), "dissolve_faces": ("mesh.dissolve_faces", set()),
    "merge": ("mesh.merge", {"type"}), "remove_doubles": ("mesh.remove_doubles", {"threshold"}), "fill": ("mesh.edge_face_add", set()),
    "select_all": ("mesh.select_all", {"action"}), "select_linked": ("mesh.select_linked", set()), "select_more": ("mesh.select_more", set()),
    "select_less": ("mesh.select_less", set()), "hide": ("mesh.hide", {"unselected"}), "reveal": ("mesh.reveal", set()),
    "smooth": ("mesh.faces_shade_smooth", set()), "flat": ("mesh.faces_shade_flat", set()), "normals": ("mesh.normals_make_consistent", {"inside"}),
    "flip": ("mesh.flip_normals", set()), "split": ("mesh.split", set()), "separate": ("mesh.separate", {"type"}),
    "triangulate": ("mesh.quads_convert_to_tris", set()), "tris_to_quads": ("mesh.tris_convert_to_quads", set()),
    "knife_project": None, "bridge": ("mesh.bridge_edge_loops", set()), "solidify": ("mesh.solidify", {"thickness"}),
    "spin": None, "poke": ("mesh.poke", set()), "wireframe": ("mesh.wireframe", {"thickness"}),
}


def v3d_override():
    """Blender's 3D View (window, area, region) as the place for operators that need one"""
    found = view3d()
    if not found:
        return {}
    win, area = found[0], found[1]
    reg = max((r for r in area.regions if r.type == "WINDOW"), key=lambda r: r.width * r.height, default=None)
    d = {"window": win, "area": area, "screen": win.screen}
    if reg is not None:
        d["region"] = reg
    return d


def edit_objects():
    if bpy.context.mode != "EDIT_MESH":
        return []
    obs = [o for o in (getattr(bpy.context, "objects_in_mode", None) or []) if o.type == "MESH"]
    act = bpy.context.view_layer.objects.active
    if not obs and act is not None and act.type == "MESH" and act.mode == "EDIT":
        obs = [act]
    return obs


def run_bl_op(idname, kw=None):
    mod, name = idname.split(".", 1)
    op = getattr(getattr(bpy.ops, mod), name)
    with bpy.context.temp_override(**v3d_override()):
        r = op("EXEC_DEFAULT", **(kw or {}))
    if "FINISHED" not in r:
        raise RuntimeError("Blender couldn't do that here")
    return r


def set_mode(to):
    ob = bpy.context.view_layer.objects.active
    if ob is None:
        raise RuntimeError("Click an object first")
    if to == "EDIT" and ob.type != "MESH":
        raise RuntimeError("Edit Mode from Cortex Scribe works for meshes")
    with bpy.context.temp_override(**v3d_override()):
        bpy.ops.object.mode_set(mode=to)
    return bpy.context.mode


class _Pix:
    """the window's camera: world points → pixels in the window, and a pixel → a ray"""
    def __init__(self, m):
        self.w, self.h = max(16, int(m.get("w") or 0)), max(16, int(m.get("h") or 0))
        found = view3d()
        sp = found[2] if found else None
        cam = m.get("cam") if isinstance(m.get("cam"), dict) else None
        self.view, self.proj = win_matrices(cam, m.get("blcam"), self.w, self.h, sp)
        self.pv = self.proj @ self.view
        self.inv = self.pv.inverted()
        self.ortho = abs(self.proj[3][3] - 1) < 1e-6
        self.eye = self.view.inverted().translation

    def px(self, co):
        p = self.pv @ Vector((co[0], co[1], co[2], 1.0))
        if p.w <= 1e-9:
            return None
        return ((p.x / p.w + 1) / 2 * self.w, (1 - p.y / p.w) / 2 * self.h, p.z / p.w)

    def pxs(self, cos):          # many points at once (numpy): x, y, depth, in front
        a = np.c_[cos, np.ones(len(cos))] @ np.array(self.pv).T
        wv = a[:, 3].copy()
        ok = wv > 1e-9
        wv[~ok] = 1
        return (a[:, 0] / wv + 1) / 2 * self.w, (1 - a[:, 1] / wv) / 2 * self.h, a[:, 2] / wv, ok

    def ray(self, x, y):
        nx, ny = x / self.w * 2 - 1, 1 - y / self.h * 2
        a = self.inv @ Vector((nx, ny, -1, 1))
        b = self.inv @ Vector((nx, ny, 1, 1))
        a, b = a.xyz / a.w, b.xyz / b.w
        return a, (b - a).normalized()

    def visible(self, bvh, mw_inv, co_world):
        """nothing of the mesh in front of this point (seen from the window's camera)"""
        o = (co_world - (self.view.inverted().to_3x3() @ Vector((0, 0, -1))) * 1e4) if self.ortho else self.eye
        d = co_world - o
        dist = d.length
        if dist < 1e-9:
            return True
        oo, dd = mw_inv @ o, (mw_inv.to_3x3() @ d).normalized()
        far = (mw_inv @ co_world - oo).length
        hit = bvh.ray_cast(oo, dd, far)
        return hit[0] is None or hit[3] >= far - max(1e-4, far * 1e-4)


def edit_pick(m):
    """a click in the window: the point / edge / face under it (Blender's select mode), chosen like a click in Blender"""
    obs = edit_objects()
    if not obs:
        raise RuntimeError("Blender isn't in Edit Mode")
    P = _Pix(m)
    x, y = float(m.get("x", 0)), float(m.get("y", 0))
    xray = bool(m.get("xray"))
    want = m.get("what") or {0: "vert", 1: "edge", 2: "face"}[[i for i, on in enumerate(bpy.context.tool_settings.mesh_select_mode) if on][0]]
    best = None          # (score, object, element)
    for ob in obs:
        me, mw = ob.data, ob.matrix_world
        mi = mw.inverted()
        bm = bmesh.from_edit_mesh(me)
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.index_update()
            seq.ensure_lookup_table()
        bvh = BVHTree.FromBMesh(bm)
        o, d = P.ray(x, y)
        hit = bvh.ray_cast(mi @ o, (mi.to_3x3() @ d).normalized())
        if want == "face":
            if hit[0] is not None:
                f = bm.faces[hit[2]]
                if not f.hide:
                    dist = (mw @ hit[0] - o).length
                    if best is None or dist < best[0]:
                        best = (dist, ob, f)
            continue
        world = [mw @ v.co for v in bm.verts]
        cand = []
        if want == "vert":
            for v, cw in zip(bm.verts, world):
                if v.hide:
                    continue
                p = P.px(cw)
                if p is None:
                    continue
                dd = math.hypot(p[0] - x, p[1] - y)
                if dd <= 14:
                    cand.append((dd, v, cw))
        else:
            for e in bm.edges:
                if e.hide:
                    continue
                a, b = P.px(world[e.verts[0].index]), P.px(world[e.verts[1].index])
                if a is None or b is None:
                    continue
                vx, vy = b[0] - a[0], b[1] - a[1]
                L2 = vx * vx + vy * vy
                t = 0 if L2 < 1e-9 else max(0.0, min(1.0, ((x - a[0]) * vx + (y - a[1]) * vy) / L2))
                dd = math.hypot(a[0] + t * vx - x, a[1] + t * vy - y)
                if dd <= 10:
                    cand.append((dd, e, world[e.verts[0].index].lerp(world[e.verts[1].index], t)))
        cand.sort(key=lambda c: c[0])
        for dd, el, cw in cand[:40]:
            if xray or P.visible(bvh, mi, cw):
                if best is None or dd < best[0]:
                    best = (dd, ob, el)
                break
    mode = m.get("mode", "set")
    if m.get("loopcut"):          # the loop cut tool: the edge under the pointer (whatever the select mode)
        if best is None or not isinstance(best[2], bmesh.types.BMEdge):
            raise RuntimeError("Point at an edge of the mesh")
        idx = obs.index(best[1])
        edit_op("loopcut", {"number_cuts": int(m.get("cuts") or 1), "object_index": idx, "edge_index": best[2].index})
        return {"hit": True, "loopcut": True, "edge": best[2].index, "oi": idx}
    if mode == "set":
        run_bl_op("mesh.select_all", {"action": "DESELECT"})
    if best is not None:
        ob, el = best[1], best[2]
        bm = bmesh.from_edit_mesh(ob.data)
        on = not el.select if mode == "toggle" else True
        el.select_set(on)
        if on:
            bm.select_history.add(el)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(ob.data, loop_triangles=False, destructive=False)
        if bpy.context.view_layer.objects.active != ob:
            bpy.context.view_layer.objects.active = ob
    return {"hit": best is not None, "what": want, "n": edit_count()}


def edit_box(m):
    """a box dragged in the window: the points / edges / faces in it (only visible ones, unless X-ray)"""
    obs = edit_objects()
    if not obs:
        raise RuntimeError("Blender isn't in Edit Mode")
    P = _Pix(m)
    x0, x1 = sorted((float(m.get("x0", 0)), float(m.get("x1", 0))))
    y0, y1 = sorted((float(m.get("y0", 0)), float(m.get("y1", 0))))
    xray, mode = bool(m.get("xray")), m.get("mode", "set")
    if mode == "set":
        run_bl_op("mesh.select_all", {"action": "DESELECT"})
    sm = bpy.context.tool_settings.mesh_select_mode
    checks = 0
    for ob in obs:
        me, mw = ob.data, ob.matrix_world
        mi = mw.inverted()
        bm = bmesh.from_edit_mesh(me)
        bm.verts.index_update()
        bvh = BVHTree.FromBMesh(bm) if not xray else None
        world = [mw @ v.co for v in bm.verts]
        pix = [P.px(c) for c in world]
        inside = [p is not None and x0 <= p[0] <= x1 and y0 <= p[1] <= y1 for p in pix]
        seen = {}

        def vis(i):
            nonlocal checks
            if xray:
                return True
            if i not in seen:
                checks += 1
                seen[i] = checks > 20000 or P.visible(bvh, mi, world[i])
            return seen[i]
        on = mode != "sub"
        if sm[0]:
            for v in bm.verts:
                if not v.hide and inside[v.index] and vis(v.index):
                    v.select_set(on)
        elif sm[1]:
            for e in bm.edges:
                a, b = e.verts[0].index, e.verts[1].index
                if not e.hide and inside[a] and inside[b] and vis(a) and vis(b):
                    e.select_set(on)
        else:
            for f in bm.faces:
                if f.hide:
                    continue
                c = mw @ f.calc_center_median()
                p = P.px(c)
                if p is not None and x0 <= p[0] <= x1 and y0 <= p[1] <= y1 and (xray or P.visible(bvh, mi, c)):
                    f.select_set(on)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(me, loop_triangles=False, destructive=False)
    return {"n": edit_count()}


def edit_count():
    n = 0
    for ob in edit_objects():
        bm = bmesh.from_edit_mesh(ob.data)
        sm = bpy.context.tool_settings.mesh_select_mode
        seq = bm.verts if sm[0] else bm.edges if sm[1] else bm.faces
        n += sum(1 for x in seq if x.select)
    return n


class EditDrag:
    """Move / Turn / Size (and pull along the normal) of the chosen points, from a drag in the window"""
    def __init__(self, m):
        self.P = _Pix(m)
        self.tool = m.get("tool", "move")
        self.items = []
        tot, n, nor = Vector(), 0, Vector()
        for ob in edit_objects():
            bm = bmesh.from_edit_mesh(ob.data)
            bm.verts.index_update()
            sel = [v for v in bm.verts if v.select and not v.hide]
            mw = ob.matrix_world
            self.items.append((ob, [(v.index, v.co.copy()) for v in sel]))
            for v in sel:
                tot += mw @ v.co
                n += 1
            for f in bm.faces:
                if f.select:
                    nor += mw.to_3x3() @ f.normal
            if not any(f.select for f in bm.faces):
                for v in sel:
                    nor += mw.to_3x3() @ v.normal
        if not n:
            raise RuntimeError("Choose some points first (click them)")
        self.pivot = tot / n
        self.normal = nor.normalized() if nor.length > 1e-9 else Vector((0, 0, 1))
        p0 = self.P.px(self.pivot)
        self.p0 = p0
        # how many Blender units one pixel is at the chosen points (for Move)
        a, b = self.P.ray(p0[0], p0[1]), self.P.ray(p0[0] + 1, p0[1])
        depth = (self.pivot - a[0]).dot(a[1])
        self.upp = ((a[0] + a[1] * depth) - (b[0] + b[1] * depth)).length or 0.01
        vi = self.view_inv = self.P.view.inverted().to_3x3()
        self.eye_dir = (vi @ Vector((0, 0, -1))).normalized()
        self.right, self.up, self.fwd = (vi @ Vector((1, 0, 0))).normalized(), (vi @ Vector((0, 1, 0))).normalized(), (vi @ Vector((0, 0, -1))).normalized()

    def apply(self, dx, dy):
        if self.tool == "move":
            T = Matrix.Translation(self.right * (dx * self.upp) - self.up * (dy * self.upp))
        elif self.tool == "normal":       # along the normal: the drag measured along where the normal points on screen
            s = self.P.px(self.pivot + self.normal * self.upp * 100)
            sv = (s[0] - self.p0[0], s[1] - self.p0[1]) if s else (0, 0)
            L = math.hypot(sv[0], sv[1])
            if L > 35:            # 100 pixels' worth of the normal shows as at least 35 pixels: follow it on screen
                amt = (dx * sv[0] + dy * sv[1]) / L * self.upp * 100 / L
            else:                 # the normal points (almost) at you: dragging up pulls it out, like towards you
                amt = -dy * self.upp * (1 if self.normal.dot(self.eye_dir) < 0 else -1)
            T = Matrix.Translation(self.normal * amt)
        elif self.tool == "turn":
            T = Matrix.Translation(self.pivot) @ Matrix.Rotation(-dx * 0.012, 4, self.fwd) @ Matrix.Translation(-self.pivot)
        else:
            f = max(0.0, min(50.0, math.exp(-dy * 0.006 + dx * 0.004)))
            T = Matrix.Translation(self.pivot) @ Matrix.Scale(f, 4) @ Matrix.Translation(-self.pivot)
        for ob, vs in self.items:
            bm = bmesh.from_edit_mesh(ob.data)
            bm.verts.ensure_lookup_table()
            mw = ob.matrix_world
            mi = mw.inverted()
            for i, co in vs:
                if i < len(bm.verts):
                    bm.verts[i].co = mi @ (T @ (mw @ co))
            bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=False)

    def cancel(self):
        for ob, vs in self.items:
            bm = bmesh.from_edit_mesh(ob.data)
            bm.verts.ensure_lookup_table()
            for i, co in vs:
                if i < len(bm.verts):
                    bm.verts[i].co = co
            bmesh.update_edit_mesh(ob.data, loop_triangles=True, destructive=False)


def edit_op(name, args):
    spec = EDIT_OPS.get(name)
    if not spec:
        raise RuntimeError("Blender doesn't know “%s”" % name)
    idname, allowed = spec
    kw = {k: v for k, v in (args or {}).items() if k in allowed and isinstance(v, (int, float, str, bool))}
    if name == "extrude":
        kw = {"TRANSFORM_OT_translate": {"value": (0, 0, 0)}}
    elif name == "loopcut":
        kw = {"MESH_OT_loopcut": {"number_cuts": max(1, min(100, int(kw.get("number_cuts") or 1))), "smoothness": 0, "falloff": "INVERSE_SQUARE",
                                  "object_index": int(kw.get("object_index") or 0), "edge_index": int(kw.get("edge_index") or 0)},
              "TRANSFORM_OT_edge_slide": {"value": 0}}
    run_bl_op(idname, kw)
    return {"n": edit_count()}


class View:
    __slots__ = ("c", "win", "w", "h", "cam", "blcam", "xray", "n", "key", "dirty", "tick", "inflight", "sent_n", "sent_t", "last_t", "refine")


def set_view(link, c, m):
    win = str(m.get("win", ""))[:80]
    if not win:
        return
    w, h = int(m.get("w") or 0), int(m.get("h") or 0)
    if w < 16 or h < 16:
        return
    k = min(1.0, math.sqrt(1.6e6 / (w * h)), 1920 / w, 1920 / h)       # at most about 1.6 megapixels
    w, h = max(16, int(w * k)), max(16, int(h * k))
    v = link.views.get((c, win))
    if v is None:
        if len([1 for k2 in link.views if k2[0] is c]) >= 12:
            return
        v = View()
        v.c, v.win, v.inflight, v.sent_n, v.sent_t, v.last_t, v.tick, v.refine = c, win, False, -1, 0.0, 0.0, -1, 0
        link.views[(c, win)] = v
    v.w, v.h, v.n, v.key = w, h, m.get("n"), str(m.get("key", ""))[:400]
    v.blcam = str(m.get("blcam") or "")[:80] or None
    v.xray = bool(m.get("xray"))
    cam = m.get("cam") if isinstance(m.get("cam"), dict) else {"th": 0.8, "ph": 1.15, "dist": 6, "tgt": [0, 0.8, 0]}
    v.cam = {"th": float(cam.get("th", 0.8)), "ph": float(cam.get("ph", 1.15)), "dist": float(cam.get("dist", 6)), "tgt": [float(x) for x in (cam.get("tgt") or [0, 0, 0])[:3]],
             "fov": float(cam.get("fov") or 40), "ortho": max(0.0, float(cam.get("ortho") or 0))}
    v.dirty = True


def has_anim(sc):
    """something in the scene moves over time (keyframes on an object, its shape, material or the scene)"""
    def ad(idb):
        a = getattr(idb, "animation_data", None)
        return bool(a and (a.action or a.drivers or a.nla_tracks))
    try:
        if ad(sc) or ad(sc.world):
            return True
        for ob in sc.objects:
            if ad(ob) or ad(getattr(ob, "data", None)) or (ob.type == "MESH" and ob.data.shape_keys and ad(ob.data.shape_keys)):
                return True
    except Exception:
        return True
    return False


def win_matrices(cam, blcam, w, h, sp, dg=None):
    """a window's view and projection (Blender's matrices): its own orbit camera, or the Blender camera it looks through"""
    ob = bpy.data.objects.get(blcam) if blcam else None
    clip0 = max(1e-3, sp.clip_start) if sp else 0.01
    clip1 = max(sp.clip_end, clip0 + 1) if sp else 1000.0
    if ob is not None and ob.type == "CAMERA":
        return ob.matrix_world.inverted(), ob.calc_matrix_camera(dg or bpy.context.evaluated_depsgraph_get(), x=w, y=h)
    cam = cam or {"th": 0.8, "ph": 1.15, "dist": 6, "tgt": [0, 0, 0], "fov": 40}
    loc, rot, dist = view_from_orbit(cam)
    eye = loc + rot @ Vector((0, 0, dist))
    view = (Matrix.Translation(eye) @ rot.to_matrix().to_4x4()).inverted()
    if float(cam.get("ortho") or 0) > 0:      # a flat view: ortho = the width of the longer side
        return view, orthographic(float(cam["ortho"]), w / h, clip1)
    return view, perspective(float(cam.get("fov") or 40), w / h, clip0, clip1)


def orthographic(width, aspect, far):
    hw = width / 2 if aspect >= 1 else width / 2 * aspect
    hh = hw / aspect
    return Matrix(((1 / hw, 0, 0, 0), (0, 1 / hh, 0, 0), (0, 0, -1 / far, 0), (0, 0, 0, 1)))


def perspective(fovy, aspect, near, far):
    t = 1 / math.tan(math.radians(max(1.0, min(170.0, fovy))) / 2)
    return Matrix(((t / aspect, 0, 0, 0), (0, t, 0, 0), (0, 0, (far + near) / (near - far), 2 * far * near / (near - far)), (0, 0, -1, 0)))


def png_rgb(rgb, w, h):
    """a PNG (RGB, no filtering, quick compression) from rows top to bottom"""
    raw = np.empty((h, w * 3 + 1), np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = rgb.reshape(h, w * 3)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw.tobytes(), 1)) + chunk(b"IEND", b"")


def portal_ok():
    """Blender can draw the windows' views: it has its window (not only the command line) and numpy"""
    return np is not None and not bpy.app.background


def _portal_draw():
    try:
        if LINK.running:
            LINK.portal_draw()
    except Exception:
        traceback.print_exc()


def allow_scripts():
    try:
        return bool(bpy.context.preferences.addons[__name__].preferences.allow_scripts)
    except Exception:
        return os.environ.get("CS_BLENDER_SCRIPTS", "1") != "0"


def undo_push(msg):
    try:
        bpy.ops.ed.undo_push(message=msg)
    except Exception:
        pass


def run_op(path):
    mod, name = path.split(".")
    op = getattr(getattr(bpy.ops, mod), name)
    v = view3d()
    try:
        if v and hasattr(bpy.context, "temp_override"):
            with bpy.context.temp_override(window=v[0], area=v[1]):
                op()
        else:
            op()
        return True
    except Exception:
        return False


PRIMS = {
    "cube": ("primitive_cube_add", {"size": 1.0}), "sphere": ("primitive_uv_sphere_add", {"radius": 0.5}),
    "cylinder": ("primitive_cylinder_add", {"radius": 0.5, "depth": 1.0}), "cone": ("primitive_cone_add", {"radius1": 0.5, "depth": 1.0}),
    "torus": ("primitive_torus_add", {"major_radius": 0.5, "minor_radius": 0.15}), "plane": ("primitive_plane_add", {"size": 2.0}),
    "monkey": ("primitive_monkey_add", {"size": 1.0}), "ico": ("primitive_ico_sphere_add", {"radius": 0.5}),
}


def add_object(kind, at, m=None):
    if kind == "camera":       # a camera at a window's angle (a camera-angle window of a Blender window)
        cam = bpy.data.cameras.new(str(m.get("name") or "Cortex camera")[:60])
        cam.lens = max(1.0, min(5000.0, float(m.get("lens") or 50)))
        ob = bpy.data.objects.new(cam.name, cam)
        bpy.context.scene.collection.objects.link(ob)
        mat = m.get("m")
        if isinstance(mat, list) and len(mat) == 16:
            ob.matrix_world = to_blender([float(x) for x in mat])
        return ob.name
    op, kw = PRIMS.get(kind, PRIMS["cube"])
    loc = pb(at) if isinstance(at, list) and len(at) == 3 else bpy.context.scene.cursor.location.copy()
    for ob in scene_objects():
        ob.select_set(False)
    getattr(bpy.ops.mesh, op)(location=loc, **kw)
    ob = bpy.context.view_layer.objects.active
    return ob.name if ob else None


def import_meshes(m):
    """a 3D model from Cortex Scribe: every part becomes a mesh object (in a collection named after the model)"""
    col = bpy.data.collections.new(str(m.get("name") or "Cortex Scribe model")[:60])
    bpy.context.scene.collection.children.link(col)
    names = []
    for part in m.get("meshes") or []:
        raw = base64.b64decode(part.get("p", ""))
        if np is not None:
            pos = np.frombuffer(raw, "<f4").reshape(-1, 3)
            vb = np.stack([pos[:, 0], -pos[:, 2], pos[:, 1]], 1)
            verts = [tuple(v) for v in vb.tolist()]
        else:
            import array
            a = array.array("f"); a.frombytes(raw)
            verts = [(a[i], -a[i + 2], a[i + 1]) for i in range(0, len(a), 3)]
        faces = [(i, i + 1, i + 2) for i in range(0, len(verts) - 2, 3)]
        me = bpy.data.meshes.new(str(part.get("n") or "Part")[:60])
        me.from_pydata(verts, [], faces)
        me.update()
        try:
            import bmesh
            bm = bmesh.new(); bm.from_mesh(me)
            bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
            bm.to_mesh(me); bm.free()
        except Exception:
            pass
        try:
            me.shade_smooth()
            if hasattr(me, "set_sharp_from_angle"):
                me.set_sharp_from_angle(angle=math.radians(35))
        except Exception:
            pass
        ob = bpy.data.objects.new(me.name, me)
        col.objects.link(ob)
        mt = part.get("m")
        if isinstance(mt, list) and len(mt) == 16:
            ob.matrix_world = to_blender([float(x) for x in mt])
        mi = part.get("mat") or {}
        mat = bpy.data.materials.new(me.name)
        mat.use_nodes = True
        n = principled(mat)
        if n:
            if "Base Color" in n.inputs and isinstance(mi.get("c"), str) and len(mi["c"]) == 7:
                rgb = rgb_of(mi["c"]); n.inputs["Base Color"].default_value = (rgb[0], rgb[1], rgb[2], 1); mat.diffuse_color = (rgb[0], rgb[1], rgb[2], 1)
            if "Metallic" in n.inputs and "metal" in mi:
                n.inputs["Metallic"].default_value = float(mi["metal"])
            if "Roughness" in n.inputs and "rough" in mi:
                n.inputs["Roughness"].default_value = float(mi["rough"])
            if "Alpha" in n.inputs and float(mi.get("op", 1)) < 1:
                n.inputs["Alpha"].default_value = float(mi["op"])
        me.materials.append(mat)
        names.append(ob.name)
    return names


def render_png(quality):
    sc = bpy.context.scene
    r = sc.render
    keep = (r.filepath, r.resolution_percentage, r.image_settings.file_format)
    path = os.path.join(tempfile.gettempdir(), "cortex-scribe-render-%d.png" % os.getpid())
    try:
        if not sc.camera:
            raise RuntimeError("The scene has no camera to render from. Add one in Blender (Add → Camera).")
        r.filepath = path
        r.image_settings.file_format = "PNG"
        if quality == "quick":
            r.resolution_percentage = min(r.resolution_percentage, 50)
        bpy.ops.render.render(write_still=True)
        with open(path, "rb") as f:
            data = f.read()
        return {"png": base64.b64encode(data).decode("ascii"), "w": int(r.resolution_x * r.resolution_percentage / 100), "h": int(r.resolution_y * r.resolution_percentage / 100), "camera": sc.camera.name}
    finally:
        r.filepath, r.resolution_percentage, r.image_settings.file_format = keep
        try:
            os.remove(path)
        except Exception:
            pass


LINK = Link()


# ---------------------------------------------------------------- Blender's side: handlers, timer, panel, preferences
@bpy.app.handlers.persistent
def _on_depsgraph(scene, depsgraph):
    if not LINK.running:
        return
    LINK.scene_tick += 1        # anything changed: the portal draws its views again
    for u in depsgraph.updates:
        idb = u.id
        if isinstance(idb, bpy.types.Object):
            if u.is_updated_geometry or u.is_updated_shading:
                LINK.dirty.add(idb.original.name)
        elif isinstance(idb, (bpy.types.Mesh, bpy.types.Curve, bpy.types.MetaBall)):
            orig = idb.original
            for ob in scene_objects():
                if ob.data == orig:
                    LINK.dirty.add(ob.name)
        elif isinstance(idb, (bpy.types.Material, bpy.types.ShaderNodeTree)):
            for ob in scene_objects():
                if any(s.material and (s.material == idb.original or s.material.node_tree == idb.original) for s in ob.material_slots):
                    LINK.dirty.add(ob.name)


@bpy.app.handlers.persistent
def _on_load(*_):
    LINK.sid += 1
    LINK.all_dirty = True
    LINK.playing = False


def _timer():
    try:
        LINK.tick()
    except Exception:
        traceback.print_exc()
    return 0.05


def _reload_self():
    """the add-on's files were just updated: switch it off and on again, so Blender loads the new one"""
    import addon_utils
    name = __name__
    try:
        addon_utils.disable(name, default_set=False)
        addon_utils.enable(name, default_set=True)
    except Exception:
        traceback.print_exc()
    return None


def _autostart():
    try:
        prefs = bpy.context.preferences.addons[__name__].preferences
        if prefs.autostart:
            LINK.start(prefs.port or PORT)
    except Exception:
        LINK.start()
    return None


class CSLINK_Prefs(bpy.types.AddonPreferences):
    bl_idname = __name__
    autostart: bpy.props.BoolProperty(name="Start the link when Blender opens", default=True)
    allow_scripts: bpy.props.BoolProperty(name="Let Cortex Scribe run Python scripts (you see each one there before it runs)", default=True)
    port: bpy.props.IntProperty(name="Port", default=PORT, min=1024, max=65535)

    def draw(self, context):
        self.layout.prop(self, "autostart")
        self.layout.prop(self, "allow_scripts")
        self.layout.prop(self, "port")


class CSLINK_OT_start(bpy.types.Operator):
    bl_idname = "cortex_scribe.start"
    bl_label = "Start the link"
    bl_description = "Let Cortex Scribe on this computer connect to this Blender"

    def execute(self, context):
        try:
            port = context.preferences.addons[__name__].preferences.port
        except Exception:
            port = PORT
        if not LINK.start(port):
            self.report({"ERROR"}, LINK.state)
        return {"FINISHED"}


class CSLINK_OT_stop(bpy.types.Operator):
    bl_idname = "cortex_scribe.stop"
    bl_label = "Stop the link"

    def execute(self, context):
        LINK.stop()
        return {"FINISHED"}


class CSLINK_OT_newcode(bpy.types.Operator):
    bl_idname = "cortex_scribe.newcode"
    bl_label = "New code"
    bl_description = "Make a new code (Cortex Scribe then asks for it again)"

    def execute(self, context):
        try:
            os.remove(code_file())
        except Exception:
            pass
        if LINK.srv:
            LINK.srv.code = load_code()
            for c in list(LINK.srv.clients):
                c.close()
        return {"FINISHED"}


class CSLINK_PT_panel(bpy.types.Panel):
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Cortex Scribe"
    bl_label = "Cortex Scribe link"

    def draw(self, context):
        col = self.layout.column()
        if LINK.running:
            n = LINK.apps()
            col.label(text=("Linked with Cortex Scribe" if n else "Waiting for Cortex Scribe…"), icon="LINKED" if n else "TIME")
            col.label(text="Code: " + LINK.srv.code)
            col.label(text="Port %d · this computer only" % LINK.srv.port)
            row = col.row(); row.operator("cortex_scribe.stop"); row.operator("cortex_scribe.newcode")
            col.separator()
            col.label(text="In Cortex Scribe: Blender tab → Connect,")
            col.label(text="then type the code.")
        else:
            col.label(text="The link is off", icon="UNLINKED")
            if LINK.state:
                col.label(text=LINK.state, icon="ERROR")
            col.operator("cortex_scribe.start")
        try:
            col.prop(context.preferences.addons[__name__].preferences, "allow_scripts", text="Allow scripts from Cortex Scribe")
        except Exception:
            pass


_portal_handle = None
CLASSES = (CSLINK_Prefs, CSLINK_OT_start, CSLINK_OT_stop, CSLINK_OT_newcode, CSLINK_PT_panel)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    if _on_depsgraph not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph)
    if _on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load)
    if not bpy.app.timers.is_registered(_timer):
        bpy.app.timers.register(_timer, first_interval=0.5, persistent=True)
    global _portal_handle
    if _portal_handle is None and not bpy.app.background:
        _portal_handle = bpy.types.SpaceView3D.draw_handler_add(_portal_draw, (), "WINDOW", "POST_PIXEL")
    bpy.app.timers.register(_autostart, first_interval=1.0, persistent=True)


def unregister():
    global _portal_handle
    LINK.stop()
    if _portal_handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_portal_handle, "WINDOW")
        except Exception:
            pass
        _portal_handle = None
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    for h, lst in ((_on_depsgraph, bpy.app.handlers.depsgraph_update_post), (_on_load, bpy.app.handlers.load_post)):
        if h in lst:
            lst.remove(h)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
