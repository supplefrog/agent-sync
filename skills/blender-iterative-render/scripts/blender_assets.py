"""Zero-dependency CC0 Blender asset search & fetch helper (Poly Haven, ambientCG, Blender Extensions)."""
from __future__ import annotations

import json
import subprocess
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

USER_AGENT = "BlenderIterativeRender/2.0"

_POLYHAVEN_TYPE_MAP = {
    "": "",
    "all": "",
    "hdri": "hdris",
    "hdris": "hdris",
    "texture": "textures",
    "textures": "textures",
    "model": "models",
    "models": "models",
}


def _safe_subpath(base: Path, rel: str) -> Path:
    base_resolved = base.resolve()
    dest = (base_resolved / rel).resolve()
    if dest != base_resolved and base_resolved not in dest.parents:
        raise ValueError(f"Unsafe relative asset path: {rel!r}")
    return dest


def _fetch_json(url: str, timeout: int = 15) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(url: str, dest: Path, timeout: int = 60) -> tuple[Path, bool]:
    if dest.is_file() and dest.stat().st_size > 0:
        return dest, True
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp = dest.with_name(f".{dest.name}.part")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as fh:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                fh.write(chunk)
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return dest, False


def search_polyhaven(query: str, asset_type: str = "all", limit: int = 15) -> list[dict[str, Any]]:
    norm_type = _POLYHAVEN_TYPE_MAP.get(asset_type.strip().lower(), asset_type.strip().lower())
    t_param = "" if not norm_type else f"?t={urllib.parse.quote(norm_type)}"
    data = _fetch_json(f"https://api.polyhaven.com/assets{t_param}")
    tokens = [tok.lower() for tok in query.replace(",", " ").split() if tok.strip()]
    type_map = {0: "hdri", 1: "texture", 2: "model"}
    hits: list[dict[str, Any]] = []
    for asset_id, meta in data.items():
        hay = " ".join([
            asset_id,
            str(meta.get("name", "")),
            " ".join(meta.get("tags", [])),
            " ".join(meta.get("categories", [])),
        ]).lower()
        score = sum(1 for tok in tokens if tok in hay)
        if tokens and score == 0:
            continue
        hits.append({
            "source": "polyhaven",
            "id": asset_id,
            "name": meta.get("name", asset_id),
            "type": type_map.get(meta.get("type"), str(meta.get("type"))),
            "tags": meta.get("tags", [])[:8],
            "downloads": meta.get("download_count", 0),
            "license": "CC0",
            "_score": score,
        })
    hits.sort(key=lambda x: (-x["_score"], -int(x["downloads"])))
    for h in hits:
        h.pop("_score", None)
    return hits[:limit]


def search_ambientcg(query: str, asset_type: str = "", limit: int = 15) -> list[dict[str, Any]]:
    params = {"q": query, "limit": str(limit), "include": "tagData,downloadData"}
    if asset_type and asset_type != "all":
        params["type"] = asset_type
    url = "https://ambientcg.com/api/v2/full_json?" + urllib.parse.urlencode(params)
    data = _fetch_json(url)
    hits: list[dict[str, Any]] = []
    for item in data.get("foundAssets", [])[:limit]:
        hits.append({
            "source": "ambientcg",
            "id": item.get("assetId", ""),
            "name": item.get("displayName", item.get("assetId", "")),
            "type": item.get("dataType", ""),
            "tags": item.get("tags", [])[:8],
            "license": "CC0",
        })
    return hits


def _pick_polyhaven_res(res_map: dict[str, Any], resolution: str) -> str:
    if resolution in res_map:
        return resolution
    low = resolution.lower()
    for k in res_map:
        if k.lower() == low:
            return k
    return next(iter(res_map.keys()))


def _download_polyhaven_pbr(files_meta: dict[str, Any], target_dir: Path, resolution: str) -> tuple[list[str], bool]:
    """Download individual Poly Haven PBR map channels (case-insensitive keys like Diffuse/Rough/nor_gl/AO/Displacement/Metal)."""
    want_prefixes = ("diffuse", "diff", "col", "albedo", "rough", "arm", "nor_gl", "ao", "displacement", "disp", "metal", "spec", "alpha", "opacity")
    downloaded: list[str] = []
    all_cached = True
    for key, val in files_meta.items():
        lk = key.lower()
        if lk in ("blend", "gltf", "usd", "fbx", "hdri", "mtlx", "tonemapped", "colorchart") or "nor_dx" in lk:
            continue
        if not any(tok in lk for tok in want_prefixes) or not isinstance(val, dict):
            continue
        res_key = _pick_polyhaven_res(val, resolution)
        sub_map = val.get(res_key)
        if not isinstance(sub_map, dict) or not sub_map:
            continue
        pref_ext = "png" if ("nor" in lk or "disp" in lk) else "jpg"
        chosen_ext = pref_ext if pref_ext in sub_map else ("png" if "png" in sub_map else ("jpg" if "jpg" in sub_map else next(iter(sub_map.keys()))))
        entry = sub_map[chosen_ext]
        url = entry.get("url")
        if not url:
            continue
        fname = Path(urllib.parse.urlparse(url).path).name or f"{lk}_{res_key}.{chosen_ext}"
        saved, was_cached = _download_file(url, _safe_subpath(target_dir / "maps", fname))
        all_cached = all_cached and was_cached
        downloaded.append(str(saved))
    return downloaded, all_cached


def fetch_polyhaven(asset_id: str, out_dir: Path, fmt: str = "auto", resolution: str = "1k") -> dict[str, Any]:
    files_meta = _fetch_json(f"https://api.polyhaven.com/files/{urllib.parse.quote(asset_id)}")
    target_dir = (out_dir / "polyhaven" / asset_id).resolve()
    downloaded: list[str] = []
    all_cached = True

    req_fmt = (fmt or "auto").strip().lower()
    if req_fmt == "pbr":
        pbr_files, all_cached = _download_polyhaven_pbr(files_meta, target_dir, resolution)
        if not pbr_files:
            raise KeyError(f"No PBR channel maps found for Poly Haven asset {asset_id!r}; available: {sorted(files_meta.keys())}")
        maps = _classify_pbr_maps([Path(p) for p in pbr_files])
        return {
            "source": "polyhaven",
            "id": asset_id,
            "format": "pbr",
            "resolution": resolution,
            "main_file": maps.get("color") or pbr_files[0],
            "files": pbr_files,
            "maps": maps,
            "cached": all_cached,
            "license": "CC0 (Poly Haven)",
        }

    key_map = {k.lower(): k for k in files_meta.keys()}
    sub_pref: str | None = None
    if req_fmt in ("auto", ""):
        for cand in ("blend", "hdri", "gltf"):
            if cand in key_map:
                req_fmt = cand
                break
    elif req_fmt in ("exr", "hdr") and "hdri" in key_map:
        sub_pref = req_fmt
        req_fmt = "hdri"

    if req_fmt in key_map:
        actual_key = key_map[req_fmt]
        res_map = files_meta[actual_key]
        res_key = _pick_polyhaven_res(res_map, resolution)
        sub_map = res_map[res_key]
        if sub_pref and sub_pref in sub_map:
            entry = sub_map[sub_pref]
            chosen_ext = sub_pref
        elif req_fmt == "hdri":
            chosen_ext = "exr" if "exr" in sub_map else ("hdr" if "hdr" in sub_map else next(iter(sub_map.keys())))
            entry = sub_map[chosen_ext]
        else:
            chosen_ext = req_fmt if req_fmt in sub_map else next(iter(sub_map.keys()))
            entry = sub_map[chosen_ext]
        main_url = entry["url"]
        main_name = Path(urllib.parse.urlparse(main_url).path).name
        main_path, was_cached = _download_file(main_url, _safe_subpath(target_dir, main_name))
        all_cached = all_cached and was_cached
        downloaded.append(str(main_path))
        for rel_inc, inc_meta in (entry.get("include") or {}).items():
            inc_path, inc_cached = _download_file(inc_meta["url"], _safe_subpath(target_dir, rel_inc))
            all_cached = all_cached and inc_cached
            downloaded.append(str(inc_path))
        res: dict[str, Any] = {
            "source": "polyhaven",
            "id": asset_id,
            "format": chosen_ext if req_fmt == "hdri" else req_fmt,
            "resolution": res_key,
            "main_file": str(main_path),
            "files": downloaded,
            "cached": all_cached,
            "license": "CC0 (Poly Haven)",
        }
        maps = _classify_pbr_maps([Path(p) for p in downloaded])
        if maps:
            res["maps"] = maps
        return res
    raise KeyError(f"Format {fmt!r} unavailable for Poly Haven asset {asset_id!r}; available: {sorted(files_meta.keys())}")


def _classify_pbr_maps(paths: list[Path]) -> dict[str, str]:
    import re

    maps: dict[str, str] = {}
    patterns = (
        ("normal_gl", r"(?:^|[_\-\.])(nor_gl|normalgl)(?:$|[_\-\.])"),
        ("normal_dx", r"(?:^|[_\-\.])(nor_dx|normaldx)(?:$|[_\-\.])"),
        ("normal", r"(?:^|[_\-\.])(nor|normal)(?:$|[_\-\.])"),
        ("roughness", r"(?:^|[_\-\.])(rough|roughness)(?:$|[_\-\.])"),
        ("arm", r"(?:^|[_\-\.])(arm|orm)(?:$|[_\-\.])"),
        ("ao", r"(?:^|[_\-\.])(ao|ambientocclusion)(?:$|[_\-\.])"),
        ("displacement", r"(?:^|[_\-\.])(disp|displacement|height)(?:$|[_\-\.])"),
        ("metalness", r"(?:^|[_\-\.])(metalness|metallic|metal_map)(?:$|[_\-\.])"),
        ("opacity", r"(?:^|[_\-\.])(opacity|alpha|mask)(?:$|[_\-\.])"),
        ("color", r"(?:^|[_\-\.])(diff|diffuse|color|albedo|col)(?:$|[_\-\.])"),
    )
    for p in sorted(paths):
        if p.suffix.lower() not in {".png", ".jpg", ".jpeg", ".exr", ".tif", ".tiff"}:
            continue
        stem = p.stem.lower()
        for slot, pat in patterns:
            if re.search(pat, stem):
                maps.setdefault(slot, str(p))
                break
    return maps


def fetch_ambientcg(asset_id: str, out_dir: Path, resolution: str = "1K", extract: bool = True) -> dict[str, Any]:
    url = "https://ambientcg.com/api/v2/full_json?" + urllib.parse.urlencode({"id": asset_id, "include": "downloadData"})
    data = _fetch_json(url)
    found = data.get("foundAssets", [])
    if not found:
        raise KeyError(f"ambientCG asset not found: {asset_id!r}")
    dl_folders = found[0].get("downloadFolders", {}).get("default", {}).get("downloadFiletypeCategories", {})
    chosen_url = None
    chosen_attr = None
    for cat in dl_folders.values():
        for dl in cat.get("downloads", []):
            attr = str(dl.get("attribute", ""))
            if resolution.upper() in attr.upper() and dl.get("downloadLink"):
                chosen_url = dl["downloadLink"]
                chosen_attr = attr
                break
        if chosen_url:
            break
    if not chosen_url:
        # Fallback to first available download
        for cat in dl_folders.values():
            for dl in cat.get("downloads", []):
                if dl.get("downloadLink"):
                    chosen_url = dl["downloadLink"]
                    chosen_attr = str(dl.get("attribute", ""))
                    break
            if chosen_url:
                break
    if not chosen_url:
        raise RuntimeError(f"No download link found for ambientCG asset {asset_id!r}")
    target_dir = (out_dir / "ambientcg" / asset_id).resolve()
    parsed = urllib.parse.urlparse(chosen_url)
    qs_file = (urllib.parse.parse_qs(parsed.query).get("file") or [""])[0]
    raw_name = Path(qs_file).name if qs_file else Path(parsed.path).name
    fname = raw_name if raw_name and "." in raw_name else f"{asset_id}.zip"
    saved, was_cached = _download_file(chosen_url, _safe_subpath(target_dir, fname))
    extracted: list[Path] = []
    if extract and (saved.suffix.lower() == ".zip" or zipfile.is_zipfile(saved)):
        maps_dir = (target_dir / "maps").resolve()
        maps_dir.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(saved, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                dest = _safe_subpath(maps_dir, info.filename)
                if not dest.is_file() or dest.stat().st_size == 0:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, dest.open("wb") as dst:
                        dst.write(src.read())
                extracted.append(dest)
    result: dict[str, Any] = {
        "source": "ambientcg",
        "id": asset_id,
        "attribute": chosen_attr,
        "main_file": str(saved),
        "cached": was_cached,
        "license": "CC0 (ambientCG)",
    }
    if extracted:
        result["maps_dir"] = str((target_dir / "maps").resolve())
        result["maps"] = _classify_pbr_maps(extracted)
    return result


def search_blender_extensions(blender_bin: str, query: str) -> dict[str, Any]:
    res = subprocess.run(
        [blender_bin, "--command", "extension", "list"],
        capture_output=True,
        text=True,
        check=False,
    )
    q = query.lower()
    lines = [ln for ln in (res.stdout + "\n" + res.stderr).splitlines() if not q or q in ln.lower()]
    return {"source": "blender_extensions", "returncode": res.returncode, "lines": lines[:40]}
