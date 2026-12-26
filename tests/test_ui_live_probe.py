"""Live tests for skills/frontend-ui-engineering/scripts/ui_live_probe.cjs.

Every case drives real Chrome. Missing tools fail the suite instead of skipping it. The probes are independent
processes, so setUpClass runs them a few at a time and each test asserts on its own finished run.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import http.server
from io import BytesIO

from PIL import Image
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PROBE_SCRIPT = REPO_ROOT / "skills" / "frontend-ui-engineering" / "scripts" / "ui_live_probe.cjs"
WORKERS = 6

HEAD = "<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"


def page(css: str, body: str, head: str = "") -> str:
    return f"{HEAD}{head}<style>body{{margin:0;font:16px system-ui}}main{{padding:16px}}{css}</style></head><body>{body}</body></html>"


TODO_APP = (
    "<main><h1 style='text-transform:uppercase'>Todo</h1><div class='dot'></div>"
    "<button onclick=\"document.body.style.background='#def'\">Add todo</button>{extra}</main>"
)
TODO_CSS = "body{background:#fff}.dot{width:120px;height:120px;border-radius:50%;background:#2563eb}button{padding:8px}"

PAGES = {
    "canvas": page(
        "body{background:#111;color:#eee}main{padding:0}canvas{display:block;width:100%;height:420px}",
        "<main><canvas id='c' width='800' height='420'></canvas><button data-try id='b'>Mode</button></main><script>"
        "const c=document.getElementById('c'),g=c.getContext('2d');let mx=200,my=150,mode=0,t=0;"
        "c.addEventListener('pointermove',e=>{mx=e.offsetX;my=e.offsetY});"
        "document.getElementById('b').addEventListener('click',()=>{mode=1-mode});"
        "function loop(){t+=0.05;g.fillStyle=mode?'#2a1838':'#14202b';g.fillRect(0,0,800,420);"
        "g.fillStyle='#f59e0b';g.beginPath();g.arc(mx,my,45+10*Math.sin(t),0,Math.PI*2);g.fill();requestAnimationFrame(loop);}"
        "loop();</script>",
    ),
    "broken": page(
        ".dead{appearance:none;border:0;background:#ccc}",  # Chrome repaints a native button's border on hover
        "<div style='width:2000px'>Lorem ipsum</div><img src='missing_img.png'><button class='dead'>Dead</button>"
        "<script>console.error('synthetic_err');</script>",
    ),
    "todo": page(TODO_CSS, TODO_APP.format(extra="")),
    "todo_stub": page(TODO_CSS, TODO_APP.format(extra="<p>TODO: write copy</p>")),
    "carousel": page(
        ".row{display:flex;gap:12px;overflow:hidden}.row button{flex:0 0 240px;height:120px}",
        "<main><h1>Shelf</h1><div class='row'>" + "".join(f"<button>Card {i}</button>" for i in range(1, 9)) + "</div></main>",
    ),
    "clipped_label": page(
        ".cut{width:60px;overflow:hidden;white-space:nowrap}", "<main><button class='cut'>Export everything now</button></main>"
    ),
    # Legitimate overflow:hidden controls under a strict CSP that also blocks injected <style> elements.
    "legit_controls": page(
        "button,a{display:block;margin:6px 0;padding:8px 14px;overflow:hidden;position:relative}"
        ".shine::after{content:'';position:absolute;inset:0;transform:translateX(100%);background:#fff}"
        ".ell{width:90px;white-space:nowrap;text-overflow:ellipsis}.ico{width:32px;height:32px;padding:0;text-indent:-9999px}"
        ".swap{height:24px;padding:0 10px}.swap span{display:block;line-height:24px}.tight{height:16px;line-height:16px;padding:0 4px}",
        "<main><button class='shine'>Shine</button><button class='ell'>Export everything right now</button>"
        "<button class='ico'>Settings</button><button class='swap'><span>Hover me</span><span>Second label</span></button>"
        "<a class='tight' href='#x'>Tight jg</a></main>",
        head="<meta http-equiv='Content-Security-Policy' content=\"style-src 'nonce-a'\">",
    ).replace("<style>", "<style nonce='a'>"),
    "dark_only": page("body{background:#111;color:#eee}", "<main><h1>Night desk</h1><p>One deliberate dark theme.</p><button>Go</button></main>"),
    "canvastext": page(
        "@media(prefers-color-scheme:dark){.panel{background:#fff}}.panel{padding:20px}",
        "<div class='panel'><p>Paragraph uses CanvasText on a white panel.</p></div>",
        head="<meta name='color-scheme' content='light dark'>",
    ),
    "nested": page(
        "html,body{height:100%;overflow:hidden}#pane{height:100vh;overflow:auto}#pane section{height:90vh;border-bottom:1px solid}",
        "<div id='pane'><section>One</section><section>Two</section><section>Three</section><section>Four</section></div>",
    ),
    "fixed_380": page("body{width:380px}", "<main><h1>Saved</h1><button>Go</button></main>"),
    "fixed_420": page("body{width:420px}", "<main><h1>Saved</h1><button>Go</button></main>"),
    "fixed_900": page("body{width:900px}", "<main><h1>Desk</h1><button>Go</button></main>"),
    "late_error": page(
        "section{height:1400px;background:#eee}",
        "<section>One</section><section>Two</section><section>Three</section><script>addEventListener('scroll',()=>{"
        "if(scrollY>1800&&!window.hit){window.hit=1;throw new Error('late scroll error')}})</script>",
    ),
}

EXTENSION = {
    "manifest.json": json.dumps({
        "manifest_version": 3, "name": "Probe fixture", "version": "1.0", "permissions": ["storage"],
        "action": {"default_popup": "popup.html"},
        "content_scripts": [{"matches": ["http://127.0.0.1/*"], "js": ["overlay.js"]}],
    }),
    "popup.html": page("", "<main><h1>Saved</h1><button id='b'>Loading</button></main><script src='popup.js'></script>"),
    "popup.js": (
        "chrome.storage.local.set({count:7}).then(()=>chrome.storage.local.get('count')).then(({count})=>{"
        "const b=document.getElementById('b');b.textContent='Stored '+count;"
        "b.onclick=()=>{document.body.style.background='#def';window.close()}})"
    ),
    "overlay.js": (
        "const b=document.createElement('button');b.textContent='Overlay action';"
        "b.style.cssText='position:fixed;right:16px;bottom:16px';b.onclick=()=>{b.style.background='#def'};document.body.append(b)"
    ),
}


@dataclass
class Run:
    code: int
    log: str
    out: Path
    telemetry: dict

    @property
    def blockers(self) -> str:
        return "\n".join(self.telemetry["blockers"])


class HostPage(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = page("", "<main><h1>Host page</h1></main>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def path_without(tool: str) -> str:
    dirs = os.environ["PATH"].split(os.pathsep)
    return os.pathsep.join(d for d in dirs if d and not shutil.which(tool, path=d))


def blue_shapes(path: Path) -> list[tuple[int, int]]:
    """Sizes of every #2563eb blob, so a circle drawn at the wrong aspect ratio is measurable."""
    with Image.open(path) as image:
        width, raw = image.width, image.convert("RGB").tobytes()
    todo = {
        i for i, (r, g, b) in enumerate(zip(raw[0::3], raw[1::3], raw[2::3]))
        if abs(r - 0x25) < 24 and abs(g - 0x63) < 24 and abs(b - 0xEB) < 24
    }
    shapes = []
    while todo:
        stack = [todo.pop()]
        xs, ys = [], []
        while stack:
            i = stack.pop()
            xs.append(i % width)
            ys.append(i // width)
            for n in (i - 1, i + 1, i - width, i + width):
                if n in todo:
                    todo.remove(n)
                    stack.append(n)
        if len(xs) > 400:
            shapes.append((max(xs) - min(xs) + 1, max(ys) - min(ys) + 1))
    return shapes


class UILiveProbeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        for tool in ("node", "ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise AssertionError(f"{tool} is required on PATH: these tests never skip")
        cls.node = shutil.which("node")
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        for name, html in PAGES.items():
            (cls.root / f"{name}.html").write_text(html, encoding="utf-8")
        cls.extension = cls.root / "extension"
        cls.extension.mkdir()
        for name, text in EXTENSION.items():
            (cls.extension / name).write_text(text, encoding="utf-8")
        cls.temp_dirs = {name: cls.root / f"tmp_{name}" for name in ("ext_popup", "ext_host")}
        for d in cls.temp_dirs.values():
            d.mkdir()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), HostPage)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)

        ext = ["--extension", str(cls.extension)]
        no_ffmpeg = path_without("ffmpeg")
        if shutil.which("ffmpeg", path=no_ffmpeg):
            raise AssertionError("could not remove ffmpeg from PATH")
        cases: dict[str, tuple[str, list[str], dict[str, str]]] = {
            "canvas": ("canvas.html", ["--require-interactive"], {}),
            "broken": ("broken.html", ["--require-interactive"], {}),
            "todo": ("todo.html", ["--surface", "popup"], {}),
            "todo_stub": ("todo_stub.html", ["--surface", "popup"], {}),
            "carousel": ("carousel.html", ["--surface", "sidepanel"], {}),
            "clipped_label": ("clipped_label.html", ["--surface", "popup"], {}),
            "legit_controls": ("legit_controls.html", ["--surface", "popup"], {}),
            "dark_only": ("dark_only.html", ["--surface", "popup", "--lossless"], {}),
            "canvastext": ("canvastext.html", ["--surface", "popup"], {}),
            "nested": ("nested.html", ["--surface", "workbench", "--width", "1000", "--height", "701"], {}),
            "fixed_380": ("fixed_380.html", ["--surface", "popup", "--format", "png"], {}),
            "fixed_420": ("fixed_420.html", ["--surface", "popup"], {}),
            "fixed_900": ("fixed_900.html", ["--surface", "workbench"], {}),
            "late_error": ("late_error.html", [], {}),
            "ext_popup": ("popup.html", ["--surface", "popup", *ext], cls._temp_env("ext_popup")),
            "ext_host": (f"http://127.0.0.1:{server.server_port}/", ["--surface", "workbench", *ext], cls._temp_env("ext_host")),
            "no_ffmpeg": ("todo.html", ["--surface", "popup"], {"PATH": no_ffmpeg}),
        }
        with ThreadPoolExecutor(WORKERS) as pool:
            futures = {name: pool.submit(cls._probe, name, *case) for name, case in cases.items()}
        cls.runs = {name: f.result() for name, f in futures.items()}

    @classmethod
    def _temp_env(cls, name: str) -> dict[str, str]:
        return dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(cls.temp_dirs[name]))

    @classmethod
    def _probe(cls, name: str, target: str, args: list[str], env: dict[str, str]) -> Run:
        out = cls.root / f"out_{name}"
        if target.endswith(".html") and "--extension" not in args:
            target = str(cls.root / target)
        done = subprocess.run(
            [cls.node, str(PROBE_SCRIPT), target, str(out), "--strict", *args],
            capture_output=True, text=True, encoding="utf-8", timeout=120, env={**os.environ, **env}, cwd=REPO_ROOT,
        )
        tel = out / "telemetry.json"
        return Run(done.returncode, done.stdout + done.stderr, out, json.loads(tel.read_text(encoding="utf-8")) if tel.is_file() else {})

    def passed(self, name: str) -> Run:
        run = self.runs[name]
        self.assertEqual(run.code, 0, run.log)
        self.assertTrue(run.telemetry["passed"])
        self.assertEqual(run.telemetry["blockers"], [])
        for path in run.telemetry["outputs"].values():
            self.assertGreater(Path(path).stat().st_size, 0, path)
        return run

    def failed(self, name: str, *only: str) -> Run:
        """Exits 1 with exactly the expected blockers, so an unrelated fault cannot satisfy the test."""
        run = self.runs[name]
        self.assertEqual(run.code, 1, run.log)
        self.assertFalse(run.telemetry["passed"])
        self.assertEqual(len(run.telemetry["blockers"]), len(only), run.blockers)
        for want in only:
            self.assertIn(want, run.blockers)
        return run

    def assert_motion(self, run: Run, width: int, height: int) -> None:
        info = json.loads(subprocess.run(
            ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0", "-of", "json", "-show_entries",
             "stream=width,height,avg_frame_rate,nb_read_frames,pix_fmt", str(run.out / "motion.mp4")],
            capture_output=True, text=True, check=True, timeout=60,
        ).stdout)["streams"][0]
        self.assertEqual((info["width"], info["height"]), (width, height))
        self.assertEqual((info["avg_frame_rate"], info["pix_fmt"]), ("30/1", "yuv420p"))
        self.assertGreater(int(info["nb_read_frames"]), 30)
        self.assertEqual(int(info["nb_read_frames"]), run.telemetry["motion"]["frames"])
        self.assertGreater(run.telemetry["motion"]["sourceFrames"], 5)

    def test_script_syntax_and_arguments_fail_closed(self) -> None:
        chk = subprocess.run([self.node, "--check", str(PROBE_SCRIPT)], capture_output=True, text=True, timeout=30)
        self.assertEqual(chk.returncode, 0, chk.stderr)
        todo = str(self.root / "todo.html")
        for args, message in (
            (["--format", "gif"], "--format must be"),
            (["--stict"], "Unknown option"),
            (["--surface", "watch"], "--surface must be"),
            (["--width", "wide"], "--width must be"),
            (["--extension", str(self.root / "missing")], "No manifest.json"),
        ):
            bad = subprocess.run([self.node, str(PROBE_SCRIPT), todo, str(self.root / "out_args"), *args], capture_output=True, text=True, timeout=30)
            self.assertEqual(bad.returncode, 2, args)
            self.assertIn(message, bad.stderr)

    def test_interactive_canvas_passes_and_broken_page_reports_every_fault(self) -> None:
        run = self.passed("canvas")
        self.assertGreater(run.telemetry["actionDelta"], 1000)
        self.assertGreaterEqual(run.telemetry["fps"], 20)
        self.assert_motion(run, 1440, 960)
        # The missing image also logs its own console error, so it shares that blocker.
        self.failed("broken", "console.error: ", "desktop horizontal overflow", "mobile 390px horizontal overflow",
                    "broken images (1): missing_img.png", "placeholder/stub text visible: lorem ipsum", "dead interaction")

    def test_native_review_jpeg_and_lossless_evidence(self) -> None:
        run = self.passed("canvas")
        reference = BytesIO()
        Image.new("RGB", (8, 8)).save(reference, "JPEG", quality=88)
        with Image.open(reference) as sample:
            for key, size in (("open", (1440, 960)), ("mobile", (390, 844)), ("sheet", None)):
                with Image.open(run.telemetry["outputs"][key]) as image:
                    self.assertEqual(image.format, "JPEG")
                    self.assertEqual(image.quantization, sample.quantization)
                    if size:
                        self.assertEqual(image.size, size)
                    else:
                        self.assertGreaterEqual(image.width, 3 * 1440 + 390)
        with Image.open(run.out / "crop.png") as crop:
            self.assertEqual((crop.format, crop.size), ("PNG", (720, 480)))
        for name in ("fixed_380", "dark_only"):
            lossless = self.passed(name)
            for key in ("open", "sheet", "motionStrip", "themesSheet"):
                with Image.open(lossless.telemetry["outputs"][key]) as image:
                    self.assertEqual(image.format, "PNG")

    def test_todo_popup_passes_with_undistorted_sheets_and_playable_motion(self) -> None:
        run = self.passed("todo")
        self.assertEqual((run.telemetry["primaryViewport"], run.telemetry["secondaryViewport"]), ("380x600", "320x600"))
        # The cursor overlay must never leak into still captures of a page that ignores hover and drag.
        self.assertEqual((run.telemetry["hoverDelta"], run.telemetry["dragDelta"]), (0, 0))
        self.assertGreater(run.telemetry["actionDelta"], 1000)
        self.assert_motion(run, 380, 600)
        for sheet, circles in (("sheet.jpg", 7), ("motion_strip.jpg", 12), ("themes_sheet.jpg", 4)):
            shapes = blue_shapes(run.out / sheet)
            self.assertEqual(len(shapes), circles, f"{sheet}: {shapes}")
            for w, h in shapes:
                self.assertAlmostEqual(w / h, 1, delta=0.04, msg=f"{sheet}: {w}x{h}")

    def test_popup_secondary_overflow_is_advisory_but_primary_overflow_fails(self) -> None:
        run = self.passed("fixed_380")
        tel = run.telemetry
        self.assertEqual((tel["desktopOverflowX"], tel["secondaryOverflowX"], tel["mobileOverflowX"]), (0, 60, 60))
        self.assertEqual(tel["advisory"]["secondaryOverflow"], "secondary 320px horizontal overflow: 60px")
        self.failed("fixed_420", "primary 380px horizontal overflow: 40px")
        # The exemption is popup-only: other surfaces still block on secondary overflow alone.
        run = self.failed("fixed_900", "secondary 820px horizontal overflow: 80px")
        self.assertIsNone(run.telemetry["advisory"]["secondaryOverflow"])

    def test_authored_todo_copy_fails(self) -> None:
        self.failed("todo_stub", "placeholder/stub text visible: TODO")

    def test_cropped_carousel_is_advisory_but_self_clipped_label_fails(self) -> None:
        run = self.passed("carousel")
        self.assertTrue(run.telemetry["advisory"]["ancestorClipped"])
        self.assertEqual(run.telemetry["selfClipped"], [])
        self.failed("clipped_label", "self-clipped control label (1): Export everything now")

    def test_legitimate_overflow_hidden_controls_pass_under_strict_csp(self) -> None:
        run = self.passed("legit_controls")
        self.assertEqual(run.telemetry["selfClipped"], [])

    def test_single_theme_passes_but_text_lost_in_dark_mode_fails(self) -> None:
        run = self.passed("dark_only")
        self.assertIs(run.telemetry["advisory"]["themeResponsive"], False)
        run = self.failed("canvastext", "invisible text (2): \"Paragraph uses CanvasText")
        self.assertIs(run.telemetry["advisory"]["themeResponsive"], True)
        self.assertEqual({i["theme"] for i in run.telemetry["invisibleText"]}, {"dark"})

    def test_nested_scroller_gets_a_scroll_sheet_and_late_scroll_error_fails(self) -> None:
        run = self.passed("nested")
        self.assertEqual(run.telemetry["scroller"]["element"], "div#pane")
        self.assertEqual((run.telemetry["scroller"]["driver"], run.telemetry["scroller"]["stops"]), ("wheel", 12))
        self.assertIn("scrollSheet", run.telemetry["outputs"])
        self.assertGreater(run.telemetry["advisory"]["scrollFps"], 0)
        self.assert_motion(run, 1000, 702)  # explicit --width/--height win, padded to even for H.264
        self.failed("late_error", "pageerror: late scroll error")
        self.assertNotIn("scrollSheet", self.runs["todo"].telemetry["outputs"])

    def test_real_extension_popup_and_content_script(self) -> None:
        popup = self.passed("ext_popup")
        self.assertRegex(popup.telemetry["target"], r"^chrome-extension://[a-p]{32}/popup\.html$")
        self.assertEqual(popup.telemetry["actionClicked"], "Stored 7")
        self.assert_motion(popup, 380, 600)
        self.assertEqual(self.passed("ext_host").telemetry["actionClicked"], "Overlay action")
        for name, folder in self.temp_dirs.items():
            self.assertEqual([p.name for p in folder.glob("ui-probe-profile-*")], [], name)

    def test_missing_ffmpeg_fails_closed_but_keeps_the_strip(self) -> None:
        run = self.failed("no_ffmpeg", "motion evidence missing: ffmpeg not found on PATH")
        self.assertFalse((run.out / "motion.mp4").exists())
        self.assertNotIn("motion", run.telemetry["outputs"])
        self.assertGreater(Path(run.telemetry["outputs"]["motionStrip"]).stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()
