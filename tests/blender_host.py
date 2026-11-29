# A real Blender for test35, without Blender's window: run it with a Python that has the bpy module
# (pip install bpy==5.3.0, Python 3.13). It loads the Cortex Scribe add-on from blender-addon/, builds a small scene
# (the default cube, camera and light, plus a red "Ball", a second camera "Top" and a short animation), starts the
# link and then plays Blender's main loop: the add-on's tick about 50 times a second (Blender's own timers don't run
# without its window). Each line on stdin is a JSON command for the test: {"exec": code} or {"eval": expr}; the answer
# is printed as "RESULT {json}". Settings: CS_BLENDER_PORT, CS_BLENDER_CODE.
import json, os, queue, sys, threading, time, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "blender-addon"))
import bpy  # noqa: E402
import cortex_scribe_link as A  # noqa: E402

A.register()
sc = bpy.context.scene
sc.render.engine = "CYCLES"                # on the CPU: this machine may have no graphics card (Workbench and EEVEE need one)
sc.cycles.device, sc.cycles.samples = "CPU", 4
sc.render.resolution_x, sc.render.resolution_y = 320, 180
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.6, location=(2.5, 0, 0.6))
ball = bpy.context.active_object
ball.name = "Ball"
mat = bpy.data.materials.new("Red")
mat.use_nodes = True
A.set_color(ball, "#e5383b")
bpy.ops.object.camera_add(location=(0, 0, 12))
top = bpy.context.active_object
top.name = "Top"
top.rotation_euler = (0, 0, 0)
cube = bpy.data.objects["Cube"]
sc.frame_start, sc.frame_end = 1, 30
cube.location.z = 0
cube.keyframe_insert("location", frame=1)
cube.location.z = 2
cube.keyframe_insert("location", frame=30)
sc.frame_set(1)
for ob in bpy.context.view_layer.objects:
    ob.select_set(False)

if not A.LINK.start():
    print("FAILED " + A.LINK.state, flush=True)
    sys.exit(1)
print("READY port=%d" % A.LINK.srv.port, flush=True)

cmds = queue.Queue()
threading.Thread(target=lambda: [cmds.put(line) for line in sys.stdin], daemon=True).start()
ns = {"bpy": bpy, "A": A}
while True:
    try:
        A.LINK.tick()
    except Exception:
        traceback.print_exc()
    try:
        line = cmds.get(timeout=0.02)
    except queue.Empty:
        continue
    try:
        c = json.loads(line)
        if "exec" in c:
            exec(c["exec"], ns)
            out = {"ok": True}
        else:
            out = {"ok": True, "v": eval(c["eval"], ns)}
    except Exception as e:
        out = {"ok": False, "err": repr(e)}
    print("RESULT " + json.dumps(out, default=str), flush=True)
