# A real Blender with its window for test38 (run under xvfb-run): blender --factory-startup --python blender_ui_host.py
# It loads the Cortex Scribe add-on from blender-addon/, builds a small scene (CS_SCENE: "werkstatt" = the default cube,
# camera and light plus a red "Ball"; "motor" = a "Gear" ring and a "Shaft"), saves it as CS_FILE, starts the link
# (the first free port from CS_BLENDER_PORT) and then runs the test's commands from stdin on Blender's main thread:
# each line is {"exec": code} or {"eval": expr}; the answer is printed as "RESULT {json}".
import json, os, queue, sys, threading, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
import bpy  # noqa: E402
if os.environ.get("CS_ADDON_ZIP"):         # the add-on installed like a user does (Install from Disk), e.g. an older one to update
    bpy.ops.preferences.addon_install(filepath=os.environ["CS_ADDON_ZIP"], overwrite=True)
    bpy.ops.preferences.addon_enable(module="cortex_scribe_link")
    A = sys.modules["cortex_scribe_link"]
else:
    sys.path.insert(0, os.path.join(HERE, "..", "blender-addon"))
    import cortex_scribe_link as A  # noqa: E402
    A.register()
kind = os.environ.get("CS_SCENE", "werkstatt")
if kind == "motor":
    bpy.data.objects.remove(bpy.data.objects["Cube"])
    bpy.ops.mesh.primitive_torus_add(major_radius=1.4, minor_radius=0.35, location=(0, 0, 0.4))
    bpy.context.active_object.name = "Gear"
    A.set_color(bpy.context.active_object, "#2b6cb0")
    bpy.ops.mesh.primitive_cylinder_add(radius=0.25, depth=3, location=(0, 0, 0.4))
    bpy.context.active_object.name = "Shaft"
else:
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.6, location=(2.5, 0, 0.6))
    bpy.context.active_object.name = "Ball"
    A.set_color(bpy.context.active_object, "#e5383b")
for ob in bpy.context.view_layer.objects:
    ob.select_set(False)
if os.environ.get("CS_FILE"):
    bpy.ops.wm.save_as_mainfile(filepath=os.environ["CS_FILE"])

cmds = queue.Queue()
threading.Thread(target=lambda: [cmds.put(line) for line in sys.stdin], daemon=True).start()
ns = {"bpy": bpy, "A": A}
started = [False]


def run():
    if not started[0]:
        started[0] = True
        if not A.LINK.start():
            print("FAILED " + A.LINK.state, flush=True)
        else:
            print("READY port=%d" % A.LINK.srv.port, flush=True)
    while True:
        try:
            line = cmds.get_nowait()
        except queue.Empty:
            return 0.02
        try:
            c = json.loads(line)
            if "exec" in c:
                exec(c["exec"], ns)
                out = {"ok": True}
            else:
                out = {"ok": True, "v": eval(c["eval"], ns)}
        except Exception as e:
            traceback.print_exc()
            out = {"ok": False, "err": str(e)}
        print("RESULT " + json.dumps(out, default=str), flush=True)


bpy.app.timers.register(run, first_interval=1.0, persistent=True)
