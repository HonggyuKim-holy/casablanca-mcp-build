# -*- coding: utf-8 -*-
"""C-MERGE 조각 합치기 — part_NN.html 조각들을 standalone HTML 한 파일로.

능력 계약(casablanca_v3/05_capabilities.md §3 · §4 · roles/layout_editor.md 「작성은 조각으로, 납품은 한 파일로」):
  입력  part_NN.html 목록           출력  standalone 한 파일
  품질선 조각 순서 그대로 · 빠진 조각 0 · 외부 참조 0
  검증  조각 수 · 합친 크기 대조
  없을 때 그 자리에서 짧은 스크립트로 합침(이 모듈이 그 「짧은 스크립트」의 고정판)

조각은 한 HTML 파일을 출력 한도 때문에 잘라 쓴 것이다 → 바이트를 번호 순으로 그대로 잇는다(고치지 않음).
조각마다 맨 앞 BOM 만 떼어 낸다(가운데 BOM 이 끼면 글자가 깨져 보임).
점검에 하나라도 걸리면 status="확인 필요" 이고 파일을 쓰지 않는다(force=True 면 쓰되 상태는 그대로).

    from casablanca_render.caps.merge import merge_parts
    r = merge_parts("runs/C1/work/v1", out_path="runs/C1/out/taipei_v1.html")   # 폴더를 주면 part_NN.html 을 모음
    r = merge_parts(["part_01.html", "part_02.html"], out_path="x.html")

결과 dict: status("ok" | "확인 필요") · label · source · as_of · checked_at · method("계산") · cached(False)
· elapsed_ms · parts · order · missing · duplicates · problems · warnings · external_refs · bytes · verify.
"""
import datetime as _dt, glob, os, re, time

FAIL_LABEL = "조각 합치기 확인 필요"
PART = re.compile(r"(?:^|[\\/])part_(\d{1,4})\.html?$", re.I)
BOM = b"\xef\xbb\xbf"

# 외부 참조 = 문서가 열릴 때 밖에서 끌어오는 것. <a href="https://…">(누르면 가는 링크)는 참조가 아니다.
_RES_ATTR = re.compile(
    r"<(?P<tag>img|script|iframe|frame|embed|source|track|audio|video|input|object|link|use|image|feimage)\b"
    r"(?P<attrs>[^>]*)>", re.I)
_ATTR = re.compile(r"""\b(?P<name>src|href|xlink:href|data|poster|srcset)\s*=\s*(?:"(?P<v1>[^"]*)"|'(?P<v2>[^']*)'|(?P<v3>[^\s>]+))""", re.I)
_CSS_URL = re.compile(r"""url\(\s*(['"]?)(?P<u>[^'")]*)\1\s*\)""", re.I)
_IMPORT = re.compile(r"""@import\s+(?:url\()?\s*['"]?(?P<u>[^'");\s]+)""", re.I)
_META_REFRESH = re.compile(r"""<meta[^>]+http-equiv\s*=\s*["']?refresh[^>]*>""", re.I)
PLACEHOLDERS = ("이하 동일", "위와 같음", "(생략)", "…생략", "(중략)")   # 영문 TODO 류는 base64 안에서 우연히 나와 뺌


def _now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _inline(u):
    """문서 안에서 끝나는 주소인가(data: · # 조각 · 빈 값 · about:blank · javascript: 는 아님 → 따로 막지 않음)."""
    u = (u or "").strip()
    return not u or u.startswith(("#", "%23")) or u.lower().startswith(("data:", "about:blank"))


def _line(text, pos):
    return text.count("\n", 0, pos) + 1


_SCRIPT = re.compile(r"<script\b[^>]*>(?P<body>.*?)</script\s*>", re.I | re.S)
_STYLE = re.compile(r"<style\b[^>]*>(?P<body>.*?)</style\s*>", re.I | re.S)
_TAG = re.compile(r"<[a-zA-Z][^<>]*>")                       # 여는 태그 하나(속성 값 안의 url() 를 보려고)
# 스크립트 안에서 밖의 것을 불러오는 꼴(fetch · import · Worker · XHR · src 대입)에 http(s)·// 주소가 붙은 경우
_JS_LOAD = re.compile(
    r"""(?P<kind>fetch|import|importScripts|new\s+Worker|new\s+SharedWorker|new\s+EventSource|new\s+WebSocket|\.open|\.src\s*=|from)"""
    r"""\s*\(?\s*(?:['"]\w+['"]\s*,\s*)?(['"`])(?P<u>(?:https?:|wss?:)?//[^'"`\s]+)\2""", re.I)
_JS_URL = re.compile(r"""(['"`])(?P<u>(?:https?:)?//[^'"`\s]+)\1""", re.I)


def _blank_out(text, rx):
    """rx 의 body 부분을 같은 길이의 공백으로 바꾼다(줄 번호 유지)."""
    return rx.sub(lambda m: m.group(0)[:m.start("body") - m.start()] + re.sub(r"[^\n]", " ", m.group("body"))
                  + m.group(0)[m.end("body") - m.start():], text)


def find_external_refs(html_text, limit=50, warnings=None):
    """밖에서 끌어오는 참조 목록 [{line, kind, ref}]. 하나라도 있으면 standalone 이 아니다.
    url()·@import 는 CSS 자리(<style> 안 · 태그 속성 값)만 본다 — 본문 글에 쓴 'url(foo)' 는 참조가 아님.
    <script> 안은 fetch·import 등 불러오기 꼴만 참조로 잡고, 그 밖의 http(s) 주소 글자는 warnings(목록)에 경고로."""
    out = []
    no_script = _blank_out(html_text, _SCRIPT)               # 스크립트 글자 속 '<img src=…>' 같은 것에 속지 않게
    for m in _RES_ATTR.finditer(no_script):
        tag = m.group("tag").lower()
        for a in _ATTR.finditer(m.group("attrs")):
            name = a.group("name").lower()
            v = a.group("v1") if a.group("v1") is not None else (a.group("v2") if a.group("v2") is not None else a.group("v3"))
            if tag == "link" and name == "href":
                rel = re.search(r"""\brel\s*=\s*["']?([^"'>]+)""", m.group("attrs"), re.I)
                if rel and not re.search(r"stylesheet|icon|preload|prefetch|modulepreload|manifest|import", rel.group(1), re.I):
                    continue                    # canonical·alternate 같은 정보용 link 는 끌어오지 않음
            vals = [x.strip().split()[0] for x in v.split(",") if x.strip()] if name == "srcset" else [v]
            for u in vals:
                if not _inline(u):
                    out.append({"line": _line(html_text, m.start()), "kind": "<%s %s>" % (tag, name), "ref": u[:200]})
    css = [(m.start("body"), m.group("body")) for m in _STYLE.finditer(no_script)]
    css += [(m.start(), m.group(0)) for m in _TAG.finditer(_blank_out(no_script, _STYLE))]   # style= · fill="url(#…)" 등
    for base, chunk in css:
        for m in _CSS_URL.finditer(chunk):
            if not _inline(m.group("u")):
                out.append({"line": _line(html_text, base + m.start()), "kind": "css url()", "ref": m.group("u")[:200]})
        for m in _IMPORT.finditer(chunk):
            if not _inline(m.group("u")):
                out.append({"line": _line(html_text, base + m.start()), "kind": "@import", "ref": m.group("u")[:200]})
    for m in _META_REFRESH.finditer(no_script):
        out.append({"line": _line(html_text, m.start()), "kind": "meta refresh", "ref": m.group(0)[:200]})
    for sm in _SCRIPT.finditer(html_text):
        body, base = sm.group("body"), sm.start("body")
        loads = set()
        for m in _JS_LOAD.finditer(body):
            loads.add(m.start("u"))
            out.append({"line": _line(html_text, base + m.start()), "kind": "script %s" % re.sub(r"\s+", " ", m.group("kind")),
                        "ref": m.group("u")[:200]})
        if warnings is not None:
            for m in _JS_URL.finditer(body):
                if m.start("u") not in loads:
                    warnings.append("스크립트 안 외부 주소 글자 %d줄 %s — 불러오는 데 쓰이는지 확인"
                                    % (_line(html_text, base + m.start()), m.group("u")[:80]))
    out.sort(key=lambda r: r["line"])
    return out[:limit] if limit else out


def collect_parts(folder):
    """폴더 안 part_NN.html 경로 목록(번호 순)."""
    fs = [f for f in glob.glob(os.path.join(folder, "*")) if PART.search(f)]
    return sorted(fs, key=lambda f: int(PART.search(f).group(1)))


def merge_parts(parts, out_path=None, force=False):
    """조각 목록(또는 조각이 든 폴더) → standalone 한 파일. 결과 dict(맨 위 설명 참고)."""
    t0 = time.perf_counter()
    problems, warnings = [], []
    given_path = None
    if isinstance(parts, (str, os.PathLike)):              # 문자열 하나를 글자마다 돌지 않게
        given_path = os.fspath(parts)
        parts = collect_parts(given_path) if os.path.isdir(given_path) else (
            [given_path] if os.path.isfile(given_path) else [])
    parts = [os.fspath(p) for p in (parts or [])]
    r = {"status": "ok", "label": None, "source": "casablanca_render.caps.merge", "as_of": _dt.date.today().isoformat(),
         "checked_at": _now_iso(), "method": "계산", "cached": False, "elapsed_ms": None,
         "parts": len(parts), "order": [], "missing": [], "duplicates": [], "problems": problems,
         "warnings": warnings, "external_refs": [], "bytes": 0, "verify": {}, "file": None}

    def done():
        if problems:
            r.update(status="확인 필요", label=FAIL_LABEL)
            if out_path and not force and os.path.isfile(out_path):   # 지난번 성공본이 남아 새 납품으로 오인되지 않게
                stale = out_path + ".stale"
                os.replace(out_path, stale)
                r["file"] = None
                warnings.append("이번 합치기 실패 — 전에 있던 %s 를 %s 로 옮김"
                                % (os.path.basename(out_path), os.path.basename(stale)))
        r["elapsed_ms"] = round((time.perf_counter() - t0) * 1000)
        return r

    if not parts:
        if given_path is not None and not os.path.exists(given_path):
            problems.append("폴더/파일 없음: %s" % given_path)
        else:
            problems.append("조각이 하나도 없음")
        return done()

    # 1) 이름·번호
    numbered = []
    for p in parts:
        m = PART.search(p)
        if not m:
            problems.append("조각 이름이 part_NN.html 꼴이 아님: %s" % os.path.basename(p))
            continue
        numbered.append((int(m.group(1)), p))
    nums = [n for n, _ in numbered]
    r["duplicates"] = sorted({n for n in nums if nums.count(n) > 1})
    if r["duplicates"]:
        problems.append("같은 번호 조각이 둘 이상: %s" % ", ".join("%02d" % n for n in r["duplicates"]))
    if nums != sorted(nums):
        warnings.append("받은 목록 순서가 번호 순서와 달라 번호 순으로 이음")
    numbered.sort(key=lambda x: x[0])
    if nums:
        start = 0 if min(nums) == 0 else 1
        r["missing"] = sorted(set(range(start, max(nums) + 1)) - set(nums))
        if r["missing"]:
            problems.append("빠진 조각: %s" % ", ".join("part_%02d" % n for n in r["missing"]))
    r["order"] = [os.path.basename(p) for _, p in numbered]

    # 2) 읽기 · 잇기
    chunks, disk = [], []
    for n, p in numbered:
        if not os.path.isfile(p):
            problems.append("조각 파일이 없음: %s" % p); continue
        b = open(p, "rb").read()
        size = os.path.getsize(p)                      # 디스크 크기 − 앞 BOM = 그 조각이 합친 파일에 들어갈 바이트
        if b.startswith(BOM):
            b = b[len(BOM):]
            size -= len(BOM)
        disk.append(size)
        if not b.strip():
            problems.append("빈 조각: %s" % os.path.basename(p))
        if BOM in b:
            problems.append("조각 가운데 BOM: %s" % os.path.basename(p))
        chunks.append(b)
    data = b"".join(chunks)
    r["bytes"] = len(data)
    r["verify"] = {"parts_read": len(chunks), "parts_given": len(parts), "disk_part_bytes": sum(disk),
                   "merged_bytes": len(data), "written_bytes": None,
                   "match": len(chunks) == len(parts) and sum(disk) == len(data)}
    if not r["verify"]["match"]:
        problems.append("조각 수·크기 대조 불일치")
    try:                                         # 글자가 조각 경계에서 잘려도 합친 뒤 온전하면 괜찮다
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        problems.append("합친 파일이 UTF-8 아님(%d바이트째)" % e.start)
        text = data.decode("utf-8", "replace")

    # 3) 한 문서로 닫혔나
    low = text.lower()
    bare = _blank_out(_blank_out(low, _SCRIPT), _STYLE)   # 스크립트·스타일 글자 속 '<svg>' 는 세지 않는다
    if not re.match(r"\s*<!doctype html", low):
        problems.append("맨 앞이 <!DOCTYPE html> 이 아님(첫 조각 확인)")
    cnt = {}
    for close, tag in re.findall(r"<(/?)(html|head|body|script|style|svg)[\s>]", bare):   # 한 번 훑기
        cnt[(tag, bool(close))] = cnt.get((tag, bool(close)), 0) + 1
    for tag in ("html", "head", "body"):
        o, c = cnt.get((tag, False), 0), cnt.get((tag, True), 0)
        if o != 1 or c != 1:
            problems.append("<%s> 여는·닫는 태그가 1쌍이 아님(%d/%d) — 조각이 겹치거나 빠졌을 수 있음" % (tag, o, c))
    if not low.rstrip().endswith("</html>"):
        problems.append("맨 끝이 </html> 이 아님(마지막 조각 확인)")
    for tag in ("script", "style", "svg"):
        o, c = cnt.get((tag, False), 0), cnt.get((tag, True), 0)
        if o != c:
            problems.append("<%s> 여닫기 수가 다름(%d/%d) — 조각 경계에서 잘렸을 수 있음" % (tag, o, c))

    # 4) 외부 참조 0
    refs = find_external_refs(text, warnings=warnings)
    r["external_refs"] = refs
    if refs:
        problems.append("외부 참조 %d건(standalone 아님) — 첫 건 %s:%d %s" % (len(refs), refs[0]["kind"], refs[0]["line"], refs[0]["ref"][:80]))

    # 5) 「이하 동일」 같은 생략 표시(layout_editor 금지어) — 경고만(본문에 정당하게 쓰일 수도 있음)
    for w in PLACEHOLDERS:
        if w in text:
            warnings.append("생략 표시로 보이는 말 「%s」 %d곳 — 조각을 줄여 쓴 것 아닌지 확인" % (w, text.count(w)))

    # 6) 쓰기
    if out_path and (not problems or force):
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(data)
        r["file"] = os.path.abspath(out_path)
        r["verify"]["written_bytes"] = os.path.getsize(out_path)
        if r["verify"]["written_bytes"] != sum(disk):
            problems.append("쓴 파일 크기가 조각 크기 합과 다름(%d ≠ %d)" % (r["verify"]["written_bytes"], sum(disk)))
            r["verify"]["match"] = False
    return done()


if __name__ == "__main__":
    import json, sys
    res = merge_parts(sys.argv[1] if len(sys.argv) == 3 else sys.argv[1:-1], out_path=sys.argv[-1])
    print(json.dumps(res, ensure_ascii=False, indent=1))
