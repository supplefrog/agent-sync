#!/usr/bin/env python3
"""Zero-float garment & surface contact audit (`blender_contact_audit.py`).

Evaluates world-space depsgraph meshes inside Blender and verifies:
  1. Zero mesh-to-mesh triangle overlaps between `--subject` and `--colliders` (and optional self-overlaps).
  2. Flush physical surface clearance (`min / p50 / p90 / max` in mm or raw BU) with `--max-med-gap-mm` gate
     so floating clothes, hover gaps, and forcefield margins fail closed immediately.
  3. Optional `--pre-contact-end F` check asserting exact `0.000` pre-contact vertex displacement vs rest frame.

Usage (system Python wrapper invokes Blender automatically):
  python blender_contact_audit.py --blend stage.blend --subject Mandy_Top --colliders Body,Bed --max-med-gap-mm 0.45 --strict
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def _find_blender(explicit: str | None) -> str:
    if explicit and Path(explicit).is_file():
        return explicit
    for env_k in ("BLENDER_EXE", "BLENDER_BIN"):
        v = os.environ.get(env_k)
        if v and Path(v).is_file():
            return v
    for cand in (
        r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 5.0\blender.exe",
        r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe",
        "blender",
    ):
        if Path(cand).is_file():
            return cand
    return "blender"


def _run_in_blender(args: argparse.Namespace) -> int:
    import bpy
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    sc = bpy.context.scene
    sub = bpy.data.objects.get(args.subject)
    if sub is None or sub.type != "MESH":
        raise SystemExit(f"ERROR: subject mesh '{args.subject}' not found")

    col_names = [c.strip() for c in args.colliders.split(",") if c.strip()]
    cols = []
    for cn in col_names:
        ob = bpy.data.objects.get(cn)
        if ob is None or ob.type != "MESH":
            raise SystemExit(f"ERROR: collider mesh '{cn}' not found")
        cols.append(ob)

    if args.range:
        a_s, b_s = args.range.split("-")
        frames = list(range(int(a_s), int(b_s) + 1, max(1, int(args.step))))
    else:
        frames = [int(args.frame if args.frame is not None else sc.frame_current)]

    unit_to_mm = float(args.unit_to_mm)
    stride_s = max(1, int(args.sample_stride))

    def _eval_mesh(ob, dg):
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        me.calc_loop_triangles()
        mw = np.asarray(ev.matrix_world, dtype=np.float64)
        nv = len(me.vertices)
        co = np.empty(nv * 3, dtype=np.float32)
        me.vertices.foreach_get("co", co)
        pts = co.reshape(nv, 3).astype(np.float64) @ mw[:3, :3].T + mw[:3, 3]
        nt = len(me.loop_triangles)
        tri = np.empty(nt * 3, dtype=np.int32)
        if nt:
            me.loop_triangles.foreach_get("vertices", tri)
        tris = [tuple(int(x) for x in r) for r in tri.reshape(nt, 3)]
        ev.to_mesh_clear()
        bvh = BVHTree.FromPolygons([Vector(p) for p in pts], tris, all_triangles=True)
        return pts, tris, bvh

    rest_pts = None
    per_frame = []
    max_ov = 0
    max_self_ov = 0
    max_pre_disp = 0.0
    worst_med_gap = 0.0

    for f in frames:
        sc.frame_set(f)
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        s_pts, s_tris, s_bvh = _eval_mesh(sub, dg)
        if rest_pts is None:
            rest_pts = s_pts.copy()

        pre_disp_mm = 0.0
        if args.pre_contact_end is not None and f <= int(args.pre_contact_end):
            pre_disp_mm = float(np.linalg.norm(s_pts - rest_pts, axis=1).max()) * unit_to_mm
            max_pre_disp = max(max_pre_disp, pre_disp_mm)

        ov_by_col = {}
        col_bvhs = []
        for cob in cols:
            _, _, cbvh = _eval_mesh(cob, dg)
            col_bvhs.append(cbvh)
            n_ov = len(s_bvh.overlap(cbvh))
            ov_by_col[cob.name] = n_ov
            max_ov = max(max_ov, n_ov)

        self_ov = 0
        if args.check_self:
            tri_sets = [set(t) for t in s_tris]
            for a, b in s_bvh.overlap(s_bvh):
                if a < b and not (tri_sets[a] & tri_sets[b]):
                    self_ov += 1
            max_self_ov = max(max_self_ov, self_ov)

        # Nearest-collider distance across sampled subject vertices
        dists = []
        for vi in range(0, len(s_pts), stride_s):
            v = Vector(s_pts[vi])
            best = 1e9
            for cbvh in col_bvhs:
                res = cbvh.find_nearest(v)
                if res[3] is not None and res[3] < best:
                    best = float(res[3])
            if best < 1e8:
                dists.append(best * unit_to_mm)
        d_arr = np.asarray(dists, dtype=np.float64) if dists else np.zeros(1)
        med_mm = float(np.median(d_arr))
        worst_med_gap = max(worst_med_gap, med_mm)
        per_frame.append({
            "frame": f,
            "overlaps": ov_by_col,
            "self_overlaps": self_ov,
            "pre_contact_max_disp_mm": round(pre_disp_mm, 5),
            "gap_min_mm": round(float(d_arr.min()), 4),
            "gap_p50_mm": round(med_mm, 4),
            "gap_p90_mm": round(float(np.percentile(d_arr, 90)), 4),
            "gap_max_mm": round(float(d_arr.max()), 4),
        })

    failures = []
    if max_ov > int(args.max_overlaps):
        failures.append(f"collider overlaps={max_ov} > {args.max_overlaps}")
    if args.check_self and max_self_ov > 0:
        failures.append(f"self_overlaps={max_self_ov} > 0")
    if args.max_med_gap_mm is not None and worst_med_gap > float(args.max_med_gap_mm):
        failures.append(f"median gap={worst_med_gap:.3f}mm > {args.max_med_gap_mm:.3f}mm (floating!)")
    if args.pre_contact_end is not None and max_pre_disp > 1e-4:
        failures.append(f"pre_contact_max_disp={max_pre_disp:.4f}mm > 0.0 (phantom pre-contact!)")

    report = {
        "blend": str(Path(bpy.data.filepath).resolve()),
        "subject": args.subject,
        "colliders": col_names,
        "frames_checked": len(frames),
        "max_overlaps": max_ov,
        "max_self_overlaps": max_self_ov,
        "worst_median_gap_mm": round(worst_med_gap, 4),
        "max_pre_contact_disp_mm": round(max_pre_disp, 5),
        "verdict": "PASS" if not failures else "FAIL",
        "failures": failures,
        "per_frame": per_frame,
    }
    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    if args.strict and failures:
        return 1
    return 0


def main() -> int:
    in_blender = "bpy" in sys.modules
    argv = sys.argv[sys.argv.index("--") + 1:] if (in_blender and "--" in sys.argv) else sys.argv[1:]
    ap = argparse.ArgumentParser(description="Zero-float garment & surface contact audit.")
    ap.add_argument("--blend", required=True)
    ap.add_argument("--subject", required=True)
    ap.add_argument("--colliders", required=True, help="Comma-separated collider mesh names")
    ap.add_argument("--frame", type=int, default=None)
    ap.add_argument("--range", default=None, help="Frame range A-B")
    ap.add_argument("--step", type=int, default=1)
    ap.add_argument("--pre-contact-end", type=int, default=None)
    ap.add_argument("--unit-to-mm", type=float, default=1000.0, help="1000.0 for metres, 10.0 for cm")
    ap.add_argument("--sample-stride", type=int, default=4)
    ap.add_argument("--max-overlaps", type=int, default=0)
    ap.add_argument("--max-med-gap-mm", type=float, default=None)
    ap.add_argument("--check-self", action="store_true")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--out", default=None)
    ap.add_argument("--blender", default=None)
    args = ap.parse_args(argv)

    if in_blender:
        return _run_in_blender(args)

    blender = _find_blender(args.blender)
    cmd = [
        blender, "--background", "--factory-startup", str(Path(args.blend).resolve()),
        "--python-exit-code", "1", "--python", str(Path(__file__).resolve()), "--", *argv,
    ]
    proc = subprocess.run(cmd)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
