# -*- coding: utf-8 -*-
"""C-FONT 서체 조달 — 문서에 실제로 쓰인 글자만 잘라 woff2 base64 @font-face 로 싣는다.

계약(casablanca_v3/05_capabilities.md · C-FONT 행):
  입력  서체 이름(4역할 · 문자 체계별) · 문서에 쓰인 글자 목록
  출력  하위 집합 서체(@font-face base64) · 라이선스 이름·출처 · 확인 날짜
  품질선 상업 이용 무료 라이선스(OFL 등)만 · 쓰인 글자 누락 0 · 문자 체계마다 1벌 이상 · 손글씨 역할 1개
  못 쓸 때 시스템 서체 대체 체인 + 「서체 임베드 미확인」(라이선스 미확인 서체는 쓰지 않음)

대체 순서(같은 문서 「대체 순서」 표):
  1 공식 배포처 원본(fonts_src/ · fetch_sources 로 받음)을 잘라 base64
  2 원본이 없으면 팩·HTML 안에 이미 실린 부분 집합을 다시 잘라 씀(팩 내장)
  3 둘 다 없으면 대체 체인 + 「서체 임베드 미확인」

    from casablanca_render.caps import fonts
    r = fonts.build_font_faces(fonts.TAIPEI_ROLES, text)   # css · mapping · coverage · colophon
    html = fonts.subset_html(html)                          # 렌더된 한 편의 서체를 다시 잘라 넣음

값을 지어내지 않는다: 라이선스는 배포처 OFL.txt 원문(확인됨) 또는 서체 안 name 표 13번(자기 표기 ·
「확인 필요」)에서만 읽고, 등록부 밖 서체는 거절한다. 선언 이름과 실린 서체의 실제 가족 이름이 다르면
콜로폰·라이선스·배포처는 실제 서체 기준으로 적는다. 결과마다 source · as_of · method(조회/계산)를 붙인다.
네트워크는 fetch_sources 한 곳에서만 쓴다(키 없는 GitHub 공개 파일 · 시간 제한 8초 · 개인정보 없음).
"""
import base64, datetime, hashlib, html as htmllib, io, json, os, re, time, unicodedata, urllib.request
from concurrent.futures import ProcessPoolExecutor

from fontTools import subset as ft_subset
from fontTools.ttLib import TTFont
from fontTools.ttLib import woff2 as _woff2

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# 원본(공식 배포처 파일 + 라이선스 원문) 폴더 — _fonts_src_OFL(12/5 받아 둠)이 있으면 그것, 없으면 fonts_src(fetch_sources)
FONTS_SRC = next((p for p in (os.path.join(ROOT, '_fonts_src_OFL'), os.path.join(ROOT, 'fonts_src')) if os.path.isdir(p)),
                 os.path.join(ROOT, 'fonts_src'))
CACHE_DIR = os.path.join(ROOT, 'out', 'cache', 'fonts')
PACKS_DIR = os.path.join(ROOT, 'packs')
PACK_LICENSES = PACKS_DIR      # packs/*/licenses/<서체>/ — 원본 폴더가 없을 때 라이선스 원문 사본을 찾는 곳
TIMEOUT = 8
CACHE_VERSION = 'c-font-4'          # 자르는 선택지가 바뀌면 올린다(캐시 무효) · 4: head.modified 를 원본 그대로(자른 시각을 박지 않음)
NEEDS_CHECK = '확인 필요'
NO_EMBED = '서체 임베드 미확인'
MODES = ('fast', 'small')

# ── 허용 라이선스(상업 이용 무료) — 목록 밖이면 거절 ─────────────────────────
# 부분 문자열이 아니라 원문의 정해진 문장으로 맞춘다('NOT licensed under …' 같은 문구는 통과 못 함).
#   name  서체 안 name 표 13번 — 줄·문장 첫머리여야 함(앞에 다른 낱말이 붙으면 불일치)
#   file  배포처 원문 파일 — 첫 문장 + 원문 머리 줄 + 본문 절 제목이 모두 있어야 함
LICENSES = {
    'OFL-1.1': {'name': 'SIL Open Font License 1.1', 'url': 'https://openfontlicense.org',
                'name_re': r'(?:^|[.!?]\s)this font software is licensed under the sil open font license,? version 1\.1\b',
                'file_all': (r'(?:^|[.!?]\s)this font software is licensed under the sil open font license,? version 1\.1\b',
                             r'sil open font license version 1\.1 - 26 february 2007',
                             r'permission & conditions')},
    'Apache-2.0': {'name': 'Apache License 2.0', 'url': 'https://www.apache.org/licenses/LICENSE-2.0',
                   'name_re': r'(?:^|[.!?]\s)licensed under the apache license,? version 2\.0\b',
                   'file_all': (r'(?:^|\s)apache license\s+version 2\.0, january 2004',
                                r'terms and conditions for use, reproduction, and distribution')},
}

_GF = 'https://raw.githubusercontent.com/google/fonts/main/ofl/'
_PT = 'https://raw.githubusercontent.com/orioncactus/pretendard/main/'

# ── 등록 서체(공식 배포처) — 확인 2026-12-04 · GitHub contents API 목록으로 경로·크기 대조 ──
# files: CSS font-weight 값 → 원본 파일 주소. 가변 서체는 '200 900' 같은 범위 하나.
# 예약 이름(OFL Reserved Font Name)이 있는 서체는 잘라 낸(=고친) 판에 그 이름을 쓸 수 없다(OFL 3조).
#   → 등록 이름(키) 자체를 새 이름으로 두고, 'origin' 에 원 서체 이름 · 'rename' 에 서체 안 name 표에 넣을 이름.
#      aliases 는 원 서체 이름(원본 파일·옛 판의 선언 이름을 같은 서체로 알아보는 데만 씀).
REGISTRY = {
    'Casa Sans': {
        'license': 'OFL-1.1', 'source': 'https://github.com/orioncactus/pretendard', 'dir': 'pretendard',
        'origin': 'Pretendard', 'copyright': 'Kil Hyung-jin 외(Adobe Source · Inter · M PLUS 1 포함)',
        'rfn': ('Pretendard', 'Source', 'Inter', 'M PLUS 1'),
        'rename': {'family': 'Casa Sans', 'ps': 'CasaSans'},
        'aliases': ('Pretendard', 'Pretendard Variable'),
        'files': {'45 930': _PT + 'packages/pretendard/dist/public/variable/PretendardVariable.ttf'},
        'license_file': _PT + 'LICENSE', 'scripts': ('hangul', 'latin'),
        'fallback': "'Noto Sans KR','Apple SD Gothic Neo','Malgun Gothic',sans-serif"},
    'Gowun Batang': {
        'license': 'OFL-1.1', 'source': 'https://github.com/google/fonts/tree/main/ofl/gowunbatang', 'dir': 'gowunbatang',
        'copyright': 'The Gowun Batang Project Authors',
        'files': {'400': _GF + 'gowunbatang/GowunBatang-Regular.ttf', '700': _GF + 'gowunbatang/GowunBatang-Bold.ttf'},
        'license_file': _GF + 'gowunbatang/OFL.txt', 'scripts': ('hangul', 'latin'),
        'fallback': "'Nanum Myeongjo','AppleMyungjo','Noto Serif KR',serif"},
    'Casa Pen': {
        'license': 'OFL-1.1', 'source': 'https://github.com/google/fonts/tree/main/ofl/nanumpenscript', 'dir': 'nanumpenscript',
        'origin': 'Nanum Pen Script', 'copyright': 'NHN Corporation',
        'rfn': ('Nanum', 'Naver Nanum', 'NanumPen', 'Naver NanumPen'),
        'rename': {'family': 'Casa Pen', 'ps': 'CasaPen'},
        'files': {'400': _GF + 'nanumpenscript/NanumPenScript-Regular.ttf'},
        'license_file': _GF + 'nanumpenscript/OFL.txt', 'scripts': ('hangul', 'latin'),
        # 원본 서체 안 이름은 'Nanum Pen' — Google Fonts METADATA.pb full_name 「Nanum Pen」(확인 2026-12-04)
        'aliases': ('Nanum Pen Script', 'Nanum Pen'),
        'fallback': "'Gaegu',cursive"},
    'Noto Serif TC': {
        'license': 'OFL-1.1', 'source': 'https://github.com/google/fonts/tree/main/ofl/notoseriftc', 'dir': 'notoseriftc',
        'copyright': 'Google Inc.',
        'files': {'200 900': _GF + 'notoseriftc/NotoSerifTC%5Bwght%5D.ttf'},
        'license_file': _GF + 'notoseriftc/OFL.txt', 'scripts': ('hant', 'latin'),
        'fallback': "'Noto Serif CJK TC','PMingLiU','Noto Serif KR',serif"},
    'Noto Serif KR': {
        'license': 'OFL-1.1', 'source': 'https://github.com/google/fonts/tree/main/ofl/notoserifkr', 'dir': 'notoserifkr',
        'files': {'200 900': _GF + 'notoserifkr/NotoSerifKR%5Bwght%5D.ttf'},
        'license_file': _GF + 'notoserifkr/OFL.txt', 'scripts': ('hangul', 'hant', 'latin'),
        'fallback': "'Nanum Myeongjo','AppleMyungjo',serif"},
    'LXGW WenKai TC': {
        'license': 'OFL-1.1', 'source': 'https://github.com/google/fonts/tree/main/ofl/lxgwwenkaitc', 'dir': 'lxgwwenkaitc',
        'copyright': 'The LXGW WenKai Project Authors',
        'files': {'400': _GF + 'lxgwwenkaitc/LXGWWenKaiTC-Regular.ttf'},
        'license_file': _GF + 'lxgwwenkaitc/OFL.txt', 'scripts': ('hant', 'latin'),
        'fallback': "'Kaiti TC','DFKai-SB','Noto Serif KR',serif"},
    'Bodoni Moda': {
        'license': 'OFL-1.1', 'source': 'https://github.com/google/fonts/tree/main/ofl/bodonimoda', 'dir': 'bodonimoda',
        'copyright': 'The Bodoni Moda Project Authors',
        'files': {'400 900': _GF + 'bodonimoda/BodoniModa%5Bopsz%2Cwght%5D.ttf'},
        'license_file': _GF + 'bodonimoda/OFL.txt', 'scripts': ('latin',),
        'fallback': "'Didot','Bodoni 72','Noto Serif KR',serif"},
}

ROLES = ('제목', '본문', '손글씨', '숫자')
SCRIPTS = ('hangul', 'hant', 'latin')
SCRIPT_KO = {'hangul': '한글', 'hant': '한자 번체', 'latin': '라틴', 'common': '공통 부호'}

# 타이베이 팩(packs/taipei-2026-12 · pack.json fonts + base.css --f-* 변수)의 4역할 × 문자 체계.
# 값 = (서체 이름, [CSS 굵기 …]) — 굵기는 그 서체에서 실을 면.
TAIPEI_ROLES = {
    '제목': {'hangul': ('Gowun Batang', ['400', '700']), 'hant': ('Noto Serif TC', ['200 900']),
             'latin': ('Bodoni Moda', ['400 900'])},
    '본문': {'hangul': ('Casa Sans', ['400', '700']), 'hant': ('Noto Serif TC', ['200 900']),
             'latin': ('Casa Sans', ['400', '700'])},
    '손글씨': {'hangul': ('Casa Pen', ['400']), 'hant': ('LXGW WenKai TC', ['400']),
               'latin': ('Casa Pen', ['400'])},
    '숫자': {'latin': ('Casa Sans', ['400', '700'])},
}

_today = lambda: datetime.date.today().isoformat()


class FontError(Exception):
    """서체 조달 오류(허용 목록 밖 · 라이선스 미확인 등)."""


# ── 글자 ──────────────────────────────────────────────────────────────────

def script_of(ch):
    """글자 하나의 문자 체계: hangul · hant · latin · common."""
    o = ord(ch)
    if 0xAC00 <= o <= 0xD7A3 or 0x1100 <= o <= 0x11FF or 0x3130 <= o <= 0x318F \
            or 0xA960 <= o <= 0xA97F or 0xD7B0 <= o <= 0xD7FF:
        return 'hangul'
    if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF or 0x20000 <= o <= 0x3134F:
        return 'hant'
    if 0x30 <= o <= 0x39 or 0x41 <= o <= 0x5A or 0x61 <= o <= 0x7A or 0xC0 <= o <= 0x24F or 0x1E00 <= o <= 0x1EFF:
        return 'latin'
    return 'common'


def _visible(chars):
    """공백·제어 글자를 뺀 집합(서체가 없어도 안 보이는 것)."""
    return {c for c in chars if not c.isspace() and unicodedata.category(c)[0] != 'C'}


_RE_COMMENT = re.compile(r'<!--.*?-->', re.S)
_RE_STYLE = re.compile(r'<style\b[^>]*>(.*?)</style\s*>', re.S | re.I)
_RE_SCRIPT = re.compile(r'<script\b[^>]*>.*?</script\s*>', re.S | re.I)
_RE_TAG = re.compile(r'<[^>]*>')
_RE_CONTENT = re.compile(r'content\s*:\s*(["\'])(.*?)(?<!\\)\1', re.S)
_RE_CSS_ESC = re.compile(r'\\([0-9a-fA-F]{1,6})\s?')
_RE_INPUT_TAG = re.compile(r'<(?:input|textarea|option)\b[^>]*>', re.I)
_RE_ATTR_TEXT = re.compile(r'\b(?:placeholder|value)\s*=\s*(["\'])(.*?)\1', re.S | re.I)


_RE_SCRIPT_OPEN = re.compile(r'<script\b([^>]*)>(.*?)</script\s*>', re.S | re.I)
_RE_SCRIPT_DATA = re.compile(r'\btype\s*=\s*["\']?(?:application/(?:ld\+)?json|text/template|importmap)', re.I)
_RE_CASE_UP = re.compile(r'text-transform\s*:\s*[^;}"\']*\b(?:uppercase|capitalize)\b|font-variant(?:-caps)?\s*:\s*[^;}"\']*\b(?:all-)?(?:small|petite)-caps\b|\bunicase\b|titling-caps', re.I)
_RE_CASE_LOW = re.compile(r'text-transform\s*:\s*[^;}"\']*\blowercase\b|font-variant(?:-caps)?\s*:\s*[^;}"\']*\b(?:small|petite)-caps\b', re.I)
_RE_CASE_ODD = re.compile(r'text-transform\s*:\s*[^;}"\']*\b(?:full-width|full-size-kana)\b', re.I)
_RE_COUNTER = re.compile(r'\bcounters?\s*\(|list-style(?:-type)?\s*:\s*[^;}"\']*\b(?:decimal|decimal-leading-zero)\b', re.I)
_RE_OL = re.compile(r'<ol\b([^>]*)>', re.I)
_RE_ALPHA = re.compile(r'(?:lower|upper)-(?:alpha|latin)\b', re.I)
_RE_ROMAN = re.compile(r'(?:lower|upper)-roman\b', re.I)
_RE_CSS_RULE = re.compile(r'([^{}]+)\{([^{}]*)\}')
_RE_WALK = re.compile(r'<(/?)([a-zA-Z][\w:-]*)((?:"[^"]*"|\'[^\']*\'|[^>"\'])*)>|([^<]+)')
_RE_CLASS_ATTR = re.compile(r'\bclass\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.I)
_RE_ID_ATTR = re.compile(r'\bid\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))', re.I)
_RE_STYLE_ATTR = re.compile(r'\bstyle\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.I)
_VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


def _attr(rx, attrs):
    m = rx.search(attrs)
    return next((g for g in m.groups() if g is not None), '') if m else ''


def _case_targets(css):
    """대·소문자를 바꾸는 CSS 규칙 → {'up'|'low': (태그, 클래스, id, 전체 여부)}.

    선택자마다 마지막 덩어리의 태그·클래스·id 만 본다(후손 조건은 무시 → 넓게 잡음 · 빠뜨리지 않는 쪽).
    태그·클래스·id 가 하나도 없는 선택자(*, [속성], :root …)는 문서 전체로 본다.
    """
    out = {}
    for m in _RE_CSS_RULE.finditer(css):
        body = m.group(2)
        for kind, rx in (('up', _RE_CASE_UP), ('low', _RE_CASE_LOW)):
            if not rx.search(body):
                continue
            tags, classes, ids, whole = out.setdefault(kind, (set(), set(), set(), [False]))
            for sel in m.group(1).split(','):
                last = re.split(r'[\s>+~]+', re.sub(r'::?[\w-]+(?:\([^)]*\))?', '', sel.strip().split('@')[-1]))[-1]
                c, i = re.findall(r'\.([\w-]+)', last), re.findall(r'#([\w-]+)', last)
                t = re.match(r'[a-zA-Z][\w-]*', last)
                classes.update(c); ids.update(i)
                if t:
                    tags.add(t.group(0).lower())
                if not (c or i or t):
                    whole[0] = True
    return out


def _case_texts(body, targets):
    """대·소문자 규칙이 걸린 요소 안의 글 → {'up': str, 'low': str}(요소 나무를 정규식으로 걷는다)."""
    got = {'up': [], 'low': []}
    stack = []  # (태그, up 활성, low 활성)
    for m in _RE_WALK.finditer(body):
        close, tag, attrs, text = m.groups()
        if text is not None:
            if stack and (stack[-1][1] or stack[-1][2]):
                t = htmllib.unescape(text)
                if stack[-1][1]:
                    got['up'].append(t)
                if stack[-1][2]:
                    got['low'].append(t)
            continue
        tag = tag.lower()
        if close:
            for k in range(len(stack) - 1, -1, -1):
                if stack[k][0] == tag:
                    del stack[k:]
                    break
            continue
        if tag in _VOID or attrs.rstrip().endswith('/'):
            continue
        cls = set(_attr(_RE_CLASS_ATTR, attrs).split())
        eid = _attr(_RE_ID_ATTR, attrs)
        inline = _attr(_RE_STYLE_ATTR, attrs)
        act = []
        for kind, rx in (('up', _RE_CASE_UP), ('low', _RE_CASE_LOW)):
            tg = targets.get(kind)
            parent = stack[-1][1 if kind == 'up' else 2] if stack else False
            mine = bool(tg) and (tg[3][0] or tag in tg[0] or bool(cls & tg[1]) or eid in tg[2])
            act.append(parent or mine or bool(inline and rx.search(inline)))
        stack.append((tag, act[0], act[1]))
    return {k: ''.join(v) for k, v in got.items()}
_RE_QUOTES = re.compile(r'content\s*:[^;}]*\b(?:open|close)-quote\b', re.I)
_RE_ATTR_CONTENT = re.compile(r'content\s*:[^;}]*\battr\s*\(', re.I)


def used_chars_report(html):
    """used_chars + 브라우저가 만들어 넣는 글자 · 못 잡는 글에 대한 경고.

    브라우저가 만드는 글자(소스엔 없음)를 더한다:
      text-transform uppercase·capitalize·lowercase · small-caps → 쓰인 라틴 등 글자의 대·소문자 짝
      <ol> · counter() · list-style decimal → 숫자 0-9 와 '.' · alpha/latin → a-z A-Z · roman → ivxlcdm
      content: open-quote/close-quote → “”‘’
    못 잡는 글(script 로 넣는 글 · content: attr())은 지어 넣지 않고 경고(「확인 필요」)로 돌려준다.
    반환 (글자 집합, [경고 …])
    """
    if not isinstance(html, str):
        raise FontError('html 은 문자열이어야 함(받은 값: %s)' % type(html).__name__)
    warnings = []
    nocomment = _RE_COMMENT.sub(' ', html)
    styles = _RE_STYLE.findall(nocomment)
    for m in _RE_SCRIPT_OPEN.finditer(nocomment):
        if not _RE_SCRIPT_DATA.search(m.group(1)) and (m.group(2).strip() or re.search(r'\bsrc\s*=', m.group(1), re.I)):
            warnings.append('script 가 있음 — 실행 중에 넣는 글은 하위 집합에 못 담을 수 있음(%s)' % NEEDS_CHECK)
            break
    body = _RE_STYLE.sub(' ', _RE_SCRIPT.sub(' ', nocomment))
    attrs = [htmllib.unescape(m.group(2)) for t in _RE_INPUT_TAG.findall(body) for m in _RE_ATTR_TEXT.finditer(t)]
    text = htmllib.unescape(_RE_TAG.sub(' ', body))
    out = set(text)
    for a in attrs:
        out.update(a)
    for css in styles:
        for m in _RE_CONTENT.finditer(_RE_FACE.sub(' ', css)):
            s = _RE_CSS_ESC.sub(lambda e: chr(int(e.group(1), 16)), m.group(2))
            out.update(s.replace('\\', ''))
    # CSS 는 <style> 안과 style="" 속성 모두에서 찾는다(서체 base64 덩어리는 빼고)
    style_css = _RE_FACE.sub(' ', '\n'.join(styles))
    inline_css = ' '.join(htmllib.unescape(m.group(1) or m.group(2) or '') for m in _RE_STYLE_ATTR.finditer(body)) \
        if 'style' in body else ''
    css_all = style_css + '\n' + inline_css
    if _RE_CASE_UP.search(css_all) or _RE_CASE_LOW.search(css_all):
        # 대·소문자 규칙이 걸린 요소의 글만 바꿔 더한다(문서 전체를 바꾸면 쓰지 않는 글자까지 「누락」이 됨)
        tx = _case_texts(body, _case_targets(style_css))
        pseudo = ''.join(m.group(2) for m in _RE_CONTENT.finditer(style_css))  # ::before 글도 물려받으니 넓게
        out.update(tx['up'].upper() + pseudo.upper())
        out.update(tx['low'].lower() + pseudo.lower())
    if _RE_CASE_ODD.search(css_all):
        warnings.append('text-transform full-width·full-size-kana — 바뀐 글자 미반영(%s)' % NEEDS_CHECK)
    ols = [m.group(1) for m in _RE_OL.finditer(body)]
    if ols or _RE_COUNTER.search(css_all):
        out.update('0123456789.')
    if _RE_ALPHA.search(css_all) or any(re.search(r'\btype\s*=\s*["\']?[aA]\b', a) for a in ols):
        out.update('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.')
    if _RE_ROMAN.search(css_all) or any(re.search(r'\btype\s*=\s*["\']?[iI]\b', a) for a in ols):
        out.update('ivxlcdmIVXLCDM.')
    if _RE_QUOTES.search(css_all):
        out.update('“”‘’')
    if _RE_ATTR_CONTENT.search(css_all):
        warnings.append('CSS content: attr() — 속성 값에서 오는 글자 미반영(%s)' % NEEDS_CHECK)
    out.discard('\x00')
    return out, warnings


def used_chars(html):
    """렌더된 HTML에서 화면에 찍히는 글자 집합(본문 글 · SVG text · CSS content · placeholder/value
    · 브라우저가 만드는 대·소문자 짝과 목록 번호). script 로 넣는 글은 못 잡는다 — 경고는 used_chars_report."""
    return used_chars_report(html)[0]


# ── 원본 · 라이선스 ───────────────────────────────────────────────────────

def _slug_dir(family):
    reg = REGISTRY.get(family)
    return os.path.join(FONTS_SRC, reg['dir'] if reg else re.sub(r'[^a-z0-9]+', '', family.lower()))


def _pick_weight(available, weight):
    """굵기 고르기: 같은 값 → 범위('200 900')가 그 굵기를 품는 것 → 가장 가까운 것."""
    if weight in available:
        return weight
    if not available:
        return None
    def rng(w):
        a = [int(x) for x in re.findall(r'\d+', w)] or [400]
        return min(a), max(a)
    lo, hi = rng(weight)
    for w in available:
        a, b = rng(w)
        if a <= lo and hi <= b or lo <= a <= hi:
            return w
    return min(available, key=lambda w: abs(sum(rng(w)) / 2 - (lo + hi) / 2))


def job_opts(family, weight, original=True):
    """자르기 선택지 — 원본이 가변 서체(굵기 범위 파일)이고 요청이 굵기 하나면 그 굵기로 고정 · 예약 이름 서체면 새 이름.
    반환 dict 또는 None(선택지 없음)."""
    reg = REGISTRY.get(family)
    if not reg:
        return None
    out = {}
    if original:
        key = _pick_weight(list(reg['files']), weight)
        if key and ' ' in key.strip() and re.fullmatch(r'\d+', str(weight).strip() or ''):
            out['pin'] = int(weight)
    if reg.get('rename'):
        out['rename'] = dict(reg['rename'])
    return out or None


def original_path(family, weight):
    """fonts_src/ 안 원본 파일 경로(없으면 None). 굵기는 _pick_weight 로 맞춘다."""
    reg = REGISTRY.get(family)
    w = _pick_weight(list(reg['files']), weight) if reg else None
    if not w:
        return None
    name = urllib.request.url2pathname(reg['files'][w].rsplit('/', 1)[1])
    p = os.path.join(_slug_dir(family), name)
    return p if os.path.isfile(p) else None


def _fetched_meta(family):
    p = os.path.join(_slug_dir(family), '_fetched.json')
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def license_from_text(text, kind='name'):
    """라이선스 문구 → 허용 라이선스 id(목록 밖이면 None).

    kind 'name' = 서체 안 name 표 13번(첫 문장 맞춤) · 'file' = 배포처 원문(정해진 문장·절 제목 모두).
    """
    t = text or ''
    if kind == 'file':  # 쉼표 뒤 줄바꿈은 같은 문장(Noto 의 OFL.txt 는 「License,⏎Version 1.1.」로 줄이 나뉨)
        t = re.sub(r',[ \t\r\f\v]*\n\s*', ', ', t)
    t = re.sub(r'[ \t\r\f\v]+', ' ', t.lower()).strip()
    for lid, spec in LICENSES.items():
        if kind == 'file':
            if all(re.search(p, t, re.M) for p in spec['file_all']):
                return lid
        elif re.search(spec['name_re'], t, re.M):
            return lid
    return None


def _norm_name(name):
    return re.sub(r'[^0-9a-z]+', '', (name or '').lower())


def registry_family(name):
    """서체 이름(선언·실제 · 별칭 포함) → 등록부 이름(없으면 None)."""
    n = _norm_name(name)
    if not n:
        return None
    for fam, reg in REGISTRY.items():
        if n == _norm_name(fam) or n in {_norm_name(a) for a in reg.get('aliases', ())}:
            return fam
    return None


def resolve_actual(declared, info):
    """선언 이름과 실린 서체의 실제 가족 이름(name 16 → 1)을 통째로 견준다(첫 낱말만 보지 않음).

    반환 (actual_family, mismatch, registered)
      actual_family  서체 안 가족 이름(못 읽으면 '')
      mismatch       선언 이름과 다르면 True(등록부 별칭은 같은 것으로 봄)
      registered     라이선스·배포처를 찾을 등록부 이름 — 실제 서체 기준(등록부 밖이면 None)
    """
    actual = (info.get('family16') or info.get('family1') or '').strip()
    reg_declared = registry_family(declared)
    if not actual:
        return '', False, reg_declared
    reg_actual = registry_family(actual)
    if reg_declared and reg_actual == reg_declared:
        return actual, False, reg_declared
    if _norm_name(actual) == _norm_name(declared):
        return actual, False, reg_actual
    return actual, True, reg_actual


def _license_dirs(family):
    """라이선스 원문을 찾을 폴더 — ① 원본 폴더(FONTS_SRC/<서체>) ② 팩에 함께 실린 원문(packs/*/licenses/<서체>).

    원본 폴더가 배포 이미지에 없어도 팩 안 원문으로 「배포처 원문 확인」이 된다(12/5 검수 1번)."""
    reg = REGISTRY.get(family)
    out = [_slug_dir(family)]
    if reg:
        try:
            packs = sorted(os.listdir(PACK_LICENSES)) if PACK_LICENSES else []
        except OSError:
            packs = []
        out += [os.path.join(PACK_LICENSES, pk, 'licenses', reg['dir']) for pk in packs]
    return out


def check_license(family, font=None):
    """서체 하나의 라이선스 확인. 지어내지 않는다 — 읽은 곳(method)을 함께 돌려준다.

    순서: ① fonts_src/<서체>/OFL.txt·LICENSE(배포처 원문) ② 서체 안 name 표 13번(자기 표기).
    family 는 실제로 실린 서체의 등록부 이름이어야 한다(선언 이름이 다르면 resolve_actual 로 먼저 바꿈).
    반환 {id, name, url, source, confirmed, method, as_of, allowed, note}
      confirmed  배포처 원문으로 확인했을 때만 True
      allowed    등록부 안 서체이고(목록 밖이면 거절) 원문 또는 자기 표기가 등록부 라이선스와 같을 때 True
                 — 자기 표기로만 허용된 면은 confirmed=False · note 에 「확인 필요」(콜로폰에도 표시)
    """
    reg = REGISTRY.get(family)
    out = {'id': None, 'name': NEEDS_CHECK, 'url': None, 'source': reg['source'] if reg else None,
           'confirmed': False, 'method': None, 'as_of': _today(), 'allowed': False, 'note': ''}
    if not reg:
        out['note'] = '등록부(상업 무료 확인된 목록) 밖 서체 — 거절'
        return out
    for d, fn in ((d, fn) for d in _license_dirs(family) for fn in ('OFL.txt', 'LICENSE', 'LICENSE.txt')):
        if out['confirmed']:
            break
        p = os.path.join(d, fn)
        if os.path.isfile(p):
            with open(p, encoding='utf-8', errors='replace') as f:
                lid = license_from_text(f.read(), kind='file')
            if lid:
                meta = _fetched_meta(family)
                out.update(id=lid, name=LICENSES[lid]['name'], url=LICENSES[lid]['url'], confirmed=True,
                           method='조회 · 배포처 원문(%s%s)' % (fn, '' if d == _slug_dir(family) else ' · 팩에 함께 실린 사본'),
                           as_of=meta.get('as_of') or datetime.date.fromtimestamp(os.path.getmtime(p)).isoformat())
                if d != _slug_dir(family) and font is not None and 'name' in font:
                    # 팩 사본은 원본 파일과 짝이 아니다 — 실린 서체 자기 표기가 다른 라이선스를 말하면 믿지 않는다
                    n13 = font['name'].getDebugName(13) or ''
                    if n13.strip() and license_from_text(n13) != lid:
                        out.update(id=None, name=NEEDS_CHECK, url=None, confirmed=False, method=None,
                                   note='서체 자기 표기(name 13)가 팩 라이선스 사본과 다름 — 거절')
                        return out
    if not out['confirmed'] and font is not None:
        nm = font['name'] if 'name' in font else None
        lid = license_from_text(nm.getDebugName(13) or '') if nm else None
        if lid:
            out.update(id=lid, name=LICENSES[lid]['name'], url=LICENSES[lid]['url'], confirmed=False,
                       method='서체 자기 표기 · 배포처 원문 미확인', as_of=_today(),
                       note='배포처 원문(OFL.txt) 미확인 — fetch_sources 로 받은 뒤 다시 확인 · %s' % NEEDS_CHECK)
    if out['id'] and out['id'] != reg['license']:
        out['note'] = '등록부(%s)와 읽은 문구(%s)가 다름 — %s' % (reg['license'], out['id'], NEEDS_CHECK)
        out['confirmed'] = False
        out['allowed'] = False
        return out
    out['allowed'] = bool(out['id'] in LICENSES)
    if not out['allowed'] and not out['note']:
        out['note'] = '허용 라이선스(OFL·Apache)로 확인되지 않음 — 거절'
    return out


def fetch_sources(families=None, timeout=TIMEOUT):
    """공식 배포처에서 원본 서체 + 라이선스 원문을 fonts_src/<서체>/ 로 받는다(이미 있으면 건너뜀).

    네트워크가 없으면 오류를 모아 돌려준다(예외 없음). 반환 {family: {files, license, as_of, errors}}
    """
    out = {}
    for fam in families or REGISTRY:
        reg = REGISTRY.get(fam)
        if not reg:
            out[fam] = {'errors': ['등록부 밖 서체 — 거절']}
            continue
        d = _slug_dir(fam)
        os.makedirs(d, exist_ok=True)
        rec = {'files': {}, 'errors': [], 'as_of': _today()}
        urls = list(reg['files'].values()) + [reg['license_file']]
        for url in urls:
            name = urllib.request.url2pathname(url.rsplit('/', 1)[1])
            p = os.path.join(d, name)
            if os.path.isfile(p) and os.path.getsize(p) > 0:
                rec['files'][name] = {'url': url, 'cached': True}
                continue
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'casablanca-renderer/fonts'})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    data = r.read()
                with open(p + '.part', 'wb') as f:
                    f.write(data)
                os.replace(p + '.part', p)
                rec['files'][name] = {'url': url, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
            except Exception as e:  # 오프라인 · 시간 초과 · 404
                rec['errors'].append('%s 받기 실패(%s) — %s' % (name, type(e).__name__, NEEDS_CHECK))
        prev = _fetched_meta(fam)
        prev.setdefault('files', {}).update(rec['files'])
        prev.update(source=reg['source'], license_file=reg['license_file'], as_of=rec['as_of'])
        with open(os.path.join(d, '_fetched.json'), 'w', encoding='utf-8') as f:
            json.dump(prev, f, ensure_ascii=False, indent=1)
        out[fam] = rec
    return out


# ── 자르기(캐시) ──────────────────────────────────────────────────────────

def _options():
    o = ft_subset.Options()
    o.flavor = 'woff2'
    o.layout_features = list(o.layout_features) + ['vert', 'vrt2', 'palt', 'halt', 'vpal']
    o.name_IDs = ['*']                 # 라이선스 문구(13·14)를 남긴다
    o.hinting = True                   # False 면 글리프마다 풀었다 다시 묶느라 느림(이 팩 서체엔 힌팅 없음)
    o.desubroutinize = True
    o.notdef_outline = True
    o.ignore_missing_unicodes = True
    return o


class _BrotliQ:
    """fontTools woff2 가 쓰는 brotli 를 품질만 바꿔 감쌈(11은 9보다 약 20배 느리고 약 4% 작다)."""
    def __init__(self, mod, q):
        self.m, self.q = mod, q
        self.MODE_FONT, self.MODE_TEXT, self.decompress = mod.MODE_FONT, mod.MODE_TEXT, mod.decompress

    def compress(self, data, mode=0, **_):
        return self.m.compress(data, mode=mode, quality=self.q)


def _as_sfnt(src, cache_dir):
    """woff·woff2 원천 → TTF/OTF 바이트(한 번만 풀어 캐시) · 파일 경로·sfnt 바이트는 그대로."""
    if isinstance(src, str) or src[:4] not in (b'wOF2', b'wOFF'):
        return src
    p = os.path.join(cache_dir, 'src2_%s.sfnt' % hashlib.sha1(src).hexdigest()[:24])      # src2: 푼 시각을 박지 않는 판
    try:
        with open(p, 'rb') as f:
            return f.read()
    except OSError:
        pass
    font = TTFont(io.BytesIO(src), recalcTimestamp=False)
    font.flavor = None
    buf = io.BytesIO()
    font.save(buf)
    data = buf.getvalue()
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with open(p + '.part', 'wb') as f:
            f.write(data)
        os.replace(p + '.part', p)
    except OSError:
        pass
    return data


_WEIGHT_NAMES = {100: 'Thin', 200: 'ExtraLight', 300: 'Light', 400: 'Regular', 500: 'Medium',
                 600: 'SemiBold', 700: 'Bold', 800: 'ExtraBold', 900: 'Black'}
_RENAME_IDS = (1, 2, 3, 4, 6, 16, 17, 18, 20, 21, 22, 25)


def rfn_rename(font, family, ps):
    """OFL 예약 이름(RFN) 서체를 고친 판(하위 집합 · 굵기 고정)에 새 이름을 붙인다 — OFL 3조.

    name 표의 가족·스타일·전체·PostScript·고유 이름(1·2·3·4·6·16·17·18·21·22·25)을 모든 플랫폼·언어에서 지우고
    영어(Windows 3/1/0x409 · Mac 1/0/0) 한 벌로 새로 쓴다(「나눔손글씨 펜」 같은 현지어 이름도 지워짐).
    저작권(0) · 상표(7) · 제작사·디자이너(8·9·11·12) · 라이선스(13·14)는 그대로 둔다(OFL 2조: 저작권·라이선스 표기 유지).
    fvar 인스턴스 이름(256번 이상)에 예약 이름이 들어 있으면 새 이름으로 바꾼다. CFF 서체면 CFF 이름도 바꾼다.
    """
    nm = font['name']
    old = {nm.getDebugName(i) for i in (1, 16, 4, 6) if nm.getDebugName(i)}
    w = font['OS/2'].usWeightClass if 'OS/2' in font else 400
    variable = 'fvar' in font
    style = 'Regular' if variable else _WEIGHT_NAMES.get(int(round(w / 100.0)) * 100, 'Regular')
    ribbi = style in ('Regular', 'Bold')
    fam1 = family if (ribbi or variable) else '%s %s' % (family, style)
    sub2 = style if ribbi else 'Regular'
    psn = '%s-%s' % (ps, style)
    ver = (nm.getDebugName(5) or '').split(';')[0].strip()
    vals = {1: fam1, 2: sub2, 3: '%s;%s' % (ver or 'Version', psn), 4: '%s %s' % (family, style) if style != 'Regular' else family,
            6: psn}
    if not ribbi and not variable:
        vals.update({16: family, 17: style})
    if variable:
        vals[25] = ps
    nm.names = [r for r in nm.names if r.nameID not in _RENAME_IDS]
    for nid, v in vals.items():
        nm.setName(v, nid, 3, 1, 0x409)
        nm.setName(v, nid, 1, 0, 0)
    for r in nm.names:
        if r.nameID >= 256:
            t = r.toUnicode()
            for o in sorted(old, key=len, reverse=True):
                t = t.replace(o, family)
            r.string = t
    if 'CFF ' in font:
        cff = font['CFF ']
        cff.cff.fontNames = [psn]
        top = cff.cff.topDictIndex[0]
        for k, v in (('FamilyName', family), ('FullName', vals[4])):
            if hasattr(top, k):
                setattr(top, k, v)
    return {'family': family, 'full': vals[4], 'postscript': psn, 'style': style}


def _name_info(font):
    nm = font['name']
    wght = None
    if 'fvar' in font:
        ax = [a for a in font['fvar'].axes if a.axisTag == 'wght']
        if ax:
            wght = '%d %d' % (round(ax[0].minValue), round(ax[0].maxValue))
    if wght is None and 'OS/2' in font:
        wght = str(font['OS/2'].usWeightClass)
    return {'actual': nm.getDebugName(4) or nm.getDebugName(1), 'family1': nm.getDebugName(1) or '',
            'family16': nm.getDebugName(16) or '', 'lic13': nm.getDebugName(13) or '',
            'lic14': nm.getDebugName(14) or '', 'variable': 'fvar' in font, 'wght': wght}


def _pin_weight(font, w):
    """가변 서체의 wght 축을 굵기 하나로 고정(다른 축은 그대로) — 정적 400·700 면을 원본 가변 서체에서 만들 때.
    축이 없거나 범위 밖이면 그대로. 반환: 고정했으면 True."""
    from fontTools.varLib import instancer
    if not w or 'fvar' not in font:
        return False
    ax = [a for a in font['fvar'].axes if a.axisTag == 'wght']
    if not ax or not (ax[0].minValue <= w <= ax[0].maxValue):
        return False
    instancer.instantiateVariableFont(font, {'wght': w}, inplace=True, updateFontNames=False)
    if 'OS/2' in font:
        font['OS/2'].usWeightClass = int(w)
    return True


def _subset_job(job):
    """(원천, 글자, 모드, 캐시 폴더[, 선택지]) → (woff2 bytes, 담긴 글자 str, name 표 정보).

    모드 fast  = glyf 변환 없음 + brotli 9 — 글리프를 풀지 않아 한 면 1초 안팎(크기 약 +20%)
         small = glyf 변환 + brotli 11 — 발행용 최소 크기(글리프마다 파이썬으로 풀어 한 면 수 초)
    선택지 {'pin': 굵기 숫자 — 가변 원천이면 그 굵기로 고정, 'rename': {'family','ps'} — 예약 이름 서체 새 이름}
    name 표 정보는 자르기·고정·이름 바꾸기 **뒤** 서체에서 읽는다(실린 서체 그대로).
    """
    src, chars, mode, cache_dir = job[:4]
    opts = job[4] if len(job) > 4 and job[4] else {}
    src = _as_sfnt(src, cache_dir)
    # recalcTimestamp=False — head.modified 에 자른 시각을 박지 않는다(같은 글자면 언제 · 어디서 잘라도 같은 바이트 ·
    # 캐시가 비었을 때만 판의 서체 바이트가 달라지던 원인)
    font = TTFont(src if isinstance(src, str) else io.BytesIO(src), recalcBBoxes=False,
                  recalcTimestamp=False)  # lazy=False 면 글리프를 전부 풀어 3배 느림
    cmap = font.getBestCmap() or {}
    covered = ''.join(sorted(c for c in chars if ord(c) in cmap))
    s = ft_subset.Subsetter(options=_options())
    s.populate(unicodes=[ord(c) for c in covered] or [0x20])
    s.subset(font)
    if opts.get('pin'):
        _pin_weight(font, opts['pin'])
    if opts.get('rename'):
        rfn_rename(font, opts['rename']['family'], opts['rename']['ps'])
    info = _name_info(font)
    buf = io.BytesIO()
    font.flavor = 'woff2'
    if mode != 'small':
        font.flavorData = _woff2.WOFF2FlavorData(transformedTables=set())
    orig = _woff2.brotli
    _woff2.brotli = _BrotliQ(orig, 11 if mode == 'small' else 9)
    try:
        font.save(buf)
    finally:
        _woff2.brotli = orig
    return buf.getvalue(), covered, info


def _src_id(src):
    if isinstance(src, str):
        st = os.stat(src)
        return 'f:%s|%d|%d' % (os.path.abspath(src), st.st_size, st.st_mtime_ns)
    return 'b:' + hashlib.sha1(src).hexdigest()


def _cache_key(src, chars, mode, _cache_dir=None, opts=None):
    h = hashlib.sha256()
    h.update(('%s|%s|%s|' % (CACHE_VERSION, mode, json.dumps(opts or {}, sort_keys=True))).encode())
    h.update(_src_id(src).encode())
    h.update(''.join(sorted(chars)).encode('utf-8'))
    return h.hexdigest()[:32]


def _cache_get(key):
    p = os.path.join(CACHE_DIR, key)
    try:
        with open(p + '.json', encoding='utf-8') as f:
            meta = json.load(f)
        with open(p + '.woff2', 'rb') as f:
            return f.read(), meta['covered'], meta['info']
    except (OSError, ValueError, KeyError):
        return None


def _cache_put(key, data, covered, info):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        p = os.path.join(CACHE_DIR, key)
        with open(p + '.woff2.part', 'wb') as f:
            f.write(data)
        os.replace(p + '.woff2.part', p + '.woff2')
        with open(p + '.json.part', 'w', encoding='utf-8') as f:
            json.dump({'covered': covered, 'info': info, 'made': _today()}, f, ensure_ascii=False)
        os.replace(p + '.json.part', p + '.json')
    except OSError:
        pass  # 캐시는 있으면 좋은 것 — 못 써도 결과는 같다


def _timed_job(job):
    """자르기 한 건(실패하면 예외 대신 (None, '', {'error'}) — 깨진 면 하나가 한 편 전체를 멈추지 않게)."""
    t = time.perf_counter()
    try:
        out = _subset_job(job)
    except Exception as e:  # 깨진 서체 · 지원 안 하는 형식
        out = (None, '', {'error': '%s: %s' % (type(e).__name__, str(e)[:120])})
    return out + (round(time.perf_counter() - t, 4),)


def _run_jobs(jobs, cache=True, workers=None, mode='fast'):
    """jobs [(원천, 글자[, 선택지])] → [(woff2|None, 담긴 글자, info, 캐시 적중, 초)] (순서 그대로).

    workers: None·1=순차(기본) · n=프로세스 n개(원본 CJK 서체처럼 한 면이 수 초일 때만 이득).
    mode: 'fast'(기본 · 조판 중) · 'small'(발행용 최소 크기) — _subset_job 참고.
    """
    if mode not in MODES:
        raise FontError('모드는 %s 중 하나' % '·'.join(MODES))
    jobs = [(j[0], j[1], mode, CACHE_DIR, j[2] if len(j) > 2 else None) for j in jobs]
    res, miss = [None] * len(jobs), []
    for i, job in enumerate(jobs):
        t = time.perf_counter()
        hit = _cache_get(_cache_key(*job)) if cache else None
        if hit:
            res[i] = hit + (True, round(time.perf_counter() - t, 4))
        else:
            miss.append(i)
    if not miss:
        return res
    if workers is None:  # 잰 값(2026-12-04 · 타이베이 8면): 순차 2.3초 · 프로세스 8개 14초(띄우는 값이 더 큼)
        workers = 1
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            outs = list(ex.map(_timed_job, [jobs[i] for i in miss]))
    else:
        outs = [_timed_job(jobs[i]) for i in miss]
    for i, (data, cov, info, sec) in zip(miss, outs):
        res[i] = (data, cov, info, False, sec)
        if cache and data is not None:
            _cache_put(_cache_key(*jobs[i]), data, cov, info)
    return res


# ── @font-face ────────────────────────────────────────────────────────────

_RE_FACE = re.compile(r'@font-face\s*\{[^{}]*\}', re.S | re.I)
# face_css 가 만드는 꼴(woff2 base64) — 시험·팩 읽기용. 실제 판정은 _face_sources 가 모든 url() 을 본다.
_RE_FACE_SRC = re.compile(r'(url\(\s*["\']?data:font/(?:woff2|woff|ttf|otf|sfnt)[^;,]*?;base64,)([A-Za-z0-9+/=\s]+)(["\']?\s*\))')
_RE_SRC_DECL = re.compile(r'(?<![-\w])src\s*:(?:url\((?:"[^"]*"|\'[^\']*\'|[^)]*)\)|local\((?:"[^"]*"|\'[^\']*\'|[^)]*)\)'
                          r'|[a-z-]+\([^)]*\)|[^;}()])*', re.I)
_RE_URL = re.compile(r'url\(\s*(?:"([^"]*)"|\'([^\']*)\'|([^)]*?))\s*\)', re.I)
_FONT_MAGIC = (b'wOF2', b'wOFF', b'\x00\x01\x00\x00', b'OTTO', b'true')


def _face_desc(block, key):
    m = re.search(r'(?<![-\w])%s\s*:\s*([^;}]+)' % re.escape(key), block)
    return m.group(1).strip().strip('\'"') if m else None


def _face_sources(block):
    """@font-face 한 블록의 src → (서체 bytes | None, url 수, 문제 목록).

    data: 는 MIME 과 무관하게(font/woff2 · application/font-woff2 · application/x-font-woff …) base64 를 풀어
    서체 머리 바이트로 판정한다. 외부 url() 은 standalone 위반 · 라이선스 미확인이라 원천으로 쓰지 않는다.
    """
    decl = _RE_SRC_DECL.search(block)
    urls = [next(g for g in m.groups() if g is not None) for m in _RE_URL.finditer(decl.group(0))] if decl else []
    data, probs = None, []
    for u in urls:
        u = u.strip()
        m = re.match(r'data:([^,]*),(.*)$', u, re.S | re.I)
        if not m:
            probs.append('외부 서체 주소(%s) — standalone 아님 · 라이선스 미확인' % u[:60])
            continue
        params = [x.strip().lower() for x in m.group(1).split(';')]
        if 'base64' not in params:
            probs.append('base64 아닌 data: 서체(%s) — 읽지 않음' % (params[0] or '형식 없음'))
            continue
        try:
            raw = base64.b64decode(re.sub(r'\s+', '', m.group(2)), validate=True)
        except (ValueError, TypeError):
            probs.append('data: 서체 base64 깨짐')
            continue
        if raw[:4] not in _FONT_MAGIC:
            probs.append('data: 안 내용이 서체 형식이 아님(%s)' % (params[0] or '형식 없음'))
            continue
        if data is None:
            data = raw
    return data, len(urls), probs


def face_css(family, weight, woff2, style='normal', extra=''):
    b64 = base64.b64encode(woff2).decode('ascii')
    return ("@font-face{font-family:'%s';src:url(data:font/woff2;base64,%s) format('woff2');"
            "font-weight:%s;font-style:%s;font-display:swap%s}" % (family, b64, weight, style, extra))


def _license_for(family, info):
    """자르기 결과의 name 표 문구로 라이선스 확인(원문 파일이 있으면 그쪽 우선).
    family 는 실린 서체의 등록부 이름(resolve_actual 의 registered)."""
    class _N:  # check_license 가 쓰는 getDebugName 만 흉내
        def __init__(s, i): s.i = i
        def getDebugName(s, k): return {13: s.i.get('lic13'), 14: s.i.get('lic14')}.get(k)
    return check_license(family, {'name': _N(info)})


def _wrange(w):
    a = [int(x) for x in re.findall(r'\d+', str(w or ''))] or [400]
    return min(a), max(a)


def _judge_face(fam, w, info):
    """한 면의 실제 이름 · 라이선스 · 굵기 판정(build_font_faces · subset_html_report 공통).

    선언 이름이 실제와 다르면 라이선스·배포처는 **실제 서체** 기준으로 찾는다. 실제 서체가 등록부 밖이면 거절.
    반환 ({actual_name, name_mismatch, registered, license, real_weight}, [문제 …])
    """
    actual, mismatch, reg = resolve_actual(fam, info)
    probs = []
    if reg is None:
        lic = check_license(actual or fam)          # 등록부 밖 → allowed False
        lic['note'] = ("실린 서체 '%s' 는 등록부(상업 무료 확인된 목록) 밖 — 거절" % (actual or fam))
    else:
        lic = _license_for(reg, info)
    if mismatch:
        probs.append("%s %s: 실린 서체의 실제 이름은 '%s' — 선언 이름과 다름(콜로폰·라이선스·배포처는 실제 서체 기준%s)"
                     % (fam, w, actual, '' if reg else ' · 등록부 밖이라 거절'))
    real_w = info.get('wght') or w
    (lo, hi), (rlo, rhi) = _wrange(w), _wrange(real_w)
    if not (rlo <= lo and hi <= rhi):
        probs.append('%s: 요청 굵기 %s 면이 없어 실제 굵기 %s 면으로 실음(%s)' % (fam, w, real_w, NEEDS_CHECK))
    return {'actual_name': actual, 'name_mismatch': mismatch, 'registered': reg, 'license': lic,
            'real_weight': real_w}, probs


def _colophon(faces):
    """콜로폰 행 — 실제 서체(등록부 이름) 기준 · 가족마다 한 줄(선언 이름이 다르면 모두 적음)."""
    groups = {}
    for f in faces:
        if f.get('removed'):
            continue
        groups.setdefault(f.get('registered') or f['family'], []).append(f)
    rows = []
    for name, fs in groups.items():
        lic = fs[0]['license']
        alias = sorted({f['family'] for f in fs if f['name_mismatch']})
        reg = REGISTRY.get(name, {})
        rows.append({'서체': name if not alias else '%s(문서 선언 이름: %s)' % (name, ' · '.join(alias)),
                     '원 서체': ('%s(OFL 예약 이름이라 고친 판에 새 이름)' % reg['origin']) if reg.get('origin') else name,
                     '저작권': reg.get('copyright') or NEEDS_CHECK,
                     '라이선스': lic['name'] if lic['confirmed'] else '%s(%s)' % (lic['name'], NEEDS_CHECK),
                     '배포처': REGISTRY[name]['source'] if name in REGISTRY else NEEDS_CHECK,
                     '임베드': '쓰인 글자 하위 집합 · woff2 base64', '확인 날짜': lic['as_of'],
                     '확인 방법': lic['method'] if lic['confirmed'] else '%s · %s' % (lic['method'], NEEDS_CHECK),
                     '라이선스 확인': '배포처 원문' if lic['confirmed'] else NEEDS_CHECK})
    return rows


def _license_problems(faces):
    out, seen = [], set()
    for f in faces:
        name = f.get('registered') or f['family']
        if f.get('removed') or f['license']['confirmed'] or name in seen:
            continue
        seen.add(name)
        out.append('%s: 라이선스 %s' % (name, f['license']['note'] or NEEDS_CHECK))
    return out


def _pack_faces(pack_dir):
    """팩 fonts.css 의 면 → {(family, weight): 서체 bytes}(data: MIME 과 무관)."""
    p = os.path.join(pack_dir, 'fonts.css')
    out = {}
    if not os.path.isfile(p):
        return out
    with open(p, encoding='utf-8') as f:
        css = f.read()
    for blk in _RE_FACE.findall(css):
        fam, w = _face_desc(blk, 'font-family'), _face_desc(blk, 'font-weight') or '400'
        data = _face_sources(blk)[0]
        if fam and data:
            out[(fam, w)] = data
    return out


def _coverage(text_by_role, roles, covered):
    """역할 × 문자 체계마다 쓰인 글자가 그 역할 서체에 있는지. covered: {family: set}."""
    by_role, total = {}, set()
    for role, m in roles.items():
        chars = _visible(text_by_role.get(role, text_by_role.get('*', set())))
        for sc in SCRIPTS:
            need = {c for c in chars if script_of(c) == sc}
            if not need:
                continue
            if sc not in m:
                if role not in text_by_role:   # 공통 글('*')은 그 역할이 맡은 문자 체계만 본다
                    continue
                miss, fam = need, None         # 역할별 글인데 그 문자 체계 서체가 없음
            else:
                fam = m[sc][0]
                miss = need - covered.get(fam, set())
            by_role.setdefault(role, {})[sc] = {'family': fam, 'need': len(need), 'missing': ''.join(sorted(miss))}
            total |= miss
    return by_role, total


def mapping_table(roles):
    """역할 4 × 문자 체계 표(행 목록). 빈 칸은 '—'."""
    rows = []
    for role in ROLES:
        m = roles.get(role, {})
        row = {'역할': role}
        for sc in SCRIPTS:
            row[SCRIPT_KO[sc]] = ('%s %s' % (m[sc][0], '/'.join(m[sc][1]))) if sc in m else '—'
        rows.append(row)
    return rows


def _validate_roles(roles):
    """역할 표 꼴 검사 — 틀리면 FontError(날 예외 대신 알아볼 수 있는 문구)."""
    if not isinstance(roles, dict):
        raise FontError('roles 는 {역할: {문자 체계: (서체, [굵기])}} 사전이어야 함(받은 값: %s)' % type(roles).__name__)
    for role, m in roles.items():
        if not isinstance(m, dict):
            raise FontError('roles[%r] 는 {문자 체계: (서체, [굵기])} 사전이어야 함' % role)
        for sc, v in m.items():
            if not (isinstance(v, (tuple, list)) and len(v) == 2 and isinstance(v[0], str)
                    and isinstance(v[1], (list, tuple)) and v[1] and all(isinstance(x, str) for x in v[1])):
                raise FontError('roles[%r][%r] 는 (서체 이름, [굵기 문자열 …]) 이어야 함' % (role, sc))


def check_roles(roles):
    """품질선 중 텍스트와 무관한 것: 4역할 · 손글씨 1개 · 문자 체계마다 1벌 · 등록부 안."""
    _validate_roles(roles)
    probs = []
    for r in ROLES:
        if not roles.get(r):
            probs.append('%s 역할 서체 없음' % r)
    if not roles.get('손글씨'):
        probs.append('손글씨 역할 1개 필수')
    for role, m in roles.items():
        for sc, (fam, _w) in m.items():
            if fam not in REGISTRY:
                probs.append('%s·%s: %s 는 등록부(상업 무료 확인된 목록) 밖 — 거절' % (role, SCRIPT_KO.get(sc, sc), fam))
    return probs


def build_font_faces(roles, text, pack=None, cache=True, workers=None, prefer_original=True, mode='fast'):
    """C-FONT 본체 — 역할 표 + 쓰인 글자 → 하위 집합 @font-face.

    roles  {역할: {문자 체계: (서체, [굵기])}} (TAIPEI_ROLES 형식)
    text   str(문서 전체 글) 또는 {역할: str}(역할별 글 — 누락 검사가 정확해진다 · '*' 는 공통)
    pack   팩 폴더(원본이 없을 때 그 fonts.css 내장 면을 원천으로 씀) — 기본 packs/taipei-2026-12
    반환   {css, faces, mapping, coverage{missing_total, by_role, uncovered, system_fallback},
            colophon, refused, needs_check, fallback_css, ok, source, as_of, method, timing}
    """
    t0 = time.perf_counter()
    problems = check_roles(roles)
    if isinstance(text, str):
        tbr = {'*': set(text)}
    elif isinstance(text, dict) and all(isinstance(v, str) for v in text.values()):
        tbr = {k: set(v) for k, v in text.items()}
    else:
        raise FontError('text 는 문서 글(str) 또는 {역할: str} 이어야 함(받은 값: %s)' % type(text).__name__)
    allc = set().union(*tbr.values()) if tbr else set()
    pack_dir = pack or os.path.join(PACKS_DIR, 'taipei-2026-12')
    embedded = _pack_faces(pack_dir)

    want = {}  # family → set(weights)
    for m in roles.values():
        for fam, ws in m.values():
            want.setdefault(fam, set()).update(ws)

    jobs, meta, refused, fallback, used_src = [], [], [], {}, {}
    chars = _visible(allc) | {' '}
    for fam in sorted(want):
        if fam not in REGISTRY:
            refused.append({'family': fam, 'reason': '등록부 밖 — 상업 무료 라이선스 미확인 · 거절'})
            continue
        for w in sorted(want[fam], key=_wrange):
            src, kind, skey, opts = None, None, None, None
            if prefer_original:
                op = original_path(fam, w)
                if op:
                    opts = job_opts(fam, w)
                    pin = (opts or {}).get('pin')
                    src, kind, skey = op, '원본(%s)' % os.path.basename(FONTS_SRC), (op, pin) if pin else op
            ew = _pick_weight([k[1] for k in embedded if k[0] == fam], w) if src is None else None
            if ew:
                opts = job_opts(fam, w, original=False)
                src, kind, skey = embedded[(fam, ew)], '팩 내장 부분 집합(%s · %s)' % (os.path.basename(pack_dir), ew), ('emb', ew)
            if src is None:
                fallback[fam] = "'%s',%s" % (fam, REGISTRY[fam]['fallback'])
                problems.append('%s %s: 원본·팩 내장 모두 없음 — 대체 체인 · %s' % (fam, w, NO_EMBED))
                continue
            if (fam, skey) in used_src:   # 같은 원천을 두 굵기로 또 자르지 않는다(가짜 굵기 선언 방지)
                problems.append('%s: 요청 굵기 %s 면이 따로 없어 %s 면 하나로 씀(%s)' % (fam, w, used_src[(fam, skey)], NEEDS_CHECK))
                continue
            used_src[(fam, skey)] = w
            jobs.append((src, chars, opts))
            meta.append((fam, w, kind, src))

    t1 = time.perf_counter()
    results = _run_jobs(jobs, cache=cache, workers=workers, mode=mode)
    t2 = time.perf_counter()

    faces, css, covered = [], [], {}
    for (fam, w, kind, src), (woff2, cov, info, hit, sec) in zip(meta, results):
        if woff2 is None:
            refused.append({'family': fam, 'weight': w, 'reason': '서체를 읽지 못함(%s) — %s' % (info.get('error'), NEEDS_CHECK)})
            fallback[fam] = "'%s',%s" % (fam, REGISTRY[fam]['fallback'])
            continue
        j, probs = _judge_face(fam, w, info)
        problems.extend(probs)
        if not j['license']['allowed']:
            refused.append({'family': fam, 'weight': w, 'reason': j['license']['note']})
            fallback[fam] = "'%s',%s" % (fam, REGISTRY[fam]['fallback'])
            continue
        covered.setdefault(fam, set()).update(cov)
        css.append(face_css(fam, j['real_weight'], woff2))
        before = os.path.getsize(src) if isinstance(src, str) else len(src)
        reg = j['registered']
        faces.append({'family': fam, 'weight': j['real_weight'], 'requested_weight': w,
                      'actual_name': j['actual_name'], 'name_mismatch': j['name_mismatch'], 'registered': reg,
                      'source_kind': kind, 'source': REGISTRY[reg]['source'], 'license': j['license'],
                      'chars_kept': len(cov), 'bytes_before': before, 'bytes_after': len(woff2),
                      'b64_bytes': (len(woff2) + 2) // 3 * 4, 'cached': hit, 'seconds': sec})
        if kind.startswith('팩'):
            problems.append('%s %s: 원본 없이 팩 내장 부분 집합에서 다시 자름(그 판에 없던 글자는 못 늘림)' % (fam, w))
    problems.extend(_license_problems(faces))

    by_role, missing_total = _coverage(tbr, roles, covered)
    any_cov = set().union(*covered.values()) if covered else set()
    vis = _visible(allc)
    uncovered = ''.join(sorted(c for c in vis if script_of(c) != 'common' and c not in any_cov))
    sysfb = ''.join(sorted(c for c in vis if script_of(c) == 'common' and c not in any_cov))
    for f in refused:
        problems.append('%s: %s' % (f['family'], f['reason']))
    lost = missing_total | set(uncovered)
    if lost:
        problems.append('쓰인 글자 누락 %d개: %s' % (len(lost), ''.join(sorted(lost))[:80]))

    t3 = time.perf_counter()
    return {
        'css': '\n'.join(css), 'faces': faces, 'mapping': mapping_table(roles),
        'coverage': {'missing_total': len(lost), 'by_role': by_role,
                     'uncovered': uncovered, 'system_fallback': sysfb, 'chars_used': len(vis)},
        'colophon': _colophon(faces), 'refused': refused, 'fallback_css': fallback,
        'needs_check': problems, 'ok': not problems and not lost,
        'source': sorted({f['source'] for f in faces}), 'as_of': _today(), 'method': '계산(fontTools.subset)',
        'timing': {'total_s': round(t3 - t0, 4), 'subset_s': round(t2 - t1, 4),
                   'cache_hits': sum(1 for r in results if r[3]), 'jobs': len(results)},
    }


def subset_html_report(html, cache=True, workers=None, prefer_original=True, extra='', mode='fast'):
    """렌더된 HTML 한 편의 @font-face 를 **모두** 살펴 쓰인 글자만 남게 다시 잘라 넣는다.

    원천: fonts_src 원본(있고 prefer_original) → 그 HTML 안 기존 면(data: 의 MIME 과 무관).
    빼는 면(needs_check 에 이유): 외부 url() 만 있는 면 · 읽을 수 없는 data: · 깨진 서체 ·
      실제 서체가 등록부 밖 · 허용 라이선스가 아님. local() 만 쓰는 면은 임베드가 아니라 그대로 둔다.
    반환 {html, faces, coverage, colophon, needs_check, ok, bytes_before, bytes_after, as_of, method, timing}
    """
    if not isinstance(html, str):
        raise FontError('html 은 문자열이어야 함(받은 값: %s)' % type(html).__name__)
    if not isinstance(extra, str):
        raise FontError('extra 는 문자열이어야 함')
    t0 = time.perf_counter()
    used, problems = used_chars_report(html)
    chars = _visible(used | set(extra)) | {' '}
    blocks, drops = [], []  # blocks (start, end, block, family, weight, src, kind) · drops (start, end, rec)
    for sm in _RE_STYLE.finditer(html):
        base = sm.start(1)
        for fm in _RE_FACE.finditer(sm.group(1)):
            blk = fm.group(0)
            s, e = base + fm.start(), base + fm.end()
            fam = _face_desc(blk, 'font-family') or ''
            w = _face_desc(blk, 'font-weight') or '400'
            data, nurl, probs = _face_sources(blk)
            if nurl == 0:
                continue                         # local() 만 — 시스템 서체 참조(임베드 아님)
            for p in probs:
                problems.append('%s %s: %s' % (fam or '(이름 없음)', w, p))
            reg = registry_family(fam)
            op = original_path(reg, w) if (prefer_original and reg) else None
            if op:
                blocks.append((s, e, blk, fam, w, op, '원본(%s)' % os.path.basename(FONTS_SRC), job_opts(reg, w)))
            elif data is not None:
                blocks.append((s, e, blk, fam, w, data, 'HTML 안 기존 면', job_opts(reg, w, original=False) if reg else None))
            else:
                rec = {'family': fam, 'weight': w, 'removed': True, 'reason': '읽을 수 있는 서체 원천 없음',
                       'license': check_license('')}
                drops.append((s, e, rec))
                problems.append('%s %s: 읽을 수 있는 서체 원천 없음 — 면을 뺌(%s)' % (fam or '(이름 없음)', w, NEEDS_CHECK))
    t1 = time.perf_counter()
    results = _run_jobs([(b[5], chars, b[7]) for b in blocks], cache=cache, workers=workers, mode=mode)
    t2 = time.perf_counter()

    edits, faces, covered = [], [], {}   # edits (start, end, 새 텍스트)
    for s, e, rec in drops:
        edits.append((s, e, ''))
        faces.append(rec)
    for (s, e, blk, fam, w, src, kind, _o), (woff2, cov, info, hit, sec) in zip(blocks, results):
        before = os.path.getsize(src) if isinstance(src, str) else len(src)
        if woff2 is None:
            edits.append((s, e, ''))
            faces.append({'family': fam, 'weight': w, 'removed': True, 'reason': info.get('error'),
                          'license': check_license('')})
            problems.append('%s %s: 서체를 읽지 못함(%s) — 면을 뺌' % (fam, w, info.get('error')))
            continue
        j, probs = _judge_face(fam, w, info)
        problems.extend(probs)
        reg = j['registered']
        rec = {'family': fam, 'weight': w, 'actual_name': j['actual_name'], 'name_mismatch': j['name_mismatch'],
               'registered': reg, 'source_kind': kind,
               'source': REGISTRY[reg]['source'] if reg else NEEDS_CHECK,
               'license': j['license'], 'chars_kept': len(cov), 'bytes_before': before, 'bytes_after': len(woff2),
               'cached': hit, 'seconds': sec}
        if not j['license']['allowed']:
            rec['removed'] = True
            problems.append('%s %s: %s — 면을 뺌' % (fam, w, j['license']['note']))
            edits.append((s, e, ''))
            faces.append(rec)
            continue
        covered.setdefault(fam, set()).update(cov)
        b64 = base64.b64encode(woff2).decode('ascii')
        new_src = "src:url(data:font/woff2;base64,%s) format('woff2')" % b64
        decl = _RE_SRC_DECL.search(blk)
        new = blk[:decl.start()] + new_src + blk[decl.end():]
        edits.append((s, e, new))
        faces.append(rec)
    problems.extend(_license_problems(faces))

    pieces, pos = [], 0
    for s, e, new in sorted(edits):
        pieces.append(html[pos:s])
        pieces.append(new)
        pos = e
    pieces.append(html[pos:])
    out = ''.join(pieces)

    any_cov = set().union(*covered.values()) if covered else set()
    vis = _visible(chars)
    uncovered = ''.join(sorted(c for c in vis if script_of(c) != 'common' and c not in any_cov))
    sysfb = ''.join(sorted(c for c in vis if script_of(c) == 'common' and c not in any_cov))
    if uncovered:
        problems.append('쓰인 글자 %d개가 어느 면에도 없음: %s' % (len(uncovered), uncovered[:80]))
    dynamic = [p for p in problems if p.startswith(('script', 'CSS content', 'text-transform'))]
    t3 = time.perf_counter()
    return {'html': out, 'faces': faces, 'colophon': _colophon(faces), 'needs_check': problems,
            'ok': not problems and not uncovered,
            'coverage': {'missing_total': len(uncovered), 'uncovered': uncovered, 'system_fallback': sysfb,
                         'chars_used': len(vis), 'dynamic_text': NEEDS_CHECK if dynamic else '없음'},
            'bytes_before': len(html.encode('utf-8')), 'bytes_after': len(out.encode('utf-8')),
            'source': sorted({f['source'] for f in faces if f.get('source')}), 'as_of': _today(),
            'method': '계산(fontTools.subset)',
            'timing': {'total_s': round(t3 - t0, 4), 'scan_s': round(t1 - t0, 4), 'subset_s': round(t2 - t1, 4),
                       'cache_hits': sum(1 for r in results if r[3]), 'jobs': len(results)}}


def subset_html(html, **kw):
    """렌더된 HTML → 서체를 쓰인 글자만 남게 다시 잘라 넣은 HTML(보고는 subset_html_report)."""
    return subset_html_report(html, **kw)['html']


if __name__ == '__main__':  # python -m casablanca_render.caps.fonts <in.html> <out.html>
    import sys
    try:
        sys.stdout.reconfigure(encoding='utf-8')   # Windows cp949 콘솔에서 한글·기호 출력 오류 방지
    except (AttributeError, ValueError):
        pass
    if len(sys.argv) != 3:
        sys.exit('쓰는 법: python -m casablanca_render.caps.fonts <in.html> <out.html>')
    with open(sys.argv[1], encoding='utf-8') as f:
        r = subset_html_report(f.read())
    with open(sys.argv[2], 'w', encoding='utf-8') as f:
        f.write(r['html'])
    print(json.dumps({k: r[k] for k in ('ok', 'coverage', 'colophon', 'needs_check', 'bytes_before', 'bytes_after', 'timing')},
                     ensure_ascii=False, indent=1))
