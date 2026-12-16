"""Detect changes that sparse probes or bounds alone would miss."""
from pathlib import Path
import subprocess
import sys


def check():
    import bpy
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from blender_surface_track import record

    s = bpy.context.scene
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=9, y_subdivisions=9)
    o = bpy.context.object
    for k in (1, 2):
        o.location.x = k
        o.keyframe_insert("location", frame=k)
    s.frame_set(3, subframe=.5)
    def probe():
        return record(bpy, o, [1, 2])['samples']
    a, b = probe()
    assert s.frame_current == 3 and s.frame_subframe == .5
    assert a['positions'] != b['positions'] and a['topology'] == b['topology']
    o.data.vertices[44].co.x += .01
    o.data.update()
    changed = probe()[0]
    assert a['bounds'] == changed['bounds'] and a['positions'] != changed['positions']
    o.data.polygons[0].flip()
    o.data.update()
    flipped = probe()[0]
    assert changed['positions'] == flipped['positions'] and changed['topology'] != flipped['topology']
    mod = o.modifiers.new('Change', 'TRIANGULATE')
    mod.show_viewport = False
    mod.keyframe_insert('show_viewport', frame=1)
    mod.show_viewport = True
    mod.keyframe_insert('show_viewport', frame=2)
    one, two = probe()
    assert two['faces'] == 2*one['faces']
    try:
        record(bpy, o, [2, 1])
    except ValueError:
        assert s.frame_current == 3 and s.frame_subframe == .5
    else:
        raise AssertionError("Accepted a reversed time step")


if __name__ == '__main__':
    if '--inside' in sys.argv:
        check()
    else:
        from blender_preview import find_blender_executable
        subprocess.run([find_blender_executable(), '-b', '--factory-startup', '--disable-autoexec',
                        '--python-exit-code', '7', '-P', str(Path(__file__).resolve()), '--', '--inside'],
                       check=True)
        print('[PASS] Bounds-preserving edit, winding, world transform, topology changes, time restore')
