"""Synthetic collision/through-motion control and a live Blender FCurve check."""
import subprocess
from pathlib import Path
import sys
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_beat_fit import fit, set_curve


def test_handles():
    t = np.arange(19)
    motion = np.column_stack([t**2, t**2+5])
    beats = [40, 49, 58]
    result = fit(motion, beats, first=40, separation=4.)
    assert result["fitted_rms"] < 1e-9 and result["ease_rms"] > 10
    altered = motion.copy()
    altered[1:8, 0] += 6
    for key in fit(altered, beats, first=40, separation=4.)["keys"]:
        for k in ("left", "right", "value"):
            if k in key:
                assert key[k][1]-key[k][0] >= 4.-1e-9
    try:
        fit(motion, beats, first=40, separation=8.)
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted colliding anchors")
    return result


if __name__ == "__main__":
    result = test_handles()
    if "--inside" in sys.argv:
        import bpy
        obj = bpy.context.scene.objects["Cube"]
        obj.keyframe_insert("location", index=0, frame=40)
        fc = obj.animation_data.action.layers[0].strips[0].channelbags[0].fcurves[0]
        fc.keyframe_points.clear()
        set_curve(fc, result, 1, scale=.1, offset=-1)
        assert max(abs(fc.evaluate(i+40)-(.1*(i*i+5)-1)) for i in range(19)) < 1e-4
        print("[PASS] Motion fit: ordered handles, contact guard and Blender evaluation")
    else:
        from blender_preview import find_blender_executable
        subprocess.run([find_blender_executable(), "--factory-startup", "--disable-autoexec", "-b",
                        "--python-exit-code", "7", "-P", str(Path(__file__).resolve()), "--", "--inside"], check=True)
