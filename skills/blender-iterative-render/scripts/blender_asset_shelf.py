"""Search inside trusted, artist-authored files. Never write a source or execute its scripts."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


SCHEMA = 1
KINDS = {".blend", ".glb", ".bvh"}


def describe(bpy):
    data = bpy.data
    items = []
    def add(kind, name, **props):
        items.append(dict(kind=kind, name=name, **props))

    for group in data.node_groups:
        inputs = [s.name for s in group.interface.items_tree
                  if s.item_type == "SOCKET" and s.in_out == "INPUT"]
        simulation = any(n.bl_idname == "GeometryNodeSimulationOutput" for n in group.nodes)
        add("node group", group.name, tree=group.bl_idname, inputs=inputs, simulation=simulation)
    for act in data.actions:
        add("action", act.name, frames=list(act.frame_range), asset=bool(act.asset_data))
    for collection in data.collections:
        add("collection", collection.name, asset=bool(collection.asset_data))
    for mat in data.materials:
        add("material", mat.name, asset=bool(mat.asset_data))
    for ob in data.objects:
        if ob.type == "ARMATURE":
            add("rig", ob.name, bones=len(ob.data.bones))
        elif ob.type in {"LIGHT", "CAMERA", "CURVES", "VOLUME"} or ob.asset_data:
            add(ob.type.lower(), ob.name, data=ob.data.name if ob.data else None)
        for mod in ob.modifiers:
            props = dict(owner=ob.name)
            if mod.type == "NODES" and mod.node_group:
                props["group"] = mod.node_group.name
            if mod.type == "CLOTH":
                props.update(baked=mod.point_cache.is_baked, pressure=mod.settings.use_pressure)
            if mod.type == "FLUID":
                props["role"] = mod.fluid_type
                if mod.domain_settings:
                    ds = mod.domain_settings
                    props.update(domain=ds.domain_type, cache=ds.cache_directory,
                                 solver=ds.simulation_method, resolution=ds.resolution_max)
            add(mod.type.lower(), mod.name, **props)
    return dict(version=list(data.version), items=items,
                scenes=[dict(name=s.name, fps=s.render.fps/s.render.fps_base,
                             frames=[s.frame_start, s.frame_end]) for s in data.scenes],
                dependencies=dict(libraries=[lib.filepath for lib in data.libraries],
                                  external_images=[im.filepath for im in data.images
                                                   if im.filepath and not im.packed_file],
                                  embedded_text=[t.name for t in data.texts],
                                  object_drivers=sum(len(ob.animation_data.drivers)
                                                     for ob in data.objects if ob.animation_data)))


def worker(source, result):
    import bpy
    if source.suffix.lower() == ".blend":
        status = bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if source.suffix.lower() == ".glb":
            status = bpy.ops.import_scene.gltf(filepath=str(source))
        else:
            status = bpy.ops.import_anim.bvh(filepath=str(source), global_scale=.01,
                                             update_scene_fps=True, update_scene_duration=True)
    if "FINISHED" not in status:
        raise RuntimeError(f"Failed to read {source}")
    result.write_text(json.dumps(describe(bpy)), encoding="utf8")


def inspect_file(binary, path):
    with tempfile.TemporaryDirectory() as tmp:
        result = Path(tmp)/"inspection.json"
        cmd = [binary, "--factory-startup", "--disable-autoexec", "--offline-mode",
               "--disable-depsgraph-on-file-load", "-b", "-t", "1", "--python-exit-code", "7",
               "-P", str(Path(__file__).resolve()), "--", str(path), str(result)]
        run = subprocess.run(cmd, cwd=tmp, timeout=120, capture_output=True,
                             env={**os.environ, "BLENDER_USER_RESOURCES": tmp})
        if run.returncode or not result.exists():
            raise RuntimeError(f"Could not inspect {path}: " +
                               (run.stdout + run.stderr)[-900:].decode("utf8", errors="replace"))
        return json.loads(result.read_bytes())


def inventory(args, bp):
    out = Path(args.out).resolve()
    if out.suffix.lower() != ".json" or not args.paths:
        raise ValueError("Supply --paths FILE [FILE ...] and --out inventory.json")
    paths = sorted({Path(p).resolve() for p in args.paths})
    if any(not p.is_file() or p.suffix.lower() not in KINDS for p in paths):
        raise ValueError("Explicit .blend, .glb or .bvh files only")
    binary = Path(bp.find_blender_executable(args.blender)).resolve()
    stamp = [str(binary), binary.stat().st_mtime_ns, SCHEMA]
    old = {}
    if out.exists():
        data = json.loads(out.read_bytes())
        if data.get("kind") != "blender-shelf":
            raise ValueError("Not a shelf; refusing overwrite")
        if data.get("stamp") == stamp:
            old = {item["path"]: item for item in data["files"]}
    files = []
    hits = 0
    for p in paths:
        digest = bp._sha256_path(p)
        record = old.get(str(p))
        if record and record["sha256"] == digest and not args.refresh:
            hits += 1
        else:
            record = dict(path=str(p), sha256=digest, **inspect_file(str(binary), p))
            if bp._sha256_path(p) != digest:
                raise ValueError(f"Source changed during inspection: {p}")
        files.append(record)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        dest = Path(tmp)/"index.json"
        dest.write_text(json.dumps(dict(kind="blender-shelf", stamp=stamp, files=files), indent=2), encoding="utf8")
        dest.replace(out)
    return dict(files=len(files), cached=hits, entries=sum(len(f["items"]) for f in files), out=str(out))


def search(path, query, limit):
    data = json.loads(Path(path).read_bytes())
    if data.get("kind") != "blender-shelf":
        raise ValueError("Expected a local Blender shelf")
    if limit < 1:
        raise ValueError("Use a positive result limit")
    # Keep human curation independent of rebuilds. A changed file cannot inherit the old review.
    sidecar = Path(path).with_suffix(".notes.json")
    notes = json.loads(sidecar.read_bytes()) if sidecar.exists() else {}
    if not isinstance(notes, dict) or not all(isinstance(v, dict) for v in notes.values()):
        raise ValueError("Expected an object of SHA-256 to review objects in " + str(sidecar))
    terms = query.casefold().split()
    results = []
    for entry in data["files"]:
        review = notes.get(entry["sha256"])
        source = dict(kind="source", name=Path(entry["path"]).name)
        for item in (source, *entry["items"]):
            label = f"{item['kind']} {item['name']}".casefold()
            values = " ".join(k if v is True else str(v) for k, v in item.items() if v is not False).casefold()
            if item is source and review:
                values += " " + " ".join(map(str, review.values())).casefold()
            if all(t in values for t in terms):
                priority = (label.endswith(" " + query.casefold()), all(t in label for t in terms), item is source)
                hit = dict(path=entry["path"], sha256=entry["sha256"], **item)
                if review:
                    hit["review"] = review
                results.append((priority, hit))
    return [r for _, r in sorted(results, key=lambda v: v[0], reverse=True)[:limit]]


if __name__ == "__main__":
    worker(*map(Path, sys.argv[sys.argv.index("--")+1:]))
