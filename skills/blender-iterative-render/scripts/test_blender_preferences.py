"""Offline packet integrity: hidden filenames, balanced repeat and plain-text questions."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from PIL import Image
from blender_preferences import build


def test_preferences():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for i in range(6):
            Image.new("RGB", (16, 16), (i*30, 24, 47)).save(root/f"secret{i}.png")
        pairs = [dict(question="</script>?", files=[f"secret{i}.png", f"secret{i+1}.png"]) for i in (0,2,4)]
        out = root/"private"
        build(pairs, root, out)
        page = (out/"review.html").read_text(encoding="utf8")
        assert "secret" not in page and "</script>?" not in page
        data = json.loads(page.split("const data=",1)[1].split(";\nconst $=",1)[0])
        questions = data["questions"]
        assert len(questions) == 4
        assert questions[0]["codes"] == questions[-2]["codes"][::-1]
        assert set(data["images"]) == set(json.loads((out/"key.json").read_text()))
        assert all(im.startswith("data:image/webp;base64,") for im in data["images"].values())
    print("[PASS] Private viewer key, reversal and escaping")


if __name__ == "__main__":
    test_preferences()
