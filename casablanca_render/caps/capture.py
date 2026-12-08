# -*- coding: utf-8 -*-
"""C-CAPTURE 렌더 캡처 · C-PDF PDF 렌더 — 헤드리스 브라우저(Edge·Chromium) 한 번 띄워 찍는다.

능력 계약(casablanca_v3/05_capabilities.md §3 · §4):
  C-CAPTURE 입력 HTML · 화면 폭(약 390px · 데스크톱)   출력 화면 이미지(첫 화면·카드·지도·음식 컷·인쇄 미리보기)
            품질선 스크롤 없는 첫 화면 포함               없을 때 HTML 구조 점검 + 「렌더 미확인」 표시
            대체 순서 1 headless 브라우저 화면 캡처 → 2 브라우저 자동화 MCP(여기 밖) → 3 HTML 구조 점검
  C-PDF     입력 완성 HTML  출력 A4 PDF  품질선 인쇄 규칙 반영  검증 첫 3쪽 캡처
            없을 때 HTML 맨 위 「🖨 인쇄용 PDF로 저장」 버튼 + 채팅 한 줄(렌더러가 이미 넣음)
  한 벌 검사(02 A41 ③): 그림 자리 5종(표지 · 바탕 · 지도 · 음식 컷 · 코디)을 휴대폰 폭에서 낱장으로 찍어 한 장 격자로.

브라우저 찾는 순서: 환경변수 CHROME_BIN → Edge(윈도) → Chrome·Chromium 흔한 경로 → PATH.
브라우저와는 DevTools 프로토콜(CDP)로 말한다 — 표준 라이브러리 웹소켓(외부 의존 없음).
  왜 CLI(--screenshot)만 쓰지 않나: 전체 높이를 모르고, 창을 키우면 100vh 표지가 늘어나 첫 화면이 거짓이 된다.
  PDF는 CDP Page.printToPDF(A4 고정 · 배경 인쇄) 두 단계 — ① 첫 3쪽(검증 미리보기 · 수 초) ② 전체.
  svg 필터가 많은 문서는 필터 생략판으로 인쇄한다(필터 그대로면 타이베이 v5 전체가 500초에도 안 끝남).
  CDP 가 시간 초과가 아닌 이유로 실패할 때만 CLI --print-to-pdf 로 떨어진다. A4가 아니면 「렌더 미확인」.

    from casablanca_render.caps.capture import capture_all, contact_sheet
    r = capture_all("out/re.html")            # 첫 화면 2폭 + 전체 조각 + 콘택트 시트 + PDF 첫 3쪽(브라우저 한 번)
    p = render_pdf("out/re.html", "out/re.pdf")  # 전체 A4 PDF(따로 — 첫 답을 막지 않게)
    s = contact_sheet("out/re.html")          # 한 벌 검사만

결과는 모두 dict: status("ok" | "렌더 미확인") · label · source(브라우저·버전·방식) · as_of(찍은 날짜)
· checked_at · method("렌더") · files · cached · elapsed_ms · (실패면) structure(HTML 구조 점검).
캐시: HTML 바이트 + 매개변수 해시 → out/cache/caps/capture/<키>/ (같은 HTML 다시 찍지 않음).
"""
import base64, datetime as _dt, hashlib, json, os, re, shutil, socket, struct, subprocess, tempfile, time
import urllib.request
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(os.environ.get("CASA_CACHE_DIR") or os.path.join(ROOT, "out", "cache", "caps"), "capture")
VERSION = "capture/3"            # 찍는 방식이 바뀌면 올린다(캐시 무효)

FAIL_LABEL = "렌더 미확인"
PHONE = (390, 844)               # 휴대폰 첫 화면(폭 · 높이)
DESKTOP = (1280, 800)
TILE = 4000                      # 전체 높이 캡처 조각 높이(px)
A4_IN = (8.27, 11.69)            # A4 인치
A4_PX = (794, 1123)              # A4 96dpi(미리보기 근사용)
LAUNCH_TIMEOUT = 20.0
LOAD_TIMEOUT = 45.0
PREVIEW_TIMEOUT = 60.0           # 첫 3쪽만 인쇄(검증용) — 빠른 단계
PDF_TIMEOUT = 150.0              # 전체 인쇄 상한. 넘기면 같은 렌더러라 CLI 로 다시 해도 소용없다 → 필터 생략판으로
PDF_SLIM = True                  # 필터 생략판 PDF 용량 줄이기(무늬 채움 · 낱 도형 투명도 · 종이결 배경 · 가변 글꼴 — 아래 _PRINT_SLIM_JS)
LITE_FILTERS = 150               # svg 필터 붙은 요소가 이보다 많으면 처음부터 필터 생략판으로 인쇄(아래 실측)
# 12/4 타이베이 v5(4.3MB · filter 요소 2,896개) 실측: 필터 그대로 인쇄는 500초에도 미완 · 첫 3쪽만 56.7초.
#   필터 생략(CSS filter:none)이면 첫 3쪽 5.8초 · 전체 132쪽 51초. 필터는 종이 질감 같은 장식이라 인쇄 판에선 뺀다.
SETTLE_MS = 250                  # 글꼴·첫 움직임 가라앉을 때까지

EDGE_WIN = (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")
CHROME_OTHERS = (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                 "/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome",
                 "/usr/bin/microsoft-edge", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
PATH_NAMES = ("chromium", "chromium-browser", "google-chrome", "chrome", "msedge", "microsoft-edge")

# 그림 자리 5종 — render.py 의 틀 클래스가 기준(표지 header#cover .c-desk/.c-mob · 지도 figure.mapfig
# · 음식 figure.meal-fig · 코디 figure.card-fig). 외부·사람 공급자 그림을 위해 data-slot · id 머리도 받는다.
# 바탕(텍스처·배경)은 render.py 에 고정 틀이 없다 → data-slot="bg" · id/클래스 bg·texture·paper 를 찾고,
# 그래도 없으면 브라우저에서 CSS 배경 그림(background-image) 가진 가장 큰 요소를 찍는다. 그것도 없으면 「없음」.
KINDS = ("cover", "bg", "map", "food", "look")
KIND_KO = {"cover": "표지", "bg": "바탕", "map": "지도", "food": "음식 컷", "look": "코디"}
SELECTORS = {
    "cover": '#cover svg, [data-slot="cover"] svg, svg[data-slot="cover"], svg[id^="cover"]',
    "bg": '[data-slot="bg"] svg, svg[data-slot="bg"], svg[id^="bg-"], svg[id^="texture"], svg[id^="paper"], '
          '.bg svg, .texture svg, .paper svg',
    "map": '.mapfig svg, [data-slot="map"] svg, svg[data-slot="map"], svg[id^="map"], svg#guide-map',
    "food": '.meal-fig svg, [data-slot="food"] svg, svg[data-slot="food"], svg[id^="food"]',
    "look": '.card-fig svg, [data-slot="look"] svg, svg[data-slot="look"], svg[id^="look"]',
}
KO_FONTS = (os.environ.get("CASA_SHEET_FONT") or "", r"C:\Windows\Fonts\malgun.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc")


# ---------------------------------------------------------------- 공통(시각 · 결과 · 캐시)
def _now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _result(status, **kw):
    r = {"status": status, "label": None if status == "ok" else FAIL_LABEL, "source": None,
         "as_of": _dt.date.today().isoformat(), "checked_at": _now_iso(), "method": "렌더",
         "files": [], "cached": False, "elapsed_ms": None}
    r.update(kw)
    return r


def _html_bytes(html_path):
    p = Path(html_path)
    if not p.is_file():
        raise FileNotFoundError("HTML 파일이 없음: %s" % html_path)
    return p.read_bytes()


def _cache_key(data, what, params):
    h = hashlib.sha256()
    h.update(VERSION.encode()); h.update(what.encode())
    h.update(json.dumps(params, sort_keys=True, ensure_ascii=False).encode())
    h.update(data)
    return h.hexdigest()[:24]


def _cache_get(key):
    meta = os.path.join(CACHE_DIR, key, "result.json")
    if not os.path.isfile(meta):
        return None
    try:
        r = json.load(open(meta, encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if r.get("status") != "ok" or not all(os.path.isfile(f) and os.path.getsize(f) > 0 for f in r.get("files", [])):
        return None
    return r


def _cache_put(key, r):
    if r.get("status") != "ok" or r.get("failed"):
        return                              # 실패·일부 실패는 담지 않는다(다음에 다시 찍어 본다)
    d = os.path.join(CACHE_DIR, key)
    os.makedirs(d, exist_ok=True)
    keep = {k: v for k, v in r.items() if k not in ("cached", "elapsed_ms")}
    with open(os.path.join(d, "result.json"), "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, indent=1)


def _copy_out(r, out_dir):
    """캐시 폴더의 파일을 out_dir 로 복사하고 경로를 바꾼 사본을 돌려준다."""
    if not out_dir:
        return r
    os.makedirs(out_dir, exist_ok=True)
    m = {}
    for f in r.get("files", []):
        dst = os.path.join(out_dir, os.path.basename(f))
        if os.path.abspath(dst) != os.path.abspath(f):
            shutil.copyfile(f, dst)
        m[f] = dst
    r = json.loads(json.dumps(r, ensure_ascii=False))
    def fix(v):
        if isinstance(v, str):
            return m.get(v, v)
        if isinstance(v, list):
            return [fix(x) for x in v]
        if isinstance(v, dict):
            return {k: fix(x) for k, x in v.items()}
        return v
    return fix(r)


# ---------------------------------------------------------------- 브라우저 찾기
def find_browser():
    """쓸 수 있는 크로뮴 계열 브라우저 실행 파일 경로. 없으면 None."""
    env = os.environ.get("CHROME_BIN")
    if env:
        return env if os.path.isfile(env) else shutil.which(env)
    for p in EDGE_WIN + CHROME_OTHERS:
        if os.path.isfile(p):
            return p
    for n in PATH_NAMES:
        w = shutil.which(n)
        if w:
            return w
    return None


# ---------------------------------------------------------------- 최소 웹소켓 + CDP(표준 라이브러리만)
class CDPError(RuntimeError):
    pass


class CDPTimeout(CDPError):
    """명령 시간 초과 — 브라우저가 아직 그 일을 하고 있으니 같은 브라우저로 다시 하지 않는다."""


class _WS:
    """CDP 한 줄 대화용 최소 웹소켓 클라이언트(텍스트 프레임 · 조각 프레임 · ping 응답)."""

    def __init__(self, url, timeout):
        m = re.match(r"ws://([^/:]+):(\d+)(/.*)", url)
        if not m:
            raise CDPError("웹소켓 주소 형식이 틀림: %s" % url)
        host, port, path = m.group(1), int(m.group(2)), m.group(3)
        self.s = socket.create_connection((host, port), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host, port, key))
        self.s.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            c = self.s.recv(4096)
            if not c:
                raise CDPError("웹소켓 연결이 끊김(손잡기 중)")
            head += c
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CDPError("웹소켓 손잡기 실패: %r" % head[:120])
        self.buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n):
        while len(self.buf) < n:
            c = self.s.recv(1 << 20)
            if not c:
                raise CDPError("웹소켓 연결이 끊김")
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text, opcode=1):
        data = text.encode() if isinstance(text, str) else text
        n = len(data)
        hdr = bytes([0x80 | opcode])
        if n < 126:
            hdr += bytes([0x80 | n])
        elif n < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        self.s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b0, b1 = self._read(2)
            fin, op, n = b0 & 0x80, b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if b1 & 0x80:
                mk = self._read(4)
                payload = bytes(b ^ mk[i % 4] for i, b in enumerate(self._read(n)))
            else:
                payload = self._read(n)
            if op == 8:
                raise CDPError("브라우저가 연결을 닫음")
            if op == 9:
                self.send(payload, opcode=10); continue
            if op in (0, 1, 2):
                msg += payload
                if fin:
                    return msg.decode("utf-8", "replace")

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def _sweep_profiles(age_s=900):
    """전에 쓴 임시 프로필 폴더(15분 넘은 것)를 뒤에서 치운다 — 기다리지 않음."""
    import threading
    base = tempfile.gettempdir()
    def work():
        now = time.time()
        try:
            names = [n for n in os.listdir(base) if n.startswith("casa_cdp_")]
        except OSError:
            return
        for n in names:
            p = os.path.join(base, n)
            try:
                if now - os.path.getmtime(p) > age_s:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass
    threading.Thread(target=work, daemon=True).start()


class Browser:
    """헤드리스 브라우저 한 개 + 페이지 한 장. with 문으로 쓴다(끝나면 프로세스·임시 폴더 정리)."""

    def __init__(self, binary=None, timeout=LOAD_TIMEOUT):
        self.bin = binary or find_browser()
        if not self.bin:
            raise CDPError("헤드리스 브라우저를 찾지 못함(CHROME_BIN 또는 Edge·Chrome 설치)")
        self.timeout = timeout
        self.proc = self.ws = None
        self.version = ""
        self._id = 0
        self._opened = None              # 같은 파일·크기·미디어면 다시 열지 않는다(속도)

    def __enter__(self):
        _sweep_profiles()
        self.tmp = tempfile.mkdtemp(prefix="casa_cdp_")
        args = [self.bin, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                "--hide-scrollbars", "--mute-audio", "--disable-extensions", "--disable-background-networking",
                "--disable-sync", "--disable-component-update", "--remote-debugging-port=0",
                "--user-data-dir=" + self.tmp, "about:blank"]
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args.insert(1, "--no-sandbox")                          # 컨테이너 root 실행
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port_file = os.path.join(self.tmp, "DevToolsActivePort")
        end = time.time() + LAUNCH_TIMEOUT
        port = None
        while time.time() < end:
            if self.proc.poll() is not None:
                raise CDPError("브라우저가 바로 끝남(코드 %s)" % self.proc.returncode)
            try:
                port = int(open(port_file).read().split()[0]); break
            except (OSError, ValueError, IndexError):
                time.sleep(0.05)
        if not port:
            self.__exit__(); raise CDPError("브라우저 디버깅 포트를 못 받음(%d초)" % LAUNCH_TIMEOUT)
        base = "http://127.0.0.1:%d" % port
        try:
            self.version = json.loads(urllib.request.urlopen(base + "/json/version", timeout=5).read()).get("Browser", "")
            pages = json.loads(urllib.request.urlopen(base + "/json/list", timeout=5).read())
            url = next(p["webSocketDebuggerUrl"] for p in pages if p.get("type") == "page")
            self.ws = _WS(url, self.timeout)
        except Exception as e:
            self.__exit__(); raise CDPError("브라우저 연결 실패: %s" % e)
        self.call("Page.enable")
        self.call("Runtime.enable")
        return self

    def __exit__(self, *a):
        """끝내기 — 기다리지 않는다(윈도에서 브라우저 종료·폴더 삭제가 수 초씩 걸려 속도를 다 잡아먹음).
        CDP Browser.close 를 보내고 못 끝나면 kill. 임시 프로필 폴더는 다음 실행 때 오래된 것부터 치운다."""
        if self.ws:
            try:
                self._id += 1
                self.ws.send(json.dumps({"id": self._id, "method": "Browser.close"}))
            except OSError:
                pass
            self.ws.close()
        if self.proc and self.proc.poll() is None:
            time.sleep(0.2)
            if self.proc.poll() is None:
                self.proc.kill()

    def call(self, method, params=None, wait_event=None, timeout=None):
        """명령 하나 보내고 결과를 받는다. wait_event 를 주면 그 사건이 올 때까지 더 기다린다."""
        tmo = timeout or self.timeout
        self.ws.s.settimeout(tmo)
        self._id += 1
        my = self._id
        self.ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
        res, seen = None, wait_event is None
        end = time.time() + tmo
        while res is None or not seen:
            if time.time() > end:
                raise CDPTimeout("%s 시간 초과(%d초)" % (method, tmo))
            try:
                m = json.loads(self.ws.recv())
            except socket.timeout:
                raise CDPTimeout("%s 시간 초과(%d초)" % (method, tmo))
            if m.get("id") == my:
                if "error" in m:
                    raise CDPError("%s 실패: %s" % (method, m["error"].get("message")))
                res = m.get("result", {})
            elif wait_event and m.get("method") == wait_event:
                seen = True
        return res

    def eval(self, expr):
        r = self.call("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if r.get("exceptionDetails"):
            raise CDPError("스크립트 오류: %s" % r["exceptionDetails"].get("text"))
        return r.get("result", {}).get("value")

    def open(self, html_path, width, height, media=""):
        """화면 크기·미디어를 정하고 파일을 연다(크기를 먼저 정해야 미디어 쿼리가 맞게 걸림)."""
        want = (os.path.abspath(html_path), width, height, media)
        if self._opened == want:
            self.eval("window.scrollTo(0,0)")
            return
        self.call("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 600})
        self.call("Emulation.setEmulatedMedia", {"media": media})
        self.call("Page.navigate", {"url": Path(os.path.abspath(html_path)).as_uri()}, wait_event="Page.loadEventFired")
        self.eval("document.fonts ? document.fonts.ready.then(function(){return 1}) : 1")
        time.sleep(SETTLE_MS / 1000)
        self._opened = want

    def resize(self, width, height):
        """보이는 화면 크기만 바꾼다(다시 열지 않음). 100vh 를 쓰는 문서면 배치가 달라질 수 있다."""
        self.call("Emulation.setDeviceMetricsOverride",
                  {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": width < 600})
        if self._opened:
            self._opened = self._opened[:1] + (width, height) + self._opened[3:]

    def shot(self, path, clip=None):
        """보이는 화면을 찍는다. clip(문서 좌표)을 주면 그 자리로 스크롤한 뒤 화면 안에서 자른다.
        captureBeyondViewport 는 쓰지 않는다 — 긴 문서(타이베이 9.6만px)에서 화면 밖 먼 곳이 흰색으로 찍혔다(12/4 실측)."""
        p = {"format": "png", "fromSurface": True}
        if clip:
            self.eval("window.scrollTo(0,%d)" % int(clip["y"]))
            p["clip"] = dict(clip, scale=1)
        data = base64.b64decode(self.call("Page.captureScreenshot", p)["data"])
        with open(path, "wb") as f:
            f.write(data)
        return path

    def page_height(self):
        return int(self.eval("Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0)") or 0)


# ---------------------------------------------------------------- HTML 구조 점검(브라우저 없을 때 · 3순위)
def classify_art(html_text):
    """브라우저 없이 그림 자리 5종을 센다. {종류: {"count": n, "ids": [...]}}."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html_text, "html.parser")
    out = {}
    for k in KINDS:
        found = [s for s in soup.select(SELECTORS[k]) if s.find_parent("svg") is None]
        uniq = list(dict.fromkeys(id(s) for s in found))
        ids = [s.get("id") or s.get("aria-label") or "" for s in found]
        out[k] = {"count": len(uniq), "ids": [i for i in dict.fromkeys(ids) if i][:20]}
    return out


def structure_check(html_path):
    """C-CAPTURE 3순위 — HTML 구조 점검. 렌더는 안 했으니 결과에 「렌더 미확인」이 붙는다."""
    try:
        text = _html_bytes(html_path).decode("utf-8", "replace")
    except OSError as e:
        return {"ok": False, "error": str(e)}
    art = classify_art(text)
    return {"ok": bool(re.search(r"<html\b", text, re.I)) and "</html>" in text.lower(),
            "viewport_meta": bool(re.search(r'<meta[^>]+name="viewport"', text, re.I)),
            "print_css": "@media print" in text or "@page" in text,
            "print_button": 'id="printbtn"' in text,
            "art": art, "art_missing": [KIND_KO[k] for k in KINDS if not art[k]["count"]],
            "bytes": len(text.encode())}


def _fail(html_path, why, t0, extra=None):
    r = _result("렌더 미확인", note=why, structure=structure_check(html_path),
                elapsed_ms=round((time.perf_counter() - t0) * 1000))
    if extra:
        r.update(extra)
    return r


# ---------------------------------------------------------------- 찍기 일(브라우저 하나로 여러 번)
def _layout_warning(b, width):
    """배치 폭이 화면 폭과 다르면 경고 한 줄(viewport meta 없는 문서는 휴대폰 흉내에서 980px 로 배치돼
    390px 캡처가 왼쪽 40%만 찍힌다)."""
    iw = int(b.eval("window.innerWidth") or 0)
    if iw and iw != width:
        vm = bool(b.eval("!!document.querySelector('meta[name=viewport]')"))
        return "배치 폭 %dpx ≠ 화면 폭 %dpx%s — 캡처가 문서 일부만 담았을 수 있음" % (
            iw, width, "" if vm else " (viewport meta 없음)")
    return None


def _do_first(b, html_path, d, widths):
    shots, warns = [], []
    for w in widths:
        h = PHONE[1] if w < 600 else DESKTOP[1]
        b.open(html_path, w, h)
        f = b.shot(os.path.join(d, "first_%d.png" % w))
        shots.append({"width": w, "height": h, "file": f})
        wn = _layout_warning(b, w)
        if wn:
            warns.append("첫 화면 %dpx: %s" % (w, wn))
    return {"first_screens": shots, "warnings": warns}


# 고정·sticky 요소 숨기기. keep=true 면 콘택트 시트가 고른 그림(window.__casaPicks)과 그 조상·자손은 숨기지 않는다
# (표지가 sticky·fixed 면 숨겨진 채 찍혀 흰 칸이 「찾음」으로 잡히던 결함 — 12/4 검증).
_HIDE_FIXED_JS = r"""
(function(on, keep){
  if(on){ var picks=keep?(window.__casaPicks||[]):[];
    window.__casaHidden=[].slice.call(document.querySelectorAll('body *')).filter(function(e){
      var p=getComputedStyle(e).position; if(p!=='fixed'&&p!=='sticky') return false;
      return !picks.some(function(k){return e.contains(k)||k.contains(e);});});
    window.__casaHidden.forEach(function(e){e.dataset.casaVis=e.style.visibility; e.style.visibility='hidden';});
    return window.__casaHidden.length; }
  (window.__casaHidden||[]).forEach(function(e){e.style.visibility=e.dataset.casaVis||''; delete e.dataset.casaVis;});
  window.__casaHidden=[]; return 0;
})(%s)
"""


def _blank(path):
    """한 색뿐인 그림인가(흰 칸·빈 조각 판정)."""
    from PIL import Image
    with Image.open(path) as im:
        lo, hi = im.convert("L").getextrema()
    return hi - lo < 3


def _do_full(b, html_path, d, width, tile):
    """전체 높이 → tile 높이 조각. 화면 높이를 조각 높이로 키운 뒤 스크롤하며 찍는다(조각 하나 = 캡처 한 번).
    둘째 조각부터는 고정·sticky 요소(날짜 바 등)를 숨긴다 — 조각마다 같은 띠가 겹쳐 찍히지 않게."""
    from PIL import Image
    b.open(html_path, width, PHONE[1] if width < 600 else DESKTOP[1])
    warn = _layout_warning(b, width)
    b.resize(width, tile)
    total = b.page_height()
    if total <= 0:
        raise CDPError("문서 높이가 0")
    tiles, y, i, blank = [], 0, 1, []
    try:
        while y < total:
            h = min(tile, total - y)
            if i == 2:
                b.eval(_HIDE_FIXED_JS % "true, false")
            f = b.shot(os.path.join(d, "full_%d_%02d.png" % (width, i)), {"x": 0, "y": y, "width": width, "height": h})
            with Image.open(f) as im:           # 조각이 제대로 된 그림인지 PIL로 확인(크기 · 한 색뿐인지)
                if im.size[0] < width * 0.9 or im.size[1] < h * 0.9:
                    raise CDPError("조각 %d 크기가 이상함 %s" % (i, im.size))
                lo, hi = im.convert("L").getextrema()
                if hi - lo < 3:
                    blank.append(i)
            tiles.append({"file": f, "y": y, "height": h})
            y += h; i += 1
    finally:
        b.eval(_HIDE_FIXED_JS % "false, false")
        b.resize(width, PHONE[1] if width < 600 else DESKTOP[1])
    if len(blank) == len(tiles):                 # 조각이 전부 한 색 = 찍힌 게 없다(빈 문서·렌더 실패)
        raise CDPError("전체 캡처 조각 %d개가 모두 한 색(빈 화면)%s" % (len(tiles), " · " + warn if warn else ""))
    return {"full": {"width": width, "page_height": total, "tile_height": tile, "tiles": tiles,
                     "blank_tiles": blank}, "warnings": ["전체 캡처: " + warn] if warn else []}


def _pdf_pages(path):
    data = open(path, "rb").read()
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", data))


def _is_a4(w_pt, h_pt):
    return abs(w_pt - 595.3) < 3 and abs(h_pt - 841.9) < 3


_LITE_JS = r"""
(function(on){
  var s=document.getElementById('__casa_lite'); if(s) s.remove();
  if(!on) return 0;
  s=document.createElement('style'); s.id='__casa_lite';
  s.textContent='*,*::before,*::after{filter:none!important;-webkit-filter:none!important;backdrop-filter:none!important}';
  document.head.appendChild(s); return 1;
})(%s)
"""
_COUNT_FILTERS_JS = "document.querySelectorAll('[filter],[style*=\"filter\"]').length"

# svg <pattern> 채움(망점 · 니트 · 트위드 같은 겹침 질감)은 Chromium(Skia) PDF가 칠한 넓이 전체를 화소 그림으로 굽는다.
# 12/5 실측: 타이베이 v5 필터 생략판 112.5MB 가운데 85MB가 이 그림(1,138장 · 대부분 880×1193 알파 그림이 쪽마다 반복).
# 인쇄 판에선 무늬 칸 하나를 캔버스에 그려 평균 색·덮임률을 재고, 그 색 · (덮임률 × 원래 불투명도)의 단색 채움으로 바꾼다 —
# 질감은 빠지지만 톤(밝기)은 그대로이고 벡터로 남는다. 잴 수 없는 무늬는 채움을 지운다(겹침 질감이라 밑그림은 남음).
_PRINT_SLIM_JS = r"""
(async function(){
  var pats={}, n={pattern:0,opacity:0,background:0}, ns='http://www.w3.org/2000/svg';
  var list=[].slice.call(document.querySelectorAll('pattern[id]'));
  async function tone(p){
    var w=parseFloat(p.getAttribute('width'))||0, h=parseFloat(p.getAttribute('height'))||0;
    if(!(w>0&&h>0)||w*h>250000) return null;
    var vb=p.getAttribute('viewBox');
    var svg='<svg xmlns="'+ns+'" width="'+w+'" height="'+h+'"'+(vb?' viewBox="'+vb+'" preserveAspectRatio="'+(p.getAttribute('preserveAspectRatio')||'xMidYMid meet')+'"':'')+'>'+p.innerHTML+'</svg>';
    var img=new Image(); img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svg);
    try{ await img.decode(); }catch(e){ return null; }
    var k=Math.max(1,Math.min(8,Math.round(64/Math.max(w,h)))), cw=Math.max(1,Math.round(w*k)), ch=Math.max(1,Math.round(h*k));
    var c=document.createElement('canvas'); c.width=cw; c.height=ch;
    var x=c.getContext('2d'); x.drawImage(img,0,0,cw,ch);
    var d=x.getImageData(0,0,cw,ch).data, a=0, r=0, g=0, b=0;
    for(var i=0;i<d.length;i+=4){ var al=d[i+3]/255; a+=al; r+=d[i]*al; g+=d[i+1]*al; b+=d[i+2]*al; }
    if(a<=0) return {c:'none',a:0};
    return {c:'rgb('+Math.round(r/a)+','+Math.round(g/a)+','+Math.round(b/a)+')', a:a/(cw*ch)};
  }
  for(var i=0;i<list.length;i++) pats[list[i].id]=await tone(list[i]);
  var els=[].slice.call(document.querySelectorAll('[fill^="url(#"],[stroke^="url(#"],[style*="url(#"]'));
  els.forEach(function(e){
    ['fill','stroke'].forEach(function(pr){
      var v=e.getAttribute(pr)||(e.style&&e.style.getPropertyValue(pr))||'';
      var m=/url\(\s*["']?#([^"')\s]+)/.exec(v); if(!m||!(m[1] in pats)) return;
      var t=pats[m[1]];
      if(!t){ e.style.setProperty(pr,'none','important'); n.pattern++; return; }
      e.style.setProperty(pr,t.c,'important');
      var o=parseFloat(e.getAttribute(pr+'-opacity')); if(isNaN(o)) o=1;
      e.style.setProperty(pr+'-opacity',String(Math.round(o*t.a*1000)/1000),'important'); n.pattern++;
    });
  });
  // 낱 도형(자식 없는 path · rect …)의 opacity 는 PDF 에서 도형마다 투명 묶음(Form XObject)이 된다(12/5 v5 1만 2천여 개).
  // 채움·선 불투명도에 곱해 넣으면 같은 모습(채움과 선이 함께 있으면 겹친 띠만 아주 조금 진해짐)으로 묶음이 사라진다.
  [].slice.call(document.querySelectorAll('svg path[opacity],svg rect[opacity],svg circle[opacity],svg ellipse[opacity],svg line[opacity],svg polyline[opacity],svg polygon[opacity]')).forEach(function(e){
    var cs=getComputedStyle(e), op=parseFloat(cs.opacity);
    if(!(op<1)||e.hasAttribute('mask')||cs.mixBlendMode!=='normal') return;
    e.style.setProperty('fill-opacity',String(op*parseFloat(cs.fillOpacity)),'important');
    e.style.setProperty('stroke-opacity',String(op*parseFloat(cs.strokeOpacity)),'important');
    e.style.setProperty('opacity','1','important'); n.opacity++;
  });
  // CSS 배경도 같은 까닭으로 쪽마다 화소 그림이 된다 — 반복 그라디언트(이동 줄 줄무늬 · 투명도 6%)와
  // feTurbulence 종이결(본문 배경 · 투명도 7%)은 인쇄 판에서 뺀다(바탕색은 남음).
  [].slice.call(document.querySelectorAll('html,body,body *')).forEach(function(e){
    if(e.ownerSVGElement) return;
    var bi=getComputedStyle(e).backgroundImage;
    if(bi&&bi!=='none'&&(/repeating-/.test(bi)||/feTurbulence/.test(decodeURIComponent(bi)))){
      e.style.setProperty('background-image','none','important'); n.background++;
    }
  });
  return n;
})()
"""


# 가변 글꼴(fvar · font-weight 범위 「200 900」)은 Chromium(Skia) PDF가 Type3(글자마다 윤곽 절차)로 넣는다 — 같은 글자가
# 글꼴 사본마다 되풀이돼 12/5 타이베이 v5 에서 6.9MB. 인쇄 직전에 문서가 실제로 쓰는 굵기만 고정 글꼴로 뽑아
# (fontTools instancer · 윤곽은 그 굵기의 가변 글꼴과 같음) 같은 이름으로 바꿔 끼운다 → 보통 글꼴(CIDFontType2)로 들어간다.
_VAR_FACE_RE = re.compile(r"@font-face\s*\{([^}]*?font-weight:\s*(\d+)\s+(\d+)[^}]*)\}", re.S)
_USED_WEIGHTS_JS = r"""
(function(fams){
  var out={}; fams.forEach(function(f){out[f]={};});
  [].slice.call(document.querySelectorAll('body, body *')).forEach(function(e){
    if(!e.firstChild) return;
    var has=false; for(var c=e.firstChild;c;c=c.nextSibling){ if(c.nodeType===3&&c.nodeValue.trim()){has=true;break;} }
    if(!has) return;
    var cs=getComputedStyle(e), w=Math.round(parseFloat(cs.fontWeight)||400);
    cs.fontFamily.split(',').forEach(function(f){ f=f.trim().replace(/^["']|["']$/g,''); if(f in out) out[f][w]=1; });
  });
  var r={}; for(var f in out) r[f]=Object.keys(out[f]).map(Number); return r;
})(%s)
"""
_SWAP_FACES_JS = r"""
(async function(fams, css){
  var n=0;
  [].slice.call(document.styleSheets).forEach(function(sh){
    var rules; try{ rules=sh.cssRules; }catch(e){ return; }
    for(var i=rules.length-1;i>=0;i--){
      var r=rules[i];
      if(r.type===5){ var f=r.style.getPropertyValue('font-family').trim().replace(/^["']|["']$/g,'');
        if(fams.indexOf(f)>=0 && /\d\s+\d/.test(r.style.getPropertyValue('font-weight'))){ sh.deleteRule(i); n++; } }
    }
  });
  var s=document.createElement('style'); s.id='__casa_static_fonts'; s.textContent=css; document.head.appendChild(s);
  await document.fonts.ready;
  var loads=[]; document.fonts.forEach(function(f){ if(f.status!=='loaded') loads.push(f.load().catch(function(){})); });
  await Promise.all(loads); await document.fonts.ready;
  return n;
})(%s, %s)
"""


def _static_instance(b64, weight, lo, hi):
    """가변 글꼴(base64) → 굵기 weight 고정 글꼴(ttf base64). 디스크 캐시."""
    raw = base64.b64decode(b64)
    key = hashlib.sha256(raw).hexdigest()[:20]
    cdir = os.path.join(CACHE_DIR, "_fonts")
    path = os.path.join(cdir, "%s_%d.ttf" % (key, weight))
    if not os.path.isfile(path):
        import io
        from fontTools.ttLib import TTFont
        from fontTools.varLib import instancer
        f = TTFont(io.BytesIO(raw))
        axes = {a.axisTag: a for a in f["fvar"].axes}
        loc = {t: (max(a.minValue, min(a.maxValue, weight)) if t == "wght" else a.defaultValue) for t, a in axes.items()}
        g = instancer.instantiateVariableFont(f, loc, updateFontNames=False)
        g.flavor = None
        os.makedirs(cdir, exist_ok=True)
        tmp = path + ".%d.tmp" % os.getpid()
        g.save(tmp)
        os.replace(tmp, path)
    return base64.b64encode(open(path, "rb").read()).decode("ascii")


def _static_fonts(b, html_path):
    """문서의 가변 글꼴 @font-face 를 쓰이는 굵기의 고정 글꼴로 바꿔 끼운다 → 바꾼 (가족, 굵기) 수."""
    try:
        text = Path(html_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    faces = []
    for m in _VAR_FACE_RE.finditer(text):
        blk, lo, hi = m.group(1), int(m.group(2)), int(m.group(3))
        fam = re.search(r"font-family:\s*['\"]?([^;'\"]+)", blk)
        src = re.search(r"base64,([A-Za-z0-9+/=]+)", blk)
        if fam and src and lo < hi:
            faces.append((fam.group(1).strip(), lo, hi, src.group(1), re.search(r"unicode-range:[^;}]+", blk)))
    if not faces:
        return 0
    fams = sorted({f[0] for f in faces})
    used = b.eval(_USED_WEIGHTS_JS % json.dumps(fams, ensure_ascii=False)) or {}
    css, n = [], 0
    try:
        for fam, lo, hi, src, ur in faces:
            for w in sorted({max(lo, min(hi, int(x))) for x in used.get(fam) or [400]}):
                css.append("@font-face{font-family:%s;font-weight:%d;font-style:normal;%ssrc:url(data:font/ttf;base64,%s) format('truetype')}"
                           % (json.dumps(fam), w, (ur.group(0) + ";") if ur else "", _static_instance(src, w, lo, hi)))
                n += 1
    except Exception:                            # fontTools 없음·깨진 글꼴 → 가변 글꼴 그대로(Type3 · 용량만 큼)
        return 0
    b.eval(_SWAP_FACES_JS % (json.dumps(fams, ensure_ascii=False), json.dumps("\n".join(css))))
    return n


def _print_to(b, path, timeout, page_ranges=""):
    """CDP 인쇄 한 번 → path. A4 고정(preferCSSPageSize=False — 문서 @page size 가 A4를 덮지 못함)."""
    p = {"paperWidth": A4_IN[0], "paperHeight": A4_IN[1], "printBackground": True,
         "preferCSSPageSize": False, "displayHeaderFooter": False, "marginTop": 0.47, "marginBottom": 0.47,
         "marginLeft": 0.47, "marginRight": 0.47}
    if page_ranges:
        p["pageRanges"] = page_ranges
    data = base64.b64decode(b.call("Page.printToPDF", p, timeout=timeout)["data"])
    with open(path, "wb") as f:
        f.write(data)
    return path


def _do_pdf(b, html_path, d, preview_pages, full=True, lite=None):
    """두 단계 — ① 첫 N쪽만 인쇄(검증 미리보기 · 빠름) ② full=True 면 전체 A4 PDF.
    lite=None 이면 svg 필터 수로 정한다(LITE_FILTERS 초과 → 필터 생략판). A4가 아니면 실패로 올린다."""
    b.open(html_path, A4_PX[0], A4_PX[1], media="print")
    nf = int(b.eval(_COUNT_FILTERS_JS) or 0)
    if lite is None:
        lite = nf > LITE_FILTERS
    b.eval(_LITE_JS % ("true" if lite else "false"))
    slim = (b.eval(_PRINT_SLIM_JS) or {}) if (lite and PDF_SLIM) else {}
    out = {"filters": nf, "lite": bool(lite), "slim": slim,
           "static_fonts": _static_fonts(b, html_path) if PDF_SLIM else 0,
           "fidelity": ("필터 생략판(svg 필터 %d개 — 인쇄 속도 때문에 뺌%s)" % (nf, (
                        " · 용량 때문에 무늬 채움 %d곳은 같은 톤 단색 · 종이결·줄무늬 배경 %d곳 뺌"
                        % (slim.get("pattern", 0), slim.get("background", 0))) if slim else "")) if lite else "원본 그대로"}
    t = time.perf_counter()
    pv = os.path.join(d, "print_preview.pdf")
    try:
        _print_to(b, pv, PREVIEW_TIMEOUT, "1-%d" % max(1, preview_pages))
    except CDPTimeout:
        raise
    except CDPError:                             # 쪽 범위가 문서보다 길면 거절하는 판이 있다 → 범위 없이
        _print_to(b, pv, PREVIEW_TIMEOUT)
    rep = _pdf_report(pv, d, preview_pages)
    out["preview_ms"] = round((time.perf_counter() - t) * 1000)
    if rep["a4"] is not True:
        raise CDPError("PDF 쪽 크기가 A4가 아님(%s pt)" % rep["size_pt"])
    out.update(preview_file=pv, preview=rep["preview"], preview_how=rep["preview_how"], a4=True)
    if not full:
        out.update(file=None, pages=None, bytes=None, full=False, how="CDP Page.printToPDF(첫 %d쪽)" % preview_pages)
        return {"pdf": out}
    t = time.perf_counter()
    pdf = _print_to(b, os.path.join(d, "print_a4.pdf"), PDF_TIMEOUT)
    rep = _pdf_report(pdf, d, 0)
    if rep["a4"] is not True:
        raise CDPError("PDF 쪽 크기가 A4가 아님(%s pt)" % rep["size_pt"])
    out.update(file=pdf, pages=rep["pages"], bytes=os.path.getsize(pdf), full=True, how="CDP Page.printToPDF",
               full_ms=round((time.perf_counter() - t) * 1000))
    return {"pdf": out}


def _pdf_report(pdf, d, preview_pages):
    """쪽 수 · 첫 쪽 크기(pt) · A4 여부 · 첫 N쪽 그림(검증 = 실제 PDF 쪽을 그림으로).
    pypdfium2 가 없으면 MediaBox 를 직접 읽어 A4만 판정(미리보기 없음). 깨진 PDF면 CDPError."""
    prev, prev_how = [], None
    try:
        import pypdfium2 as pdfium
    except ImportError:
        pdfium = None
    if pdfium:
        try:
            doc = pdfium.PdfDocument(pdf)
        except Exception as e:
            raise CDPError("PDF를 열 수 없음(깨진 파일): %s" % e)
        try:
            pages = len(doc)
            w_pt, h_pt = doc[0].get_size() if pages else (0, 0)
            for i in range(min(preview_pages, pages)):
                f = os.path.join(d, "pdf_p%d.png" % (i + 1))
                doc[i].render(scale=1).to_pil().save(f)
                prev.append(f)
        finally:
            doc.close()
        prev_how = "pypdfium2 쪽 렌더" if preview_pages else None
    else:
        data = open(pdf, "rb").read()
        if not data.startswith(b"%PDF-"):
            raise CDPError("PDF가 아님(머리 %r)" % data[:8])
        pages = _pdf_pages(pdf)
        m = re.search(rb"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s*\]", data)
        w_pt, h_pt = (float(m.group(3)) - float(m.group(1)), float(m.group(4)) - float(m.group(2))) if m else (0, 0)
        prev_how = "미리보기 없음(pypdfium2 없음 · MediaBox 로 A4만 확인)"
    a4 = bool(pages) and _is_a4(w_pt, h_pt)
    return {"pages": pages, "a4": a4, "size_pt": "%.1f×%.1f" % (w_pt, h_pt), "preview": prev, "preview_how": prev_how}


_FIND_JS = r"""
(function(sel){
  function vis(el){var r=el.getBoundingClientRect(); var cs=getComputedStyle(el);
    return r.width>20&&r.height>20&&cs.visibility!=='hidden'&&cs.display!=='none'&&parseFloat(cs.opacity||'1')>0.05;}
  function box(el){var r=el.getBoundingClientRect();
    return {x:Math.max(0,r.left+scrollX),y:Math.max(0,r.top+scrollY),width:Math.min(r.width,document.documentElement.scrollWidth),height:Math.min(r.height,6000),
            id:el.id||el.getAttribute('aria-label')||el.getAttribute('class')||el.tagName.toLowerCase()};}
  var out={}; window.__casaPicks=[];
  for(var k in sel){
    var all=[].slice.call(document.querySelectorAll(sel[k])).filter(function(e){return !e.ownerSVGElement;});
    var seen=[]; all.forEach(function(e){if(seen.indexOf(e)<0)seen.push(e);});
    var v=seen.filter(vis);
    if(v.length) window.__casaPicks.push(v[0]);
    out[k]={count:seen.length, visible:v.length, pick:v.length?box(v[0]):null, how:'svg'};
  }
  if(!out.bg.pick){                       // 바탕: CSS 배경 그림 가진 가장 큰 요소 — 화면 절반 이상이거나 html·body·main 만
    var best=null,ba=0, minA=0.5*innerWidth*innerHeight;   // (40px 아이콘 단추가 「바탕」으로 잡히던 결함 — 12/4 검증)
    [].slice.call(document.querySelectorAll('html,body,body *')).forEach(function(e){
      var bi=getComputedStyle(e).backgroundImage; if(!bi||bi==='none'||bi.indexOf('url(')<0)return;
      var big=/^(HTML|BODY|MAIN)$/.test(e.tagName); if(!big&&!vis(e))return;
      var r=e.getBoundingClientRect(), a=r.width*r.height; if(!big&&a<minA)return;
      if(big) a=Math.max(a,minA); if(a>ba){ba=a;best=e;}});
    if(best){var cs=getComputedStyle(best); /* 견본 칸을 따로 칠하므로 보호 목록(__casaPicks)엔 넣지 않음 */ out.bg.pick={x:0,y:0,width:0,height:0,id:(best.id||best.getAttribute('class')||best.tagName.toLowerCase())+' (CSS 배경)',
      css:{img:cs.backgroundImage,color:cs.backgroundColor,size:cs.backgroundSize,repeat:cs.backgroundRepeat,pos:cs.backgroundPosition}};
      out.bg.how='css-background'; out.bg.count=Math.max(out.bg.count,1);}
  }
  return out;
})(%s)
"""


def _font(size):
    from PIL import ImageFont
    for p in KO_FONTS:
        if p and os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size), True
            except OSError:
                pass
    return ImageFont.load_default(), False


_SWATCH_JS = r"""
(function(css,w,h){
  var old=document.getElementById('__casa_swatch'); if(old) old.remove();
  if(!css) return null;
  var e=document.createElement('div'); e.id='__casa_swatch';
  e.style.cssText='position:absolute;left:0;z-index:2147483647;margin:0;padding:0;border:0';
  e.style.top=scrollY+'px'; e.style.width=w+'px'; e.style.height=h+'px';
  e.style.backgroundColor=css.color; e.style.backgroundImage=css.img; e.style.backgroundSize=css.size;
  e.style.backgroundRepeat=css.repeat; e.style.backgroundPosition=css.pos;
  document.body.appendChild(e);
  return {x:0,y:scrollY,width:w,height:h};
})(%s,%d,%d)
"""


def _sheet_cells(b, d, found, sheet, dr, font, small, ko, cw, ch, lab_h, cols, cells, missing, width):
    """콘택트 시트 칸 5개를 찍어 붙인다(cells · missing 을 채움)."""
    from PIL import Image
    for i, k in enumerate(KINDS):
        f = found.get(k) or {}
        x0, y0 = 16 + (i % cols) * (cw + 16), 16 + (i // cols) * (ch + lab_h + 16)
        name = KIND_KO[k] if ko else k
        dr.text((x0, y0 + 6), "%s  (%d)" % (name, f.get("count", 0)), fill="#222", font=font)
        dr.rectangle([x0, y0 + lab_h, x0 + cw, y0 + lab_h + ch], outline="#bbb")
        pk = f.get("pick")
        if not pk:
            missing.append(KIND_KO[k])
            dr.text((x0 + 12, y0 + lab_h + 12), "없음" if ko else "none", fill="#b00", font=font)
            cells.append({"kind": k, "kind_ko": KIND_KO[k], "found": f.get("count", 0), "file": None})
            continue
        if f.get("how") == "css-background":    # 바탕 = 그 CSS 배경만 따로 칠한 견본 칸(글자 없이)
            clip = b.eval(_SWATCH_JS % (json.dumps(pk.get("css")), width, min(480, PHONE[1])))
        else:
            clip = {"x": pk["x"], "y": pk["y"], "width": max(1, pk["width"]), "height": max(1, pk["height"])}
        fp = b.shot(os.path.join(d, "art_%s.png" % k), clip)
        if _blank(fp):                          # 찾았지만 찍힌 건 한 색 = 「없음」으로 친다(거짓 통과 막기)
            missing.append(KIND_KO[k])
            dr.text((x0 + 12, y0 + lab_h + 12), "빈 그림" if ko else "blank", fill="#b00", font=font)
            cells.append({"kind": k, "kind_ko": KIND_KO[k], "found": f.get("count", 0), "how": f.get("how"),
                          "id": pk.get("id"), "file": fp, "blank": True})
            if f.get("how") == "css-background":
                b.eval(_SWATCH_JS % ("null", 0, 0))
            continue
        with Image.open(fp) as im:
            im = im.convert("RGB")
            im.thumbnail((cw - 2, ch - 2))
            sheet.paste(im, (x0 + 1 + (cw - 2 - im.size[0]) // 2, y0 + lab_h + 1 + (ch - 2 - im.size[1]) // 2))
        dr.text((x0 + 4, y0 + lab_h + ch - 18), str(pk.get("id"))[:40], fill="#888", font=small)
        cells.append({"kind": k, "kind_ko": KIND_KO[k], "found": f.get("count", 0), "how": f.get("how"),
                      "id": pk.get("id"), "file": fp, "blank": False})
        if f.get("how") == "css-background":
            b.eval(_SWATCH_JS % ("null", 0, 0))


def _do_sheet(b, html_path, d, width, cell):
    from PIL import Image, ImageDraw
    b.open(html_path, width, PHONE[1])
    found = b.eval(_FIND_JS % json.dumps(SELECTORS))
    tallest = max([int((f.get("pick") or {}).get("height", 0)) for f in found.values()] + [0])
    if tallest > PHONE[1]:                      # 화면보다 큰 그림이면 화면을 그만큼 키우고 자리를 다시 잰다
        b.resize(width, min(tallest + 2, 6000))
        found = b.eval(_FIND_JS % json.dumps(SELECTORS))
    cw, ch = cell
    lab_h = 34
    cols, rows = 3, 2
    sheet = Image.new("RGB", (cols * (cw + 16) + 16, rows * (ch + lab_h + 16) + 16), "white")
    dr = ImageDraw.Draw(sheet)
    font, ko = _font(18)
    small, _ = _font(13)
    cells, missing = [], []
    b.eval(_HIDE_FIXED_JS % "true, true")       # 날짜 바 같은 고정 띠가 그림 위에 겹쳐 찍히지 않게(고른 그림은 빼고)
    try:
        _sheet_cells(b, d, found, sheet, dr, font, small, ko, cw, ch, lab_h, cols, cells, missing, width)
    finally:
        b.eval(_SWATCH_JS % ("null", 0, 0))
        b.eval(_HIDE_FIXED_JS % "false, false")
    # 여섯째 칸 = 설명
    x0, y0 = 16 + 2 * (cw + 16), 16 + (ch + lab_h + 16)
    note = ["한 벌 검사 (A41 ③)" if ko else "A41 contact sheet", "폭 %dpx" % width if ko else "width %dpx" % width,
            ("빠짐: " + ", ".join(missing)) if (missing and ko) else ("missing: %d" % len(missing) if missing else "5/5")]
    for j, t in enumerate(note):
        dr.text((x0, y0 + 10 + j * 26), t, fill="#444", font=font)
    sp = os.path.join(d, "contact_sheet.png")
    sheet.save(sp)
    return {"contact_sheet": {"file": sp, "width": width, "cells": cells, "missing": missing,
                              "complete": not missing, "label_font_ko": ko}}


def _files_of(r):
    fs = []
    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, str) and os.path.isabs(v) and os.path.isfile(v):
            fs.append(v)
    walk(r)
    return list(dict.fromkeys(fs))


def _merge(body, part):
    """일 결과 합치기 — 첫 화면 목록·경고는 이어 붙이고 나머지는 덮는다."""
    for k in ("first_screens", "warnings"):
        body.setdefault(k, [])
        body[k] += part.pop(k, None) or []
    body.update(part)
    return body


def _run(html_path, what, params, jobs, out_dir=None, use_cache=True, binary=None):
    """공통 실행 틀: 캐시 → 브라우저 한 번 → 일들 → 결과·캐시. 실패면 구조 점검 + 「렌더 미확인」."""
    t0 = time.perf_counter()
    try:
        data = _html_bytes(html_path)
    except OSError as e:
        return _result("렌더 미확인", note=str(e), html_missing=True,
                       elapsed_ms=round((time.perf_counter() - t0) * 1000))
    key = _cache_key(data, what, params)
    if use_cache:
        c = _cache_get(key)
        if c:
            c = _copy_out(c, out_dir)
            c.update(cached=True, elapsed_ms=round((time.perf_counter() - t0) * 1000))
            return c
    d = os.path.join(CACHE_DIR, key)
    os.makedirs(d, exist_ok=True)
    body = {}
    try:
        with Browser(binary) as b:
            for job in jobs:
                _merge(body, job(b, html_path, d))
            src = "%s headless · CDP" % (b.version or os.path.basename(b.bin))
    except Exception as e:                     # 브라우저 없음·시간 초과·연결 끊김 → 3순위로
        r = _fail(html_path, "%s: %s" % (type(e).__name__, e), t0, body or None)
        r["timeout"] = isinstance(e, CDPTimeout)
        return r
    if not body.get("first_screens"):
        body.pop("first_screens", None)
    r = _result("ok", source=src, html=os.path.abspath(html_path), **body)
    r["files"] = _files_of(body)
    _cache_put(key, r)
    r = _copy_out(r, out_dir)
    r["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
    return r


# ---------------------------------------------------------------- 공개 함수
def capture_first_screen(html_path, widths=(PHONE[0], DESKTOP[0]), out_dir=None, use_cache=True, binary=None):
    """스크롤 없는 첫 화면 — 기본 390px 휴대폰(높이 844) · 1280px 데스크톱(높이 800).
    폭이 하나도 없으면 품질선(첫 화면 포함)을 못 지키므로 「렌더 미확인」."""
    widths = tuple(int(w) for w in (widths or ()))
    if not widths or any(w <= 0 for w in widths):
        return _result("렌더 미확인", note="화면 폭이 비었거나 0 이하: %r — 첫 화면을 찍을 수 없음" % (widths,))
    return _run(html_path, "first", {"w": widths}, [lambda b, h, d: _do_first(b, h, d, widths)],
                out_dir, use_cache, binary)


def capture_full(html_path, width=PHONE[0], tile_height=TILE, out_dir=None, use_cache=True, binary=None):
    """문서 전체 높이를 tile_height(기본 4000px) 조각 PNG로. 조각이 모두 한 색이면 「렌더 미확인」."""
    return _run(html_path, "full", {"w": int(width), "t": int(tile_height)},
                [lambda b, h, d: _do_full(b, h, d, int(width), int(tile_height))], out_dir, use_cache, binary)


PDF_CHAT_LINE = "PDF를 자동으로 만들지 못했습니다. 문서 맨 위 「🖨 인쇄용 PDF로 저장」 버튼으로 저장해 주세요."


def render_pdf(html_path, out_path=None, preview_pages=3, full=True, lite=None, use_cache=True, binary=None):
    """C-PDF — A4 PDF(배경 인쇄 · A4 고정) + 첫 N쪽 그림(검증).
    ① 첫 N쪽만 먼저 인쇄해 미리보기를 확보하고 ② full=True 면 전체를 인쇄한다(full=False 면 ①만 — 수 초).
    lite=None: svg 필터가 LITE_FILTERS 개를 넘으면 필터 생략판(pdf.lite=True · pdf.fidelity 에 표시).
    CDP 인쇄가 시간 초과면 새 브라우저에서 필터 생략판으로 한 번 더(같은 렌더러인 CLI 는 건너뜀).
    시간 초과가 아닌 CDP 실패에만 CLI --print-to-pdf 로 떨어진다. A4가 아니면 「렌더 미확인」.
    out_path 를 주면 전체 PDF(없으면 미리보기 PDF)를 그리로 복사."""
    t0 = time.perf_counter()
    pp = max(1, int(preview_pages))
    def go(lt):
        return _run(html_path, "pdf", {"p": pp, "full": bool(full), "lite": lt},
                    [lambda b, h, d: _do_pdf(b, h, d, pp, bool(full), lt)], None, use_cache, binary)
    r = go(lite)
    if r["status"] != "ok" and r.get("timeout") and lite is not True:
        first_note = r.get("note")
        r = go(True)
        r.setdefault("warnings", []).append("원본 인쇄 시간 초과(%s) → 필터 생략판으로 다시 인쇄" % first_note)
    if r["status"] != "ok" and not r.get("timeout") and not r.get("html_missing") and lite is not True:
        r2 = _cli_pdf(html_path, binary, pp)
        if r2 and r2["status"] == "ok":
            r = r2
        elif r2:
            r["cli_note"] = r2.get("note")
    if r["status"] != "ok":
        r["chat_line"] = PDF_CHAT_LINE
    r["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
    if r["status"] == "ok" and out_path:
        src = r["pdf"].get("file") or r["pdf"].get("preview_file")
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        shutil.copyfile(src, out_path)
        r = json.loads(json.dumps(r, ensure_ascii=False))
        r["pdf"]["file" if r["pdf"].get("file") else "preview_file"] = os.path.abspath(out_path)
    return r


def _cli_pdf(html_path, binary, preview_pages):
    """대체 — 브라우저 명령줄 --print-to-pdf. 쪽 크기를 정할 수 없어 결과가 A4가 아니면 「렌더 미확인」.
    돌려주는 것: 결과 dict(ok 또는 렌더 미확인) · 브라우저가 없거나 HTML 이 없으면 None."""
    bin_ = binary or find_browser()
    if not bin_ or not os.path.isfile(bin_):
        return None
    try:
        data = _html_bytes(html_path)
    except OSError:
        return None
    d = os.path.join(CACHE_DIR, "cli_" + _cache_key(data, "clipdf", {}))
    os.makedirs(d, exist_ok=True)
    pdf = os.path.join(d, "print_a4.pdf")
    if os.path.isfile(pdf):
        os.remove(pdf)
    tmp = tempfile.mkdtemp(prefix="casa_pdf_")
    try:
        subprocess.run([bin_, "--headless=new", "--disable-gpu", "--no-first-run", "--user-data-dir=" + tmp,
                        "--no-pdf-header-footer", "--print-to-pdf=" + pdf, Path(os.path.abspath(html_path)).as_uri()],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=LOAD_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not (os.path.isfile(pdf) and os.path.getsize(pdf) > 0):
        return None
    try:
        rep = _pdf_report(pdf, d, preview_pages)
    except (CDPError, OSError) as e:
        return _result("렌더 미확인", note="CLI PDF 점검 실패: %s" % e)
    if rep["a4"] is not True:
        return _result("렌더 미확인", note="CLI PDF 쪽 크기가 A4가 아님(%s pt)" % rep["size_pt"])
    body = {"pdf": {"file": pdf, "pages": rep["pages"], "a4": True, "how": "CLI --print-to-pdf", "full": True,
                    "bytes": os.path.getsize(pdf), "preview": rep["preview"], "preview_how": rep["preview_how"],
                    "lite": False, "fidelity": "원본 그대로"}}
    r = _result("ok", source="%s · CLI" % os.path.basename(bin_), html=os.path.abspath(html_path), **body)
    r["files"] = _files_of(body)
    return r


def contact_sheet(html_path, width=PHONE[0], cell=(360, 480), out_dir=None, use_cache=True, binary=None):
    """한 벌 검사(02 A41 ③) — 그림 자리 5종을 휴대폰 폭에서 하나씩 찍어 3×2 격자 한 장으로.
    찾았어도 찍힌 칸이 한 색이면 「빈 그림」 = 빠짐으로 친다.
    complete=False(빠진 종류 있음)여도 status 는 ok — 판정은 qa 몫. 브라우저 실패면 「렌더 미확인」."""
    return _run(html_path, "sheet", {"w": int(width), "c": list(cell)},
                [lambda b, h, d: _do_sheet(b, h, d, int(width), tuple(cell))], out_dir, use_cache, binary)


def capture_all(html_path, out_dir=None, tile_height=TILE, preview_pages=3, include_full=True, pdf="preview",
                use_cache=True, binary=None):
    """첫 화면 2폭 + 전체 조각(390px) + 콘택트 시트 + PDF — 브라우저 한 번으로(가장 빠름).
    pdf="preview"(기본): 첫 N쪽만 인쇄해 검증 미리보기만(수 초) — 전체 PDF는 render_pdf 를 따로(첫 답을 막지 않게).
    pdf="full": 전체 PDF까지 여기서(큰 문서는 1분 안팎) · pdf=None: 인쇄 건너뜀.
    한 가지가 실패해도 나머지는 찍어 둔다: failed 에 실패한 일, status 는 「렌더 미확인」(캐시에 안 담김).
    include_full=False 면 전체 조각을 건너뛴다(긴 문서에서 가장 오래 걸리는 일 — 타이베이 25조각 ≈ 1~2분)."""
    def job(b, h, d):                          # 같은 폭끼리 묶어 페이지를 덜 연다: 390 → 1280 → 인쇄
        out, failed = {"first_screens": [], "warnings": []}, {}
        steps = [("first_390", lambda: _do_first(b, h, d, (PHONE[0],)))]
        if include_full:
            steps.append(("full", lambda: _do_full(b, h, d, PHONE[0], int(tile_height))))
        steps += [("contact_sheet", lambda: _do_sheet(b, h, d, PHONE[0], (360, 480))),
                  ("first_1280", lambda: _do_first(b, h, d, (DESKTOP[0],)))]
        if pdf:
            steps.append(("pdf", lambda: _do_pdf(b, h, d, int(preview_pages), pdf == "full")))
        for name, fn in steps:
            t = time.perf_counter()
            try:
                _merge(out, fn())
            except Exception as e:
                failed[name] = "%s: %s" % (type(e).__name__, e)
                if b.proc.poll() is not None or isinstance(e, (OSError, CDPTimeout)):
                    break                       # 브라우저가 죽었거나 아직 일하는 중이면 더 하지 않는다
            out.setdefault("step_ms", {})[name] = round((time.perf_counter() - t) * 1000)
        if failed:
            out["failed"] = failed
            if "pdf" in failed:
                out["chat_line"] = PDF_CHAT_LINE
        return out
    r = _run(html_path, "all", {"t": int(tile_height), "p": int(preview_pages), "f": bool(include_full),
                                "pdf": pdf or ""}, [job], out_dir, use_cache, binary)
    if r.get("failed") and r["status"] == "ok":
        r.update(status="렌더 미확인", label=FAIL_LABEL, structure=structure_check(html_path))
    return r


if __name__ == "__main__":
    import sys
    res = capture_all(sys.argv[1], out_dir=sys.argv[2] if len(sys.argv) > 2 else None)
    print(json.dumps(res, ensure_ascii=False, indent=1))
