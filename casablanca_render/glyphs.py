# -*- coding: utf-8 -*-
"""빠진 글자 점검 — SVG 글이 팩 서체 부분 집합에 없는 글자를 쓰는지 본다.

    from casablanca_render.glyphs import check_glyphs
    check_glyphs(svg, "packs/taipei-2026-12/fonts.css")        # → ['官', '宮', ...]
    check_glyphs(svg, "font.woff2")                            # 서체 파일 하나와 대조

fonts.css를 주면 글 줄마다 붙은 class(f-kai · f-hand …)나 font-family 속성이 가리키는 **서체 스택**을 따라가며
팩에 실린 서체 가운데 하나라도 그 글자를 담으면 통과로 본다(브라우저가 글자마다 스택을 내려가는 것과 같음 · 12/5 검수 2번).
스택에 팩 서체가 하나도 없으면 그 줄은 건너뛴다(시스템 글꼴 몫).
기호(☀ ★ ≈ …)는 일부러 대체 글꼴로 그리므로 기본은 글자(문자 · 숫자)만 본다(letters_only=False면 전부).
"""
import base64, functools, html, io, os, re, unicodedata

from .style import MAP_FONT, stack_families

_FACE = re.compile(r"@font-face\s*\{([^}]*)\}", re.S)
_FAM = re.compile(r"font-family\s*:\s*['\"]?([^;'\"]+)['\"]?")
_SRC = re.compile(r"url\(\s*['\"]?data:[^;,]+;base64,([A-Za-z0-9+/=\s]+)['\"]?\s*\)")
_CLS_FAMILY = {f"f-{k}": v.split(",")[0].strip().strip("'\"") for k, v in MAP_FONT.items()}   # 첫 서체(옛 쓰임)
_CLS_STACK = {f"f-{k}": stack_families(v) for k, v in MAP_FONT.items()}
_FF_ATTR = re.compile(r'font-family="([^"]*)"')


def _cmap_bytes(data):
    from fontTools.ttLib import TTFont
    f = TTFont(io.BytesIO(data), lazy=True)
    return frozenset((f.getBestCmap() or {}).keys())


@functools.lru_cache(maxsize=16)
def font_cmaps(font_path, _mtime=None):
    """{가족 이름: 담긴 코드포인트 집합}. 서체 파일 하나면 {'*': …}."""
    if font_path.lower().endswith(".css"):
        css = open(font_path, encoding="utf-8").read()
        out = {}
        for blk in _FACE.findall(css):
            fm = _FAM.search(blk); sm = _SRC.search(blk)
            if not (fm and sm): continue
            fam = fm.group(1).strip()
            out[fam] = out.get(fam, frozenset()) | _cmap_bytes(base64.b64decode(re.sub(r"\s+", "", sm.group(1))))
        return out
    with open(font_path, "rb") as fh:
        return {"*": _cmap_bytes(fh.read())}


def _texts(svg_text):
    """(class 묶음, 글) — <text>와 그 안 <tspan>. 안쪽 class가 바깥을 이긴다."""
    out = []
    for m in re.finditer(r"<text\b([^>]*)>(.*?)</text>", svg_text, re.S):
        outer = re.search(r'class="([^"]*)"', m.group(1))
        oc = outer.group(1).split() if outer else []
        ff = _FF_ATTR.search(m.group(1))
        if ff: oc = oc + ["ff:" + html.unescape(ff.group(1))]
        body = m.group(2); pos = 0
        for t in re.finditer(r"<tspan\b([^>]*)>(.*?)</tspan>", body, re.S):
            out.append((oc, re.sub(r"<[^>]+>", "", body[pos:t.start()])))
            ic = re.search(r'class="([^"]*)"', t.group(1))
            iff = _FF_ATTR.search(t.group(1))
            inner = (ic.group(1).split() if ic else []) + (["ff:" + html.unescape(iff.group(1))] if iff else [])
            out.append((inner + oc, re.sub(r"<[^>]+>", "", t.group(2))))
            pos = t.end()
        out.append((oc, re.sub(r"<[^>]+>", "", body[pos:])))
    for m in re.finditer(r"<(title|desc)\b[^>]*>(.*?)</\1>", svg_text, re.S):
        out.append(([], m.group(2)))           # 화면에 안 그려지지만 파일 하나 기준이면 대조
    return [(c, html.unescape(s)) for c, s in out if s.strip()]


def _wanted(ch, letters_only):
    if ch.isspace(): return False
    return (not letters_only) or unicodedata.category(ch)[0] in "LN"


def _stack_of(cls):
    """class 묶음 → 서체 스택(이름 목록). 안쪽이 먼저 — 처음 만나는 f-* class 나 font-family 속성."""
    for c in cls:
        if c in _CLS_STACK: return _CLS_STACK[c]
        if c.startswith("ff:"): return stack_families(c[3:])
    return None


def check_glyphs_detail(svg_text, font_path, letters_only=True):
    """{가족: [빠진 글자…]} — 글 줄의 스택 첫 서체 이름 아래에 모은다(스택 어디에도 없는 글자만)."""
    font_path = os.fspath(font_path)
    cm = font_cmaps(font_path, os.path.getmtime(font_path))
    return _detail(svg_text, cm, letters_only)


def _detail(svg_text, cm, letters_only=True):
    miss = {}
    for cls, s in _texts(svg_text):
        if "*" in cm:
            fam, haves = "*", [cm["*"]]
        else:
            stack = _stack_of(cls)
            if not stack: continue
            fams = [f for f in stack if f in cm]
            if not fams: continue
            fam, haves = stack[0], [cm[f] for f in fams]
        for ch in s:
            if _wanted(ch, letters_only) and not any(ord(ch) in h for h in haves):
                miss.setdefault(fam, set()).add(ch)
    return {k: sorted(v) for k, v in sorted(miss.items())}


def css_cmaps(css_text):
    """CSS(또는 HTML) 문자열 안 @font-face(base64) → {가족: 코드포인트}. 찍은 판의 최종 하위 집합 대조용."""
    out = {}
    for blk in _FACE.findall(css_text):
        fm = _FAM.search(blk); sm = _SRC.search(blk)
        if not (fm and sm): continue
        fam = fm.group(1).strip()
        try:
            out[fam] = out.get(fam, frozenset()) | _cmap_bytes(base64.b64decode(re.sub(r"\s+", "", sm.group(1))))
        except Exception:
            continue
    return out


def check_glyphs(svg_text, font_path, letters_only=True):
    """팩 서체 부분 집합에 없는 글자 목록(정렬 · 중복 없음). 빈 목록이면 통과."""
    return sorted({ch for v in check_glyphs_detail(svg_text, font_path, letters_only).values() for ch in v})
