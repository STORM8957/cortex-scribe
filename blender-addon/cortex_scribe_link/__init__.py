# Cortex Scribe link for Blender: shows this Blender scene live in a Blender window inside Cortex Scribe, and lets
# that window change the scene (select, move, turn, resize, add, delete, colour, cameras, the view, the animation
# frame, rendering, undo). Install: Blender → Edit → Preferences → Add-ons → Install from Disk… → this zip; then the
# “Cortex Scribe” tab in the 3D View's sidebar (press N) shows the code to type into Cortex Scribe.
#
# How it works: a small WebSocket server on this computer only (127.0.0.1, port 3480, CS_BLENDER_PORT to change it).
# Cortex Scribe connects and says hello with the 6-digit code (kept in ~/.cortex-scribe/blender-code.txt;
# CS_BLENDER_CODE sets it). The network runs in its own threads; everything that touches Blender runs in a timer on
# Blender's main thread (tick). Coordinates are sent the way Cortex Scribe's 3D windows use them (three.js: Y up,
# metres), so Blender's Z-up scene is turned on the way out and back on the way in (see to_three / to_blender).
# The message format is described in Cortex Scribe's ARCHITECTURE.md, section 2f.
bl_info = {
    "name": "Cortex Scribe link",
    "author": "Kawi (STORM8957)",
    "version": (1, 0, 0),
    "blender": (3, 3, 0),
    "location": "3D View > Sidebar (N) > Cortex Scribe",
    "description": "Show this scene live in Cortex Scribe and change it from there",
    "category": "3D View",
}

import base64, hashlib, json, math, os, queue, random, socket, struct, sys, tempfile, threading, time, traceback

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
            if hasattr(me, "corner_normals"):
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
        e["cam"] = {"fovy": round(math.degrees(cam_fovy(cam)), 3), "ortho": cam.type == "ORTHO"}
    elif ob.type == "LIGHT":
        e["light"] = {"k": ob.data.type, "c": hex_of(ob.data.color), "e": round(float(ob.data.energy), 3)}
    if geo and ob.type in SHAPED:
        e["geo"] = mesh_of(ob, dg)
    return e


def cam_fovy(cam):
    sc = bpy.context.scene.render
    w, h = sc.resolution_x * sc.pixel_aspect_x, sc.resolution_y * sc.pixel_aspect_y
    fit = cam.sensor_fit
    if fit == "AUTO":
        fit = "HORIZONTAL" if w >= h else "VERTICAL"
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

    def send(self, obj):
        if self.alive:
            self.out.put(json.dumps(obj, separators=(",", ":")))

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
                    c.sock.sendall(frame(m[1], 10))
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

    # -- starting and stopping
    def start(self, port=None):
        if self.srv:
            return True
        port = port or PORT
        srv = Server(port, load_code())
        try:
            srv.start()
        except OSError as e:
            self.state = "Port %d is busy (%s). Is another Blender linked already?" % (port, e.strerror or e)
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

    def info(self):
        sc = bpy.context.scene
        return {"blender": bpy.app.version_string, "file": os.path.basename(bpy.data.filepath) or "Untitled", "scene": sc.name,
                "frame": sc.frame_current, "fstart": sc.frame_start, "fend": sc.frame_end, "fps": sc.render.fps / max(1e-6, sc.render.fps_base),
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
            self.srv.broadcast({"type": "sel", "sel": sel, "act": sk[1]})
        sc = bpy.context.scene
        fk = (sc.frame_current, sc.frame_start, sc.frame_end, self.playing)
        if fk != getattr(self, "_frame", None):
            self._frame = fk
            self.srv.broadcast({"type": "frame", "frame": fk[0], "fstart": fk[1], "fend": fk[2], "playing": self.playing})
        # the viewport
        if now > self.view_hold:
            v = view3d()
            if v:
                r3 = v[3]
                o = orbit_from_view(r3.view_location.copy(), r3.view_rotation.copy(), r3.view_distance)
                o["persp"] = r3.view_perspective
                if o != self.last_view:
                    self.last_view = o
                    self.srv.broadcast(dict(o, type="view"))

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
            res["name"] = add_object(m.get("kind", "cube"), m.get("at"))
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
                v[2].lock_camera = False
                v[1].tag_redraw()
                self.last_view = orbit_from_view(r3.view_location.copy(), r3.view_rotation.copy(), r3.view_distance)
                self.last_view["persp"] = r3.view_perspective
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
        elif t == "ping":
            pass
        else:
            raise RuntimeError("Blender doesn't know “%s” (update the Cortex Scribe add-on?)" % t)
        if rid is not None:
            c.send(dict(res, type="done", id=rid, ok=True))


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


def add_object(kind, at):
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
    bpy.app.timers.register(_autostart, first_interval=1.0, persistent=True)


def unregister():
    LINK.stop()
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    for h, lst in ((_on_depsgraph, bpy.app.handlers.depsgraph_update_post), (_on_load, bpy.app.handlers.load_post)):
        if h in lst:
            lst.remove(h)
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
