"""Live tests for ui_live_probe.cjs and palette_sample.cjs in skills/frontend-ui-engineering/scripts.

Every case drives real Chrome. Missing tools fail the suite instead of skipping it. The probes are independent
processes, so setUpClass runs them a few at a time and each test asserts on its own finished run. The classes
share nothing, so each can run on its own:

    python -B -m unittest tests.test_ui_live_probe.UILiveProbeTests
    python -B -m unittest tests.test_ui_live_probe.WholeVisitTests
    python -B -m unittest tests.test_ui_live_probe.GateProofTests
    python -B -m unittest tests.test_ui_live_probe.CausalityTests
    python -B -m unittest tests.test_ui_live_probe.PaletteSampleTests
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import http.server
from io import BytesIO

from PIL import Image, ImageDraw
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
PALETTE_SCRIPT = PROBE_SCRIPT.with_name("palette_sample.cjs")
WORKERS = 4  # a full-surface probe peaks near 1 GB, so memory is the limit, not CPU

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



def journey(pick: str = "", load: str = "", copy: str = "navigator.clipboard.writeText(pick).then(()=>say('Copied'),()=>say('Copy blocked'))") -> str:
    """A six-screen shop whose choice shows in the page and in a sticky bar, survives reload and can be undone."""
    return page(
        "body{padding-bottom:90px}section{min-height:100vh;box-sizing:border-box;padding:80px 16px 16px;background:#fff;color:#111}"
        "header{position:sticky;top:0;height:56px;background:#111;color:#fff;z-index:2}.first{background:#e11d48;color:#fff}"
        ".last{background:#15803d;color:#fff}#bar{position:fixed;left:0;right:0;bottom:0;height:64px;background:#111;color:#fff}"
        "@media(min-width:700px){.cols{display:grid;grid-template-columns:1fr 1fr}}",
        "<header>Timber shop</header><main><section class='first'><h1>Pick a wood</h1><button data-try id='cherry'>Use cherry</button>"
        "<select id='wood'><option>Ash<option>Oak<option>Walnut</select><p>Chosen: <b id='picked'></b></p><canvas id='swatch' width='80' height='80'></canvas>"
        "<button id='undo'>Undo</button><button>Care</button><button id='copy'>Copy</button><p id='said'>Ready</p></section>"
        + "".join(f"<section class='cols'><h2>Chapter {i}</h2><p>Grain, weight and finish.</p></section>" for i in range(1, 5))
        + "<section class='last'><h2>Order</h2><p>Free samples by post.</p></section></main><div id='bar'>Your wood: <b id='carried'></b></div><script>"
        "const $=i=>document.getElementById(i),say=t=>{$('said').textContent=t},past=[];let pick=localStorage.pick||'Ash';"
        "const both=()=>{$('picked').textContent=pick;$('carried').textContent=pick;const g=$('swatch').getContext('2d');"
        "g.fillStyle={Ash:'#eee',Oak:'#c9a36a',Walnut:'#4a2f1d',Cherry:'#8b3a2b'}[pick];g.fillRect(0,0,80,80)};"
        f"const set=(next,keep)=>{{if(keep)past.push(pick);const old=pick;pick=next;localStorage.pick=next;both();{pick}}};both();{load};"
        "$('wood').onchange=e=>set(e.target.value,1);$('cherry').onclick=()=>set('Cherry',1);$('undo').onclick=()=>past.length&&set(past.pop());"
        f"$('copy').onclick=()=>{{{copy}}};</script>",
    )


CARRY = {"action": "assertCarry", "selectors": ["#picked", "#carried"]}
JOURNEY_FLOW = [
    {"action": "select", "selector": "#wood", "value": "Oak"}, CARRY,
    {"action": "select", "selector": "#wood", "value": "Walnut"}, CARRY,
    {"action": "assertChanged", "selector": "#carried"}, {"action": "assertChanged", "selector": "#swatch"},
    {"action": "click", "selector": "#undo"}, {"action": "assertText", "selector": "#picked", "equals": "Oak"},
    {"action": "reload"}, CARRY, {"action": "assertText", "selector": "#bar", "contains": "Oak"},
    {"action": "denyClipboard"}, {"action": "click", "selector": "#copy"},
    {"action": "assertText", "selector": "#said", "contains": "Copy blocked"},
]
COPY_FLOW = [{"action": "denyClipboard"}, {"action": "click", "selector": "#copy"}, {"action": "wait", "ms": 100}]

VISIT_PAGES = {
    # Everything moves by itself: a random-walk canvas, a CSS loop and a ticking readout. The button only has paint.
    "animated_dead": page(
        "body{background:#111;color:#eee}canvas{display:block;width:100%;height:420px}.spin{width:60px;height:60px;background:#2563eb;animation:s 1s linear infinite}"
        "@keyframes s{to{transform:rotate(1turn)}}button{padding:12px;transition:.1s}button:hover{background:#fc0}button:focus{outline:4px solid red}button:active{scale:.9}",
        "<main><canvas id='c' width='800' height='420'></canvas><div class='spin'></div><p id='clock'>0</p><button data-try>Launch</button></main><script>"
        "const g=document.getElementById('c').getContext('2d');let x=400,y=200,n=0;setInterval(()=>{document.getElementById('clock').textContent=++n},150);"
        "(function loop(){x=(x+Math.random()*40+780)%800;y=(y+Math.random()*30+405)%420;g.fillStyle='#14202b';g.fillRect(0,0,800,420);"
        "g.fillStyle='#f59e0b';g.fillRect(x,y,50,50);requestAnimationFrame(loop)})()</script>",
    ),
    "quiet_working": page("", "<main><h1>Counter</h1><button onclick=\"document.getElementById('n').textContent++\">Add</button><p id='n'>0</p></main>"),
    "covered": page(".lid{position:fixed;inset:0}", "<main><button onclick=\"this.textContent='Done'\">Save</button></main><div class='lid'></div>"),
    "journey": journey(),
    "forgets": journey(load="$('carried').textContent='Ash'"),
    "stale": journey(pick="$('carried').textContent=old"),
    "uncaught": journey(copy="navigator.clipboard.writeText(pick).then(()=>say('Copied'))"),
    "layout_faults": page(
        "section{height:900px}#promo{position:fixed;left:0;right:0;bottom:0;height:90px;background:#111;color:#fff}.card{width:20rem}"
        "@media(min-width:700px) and (max-width:899px){.card{width:1000px}}",
        "<section><h1>Plans</h1><div class='card'>Team plan</div></section><section>Details</section>"
        "<p>Last line of terms</p><button>Accept terms</button><div id='promo'>Spring sale</div>",
    ),
}

# A wandering square: the whole canvas is ambient motion.
WANDER = (
    "const g=document.getElementById('c').getContext('2d');let x=400,y=200;(function loop(){x=(x+Math.random()*40+780)%800;y=(y+Math.random()*30+405)%420;"
    "g.fillStyle='#14202b';g.fillRect(0,0,800,420);g.fillStyle='#f59e0b';g.fillRect(x,y,50,50);requestAnimationFrame(loop)})();"
)
# Twelve clocks, each ticking once in 4 s and a third of a second apart. Some tick in every response window, and no short
# look at the resting page sees them all. Half commit through a message task, the way React schedules its updates.
CLOCKS = (
    "const row=document.getElementById('clocks');for(let i=0;i<12;i++){const o=document.createElement('p');o.textContent='Feed '+i+': 1000';row.append(o);let n=1000;"
    "const say=()=>{o.textContent='Feed '+i+': '+n},c=new MessageChannel();c.port1.onmessage=say;"
    "setTimeout(()=>setInterval(()=>{n+=1111;i%2?c.port2.postMessage(0):say()},4000),i*333)}"
)
# Everything a dead button may still do for analytics: a data attribute, an unstyled class and a hidden counter.
BOOKKEEPING = "this.dataset.lastClick=Date.now();this.classList.add('was-clicked');document.getElementById('log').textContent++"
SURFACE = (  # draws under the pointer only while it is pressed
    "const c=document.getElementById('c'),g=c.getContext('2d');let down=0;g.fillStyle='#14202b';g.fillRect(0,0,c.width,c.height);"
    "c.onpointerdown=e=>{down=1;c.setPointerCapture(e.pointerId)};c.onpointerup=()=>{down=0};"
    "c.onpointermove=e=>{if(!down)return;g.fillStyle='hsl('+e.offsetX+' 80% 60%)';g.fillRect(0,0,c.width,c.height)};"
)


def tall(css: str, extra: str, sections: int = 5) -> str:
    """A long readable page whose text passes under whatever `extra` pins to the screen."""
    lines = "".join(f"<p>Line {i} of the running text.</p>" for i in range(1, 16))
    return page(f"section{{min-height:900px}}main{{padding-bottom:140px}}{css}", "<main>" + f"<section><h2>Part</h2>{lines}</section>" * sections + f"</main>{extra}")


GATE_PAGES = {
    "empty_slot_hidden": page("", "<main><h1>Photos</h1><p>Two prints.</p></main><dialog><img alt=''></dialog>"),
    "empty_slot_shown": page("img{display:block;width:300px;height:200px}", "<main><h1>Photos</h1><img alt=''></main>"),
    "hidden_missing_file": page("", "<main><h1>Photos</h1><p>Two prints.</p></main><dialog><img src='gone.png' alt=''></dialog>"),
    **{name: page(
        ".card{display:block;width:100%;height:80vh}",
        "<main><button class='card' onclick=\"d.showModal()\">Monstera</button><button onclick=\"n.textContent++\">Save</button><p id='n'>0</p></main>"
        f"<dialog id='d'{trap}><p>Water weekly.</p></dialog>",
    ) for name, trap in (("drag_opens_panel", ""), ("drag_opens_trap", " oncancel='event.preventDefault()' onkeydown='event.preventDefault()'"))},
    "slow_clock_dead": page(
        "body{background:#111;color:#eee}canvas{display:block;width:100%;height:420px}button{padding:12px}",
        "<main><canvas id='c' width='800' height='420'></canvas><p id='t'>0</p><button>Launch</button></main><script>"
        + WANDER + "let n=0;setInterval(()=>{document.getElementById('t').textContent=++n},1550)</script>",
    ),
    "clocks_dead": page("p{margin:2px}", f"<main><button>Refresh</button><div id='clocks'></div></main><script>{CLOCKS}</script>"),
    "clocks_working": page(
        "p{margin:2px}", "<main><button onclick=\"document.getElementById('n').textContent++\">Add</button><b id='n'>0</b><div id='clocks'></div></main>"
        f"<script>{CLOCKS}</script>",
    ),
    "bookkeeping_attr_dead": page("", f"<main><button onclick=\"{BOOKKEEPING}\">Launch</button><span id='log' hidden>0</span></main>"),
    # The same data attribute is a real result once the page styles it, even if only the button itself changes.
    "styled_attr_working": page(
        "button{transition:background .1s}button[data-on]{background:#16a34a}button:focus{outline:3px solid red}", "<main><button onclick=\"this.dataset.on=1\">Like</button></main>",
    ),
    "drag_canvas": page("main{padding:0}canvas{display:block;width:100vw;height:100vh;touch-action:none}",
                        f"<main><canvas id='c' data-try aria-label='Stage' width='800' height='600'></canvas></main><script>{SURFACE}</script>"),
    "right_canvas": page("main{padding:0;position:relative;height:100vh}canvas{position:absolute;right:0;top:0;width:30%;height:100%}",
                         f"<main><h1>Studio</h1><canvas id='c' width='400' height='800'></canvas></main><script>{SURFACE}</script>"),
    "canvas_dead_button": page("main{padding:0}canvas{display:block;width:100%;height:600px}button{appearance:none;border:0;background:#ccc}",
                               f"<main><canvas id='c' data-try aria-label='Stage' width='800' height='600'></canvas><button>Export</button></main><script>{SURFACE}</script>"),
    "hover_only": page("button{padding:20px 40px;border:0;background:#ddd;transition:.15s}button:hover{background:#fc0;transform:translateY(-3px)}button:focus{outline:4px solid red}",
                       f"<main><h1>Hover</h1><button id='b' onclick=\"{BOOKKEEPING}\">Go</button><span id='log' hidden>0</span></main>"),
    "fold_dead": page("i{display:block;height:1500px;background:linear-gradient(#fff,#08f)}", "<main><i></i><button id='b'>Go</button><i></i></main>"),
    "fold_working": page("i{display:block;height:1500px;background:linear-gradient(#fff,#08f)}",
                         "<main><i></i><button id='b' onclick=\"document.getElementById('out').textContent='Sent'\">Go</button><p id='out'>Draft</p><i></i></main>"),
    "carry_partial": page("", "<main><p id='from'>Dark Oak</p><p id='to'>Oak</p></main>"),
    "carry_full": page("", "<main><p id='from'>Dark Oak</p><p id='to'>Selected:  dark\n oak</p></main>"),
    "erase": page("", "<main><button data-try onclick=\"this.textContent='Noted'\">Note</button><button id='erase' onclick=\""
                  "if(confirm('Erase all drafts?'))document.getElementById('drafts').textContent='0 drafts'\">Erase</button><button>Help</button><p id='drafts'>3 drafts</p></main>"),
    "save_throws": page("", "<main><button data-try onclick=\"this.textContent='Noted'\">Note</button>"
                        "<button id='save' onclick=\"setTimeout(()=>{throw new Error('save failed')},80)\">Save</button><button>Help</button>"
                        "<button id='send' onclick=\"console.error('SENT')\">Send</button></main>"),
    "seven_breakpoints": page(
        "".join(f"@media(min-width:{w}px){{.card{{width:{'770px' if w == 700 else 'auto'}}}}}" for w in range(400, 1001, 100)), "<div class='card'>Team plan</div>"),
    "root_24px": page("html{font-size:24px}.card{width:13rem}", "<div class='card'>Team plan</div>"),
    "root_62_5": page("html{font-size:62.5%}.card{width:20rem}", "<div class='card'>Team plan</div>"),
    "narrow_340": page(".card{width:340px}", "<div class='card'>Team plan</div>"),
    "modal": tall("#m{position:fixed;left:20%;right:20%;top:40%;height:160px;background:#fff;border:2px solid}", "<div id='m' role='dialog' aria-label='Offer'><p>Spring offer</p><button>Close</button></div>"),
    "dock": tall("#dock{position:fixed;left:0;right:0;bottom:0;height:80px}#dock button{position:absolute;right:8px;bottom:8px;width:44px;height:44px}p{max-width:60%}main{padding-bottom:0}",
                 "<div id='dock'><button aria-label='Chat'>?</button></div>"),
    "dock_hides": tall("#dock{position:fixed;left:0;right:0;bottom:0;height:80px;pointer-events:none}#dock div{pointer-events:auto;margin:0 5%;height:80px;background:#111;color:#fff}section{min-height:0}main{padding-bottom:0}",
                       "<div id='dock'><div>Spring sale</div></div>", sections=6),
    "swapped": page(
        "section{height:100vh;background:#2563eb}.first{background:#e11d48}.last{background:#15803d}.detail{background:#facc15}",
        "<section class='first'><button data-try onclick=\"document.body.innerHTML='<section class=detail></section>'\">Details</button></section>"
        + "<section></section>" * 4 + "<section class='last'></section>",
    ),
    "white_24": page("body{background:#fff}div{height:20256px}", "<div></div>"),
}

# The first and third buttons absorb the probe's own primary and deep clicks, so only the journey presses the rest.
DESK = "<main><button data-try onclick=\"this.textContent='Noted'\">Note</button>{one}<button>Help</button>{two}</main><script>const $=i=>document.getElementById(i);{script}</script>"
TIP = "canvas{display:block}button{padding:12px}#tooltip{display:none;margin-top:40px;width:160px;height:52px;background:#111}button:hover + #tooltip{display:block}"
# Save turns Send on later. In between the page breaks, while the journey is already waiting to press Send.
SEND = DESK.format(one="<button id='save'>Save</button>", two="<button id='send' disabled onclick=\"console.error('SENT')\">Send</button>", script="$('save').onclick=()=>{%s}")
BOTTOM = "section{height:900px}p{margin:0;line-height:24px}#bar{position:fixed;left:0;right:0;bottom:0;height:110px;background:#000;pointer-events:none}"
BIG = "button{display:block;width:100%;height:180px;margin-bottom:20px}"  # above a quarter of the popup, so its own box is never masked
PAIR = "<button id='a'>First</button><button id='b'>Second</button>"
LAST_LINES = "<main><section><h1>Terms</h1></section><section><br><br><br>Details</section><p>Third to last line</p><p>Second to last line</p><p>Last line</p><button>Accept terms</button></main>"

CAUSE_PAGES = {
    "two_dead": page("button{display:block;margin:30px;padding:12px}button:focus{outline:4px solid red}",
                     "<main><button id='a'>First</button><button id='b' onclick=\"this.dataset.click=Date.now()\">Second</button></main>"),
    "big_dead": page(BIG + "button:focus{outline:4px solid red}", f"<main>{PAIR}</main>"),
    "big_dead_default_ring": page(BIG, f"<main>{PAIR}</main>"),
    "ring_wrapper_dead": page("button{padding:12px}div{padding:30px;margin:20px 0}div:focus-within{outline:4px solid red;background:#fee}",
                              "<main><div><button id='a'>First</button></div><div><button id='b'>Second</button></div></main>"),
    "big_dead_after_typing": page(BIG + "button:focus{outline:4px solid red}input:focus{outline:4px solid blue}", "<main><input id='q' aria-label='Query'><button id='b'>Go</button></main>"),
    # Focus that opens something is a real result: a CSS menu, and tabs that select on focus and ignore the click that follows.
    "focus_menu": page("ul{opacity:0;transition:opacity .3s}nav:focus-within ul{opacity:1}", "<main><nav><button id='b'>Menu</button><ul><li>Oak</li><li>Ash</li></ul></nav></main>"),
    "focus_tabs": page("", "<main><div id='panel'>Overview</div><button id='b' role='tab' aria-selected='false' onfocus=\"if(!window.on){window.on=1;this.setAttribute('aria-selected','true');"
                       "document.getElementById('panel').textContent='Pricing'}\">Pricing</button></main>"),
    # The list closes when the field loses focus, and picking an option deliberately leaves focus in the field.
    "autocomplete": page("", "<main><p id='picked'>None</p><input id='q' aria-label='Wood' oninput=\"choices.hidden=false\" onblur=\"choices.hidden=true\"><div id='choices' hidden>"
                         "<button id='b' onmousedown='event.preventDefault()' onclick=\"document.getElementById('picked').textContent='Oak';choices.hidden=true\">Oak</button></div></main>"),
    "focus_lands": page("", "<main><button id='a'>First</button><button data-try id='b' onclick=\"document.getElementById('q').focus()\">Search</button><p><input id='q' aria-label='Query'></p></main>"),
    "tip_dead": page(TIP, "<main><button id='b'>Info</button><div id='tooltip'></div></main>"),
    "tip_working": page(TIP, "<main><button id='b' onclick=\"document.getElementById('c').getContext('2d').fillRect(0,0,200,90)\">Info</button><div id='tooltip'></div>"
                        "<canvas id='c' width='200' height='90'></canvas></main>"),
    "send_healthy": page("", SEND % "setTimeout(()=>{$('send').disabled=false},650)"),
    "send_late_error": page("", SEND % "setTimeout(()=>{throw new Error('boom')},380);setTimeout(()=>{$('send').disabled=false},650)"),
    "send_same_instant": page("", SEND % "setTimeout(()=>{$('send').disabled=false;throw new Error('boom')},650)"),
    "send_late_rejection": page("", SEND % "setTimeout(()=>{$('send').disabled=false;Promise.reject(new Error('boom'))},650)"),
    "two_confirms": page("", DESK.format(
        one="<button id='save'>Save</button>", two="<button id='both'>Save and erase</button><p id='said'>Draft</p><p id='drafts'>3 drafts</p>",
        script="const erase=()=>{if(confirm('Erase all drafts?'))$('drafts').textContent='0 drafts'};"
               "$('save').onclick=()=>{if(confirm('Save?'))setTimeout(()=>{erase();$('said').textContent='Synced'},650)};"
               "$('both').onclick=()=>{if(confirm('Save again?'))erase();$('said').textContent='Done'}")),
    "bar_untouchable": page(BOTTOM, LAST_LINES + "<div id='bar'></div>"),
    "bar_short_page": page(BOTTOM + "section{height:50vh}", LAST_LINES + "<div id='bar'></div>"),
    "bar_one_screen": page(BOTTOM + "#bar{pointer-events:auto}main{position:absolute;bottom:0}section{height:auto}", LAST_LINES + "<div id='bar'></div>"),
    "bar_short_page_with_room": page(BOTTOM + "section{height:50vh}main{padding-bottom:110px}", LAST_LINES + "<div id='bar'></div>"),
    "bar_untouchable_inline": page(BOTTOM, LAST_LINES + "<div id='bar' style='pointer-events:none!important'></div>"),
    "bar_harmless": page(BOTTOM + "#bar{background:none}#under{position:fixed;left:0;right:0;bottom:0;height:110px;background:#dbeafe;z-index:-1}"
                         "#faded{position:fixed;left:0;right:0;bottom:0;height:110px;background:#000;opacity:.01}",
                         LAST_LINES + "<div id='under'></div><div id='faded' style='pointer-events:none'></div><div id='bar'></div>"),
}
SIX_SCREENS = page(
    "section{height:100vh;background:#2563eb}.first{background:#e11d48}.last{background:#15803d}",
    "<section class='first'><button data-try onclick=\"fetch('/finish',{method:'POST'}).then(()=>location.reload())\">Finish</button></section>"
    + "<section></section>" * 4 + "<section class='last'></section>",
)
ONE_SCREEN = page("section{height:100vh;background:#facc15}", "<section>Finished</section>")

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


class OneUserApp(HostPage):
    """Forgets its six screens for every later visitor once anybody presses Finish."""
    log: list[str]

    def do_GET(self) -> None:
        self.answer(ONE_SCREEN if "POST" in self.log else SIX_SCREENS)

    def do_POST(self) -> None:
        self.log.append("POST")
        self.answer("")

    def answer(self, html: str) -> None:
        if self.command == "GET" and self.path == "/":
            self.log.append("six screens" if html is SIX_SCREENS else "one screen")
        body = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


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


class LiveProbeCase(unittest.TestCase):
    """Shared plumbing: one temp folder per class and a bounded pool of independent probe processes."""

    @classmethod
    def prepare(cls, pages: dict[str, str]) -> None:
        for tool in ("node", "ffmpeg", "ffprobe"):
            if not shutil.which(tool):
                raise AssertionError(f"{tool} is required on PATH: these tests never skip")
        cls.node = shutil.which("node")
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        for name, html in pages.items():
            (cls.root / f"{name}.html").write_text(html, encoding="utf-8")

    @classmethod
    def serve(cls, handler: type[http.server.BaseHTTPRequestHandler]) -> str:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/"

    @classmethod
    def run_cases(cls, cases: dict[str, tuple[str, list[str], dict[str, str]]]) -> None:
        with ThreadPoolExecutor(WORKERS) as pool:
            futures = {name: pool.submit(cls._probe, name, *case) for name, case in cases.items()}
        cls.runs = {name: f.result() for name, f in futures.items()}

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


    def steps(self, name: str) -> list[dict]:
        return self.runs[name].telemetry["flow"]["steps"]

    def crop(self, name: str, output: str, box: tuple[int, int, int, int] | None = None) -> Image.Image:
        with Image.open(self.runs[name].telemetry["outputs"][output]) as image:
            return image.convert("RGB").crop(box or (0, 0, *image.size))

    def colors(self, name: str, output: str, box: tuple[int, int, int, int] | None = None) -> set[str]:
        """Which of the marker colors a still or sheet shows anywhere inside `box`."""
        names = {"red": (0xE1, 0x1D, 0x48), "blue": (0x25, 0x63, 0xEB), "green": (0x15, 0x80, 0x3D), "yellow": (0xFA, 0xCC, 0x15)}
        raw = self.crop(name, output, box).tobytes()
        pixels = set(zip(raw[0::3], raw[1::3], raw[2::3]))
        return {n for n, c in names.items() if any(all(abs(a - b) < 14 for a, b in zip(p, c)) for p in pixels)}


class UILiveProbeTests(LiveProbeCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.prepare(PAGES)
        cls.extension = cls.root / "extension"
        cls.extension.mkdir()
        for name, text in EXTENSION.items():
            (cls.extension / name).write_text(text, encoding="utf-8")
        cls.temp_dirs = {name: cls.root / f"tmp_{name}" for name in ("ext_popup", "ext_host")}
        for d in cls.temp_dirs.values():
            d.mkdir()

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
            "ext_host": (cls.serve(HostPage), ["--surface", "workbench", *ext], cls._temp_env("ext_host")),
            "no_ffmpeg": ("todo.html", ["--surface", "popup"], {"PATH": no_ffmpeg}),
        }
        cls.run_cases(cases)

    @classmethod
    def _temp_env(cls, name: str) -> dict[str, str]:
        return dict.fromkeys(("TEMP", "TMP", "TMPDIR"), str(cls.temp_dirs[name]))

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
            (["--playwright-dir", "-x"], "--playwright-dir needs a value"),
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
        late = self.failed("late_error", "late scroll error")
        # The phone view runs at the same time, so either one may report first; the desktop tour must report its own.
        found = next(b for b in late.telemetry["blockers"] if b.startswith("pageerror: "))
        self.assertIn("late scroll error", found.removeprefix("pageerror: ").split("; "))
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


class WholeVisitTests(LiveProbeCase):
    """Cause-and-effect interaction, whole-visit sheets, responsive edges and scripted journeys."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.prepare(VISIT_PAGES)
        flows = {}
        for name, steps in (("journey", JOURNEY_FLOW), ("desktop", {"mobile": False, "steps": JOURNEY_FLOW}), ("copy", COPY_FLOW)):
            path = cls.root / f"{name}.json"
            path.write_text(json.dumps(steps), encoding="utf-8")
            flows[name] = ["--flow", str(path)]
        live, small = ["--require-interactive"], ["--surface", "popup"]
        cls.run_cases({
            "journey": ("journey.html", [*live, *flows["journey"]], {}),
            "layout_faults": ("layout_faults.html", [], {}),
            "animated_dead": ("animated_dead.html", live, {}),
            "quiet_working": ("quiet_working.html", live, {}),
            "covered": ("covered.html", [*live, *small], {}),
            "forgets": ("forgets.html", [*small, *flows["desktop"]], {}),
            "stale": ("stale.html", [*small, *flows["desktop"]], {}),
            "uncaught": ("uncaught.html", [*small, *flows["copy"]], {}),
        })

    def failed_steps(self, name: str) -> list[tuple[int, str]]:
        return [(s["step"], s["action"]) for s in self.runs[name].telemetry["flow"]["steps"] if not s["passed"] and not s.get("skipped")]

    def test_ambient_motion_never_hides_a_dead_button(self) -> None:
        run = self.failed("animated_dead", 'dead interaction: no response beyond ambient motion from "Launch"')
        self.assertGreater(run.telemetry["ambientDelta"], 1000)  # the old sum-of-deltas gate passed this page
        self.assertGreater(run.telemetry["actionDelta"], 1000)
        self.assertEqual([c["responded"] for c in run.telemetry["interaction"]["controls"]], [False])

    def test_still_page_with_a_working_button_passes(self) -> None:
        run = self.passed("quiet_working")
        self.assertEqual(run.telemetry["ambientDelta"], 0)
        self.assertEqual(run.telemetry["interaction"]["controls"][0]["evidence"], ["p#n content"])
        self.assertTrue(run.telemetry["interaction"]["mobile"]["responded"])
        self.assertEqual(set(run.telemetry["skippedSheets"]), {"inside", "values"})
        self.assertEqual({"entry", "ending", "inside", "values"} & set(run.telemetry["outputs"]), {"entry", "ending"})
        self.assertFalse((run.out / "inside.jpg").exists())

    def test_unclickable_control_reports_why(self) -> None:
        self.assertIn("intercepts pointer events", self.failed("covered", "dead interaction").blockers)

    def test_whole_visit_sheets_and_journey_pass(self) -> None:
        run = self.passed("journey")
        outputs = run.telemetry["outputs"]
        self.assertEqual(run.telemetry["skippedSheets"], {})
        with Image.open(outputs["entry"]) as entry:
            self.assertEqual(entry.width, 12 * 4 + 864 + 390 + 320)

        def share(key: str, rgb: tuple[int, int, int]) -> float:
            with Image.open(outputs[key]) as image:
                pixels = image.convert("RGB").tobytes()
            near = sum(all(abs(c - w) < 14 for c, w in zip(p, rgb)) for p in zip(pixels[0::3], pixels[1::3], pixels[2::3]))
            return near * 3 / len(pixels)

        # Only the first section is red and only the last is green.
        opening, closing = (0xE1, 0x1D, 0x48), (0x15, 0x80, 0x3D)
        self.assertGreater(share("entry", opening), 0.2)
        self.assertEqual((share("inside", opening), share("inside", closing)), (0, 0))
        self.assertGreater(share("ending", closing), 0.2)
        with Image.open(outputs["values"]) as values:
            self.assertGreater(values.height, 600)
            # The middle chapters are white: the sticky bars must not be stitched in again at every stop.
            self.assertGreater(min(values.convert("L").crop((250, 500, 280, 950)).tobytes()), 200)

        tel = run.telemetry
        # A sticky header and a bottom bar with room reserved below the content are both legitimate.
        self.assertEqual([b for b in tel["stickyOcclusion"] if b["severe"]], [])
        self.assertEqual([b["width"] for b in tel["breakpoints"]], [699, 700])
        self.assertEqual((tel["narrowOverflowX"], tel["mobileScrollOverflowX"], tel["fontReflow320"]["overflowX"]), (0, 0, 0))
        self.assertTrue(tel["flow"]["passed"])
        self.assertEqual([s["viewport"] for s in tel["flow"]["steps"]], ["primary"] * len(JOURNEY_FLOW) + ["mobile"] * len(JOURNEY_FLOW))

    def test_journey_fails_when_state_is_lost_or_an_error_escapes(self) -> None:
        self.failed("forgets", 'flow failed (2): primary step 10 assertCarry: #picked="Oak" #carried="Ash"')
        self.assertEqual(self.failed_steps("forgets"), [(10, "assertCarry"), (11, "assertText")])
        self.failed("stale", "flow failed")
        # The stale value fails the first check, and no later action runs on top of it.
        self.assertEqual(self.failed_steps("stale"), [(2, "assertCarry")])
        self.assertTrue(all(s.get("skipped") for s in self.runs["stale"].telemetry["flow"]["steps"][2:]))
        self.assertIn("Write permission denied", self.failed("uncaught", "flow failed (1): primary step 2 click uncaught").blockers)

    def test_covered_ending_breakpoint_gap_and_font_scaling_fail(self) -> None:
        run = self.failed("layout_faults", "fixed bar hides content", "breakpoint horizontal overflow", "320px at 150% font size horizontal overflow: 160px")
        self.assertIn("div#promo hides content at the end of the page", run.blockers)
        self.assertEqual([b["width"] for b in run.telemetry["breakpoints"] if b["overflowX"]], [700, 899])
        self.assertEqual([b["width"] for b in run.telemetry["breakpoints"]], [699, 700, 899, 900])

    def test_invalid_flows_fail_before_the_browser_starts(self) -> None:
        bad = self.root / "bad.json"
        for doc, message in (
            ([], "non-empty array"),
            ([{"action": "clik", "selector": "#a"}], "unknown action"),
            ([{"action": "click"}], 'needs "selector"'),
            ([{"action": "click", "selector": "#a", "sel": "#b"}], 'unknown field "sel"'),
            ([{"action": "assertText", "selector": "#a"}], "exactly one of"),
            ([{"action": "assertCarry", "selectors": ["#a"]}], 'invalid "selectors"'),
            ([{"action": "assertChanged", "selector": "#a"}], "no earlier step"),
            ([{"action": "click", "selector": "#a", "acceptDialog": "yes"}], 'invalid "acceptDialog"'),
        ):
            bad.write_text(json.dumps(doc), encoding="utf-8")
            run = subprocess.run([self.node, str(PROBE_SCRIPT), str(self.root / "journey.html"), str(self.root / "out_bad"), "--flow", str(bad)],
                                 capture_output=True, text=True, timeout=30)
            self.assertEqual(run.returncode, 2, doc)
            self.assertIn(message, run.stderr)



class GateProofTests(LiveProbeCase):
    """Each gate meets a page that once fooled it and a page that it must leave alone."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.prepare(GATE_PAGES)
        press = [{"action": "click", "selector": "#b"}]
        carry = [{"action": "assertCarry", "selectors": ["#from", "#to"]}]
        erase = {"action": "click", "selector": "#erase"}
        drafts = {"action": "assertText", "selector": "#drafts"}
        flows = {
            "hover_only": ("hover_only", [*press, {"action": "assertChanged"}]),
            "hover_only_self": ("hover_only", [*press, {"action": "assertChanged", "selector": "#b"}]),
            "fold_dead": ("fold_dead", [*press, {"action": "assertChanged"}]),
            "fold_working": ("fold_working", [*press, {"action": "assertChanged"}, {"action": "assertChanged", "selector": "#out"}]),
            "carry_partial": ("carry_partial", carry),
            "carry_full": ("carry_full", carry),
            "erase_dismissed": ("erase", [erase, {**drafts, "equals": "3 drafts"}]),
            "erase_accepted": ("erase", [{**erase, "acceptDialog": True}, {**drafts, "equals": "0 drafts"}]),
            "save_throws": ("save_throws", [{"action": "click", "selector": "#save"}, {"action": "click", "selector": "#send"}]),
        }
        live, popup, desk = ["--require-interactive"], ["--surface", "popup"], ["--surface", "workbench"]
        cases: dict[str, tuple[str, list[str], dict[str, str]]] = {
            name: (f"{name}.html", args, {}) for name, args in {
                "slow_clock_dead": [*live, *desk], "clocks_dead": [*live, *popup], "clocks_working": [*live, *popup],
                "bookkeeping_attr_dead": [*live, *popup], "styled_attr_working": [*live, *popup],
                "drag_canvas": live, "right_canvas": [*live, *desk], "canvas_dead_button": [*live, *desk],
                "drag_opens_panel": [*live, *desk], "drag_opens_trap": [*live, *desk],
                "empty_slot_hidden": popup, "empty_slot_shown": popup, "hidden_missing_file": popup,
                **dict.fromkeys(("seven_breakpoints", "root_24px", "root_62_5", "narrow_340", "modal", "dock", "dock_hides", "swapped", "white_24"), []),
            }.items()
        }
        for name, (target, steps) in flows.items():
            path = cls.root / f"{name}.json"
            path.write_text(json.dumps(steps), encoding="utf-8")
            cases[name] = (f"{target}.html", [*popup, "--flow", str(path)], {})
        cls.run_cases(cases)

    def test_s1_slow_clocks_never_vouch_for_a_dead_button(self) -> None:
        self.failed("slow_clock_dead", 'dead interaction: no response beyond ambient motion from "Launch"')
        run = self.failed("clocks_dead", 'dead interaction: no response beyond ambient motion from "Refresh"')
        self.assertEqual(run.telemetry["interaction"]["controls"][0]["evidence"], [])
        run = self.passed("clocks_working")
        self.assertEqual(run.telemetry["interaction"]["controls"][0]["evidence"], ["b#n content"])

    def test_s1_bookkeeping_attributes_are_not_a_response_but_styled_ones_are(self) -> None:
        run = self.failed("bookkeeping_attr_dead", 'dead interaction: no response beyond ambient motion from "Launch"')
        self.assertEqual(run.telemetry["interaction"]["controls"][0]["evidence"], [])
        run = self.passed("styled_attr_working")
        self.assertEqual(run.telemetry["interaction"]["controls"][0]["evidence"], ["button @data-on"])

    def test_s2_stage_proves_itself_by_a_drag(self) -> None:
        tel = self.passed("drag_canvas").telemetry["interaction"]
        self.assertEqual((tel["controls"][0]["via"], tel["mobile"]["controls"][0]["via"]), ("drag", "touch drag"))
        self.assertGreater(tel["drag"]["pixels"], 1_000_000)
        tel = self.passed("right_canvas").telemetry["interaction"]
        self.assertEqual((tel["drag"]["target"], tel["controls"]), ("canvas#c", []))
        self.assertGreater(tel["drag"]["pixels"], 300_000)

    def test_s2_working_stage_never_vouches_for_a_dead_button(self) -> None:
        run = self.failed("canvas_dead_button", 'dead interaction: no response beyond ambient motion from "Export"')
        self.assertTrue(run.telemetry["interaction"]["drag"]["responded"])

    def test_s2_panel_opened_by_the_drag_is_closed_before_controls_are_judged(self) -> None:
        run = self.passed("drag_opens_panel")
        self.assertTrue(run.telemetry["interaction"]["controls"][0]["responded"])
        self.assertIn("intercepts pointer events", self.failed("drag_opens_trap", "dead interaction").blockers)

    def test_s2_only_a_hidden_image_without_a_source_is_not_broken(self) -> None:
        self.passed("empty_slot_hidden")
        self.failed("empty_slot_shown", "broken images (1): (img)")
        self.failed("hidden_missing_file", "ERR_FILE_NOT_FOUND", "broken images (1): gone.png")

    def test_s3_assert_changed_rejects_hover_styling_and_auto_scroll(self) -> None:
        for name in ("hover_only", "hover_only_self", "fold_dead"):
            self.failed(name, "flow failed (1): primary step 2 assertChanged: 0px changed")
        self.passed("fold_working")
        self.assertEqual([s["passed"] for s in self.steps("fold_working")], [True] * 3)

    def test_s4_assert_carry_needs_the_whole_source_value(self) -> None:
        self.failed("carry_partial", 'flow failed (1): primary step 1 assertCarry: #from="Dark Oak" #to="Oak"')
        self.passed("carry_full")

    def test_s5_dialogs_are_dismissed_unless_the_step_opts_in(self) -> None:
        for name, accepted in (("erase_dismissed", False), ("erase_accepted", True)):
            self.assertEqual(self.passed(name).telemetry["flow"]["dialogs"], [
                {"viewport": "primary", "step": 1, "type": "confirm", "message": "Erase all drafts?", "accepted": accepted}])

    def test_s5_nothing_runs_after_an_uncaught_error(self) -> None:
        run = self.failed("save_throws", "flow failed (1): primary step 1 click uncaught save failed")
        self.assertTrue(self.steps("save_throws")[1]["skipped"])
        self.assertEqual(run.telemetry["flow"]["consoleErrors"], [])  # Send would have logged

    def test_s6_every_breakpoint_is_checked_on_both_sides(self) -> None:
        run = self.failed("seven_breakpoints", "breakpoint horizontal overflow: 70px at 700px")
        self.assertEqual([b["width"] for b in run.telemetry["breakpoints"]], [w + d for w in range(400, 1001, 100) for d in (-1, 0)])

    def test_s7_font_scaling_starts_from_the_size_the_page_uses(self) -> None:
        run = self.failed("root_24px", "320px at 150% font size horizontal overflow: 148px")
        self.assertEqual(run.telemetry["fontReflow320"]["fontScale"], 1.5)
        run = self.passed("root_62_5")
        self.assertEqual((run.telemetry["fontReflow320"]["basePx"], run.telemetry["fontReflow320"]["overflowX"]), (10, 0))

    def test_s7_ordinary_narrow_overflow_blocks_once(self) -> None:
        self.failed("narrow_340", "narrow 320px horizontal overflow: 20px")

    def test_s8_only_painted_undismissable_bars_hide_content(self) -> None:
        modal = self.passed("modal").telemetry["stickyOcclusion"]
        self.assertTrue(modal)  # it does sit on the text, and it can be closed
        self.assertEqual({(b["dismissible"], b["severe"]) for b in modal}, {(True, None)})
        self.assertEqual(self.passed("dock").telemetry["stickyOcclusion"], [])
        self.assertIn("div#dock hides content at the end of the page", self.failed("dock_hides", "fixed bar hides content").blockers)

    def test_s9_whole_visit_shows_the_page_before_any_click(self) -> None:
        run = self.passed("swapped")
        self.assertEqual((run.telemetry["scrollHeight"], run.telemetry["scroller"]["stops"]), (5760, 12))
        self.assertIn("DETAIL", run.telemetry["actionClicked"].upper())
        self.assertEqual(self.crop("swapped", "action", (700, 500, 701, 501)).getpixel((0, 0))[2] < 90, True)  # the click did swap the page

        # Each tile sits 12 px in and 100 px down. Desktop is drawn at half size, the phone at full size beside it.
        self.assertEqual(self.colors("swapped", "ending", (20, 110, 720, 570)), {"green"})
        self.assertEqual(self.colors("swapped", "ending", (752, 110, 1120, 930)), {"green"})
        self.assertEqual(self.colors("swapped", "inside"), {"blue"})

    def test_s10_white_page_stays_white_in_the_value_strips(self) -> None:
        run = self.passed("white_24")
        self.assertEqual(run.telemetry["scrollHeight"], 20256)
        x = 12
        for width in (114, 114, 31, 31):  # desktop gray and masses, then phone gray and masses, all 1600 px tall
            strip = self.crop("white_24", "values", (x + 3, 102, x + width - 3, 1698)).convert("L")
            self.assertGreater(min(strip.tobytes()), 240, f"dark band in the strip at x={x}")
            x += width + 12


class CausalityTests(LiveProbeCase):
    """Only what an input causes counts, nothing outlives its step, and every still shows the page nobody has touched."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.prepare(CAUSE_PAGES)
        changed, press = {"action": "assertChanged"}, {"action": "click", "selector": "#b"}
        save, send = {"action": "click", "selector": "#save"}, {"action": "click", "selector": "#send"}
        both = [{"action": "click", "selector": "#a"}, press, changed]
        confirms = [
            {**save, "acceptDialog": True}, {"action": "assertText", "selector": "#said", "equals": "Synced"}, {"action": "assertText", "selector": "#drafts", "equals": "3 drafts"},
            {"action": "click", "selector": "#both", "acceptDialog": True}, {"action": "assertText", "selector": "#said", "equals": "Done"},
            {"action": "assertText", "selector": "#drafts", "equals": "3 drafts"},
        ]
        live, popup = ["--require-interactive"], ["--surface", "popup"]
        cases: dict[str, tuple[str, list[str], dict[str, str]]] = {}
        for name, args, steps in (
            *((name, [*live, *popup], both) for name in ("two_dead", "focus_lands", "big_dead", "big_dead_default_ring", "ring_wrapper_dead")),
            ("focus_menu", [*live, *popup], [press, changed]), ("focus_tabs", [*live, *popup], [press, changed, {**changed, "selector": "#panel"}]),
            ("big_dead_after_typing", popup, [{"action": "fill", "selector": "#q", "value": "Oak"}, press, changed]),
            ("autocomplete", popup, [{"action": "fill", "selector": "#q", "value": "O"}, press, {**changed, "selector": "#picked"}]),
            ("tip_dead", live, [press, changed]), ("tip_working", live, [press, changed]),
            *((name, popup, [save, send]) for name in ("send_healthy", "send_late_error", "send_same_instant", "send_late_rejection")),
            ("two_confirms", popup, confirms),
        ):
            path = cls.root / f"{name}.json"
            path.write_text(json.dumps(steps), encoding="utf-8")
            cases[name] = (f"{name}.html", [*args, "--flow", str(path)], {})
        for name in ("bar_untouchable", "bar_untouchable_inline", "bar_harmless", "bar_short_page", "bar_one_screen", "bar_short_page_with_room"):
            cases[name] = (f"{name}.html", [], {})
        cls.app = type("App", (OneUserApp,), {"log": []})
        cases["one_user_app"] = (cls.serve(cls.app), [], {})
        cls.run_cases(cases)

    def test_r2_ordinary_focus_transfer_is_not_a_response(self) -> None:
        run = self.failed("two_dead", 'dead interaction: no response beyond ambient motion from "First", "Second"', "flow failed (1): primary step 3 assertChanged: 0px changed")
        self.assertEqual([(c["evidence"], c["pixels"]) for c in run.telemetry["interaction"]["controls"]], [([], 0)] * 2)

    def test_r2_focus_sent_to_another_element_is_a_response(self) -> None:
        run = self.passed("focus_lands")
        self.assertIn("focus changed", run.telemetry["interaction"]["controls"][0]["evidence"])
        self.assertIn("focus changed", self.steps("focus_lands")[2]["detail"])

    def test_t2_focus_paint_never_proves_a_control(self) -> None:
        for name in ("big_dead", "big_dead_default_ring", "ring_wrapper_dead"):
            run = self.failed(name, 'dead interaction: no response beyond ambient motion from "First", "Second"', "flow failed (1): primary step 3 assertChanged: 0px changed")
            self.assertEqual([(c["evidence"], c["pixels"]) for c in run.telemetry["interaction"]["controls"]], [([], 0)] * 2, name)
        self.failed("big_dead_after_typing", "flow failed (1): primary step 3 assertChanged: 0px changed")

    def test_t2_what_focus_opens_or_closes_still_counts(self) -> None:
        for name in ("focus_menu", "focus_tabs", "autocomplete"):
            self.passed(name)
            self.assertTrue(all(s["passed"] for s in self.steps(name)), name)
        self.assertGreater(self.runs["focus_menu"].telemetry["interaction"]["controls"][0]["pixels"], 100)
        self.assertIn("div#panel content", self.runs["focus_tabs"].telemetry["interaction"]["controls"][0]["evidence"])

    def test_r3_tap_ignores_hover_styling_but_sees_a_real_result(self) -> None:
        run = self.failed("tip_dead", 'dead interaction: no response beyond ambient motion from "Info"',
                          "flow failed (2): primary step 2 assertChanged: 0px changed")
        self.assertIn("mobile step 2 assertChanged: 0px changed", run.blockers)
        self.assertEqual([(c["responded"], c["pixels"]) for c in run.telemetry["interaction"]["mobile"]["controls"]], [(False, 0)])
        run = self.passed("tip_working")
        self.assertEqual([(s["viewport"], s["passed"]) for s in self.steps("tip_working")], [(v, True) for v in ("primary", "primary", "mobile", "mobile")])
        # The handler only paints a canvas, so pixels alone had to prove both taps.
        self.assertEqual(run.telemetry["interaction"]["mobile"]["controls"][0]["evidence"], [])
        self.assertGreater(run.telemetry["interaction"]["mobile"]["controls"][0]["pixels"], 15_000)

    def test_r4_error_cancels_the_action_that_is_still_waiting(self) -> None:
        self.assertEqual(self.passed("send_healthy").telemetry["flow"]["consoleErrors"], ["SENT"])  # the wait does end in a click
        for name in ("send_late_error", "send_same_instant", "send_late_rejection"):
            run = self.failed(name, "flow failed (1): primary step 2 click uncaught boom")
            self.assertEqual(run.telemetry["flow"]["consoleErrors"], [], name)

    def test_r5_consent_covers_one_dialog_of_one_action(self) -> None:
        run = self.passed("two_confirms")  # its checks prove that the erase branch never ran
        self.assertEqual([(d["step"], d["message"], d["accepted"]) for d in run.telemetry["flow"]["dialogs"]], [
            (1, "Save?", True), (2, "Erase all drafts?", False), (4, "Save again?", True), (4, "Erase all drafts?", False)])

    def test_r6_painted_bar_hides_content_even_when_taps_pass_through(self) -> None:
        for name in ("bar_untouchable", "bar_untouchable_inline"):
            run = self.failed(name, "fixed bar hides content (2): div#bar hides content at the end of the page")
            self.assertEqual({(b["viewport"], b["text"], b["controls"]) for b in run.telemetry["stickyOcclusion"]}, {("desktop", 3, 1), ("mobile", 3, 1)}, name)
        self.assertEqual(self.passed("bar_harmless").telemetry["stickyOcclusion"], [])

    def test_t3_ending_is_checked_on_pages_too_short_for_a_tour(self) -> None:
        for name, height in (("bar_short_page", 1108), ("bar_one_screen", 960)):
            run = self.failed(name, "fixed bar hides content (2): div#bar hides content at the end of the page")
            self.assertEqual((run.telemetry["scrollHeight"], run.telemetry["skippedSheets"].keys()), (height, {"inside", "values"}), name)
            self.assertEqual({(b["viewport"], b["text"], b["controls"]) for b in run.telemetry["stickyOcclusion"]}, {("desktop", 3, 1), ("mobile", 3, 1)}, name)
        self.assertEqual(self.passed("bar_short_page_with_room").telemetry["stickyOcclusion"], [])

    def test_r7_untouched_captures_finish_before_the_first_click(self) -> None:
        run = self.passed("one_user_app")
        log = self.app.log
        self.assertEqual(log[:log.index("POST")], ["six screens"] * 4)  # desktop visit, phone visit, 320px checks, then the page that gets clicked
        self.assertIn("one screen", log)
        self.assertEqual(self.colors("one_user_app", "action"), {"yellow"})
        self.assertEqual((run.telemetry["scrollHeight"], run.telemetry["scroller"]["stops"], run.telemetry["skippedSheets"]), (5760, 12, {}))
        self.assertEqual(self.colors("one_user_app", "entry"), {"red"})
        self.assertEqual(self.colors("one_user_app", "inside"), {"blue"})
        self.assertEqual(self.colors("one_user_app", "ending", (20, 110, 720, 570)), {"green"})
        self.assertEqual(self.colors("one_user_app", "ending", (752, 110, 1120, 930)), {"green"})
        self.assertEqual(self.colors("one_user_app", "scrollSheet"), {"red", "blue", "green"})


class PaletteSampleTests(LiveProbeCase):
    """Colors, arguments and trusted code loading of palette_sample.cjs."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.prepare({})
        # The sampler takes Playwright only from trusted places, so the tests name the install that the probe uses.
        find = (f"require({json.dumps(str(PROBE_SCRIPT))}).resolvePlaywright([process.cwd()], null, {{allowSiblingProjects:true}});"
                "const at=Object.keys(require.cache).find(k=>/[\\\\/]node_modules[\\\\/]playwright[\\\\/]index\\.js$/.test(k));"
                "console.log(require('path').resolve(at,'../..'))")
        done = subprocess.run([cls.node, "-e", find], capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=REPO_ROOT)
        if done.returncode:
            raise AssertionError(f"Playwright is required: {done.stderr}")
        cls.playwright = done.stdout.strip()

    def palette(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([self.node, str(PALETTE_SCRIPT), *args], capture_output=True, text=True, encoding="utf-8", timeout=60,
                              cwd=REPO_ROOT, env={**os.environ, "PLAYWRIGHT_NODE_MODULES": self.playwright})

    def test_palette_sampler_returns_readable_colors(self) -> None:
        scene, gray = self.root / "scene.png", self.root / "gray.png"
        image = Image.new("RGB", (600, 400), "#f3ece0")
        draw = ImageDraw.Draw(image)
        draw.rectangle((60, 60, 300, 340), fill="#2b2622")
        draw.ellipse((380, 120, 520, 260), fill="#c8402a")
        image.save(scene)
        Image.new("RGB", (300, 300), "#808080").save(gray)

        def luminance(color: str) -> float:
            self.assertRegex(color, r"^#[0-9a-f]{6}$")
            parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            return sum(w * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4) for w, v in zip((0.2126, 0.7152, 0.0722), parts))

        def contrast(a: str, b: str) -> float:
            hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
            return (hi + 0.05) / (lo + 0.05)

        for path in (scene, gray):
            done = self.palette(str(path), "--json")
            self.assertEqual(done.returncode, 0, done.stderr)
            result = json.loads(done.stdout)
            for colors in (result, result["light"], result["dark"]):
                self.assertGreaterEqual(contrast(colors["ink"], colors["paper"]), 4.5)
                self.assertGreaterEqual(contrast(colors["accentText"], colors["paper"]), 4.5)
                self.assertAlmostEqual(contrast(colors["accent"], colors["paper"]), colors["contrast"]["accent"], delta=0.02)
            if path == scene:
                self.assertEqual((result["mode"], result["paper"]), ("light", "#f3ece0"))
                red, green, blue = (int(result["accent"][i:i + 2], 16) for i in (1, 3, 5))
                self.assertTrue(red > 180 and green < 90 and blue < 70, result["accent"])
            else:
                self.assertEqual(result["accent"], result["ink"])
        self.assertIn("accent", self.palette(str(scene)).stdout)

    def test_palette_sampler_fails_cleanly(self) -> None:
        broken = self.root / "broken.png"
        broken.write_bytes(b"not an image")
        for args, message in (((str(self.root / "none.png"),), "Image not found"), ((str(broken),), "Cannot decode"), ((), "Usage:")):
            done = self.palette(*args)
            self.assertEqual((done.returncode, done.stdout), (2, ""), args)
            self.assertIn(message, done.stderr)
        self.assertEqual(self.palette("--help").returncode, 0)

    def test_palette_rejects_flags_used_as_values(self) -> None:
        image = self.root / "flat.png"
        Image.new("RGB", (40, 40), "#f3ece0").save(image)
        for value in (("--json",), ("-x",), (), ("--help",), ("-h",), ("",), ("  ",)):
            args = ("--playwright-dir", *value)
            done = self.palette(str(image), *args)
            self.assertEqual((done.returncode, done.stdout), (2, ""), args)
            self.assertIn("--playwright-dir needs a value", done.stderr)
        self.assertIn("Unknown option: -j", self.palette(str(image), "-j").stderr)
        # Arguments are read in order, so a mistake before --help is still a mistake.
        self.assertEqual(self.palette("-j", "--help").returncode, 2)
        for flag in ("--help", "-h"):
            self.assertEqual(self.palette(str(image), flag).stdout.split()[0], "Usage:")

    def test_r1_palette_loads_code_only_from_trusted_places(self) -> None:
        home = self.root / "home"
        projects = home / "Documents" / "Projects"
        inbox = projects / "downloaded" / "photos"  # the image lies inside a project that ships its own "playwright"
        ran = self.root / "planted_code_ran"
        # A copy of both scripts, so that the folder above them holds a project that happens to be called playwright.
        scripts = projects / "agent" / "scripts"
        scripts.mkdir(parents=True)
        for script in (PROBE_SCRIPT, PALETTE_SCRIPT):
            shutil.copy(script, scripts)
        plant = f"require('fs').writeFileSync({json.dumps(str(ran))},'');module.exports={{planted:true}}"
        # Playwright asks for bufferutil and utf-8-validate by bare name, so a trusted Playwright could still pull those in.
        modules = [folder / "node_modules" / name for folder in (inbox, inbox.parent) for name in ("playwright", "playwright-core", "bufferutil", "utf-8-validate")]
        for module in (*modules, projects / "playwright"):
            module.mkdir(parents=True)
            (module / "package.json").write_text('{"main":"index.js"}', encoding="utf-8")
            (module / "index.js").write_text(plant, encoding="utf-8")
        (inbox / "npm.cmd").write_text(f'@echo. > "{ran}"\n', encoding="utf-8")
        Image.new("RGB", (40, 40), "#f3ece0").save(inbox / "flat.png")
        bare = {k: v for k, v in os.environ.items() if k != "PLAYWRIGHT_NODE_MODULES"} | {"USERPROFILE": str(home), "HOME": str(home)}

        def node(args: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
            return subprocess.run([self.node, *args], capture_output=True, text=True, encoding="utf-8", timeout=60, cwd=cwd, env=env)

        by_path = {**bare, "NODE_PATH": "./node_modules"}
        # The plant is live: this is what a bare require does in that folder.
        node(["-e", "require('playwright')"], inbox, by_path)
        self.assertTrue(ran.exists())
        ran.unlink()
        # Named by path, run from inside the folder, with a relative NODE_PATH, and from scripts that sit beside Projects/playwright.
        for script, cwd, bare in ((PALETTE_SCRIPT, REPO_ROOT, bare), (PALETTE_SCRIPT, inbox, bare), (PALETTE_SCRIPT, inbox, by_path), (scripts / PALETTE_SCRIPT.name, inbox, by_path)):
            sample = [str(script), str(inbox / "flat.png"), "--json"]
            done = node(sample, cwd, bare)
            self.assertFalse(ran.exists(), f"untrusted code ran: {script} with cwd={cwd}")
            if done.returncode:  # without a global install there is nothing trusted to load, and it says so
                self.assertEqual(done.returncode, 2)
                self.assertIn("Playwright not found", done.stderr)
            done = node([*sample, "--playwright-dir", self.playwright], cwd, bare)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads(done.stdout)["paper"], "#f3ece0")
            self.assertFalse(ran.exists(), f"untrusted code ran: {script} with cwd={cwd}")
        # A resolver that is told to trust sibling projects takes their installs, never the project that is called playwright.
        script = f"require({json.dumps(str(scripts / PROBE_SCRIPT.name))}).resolvePlaywright([], null, {{allowSiblingProjects:true}})"
        sibling = projects / "sibling" / "node_modules"
        shutil.move(projects / "downloaded", home / "downloaded")
        node(["-e", script], REPO_ROOT, bare)
        self.assertFalse(ran.exists())
        shutil.copytree(projects / "playwright", sibling / "playwright")
        (sibling / "playwright.json").write_text('{"shadowed":true}', encoding="utf-8")
        node(["-e", script], REPO_ROOT, bare)
        self.assertTrue(ran.exists())


if __name__ == "__main__":
    unittest.main()
