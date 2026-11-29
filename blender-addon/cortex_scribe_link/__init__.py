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
    "version": (1, 2, 0),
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
        if cam is not None and cam.type == "CAMERA":
            view = cam.matrix_world.inverted()
            proj = cam.calc_matrix_camera(ctx.evaluated_depsgraph_get(), x=v.w, y=v.h)
        else:
            loc, rot, dist = view_from_orbit(v.cam)
            eye = loc + rot @ Vector((0, 0, dist))
            view = (Matrix.Translation(eye) @ rot.to_matrix().to_4x4()).inverted()
            if v.cam.get("ortho", 0) > 0:      # a flat view: ortho = the width of the longer side
                proj = orthographic(float(v.cam["ortho"]), v.w / v.h, sp.clip_end)
            else:
                proj = perspective(float(v.cam.get("fov") or 40), v.w / v.h, max(1e-3, sp.clip_start), max(sp.clip_end, sp.clip_start + 1))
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

    def portal_draw(self):
        ctx = bpy.context
        if not self.views or not ctx.area or ctx.area.as_pointer() != self.portal_area or not ctx.region or ctx.region.as_pointer() != self.portal_region:
            return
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
            if op not in c.pan_ops or not (op == "cs.material_new" or _op_ok(op)):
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
PANEL_TABS = [("object", "Object"), ("modifier", "Modifiers"), ("data", "Data"), ("material", "Material"), ("physics", "Physics"),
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
    def menu(self, *a, **k): pass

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
        if ft is not None and isinstance(ft, bpy.types.Struct):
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
                out.append({"k": "op", "op": it[1], "n": it[2] if it[2] is not None else _op_name(it[1]), "pr": pr})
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
        elif k == "sub":
            hd, body = ser_layout(it[3], ops, budget), ser_layout(it[4], ops, budget)
            title = next((x["n"] for x in hd if x.get("k") == "l"), it[1].replace("_", " ").title())
            if body:
                out.append({"k": "sub", "id": it[1], "n": title, "closed": 1 if it[2] else 0, "hd": [x for x in hd if x.get("k") != "l"], "c": body})
    return out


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
        body.append({"k": "row", "c": [{"k": "op", "op": "object.modifier_move_up", "n": "Move up", "pr": {"modifier": md.name}},
                                         {"k": "op", "op": "object.modifier_move_down", "n": "Move down", "pr": {"modifier": md.name}},
                                         {"k": "op", "op": "object.modifier_apply", "n": "Apply", "pr": {"modifier": md.name}},
                                         {"k": "op", "op": "object.modifier_remove", "n": "Remove", "pr": {"modifier": md.name}, "danger": 1}]})
        hd = [x for x in (prop_item(md, "name", text=""), prop_item(md, "show_viewport", text="", icon_only=True), prop_item(md, "show_render", text="", icon_only=True)) if x]
        out.append({"id": "cs_mod:" + md.name, "n": md.name, "hd": hd, "c": body})
    return out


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
    return panels


def panel_tabs(ob):
    tabs = []
    for tab, label in PANEL_TABS:
        if tab in ("object", "modifier", "physics", "material") and ob is None:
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
    data, attr, index, rna = resolve_addr(a)
    if data.is_property_readonly(attr):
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
