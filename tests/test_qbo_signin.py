"""The QuickBooks robot check: /api/aiva/qbo-signin through the deck (auth, body shape, size, signing), the page's view in node, and the request body reader."""
import json, re, shutil, socket, subprocess, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import serve
import test_aiva_proxy as tp  # the fake Aiva on a Unix socket (a module, so its tests aren't collected twice)
from test_aiva_proxy import GOT, Stub, server
from test_aiva_rich import FORBIDDEN

ROOT = Path(__file__).resolve().parent.parent

class QboProxy(unittest.TestCase):
    setUpClass, tearDownClass = (classmethod(f.__func__) for f in (tp.AivaProxy.setUpClass, tp.AivaProxy.tearDownClass))
    setUp, verify = tp.AivaProxy.setUp, tp.AivaProxy.verify

    def test_get_forwarded_as_a_signed_look(self):  # only a signed look may start Aiva's sign-in (Aiva audit Low)
        h = Stub("/api/aiva/qbo-signin?x=1"); self.assertTrue(server.aiva_api(h, "/api/aiva/qbo-signin"))
        g = GOT[-1]; self.assertEqual((g["method"], g["path"], json.loads(g["body"]), h.out[0]), ("POST", "/qbo-signin", {"frame": True}, 200)); self.verify(g)

    def test_good_inputs_signed(self):
        for b, want in (({"tap": [0, 1]}, {"tap": [0.0, 1.0]}), ({"tap": [0.25, 0.5]}, {"tap": [0.25, 0.5]}), ({"text": "a" * 200}, None), ({"text": " x "}, None),
                        ({"key": "Enter"}, None), ({"key": "Backspace"}, None), ({"key": "Tab"}, None)):
            for kw in ({}, {"ts": True, "se": ("me@example.com", "sid")}):
                h = Stub("/api/aiva/qbo-signin", **kw); self.assertTrue(server.aiva_api(h, "/api/aiva/qbo-signin", b))
                g = GOT[-1]; self.assertEqual((g["method"], g["path"], json.loads(g["body"])), ("POST", "/qbo-signin", want or b)); self.verify(g)

    def test_bad_inputs_never_reach_aiva(self):
        n = len(GOT)
        for b in ({}, [], "tap", {"tap": [0.5, 0.5], "text": "x"}, {"tap": [0.5]}, {"tap": [0.1, 0.2, 0.3]}, {"tap": [-0.1, 0.5]}, {"tap": [0.5, 1.01]},
                  {"tap": [True, False]}, {"tap": ["0.5", "0.5"]}, {"tap": [float("nan"), 0.5]}, {"tap": {"x": 0.5}}, {"text": ""}, {"text": "a" * 201},
                  {"text": 5}, {"text": "a\nb"}, {"text": "\x00"}, {"text": "a\u200bb"}, {"text": "\ud800"}, {"key": "Escape"}, {"key": "enter"}, {"key": ["Enter"]}, {"click": [0.5, 0.5]}):
            h = Stub("/api/aiva/qbo-signin"); self.assertTrue(server.aiva_api(h, "/api/aiva/qbo-signin", b), b); self.assertEqual(h.out[0], 400, b)
        self.assertEqual(len(GOT), n)

class Http(unittest.TestCase):  # through the real handler: the deck's sign-in, the size cap and the body reader
    @classmethod
    def setUpClass(cls):
        tp.AivaProxy.setUpClass.__func__(cls)
        cls.http = serve()
    @classmethod
    def tearDownClass(cls): cls.http.shutdown(); cls.http.server_close(); cls.srv.shutdown(); cls.srv.server_close()
    def setUp(self): GOT.clear(); server.AIVA_SOCK = self.sock; server.HITS.clear()

    def req(self, method, path, body=b"", token=True, length=None, chunk=None):
        h = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1", "Content-Type: application/json", "Sec-Fetch-Site: same-origin"]
        if token: h.append("X-Deck-Token: " + server.TOK)
        if chunk is not None: h.append("Transfer-Encoding: chunked"); body = chunk
        elif method == "POST": h.append(f"Content-Length: {len(body) if length is None else length}")
        with socket.create_connection(self.http.server_address, timeout=5) as c:
            c.sendall(("\r\n".join(h) + "\r\n\r\n").encode() + body); return int(c.recv(300).split()[1])

    def test_sign_in_required(self):
        self.assertEqual(self.req("GET", "/api/aiva/qbo-signin", token=False), 401)
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", b'{"key":"Enter"}', token=False), 401); self.assertEqual(GOT, [])
        self.assertEqual(self.req("GET", "/api/aiva/qbo-signin"), 200); self.assertEqual(GOT[-1]["path"], "/qbo-signin")
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", b'{"key":"Enter"}'), 200); self.assertEqual(json.loads(GOT[-1]["body"]), {"key": "Enter"})

    def test_body_cap_and_bad_lengths(self):
        big = json.dumps({"text": "a" * 2000}).encode()
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", big), 413)
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", b"{}", length=-1), 400)
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", b"{}", length="2x"), 400)
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", b"{not json"), 400)
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", chunk=b"f\r\n{\"key\":\"Enter\"}\r\n0\r\n\r\n"), 200)  # a chunked body is read whole
        self.assertEqual(GOT[-1]["body"], b'{"key": "Enter"}'); GOT.clear()
        self.assertEqual(self.req("POST", "/api/aiva/qbo-signin", b"\xff\xfe"), 400); self.assertEqual(GOT, [])

    def test_siri_bad_length_or_chunk_is_400_not_a_hang(self):
        for kw in ({"length": -5}, {"length": "abc"}, {"chunk": b"-5\r\nabc\r\n0\r\n\r\n"}, {"chunk": b"zz\r\nabc\r\n0\r\n\r\n"}, {"chunk": b"1" * 50 + b"\r\n"}):
            self.assertEqual(self.req("POST", "/api/siri", b"hello", **kw), 400, kw)
        self.assertEqual(self.req("POST", "/api/siri", chunk=b"%x\r\n%s\r\n0\r\n\r\n" % (30000, b"x" * 30000)), 413)

def view_block():
    s = (ROOT / "index.html").read_text()
    a, b = s.count("// qbo-signin:start"), s.count("// qbo-signin:end")
    if a != 1 or b != 1: raise AssertionError(f"markers: start {a}, end {b}")
    return s[s.index("// qbo-signin:start"):s.index("// qbo-signin:end")]

class View(unittest.TestCase):
    def test_no_html_parsing_and_no_outside_scripts(self):
        blk = view_block()
        self.assertIn("function rcPoll(", blk)
        for f in FORBIDDEN: self.assertIsNone(re.search(f, blk), f)
        self.assertNotRegex((ROOT / "index.html").read_text(), r"<script[^>]+src=[\"']?(https?:)?//")

    def test_hash_opens_it(self):
        s = (ROOT / "index.html").read_text()
        self.assertIn("location.hash=='#qbo-signin'", s); self.assertIn("if(rc)rcOpen()", s); self.assertIn('id=rc hidden', s)
        self.assertIn("Aiva\\'s sign-in tab, live. Tap to click, type after tapping; Keys has Enter, Backspace and Tab. After you act, Aiva takes the sign-in on again.", view_block())
        self.assertIn("Tap to click, drag to scroll, type after tapping", view_block())
        self.assertIn("'QuickBooks sign-in'", view_block()); self.assertNotIn("robot check'", view_block())

# The view in node, with a tiny DOM, fake timers and a fake api()
FAKE = r"""
class N{constructor(t){this.tagName=t.toUpperCase();this.kids=[];this.attrs={};this.textContent='';this.hidden=false;this.ev={};this.style={setProperty(){}}}
 append(...k){this.kids.push(...k)}setAttribute(k,v){this.attrs[k]=String(v)}removeAttribute(k){if(k=='src')delete this.src}addEventListener(k,f){this.ev[k]=f}
 focus(){this.focused=true}blur(){this.focused=false}setPointerCapture(){}getBoundingClientRect(){return{left:10,top:20,width:200,height:100}}}
const T=[],F={},calls=[],toasts=[];let Q=[];
globalThis.document={hidden:false,createElement:t=>new N(t),addEventListener(){}};
const ROOT=new N('div'),LOCK=new N('div');ROOT.hidden=LOCK.hidden=true;const $=id=>id=='lock'?LOCK:ROOT,toast=m=>toasts.push(m);
globalThis.setTimeout=(f,d)=>{T.push(d);F[T.length]=[f,d];return T.length};globalThis.clearTimeout=i=>{delete F[i]};
const tick=d=>{for(const i in F)if(F[i][1]==d){const[f]=F[i];delete F[i];f()}};// runs the timers set for d ms
const api=async(p,b)=>{calls.push(b||'GET');const r=Q.shift();if(r instanceof Error)throw r;return r};
const flush=()=>new Promise(r=>setImmediate(r));
"""

@unittest.skipUnless(shutil.which("node"), "needs node")
class ViewInNode(unittest.TestCase):
    def run_js(self, code):
        r = subprocess.run(["node"], input=FAKE + view_block() + "\n(async()=>{" + code + "})().then(x=>console.log(JSON.stringify(x)))",
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr); return json.loads(r.stdout)

    def test_fractions_and_backoff(self):
        out = self.run_js("return[rcFrac(110,70,{left:10,top:20,width:200,height:100}),rcFrac(-5,500,{left:10,top:20,width:200,height:100}),[0,1,2,3,9].map(rcDelay)]")
        self.assertEqual(out, [[0.5, 0.5], [0, 1], [700, 1400, 2800, 5600, 10000]])

    def test_polls_while_active_stops_when_inactive_backs_off_on_errors(self):
        out = self.run_js("""
          Q=[{active:true,frame:'QUJD',w:2,h:1}];rcOpen();await flush();const a=[RC.img.src,T.slice(),RC.live.hidden,RC.idle.hidden];
          Q=[Object.assign(new Error('503'),{reason:"Aiva isn't running"}),new Error('x')];rcPoll(RC.n);await flush();rcPoll(RC.n);await flush();const b=[T.slice(-2),RC.msg.textContent];
          Q=[{active:true,frame:'<bad>'}];rcPoll(RC.n);await flush();const c=[RC.img.src,T[T.length-1]];
          Q=[{active:false,reason:'QuickBooks is signed in'}];T.length=0;rcPoll(RC.n);await flush();const d=[T.length,RC.live.hidden,RC.idle.hidden,RC.why.textContent,RC.img.src];
          Q=[{active:true,frame:'QUJD'}];document.hidden=true;rcPoll(RC.n);await flush();const e=Q.length;document.hidden=false;
          RC.img.src='x';LOCK.hidden=false;rcPoll(RC.n);await flush();const l=[Q.length,RC.img.src];LOCK.hidden=true;
          rcClose();Q=[{active:true}];rcPoll(RC.n);await flush();return[a,b,c,d,e,l,Q.length,ROOT.hidden]""")
        a, b, c, d, e, l, left, hidden = out
        self.assertEqual(l, [1, None])  # the lock screen showing: no fetch, and the picture is cleared
        self.assertEqual(a, ["data:image/jpeg;base64,QUJD", [700], False, True])
        self.assertEqual(b, [[1400, 2800], "Aiva didn't answer. Trying again…"])
        self.assertEqual(c, ["data:image/jpeg;base64,QUJD", 700])  # a malformed frame keeps the last picture
        self.assertEqual(d, [0, True, False, "QuickBooks is signed in", None])
        self.assertEqual((e, left, hidden), (1, 1, True))  # hidden page or closed view: no fetch

    def test_reason_shown_and_wait_polls_again_then_comes_back_live(self):
        out = self.run_js("""
          Q=[{active:true,frame:'QUJD',reason:'Intuit wants the robot check.'}];rcOpen();await flush();const a=[RC.msg.textContent,RC.msg.className,T.slice()];
          Q=[{active:false,wait:true,reason:'Aiva is signing in.'}];T.length=0;rcPoll(RC.n);await flush();const b=[RC.idle.hidden,RC.live.hidden,RC.ttl.textContent,RC.why.textContent,T.slice(),RC.img.src];
          Q=[{active:true,frame:'QUJD',reason:'Intuit is showing a screen I do not recognise.'}];T.length=0;rcPoll(RC.n);await flush();const c=[RC.live.hidden,RC.idle.hidden,RC.msg.textContent,T.slice()];
          Q=[{active:false,reason:'Signed in.'}];T.length=0;rcPoll(RC.n);await flush();const d=[RC.ttl.textContent,RC.why.textContent,T.length];
          Q=[{active:true,frame:'QUJD'}];rcPoll(RC.n);await flush();const e=RC.msg.textContent;
          Q=[{active:false,wait:true}];rcPoll(RC.n);await flush();const f=RC.why.textContent;
          return[a,b,c,d,e,f]""")
        a, b, c, d, e, f = out
        self.assertEqual(a, ["Intuit wants the robot check.", "rcm", [700]])
        self.assertEqual(b, [False, True, "Aiva is on it", "Aiva is signing in.", [2000], None])
        self.assertEqual(c, [False, True, "Intuit is showing a screen I do not recognise.", [700]])
        self.assertEqual(d, ["Nothing to do", "Signed in.", 0])
        self.assertEqual((e, f), ("", ""))

    def test_a_tap_brings_the_keyboard_and_typing_goes_in_order_in_batches(self):
        out = self.run_js("""
          Q=[{active:true,frame:'QUJD'}];rcOpen();await flush();calls.length=0;T.length=0;const I=RC.in;
          Q=[{ok:false,reason:'Not now'}];RC.img.onclick({clientX:60,clientY:45});await flush();await flush();
          const a=[calls.slice(),toasts.slice(),I.focused,I.style.left,I.style.top,T.slice()];
          Q=[{active:true}];tick(150);await flush();calls.length=0;T.length=0;
          I.value='hel';I.oninput({});I.value='lo';I.oninput({});I.value='wo';I.oninput({isComposing:true});
          const b=[I.value,calls.length,T.slice()];I.ev.compositionend();
          let pd=0;const ev=k=>({key:k,preventDefault(){pd++}});
          Q=[{ok:true},{ok:true}];I.onkeydown(ev('Enter'));await flush();await flush();await flush();
          I.onkeydown(ev('Escape'));I.onkeydown(ev('a'));I.onkeydown({...ev('Enter'),metaKey:true});I.onkeydown({...ev('Enter'),isComposing:true});
          const c=[calls.slice(),pd];calls.length=0;
          I.value='a\\nb\\u200b'+'x'.repeat(250);I.oninput({});Q=[{ok:true},{ok:true}];tick(150);await flush();await flush();await flush();
          const d=calls.filter(c=>c.text).map(c=>c.text.length);calls.length=0;Q=[{ok:true}];I.ev.beforeinput({inputType:'deleteContentBackward',preventDefault(){pd++}});await flush();
          RC.img.onpointerdown({isPrimary:true,pointerId:1,clientX:50,clientY:50});RC.img.onpointermove({pointerId:1,clientX:50,clientY:10});
          RC.img.ev.wheel({deltaX:0,deltaY:40,deltaMode:0,preventDefault(){pd++}});tick(100);
          return[a,b,c,d,calls,pd]""")
        a, b, c, d, rest, pd = out
        self.assertEqual(a, [[{"tap": [0.25, 0.25]}], ["Not now"], True, "50px", "25px", [150]])  # the tap, its keyboard at the tap, a look in 150 ms
        self.assertEqual(b, ["wo", 0, [150]])  # nothing sent yet: one batch due in 150 ms, the word being composed left alone
        self.assertEqual(c, [[{"text": "hellowo"}, {"key": "Enter"}], 1])  # Enter sends what was waiting first; Escape, letters and shortcuts aren't the QuickBooks check's
        self.assertEqual(d, [200, 52])  # control and format characters dropped, at most 200 at a time
        self.assertEqual((rest, pd), ([{"key": "Backspace"}], 2))  # a drag or a wheel turn scrolls nothing here and leaves the deck its wheel

# The Aiva chat's offer fetch: a failing fetch for a new offer id backs off, and an offer that comes back has its misses reset
@unittest.skipUnless(shutil.which("node"), "needs node")
class OfferFetch(unittest.TestCase):
    def test_backoff_and_misses_reset(self):
        s = (ROOT / "index.html").read_text(); fn = s[s.index("async function avOffers("):s.index("async function avLoad(")]
        js = """let now=1e6,n=0,fail=true,list=[];Date.now=()=>now;const AV={m:[{offer_id:'of_1'}],of:{},mc:{},ot:0,ob:0};
          const api=async()=>{n++;if(fail)throw new Error('x');return{offers:list}};""" + fn + """
          (async()=>{const go=async()=>{try{await avOffers()}catch(e){}},seen=[];
            for(let i=0;i<20;i++){await go();now+=3e3;seen.push(n)}// 60 s of 3 s polls while the fetch fails
            fail=false;now+=3e4;await go();const missed=AV.mc.of_1;
            list=[{id:'of_1',status:'open'}];now+=3e4;await go();
            console.log(JSON.stringify([seen,missed,AV.mc.of_1===undefined,AV.of.of_1,AV.ob]))})()"""
        r = subprocess.run(["node"], input=js, capture_output=True, text=True, timeout=30); self.assertEqual(r.returncode, 0, r.stderr)
        seen, missed, reset, of, ob = json.loads(r.stdout)
        self.assertLessEqual(seen[-1], 6)  # not 20: 6, 12, 24, 30 s apart
        self.assertEqual((missed, reset, of, ob), (1, True, {"status": "open"}, 0))

if __name__ == "__main__": unittest.main()

class BrowseProxy(unittest.TestCase):  # Take control of an agent's browser: a passkey session only, Aiva's shapes, signed
    setUpClass, tearDownClass = (classmethod(f.__func__) for f in (tp.AivaProxy.setUpClass, tp.AivaProxy.tearDownClass))
    setUp, verify = tp.AivaProxy.setUp, tp.AivaProxy.verify
    SE = {"ts": True, "se": ("me@example.com", "sid")}

    def test_good_inputs_signed(self):
        for b, want in (({"frame": True}, None), ({"tap": [0.25, 0.5]}, None), ({"text": "abc"}, None), ({"scroll": "up"}, None),
                        ({"scroll": "down"}, None), ({"scroll": [0, -0.25]}, {"scroll": [0.0, -0.25]}), ({"scroll": [-5, 5]}, {"scroll": [-5.0, 5.0]}),
                        *[({"key": k}, None) for k in server.BROWSE_KEYS]):
            h = Stub("/api/aiva/browse/ag_1-x", **self.SE); self.assertTrue(server.aiva_api(h, "/api/aiva/browse/ag_1-x", b))
            g = GOT[-1]; self.assertEqual((g["method"], g["path"], json.loads(g["body"])), ("POST", "/browse/ag_1-x", want or b)); self.verify(g)

    def test_needs_a_passkey_session(self):
        for kw in ({}, {"ts": True}, {"se": ("me@example.com", "sid")}):
            h = Stub("/api/aiva/browse/ag_1", **kw); self.assertTrue(server.aiva_api(h, "/api/aiva/browse/ag_1", {"frame": True}))
            self.assertEqual(h.out[0], 403, kw)
        self.assertEqual(GOT, [])

    def test_bad_inputs_and_keys_never_reach_aiva(self):
        for b in ({}, {"frame": False}, {"frame": True, "tap": [0, 0]}, {"key": "F5"}, {"key": "enter"}, {"scroll": "left"}, {"text": "a\nb"},
                  {"tap": [2, 0]}, {"eval": "x"}, [], {"scroll": [0, 5.5]}, {"scroll": [0]}, {"scroll": [True, 0]}, {"scroll": ["0", "1"]},
                  {"scroll": [float("nan"), 0]}, {"scroll": {"y": 1}}):
            h = Stub("/api/aiva/browse/ag_1", **self.SE); self.assertTrue(server.aiva_api(h, "/api/aiva/browse/ag_1", b), b); self.assertEqual(h.out[0], 400, b)
        for p in ("/api/aiva/browse/", "/api/aiva/browse/a/b", "/api/aiva/browse/../x", "/api/aiva/browse/" + "a" * 65, "/api/aiva/browse/a%2Fb"):
            self.assertFalse(server.aiva_api(Stub(p, **self.SE), p, {"frame": True}), p)
        self.assertFalse(server.aiva_api(Stub("/api/aiva/browse/ag_1", **self.SE), "/api/aiva/browse/ag_1"))  # no GET: a frame is a signed POST
        self.assertEqual(GOT, [])
        self.assertIsNone(server.qbo_input({"key": "Escape"}))  # the QuickBooks check keeps its three keys, and no scroll
        self.assertIsNone(server.qbo_input({"scroll": [0, 0.5]}))

class BrowseView(unittest.TestCase):
    def test_hash_opens_take_control(self):
        s = (ROOT / "index.html").read_text()
        self.assertIn(r"/^#browse\/([A-Za-z0-9_-]{1,64})$/.exec(location.hash)", s); self.assertIn("if(bk)rcOpen(bk[1])", s)

@unittest.skipUnless(shutil.which("node"), "needs node")
class BrowseInNode(unittest.TestCase):
    run_js = ViewInNode.run_js
    def test_take_control_looks_by_post_and_sends_to_its_key(self):
        out = self.run_js("""
          Q=[{active:true,frame:'QUJD',site:'karting.example'},{ok:true},{active:true,frame:'QUJD'}];rcOpen('ag_1');await flush();
          const a=[RC.url,RC.h.textContent,RC.more.hidden,calls.slice()];
          rcSend({scroll:'down'});await flush();await flush();tick(150);await flush();
          Q=[{active:false,reason:'That browser has closed'}];rcOpen();await flush();
          return[a,calls.slice(1,3),RC.url,RC.more.hidden,RC.h.textContent]""")
        self.assertEqual(out, [["/api/aiva/browse/ag_1", "Take control: karting.example", False, [{"frame": True}]],
                               [{"scroll": "down"}, {"frame": True}], "/api/aiva/qbo-signin", True, "QuickBooks sign-in"])

    def test_a_drag_or_a_wheel_turn_scrolls_by_as_much_and_a_drag_is_no_tap(self):
        out = self.run_js("""
          Q=[{active:true,frame:'QUJD'}];rcOpen('ag_1');await flush();calls.length=0;T.length=0;let pd=0;const P=RC.img;
          P.onpointerdown({isPrimary:true,pointerId:1,clientX:100,clientY:50});P.onpointermove({pointerId:1,clientX:103,clientY:53});const a=T.slice();
          P.onpointermove({pointerId:1,clientX:100,clientY:30});P.onpointermove({pointerId:2,clientX:0,clientY:0});P.onpointermove({pointerId:1,clientX:90,clientY:10});
          P.onpointerup({pointerId:1});P.onclick({clientX:90,clientY:10});const b=[calls.length,T.slice()];
          Q=[{ok:true}];tick(100);await flush();await flush();
          P.ev.wheel({deltaX:0,deltaY:3,deltaMode:1,preventDefault(){pd++}});P.ev.wheel({deltaX:0,deltaY:-4000,deltaMode:0,preventDefault(){pd++}});P.ev.wheel({deltaY:9,ctrlKey:true});
          Q=[{ok:true}];tick(100);await flush();await flush();const c=[calls.slice(),pd,T.filter(d=>d==150).length];
          P.onclick({clientX:60,clientY:45});await flush();RC.in.onkeydown({key:'ArrowDown',preventDefault(){}});await flush();await flush();
          return[a,b,c,calls.slice(2).filter(c=>c!='GET'&&!c.frame)]""")
        a, b, c, d = out
        self.assertEqual(a, [])  # under 8 px it's still a tap
        self.assertEqual(b, [0, [100]])  # the drag's moves summed for one post; the click at its end isn't a tap
        self.assertEqual(c, [[{"scroll": [0.05, 0.4]}, {"scroll": [0, -5]}], 2, 1])  # finger up 40 of 100 px: 0.4 down; 3 lines, then a fling capped at 5; one look due
        self.assertEqual(d, [{"tap": [0.25, 0.25]}, {"key": "ArrowDown"}])

    def test_a_look_in_flight_brings_the_next_one_forward(self):
        out = self.run_js("""
          Q=[{active:true,frame:'QUJD'}];rcOpen('ag_1');await flush();T.length=0;let go;
          Q=[new Promise(r=>go=r)];tick(700);await flush();rcSoon();const a=RC.again;go({active:true,frame:'QUJD'});await flush();await flush();
          return[a,T]""")
        self.assertEqual(out, [1, [150]])  # an input while a look was out: the next one in 150 ms, not 700
