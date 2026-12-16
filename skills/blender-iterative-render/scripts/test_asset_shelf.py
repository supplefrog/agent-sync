"""Test local artist source inventory without network, downloads or installed addons."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import blender_asset_shelf as shelf
import blender_preview as bp


def test_shelf():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        path = root/"index.json"
        bvh = root/"test.bvh"
        bvh.write_text("""HIERARCHY
ROOT Hips
{
 OFFSET 0.0 0.0 0.0
 CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation
 JOINT Leg
 {
  OFFSET 0.0 -2.0 0.0
  CHANNELS 3 Zrotation Xrotation Yrotation
  End Site
  {
   OFFSET 0.0 -2.0 0.0
  }
 }
}
MOTION
Frames: 3
Frame Time: 0.0333333
0 0 0 0 0 0 0 0 0
1 0 0 0 0 0 0 2 0
2 0 0 0 0 0 0 0 0
""", encoding="ascii")
        args = bp.build_parser().parse_args(["assets", "inventory", "--paths", str(bvh), "--out", str(path)])
        sha = bp._sha256_path(bvh)
        assert shelf.inventory(args, bp)["cached"] == 0
        assert bp._sha256_path(bvh) == sha
        assert shelf.search(path, "rig", 1)[0]["bones"] == 2
        assert shelf.search(path, "test ACTION", 1)[0]["frames"] == [1, 3]
        note = dict(tags="march retarget", rights="test only", check="shoe drift")
        path.with_suffix(".notes.json").write_text(json.dumps({sha: note}))
        assert shelf.search(path, "retarget MARCH", 2) == [
            dict(kind="source", name=bvh.name, path=str(bvh.resolve()), sha256=sha, review=note)]
        assert shelf.search(path, "rig", 1)[0]["review"] == note
        with patch.object(shelf, "inspect_file", side_effect=AssertionError("cold read")):
            assert shelf.inventory(args, bp)["cached"] == 1
        bvh.write_text(bvh.read_text().replace("2 0 0 0 0 0 0 0 0", "4 0 0 0 0 0 0 0 0"))
        assert shelf.inventory(args, bp)["cached"] == 0
        assert json.loads(path.read_bytes())["files"][0]["sha256"] != sha
        assert not shelf.search(path, "retarget", 1)
        assert "review" not in shelf.search(path, "rig", 1)[0]
        path.write_text("{}")
        try:
            shelf.inventory(args, bp)
        except ValueError:
            assert path.read_text() == "{}"
        else:
            raise AssertionError("Unrelated file overwritten")
    print("[PASS] Stock BVH import, source SHA, local search, cache reuse/invalidation and output safety")


if __name__ == "__main__":
    test_shelf()
