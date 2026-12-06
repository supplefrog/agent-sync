"""Zero-dependency CC0 Blender asset search & fetch helper (Poly Haven, ambientCG, Blender Extensions)."""
from __future__ import annotations

import json
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "BlenderIterativeRender/2.0"


def _fetch_json(url: str, timeout: int = 15) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(url: str, dest: Path, timeout: int = 60) -> Path:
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
    return dest


def search_polyhaven(query: str, asset_type: str = "all", limit: int = 15) -> list[dict[str, Any]]:
    t_param = "" if asset_type == "all" else f"?t={urllib.parse.quote(asset_type)}"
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


def fetch_polyhaven(asset_id: str, out_dir: Path, fmt: str = "blend", resolution: str = "1k") -> dict[str, Any]:
    files_meta = _fetch_json(f"https://api.polyhaven.com/files/{urllib.parse.quote(asset_id)}")
    target_dir = out_dir / "polyhaven" / asset_id
    downloaded: list[str] = []

    if fmt in files_meta:
        res_map = files_meta[fmt]
        res_key = resolution if resolution in res_map else next(iter(res_map.keys()))
        sub_map = res_map[res_key]
        entry = sub_map.get(fmt) or next(iter(sub_map.values()))
        main_url = entry["url"]
        main_name = Path(urllib.parse.urlparse(main_url).path).name
        main_path = _download_file(main_url, target_dir / main_name)
        downloaded.append(str(main_path))
        for rel_inc, inc_meta in (entry.get("include") or {}).items():
            inc_path = _download_file(inc_meta["url"], target_dir / rel_inc)
            downloaded.append(str(inc_path))
        return {
            "source": "polyhaven",
            "id": asset_id,
            "format": fmt,
            "resolution": res_key,
            "main_file": str(main_path),
            "files": downloaded,
            "license": "CC0 (Poly Haven)",
        }
    raise KeyError(f"Format {fmt!r} unavailable for Poly Haven asset {asset_id!r}; available: {sorted(files_meta.keys())}")


def fetch_ambientcg(asset_id: str, out_dir: Path, resolution: str = "1K") -> dict[str, Any]:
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
    target_dir = out_dir / "ambientcg" / asset_id
    fname = Path(urllib.parse.urlparse(chosen_url).path).name or f"{asset_id}.zip"
    saved = _download_file(chosen_url, target_dir / fname)
    return {
        "source": "ambientcg",
        "id": asset_id,
        "attribute": chosen_attr,
        "main_file": str(saved),
        "license": "CC0 (ambientCG)",
    }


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
