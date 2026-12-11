# -*- coding: utf-8 -*-
"""내보내기 전 금칙어 관문(261211 해외 첫 판 시험 묶음 1) — 손님 화면 글(스타일 · 스크립트 · 태그 · 주소 제외)에
만드는 과정 흔적 · 내부 값(「비어 있음」 · 「자체 점검」 · 「추출 실패」 · TODO · couple · solo · Casa Sans …)이 남으면
그 줄(li · tr · p · dd · 부록 한 칸)을 지우고 경고를 돌려준다. 판은 막지 않는다.

    from casablanca_render.compose import banned
    warns = banned.scrub(plan)     # plan 을 고쳐 쓰고 [경고 …]
    hits = banned.scan(plan)       # 고치지 않고 [(위치, 금칙어, 앞뒤 글)]
"""
import re

# (보일 이름, 정규식) — 영어 코드값은 소문자 그대로 · 단어 경계로만(「Couple's Bar」 같은 가게 이름은 건드리지 않음)
WORDS = [
    ('비어 있음', re.compile(r'비어\s?있음')),
    ('자체 점검', re.compile(r'자체\s?점검')),
    ('추출 실패', re.compile(r'추출\s?실패')),
    ('예약 이름 조항', re.compile(r'예약\s?이름\s?조항')),
    ('TODO', re.compile(r'(?<![A-Za-z])(?:TODO|FIXME|TBD|XXX)(?![A-Za-z])')),
    ('couple', re.compile(r'(?<![A-Za-z])couples?(?![A-Za-z])')),
    ('solo', re.compile(r'(?<![A-Za-z])solo(?![A-Za-z])')),
    ('Casa Sans', re.compile(r'Casa\s?Sans')),
    ('Casa Pen', re.compile(r'Casa\s?Pen')),
    # 빈 값 표기는 문장 속도 잡음(「운전 ≈None분」 · 「입장 NaN원」) · 「None」 뒤에 띄고 영어 소문자 낱말이 오면 손님 말(「None of the rush」 · 261211 검증)
    ('undefined', re.compile(r'(?<![A-Za-z])(?:undefined|None(?! [a-z])|null|NaN)(?![A-Za-z])')),
]

# 손님 화면에 나오지 않는 칸(그림 이름 · 꾸밈 · 링크 · 브리프 사본)
SKIP_KEYS = {'compose', 'art_brief', 'theme', 'style', 'cls', 'id', 'type', 'href', 'svg_desk', 'svg_mob', 'look', 'food', 'map',
             'kind', 'accent', 'residue_ok',
             'concept'}   # map_spec 은 지도 이름표로 보이므로 본다 · 표지 테마 콘셉트(cover.concept)는 테마 정규화에서 이미 거름
# 크레딧 Art Direction 의 테마 콘셉트 줄 — 손님 말 그대로라 관문이 지우지 않음(테마 정규화에서 거름)
_EXEMPT = re.compile(r'(?s)<tr class="th-concept">.*?</tr>')
_URL = re.compile(r'(?:https?://|www\.)\S+|\b[\w.-]+\.(?:com|net|org|gov|edu|tw|jp|kr|fr|es|au|hk|th|vn|io|co|us|uk)(?:/\S*)?', re.I)
_BLOCK = ('li', 'tr', 'p', 'dd', 'dt', 'h3', 'h4', 'small')


def _hidden_spans(s):
    """태그 · 스타일 · 스크립트 · 주소 자리 → [(시작, 끝)] — 이 안의 글은 손님이 읽는 글이 아님."""
    spans = [m.span() for m in re.finditer(r'(?is)<(style|script)\b.*?</\1\s*>', s)]
    spans += [m.span() for m in re.finditer(r'<[^>]*>', s)]
    spans += [m.span() for m in _URL.finditer(s)]
    spans += [m.span() for m in _EXEMPT.finditer(s)]
    return spans


def find(s):
    """글 하나 → [(금칙어, 시작, 끝)] (보이는 자리만)."""
    if not isinstance(s, str) or not s:
        return []
    hid = _hidden_spans(s)
    out = []
    for name, rx in WORDS:
        for m in rx.finditer(s):
            if not any(a <= m.start() < b for a, b in hid):
                out.append((name, m.start(), m.end()))
    return sorted(out, key=lambda x: x[1])


def _ctx(s, a, b):
    t = re.sub(r'<[^>]+>', ' ', s[max(0, a - 30):b + 30])
    return re.sub(r'\s+', ' ', t).strip()


def _walk(node, path, out):
    if isinstance(node, dict):
        for k, v in node.items():
            if k in SKIP_KEYS:
                continue
            _walk(v, path + [k], out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk(v, path + [i], out)
    elif isinstance(node, str):
        for name, a, b in find(node):
            out.append(('/'.join(str(x) for x in path), name, _ctx(node, a, b)))


def scan(plan):
    """→ [(위치, 금칙어, 앞뒤 글)] — plan 을 고치지 않는다."""
    out = []
    _walk(plan, [], out)
    return out


def _drop_block(s, pos):
    """pos 를 감싼 가장 안쪽 줄 요소(li · tr · p …)를 통째로 지운다. 못 찾으면 None."""
    best = None
    for tag in _BLOCK:
        for m in re.finditer(r'<%s\b[^>]*>' % tag, s, re.I):
            if m.start() > pos:
                break
            depth, j = 1, m.end()
            rx = re.compile(r'<(/?)%s\b[^>]*>' % tag, re.I)
            while depth:
                n = rx.search(s, j)
                if not n:
                    break
                depth += -1 if n.group(1) else 1
                j = n.end()
            if depth == 0 and j > pos and (best is None or j - m.start() < best[1] - best[0]):
                best = (m.start(), j)
    if not best:
        return None
    a, b = best
    if re.match(r'<dd\b', s[a:], re.I):   # 「dt · dd」 짝은 함께
        m = None
        for m in re.finditer(r'<dt\b[^>]*>.*?</dt>\s*$', s[:a], re.I | re.S):
            pass
        if m:
            a = m.start()
    return s[:a] + s[b:]


def _drop_clause(s, a, b):
    """태그 없는 글: 금칙어가 든 마디(· , . 사이)만 뺀다. 남는 게 없으면 ''."""
    left = max(s.rfind(x, 0, a) for x in (' · ', ', ', '. ', '\n', '(', '（'))
    rights = [i for i in (s.find(x, b) for x in (' · ', ', ', '. ', '\n', ')', '）')) if i >= 0]
    right = min(rights) if rights else len(s)
    lo = 0 if left < 0 else left
    if left >= 0 and s[left] in '(（' and right < len(s) and s[right] in ')）':   # 괄호 마디는 괄호째
        right += 1
    t = (s[:lo] + s[right:]).strip(' ·,.')
    t = re.sub(r'\(\s*\)|（\s*）', '', t).strip()
    return t


def _fix_str(s):
    for _ in range(20):
        h = find(s)
        if not h:
            return s
        _name, a, b = h[0]
        t = _drop_block(s, a) if '<' in s else None
        s = t if t is not None else _drop_clause(s, a, b)
    return s


def _scrub(node, path, warns):
    if isinstance(node, dict):
        for k in list(node):
            if k in SKIP_KEYS:
                continue
            v = node[k]
            if isinstance(v, str):
                h = find(v)
                if h:
                    warns.append('금칙어 「%s」가 손님 화면 글에 — 그 줄을 지움(%s: %s)' % (h[0][0], '/'.join(str(x) for x in path + [k]), _ctx(v, h[0][1], h[0][2])))
                    node[k] = _fix_str(v)
            else:
                _scrub(v, path + [k], warns)
    elif isinstance(node, list):
        keep = []
        for i, v in enumerate(node):
            if isinstance(v, dict) and any(find(v.get(t)) for t in ('title', 'k')):   # 부록 · 칸 제목이 걸리면 그 칸째로
                t = next(v.get(t) for t in ('title', 'k') if find(v.get(t)))
                warns.append('금칙어 「%s」가 손님 화면 글에 — 그 칸을 지움(%s: %s)' % (find(t)[0][0], '/'.join(str(x) for x in path + [i]), t[:40]))
                continue
            if isinstance(v, str):
                h = find(v)
                if h:
                    warns.append('금칙어 「%s」가 손님 화면 글에 — 그 줄을 지움(%s: %s)' % (h[0][0], '/'.join(str(x) for x in path + [i]), _ctx(v, h[0][1], h[0][2])))
                    v = _fix_str(v)
                    if not v.strip():
                        continue
            else:
                _scrub(v, path + [i], warns)
            keep.append(v)
        node[:] = keep


def scrub(plan):
    """plan 을 고쳐 쓰고 → [경고]. 걸린 것이 없으면 []."""
    warns = []
    if isinstance(plan, dict):
        _scrub(plan, [], warns)
    return warns
