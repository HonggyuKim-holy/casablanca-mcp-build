# -*- coding: utf-8 -*-
"""여행별 가벼운 테마(trip.theme · 261211) — 콘셉트 한 줄 · 현지 색 이름 팔레트 3~5색 · 제목 글꼴 하나.

brief.trip.theme = {concept: '한 줄', palette: [{hex, name}] 3~5개, font: '판에 실린 제목 글꼴 이름'}
- 칸이 없으면 아무것도 바꾸지 않는다(판 바이트 동일).
- 공용 자료(기본판)에만 쓴다 — 완성 자료(타이베이 등)는 자체 디자인이라 무시 + 경고.
- 팔레트는 밝기 순으로 역할에 배정: 가장 어두운 색 = --night-river(종이 바탕과 7:1 이상) · 다음 = --river-silt(4.5:1 이상) ·
  남은 밝은 · 채도 높은 색 = 강조(--tamsui-dusk · --guanyin-violet). 대비가 모자라면 그 색만 명도를 낮추고 경고.
- 글꼴은 표지 큰 제목(.cv-head)에만 · 판 fonts.css 에 실제로 실린 제목용 글꼴만(허용 목록은 서버가 정함).
"""
import colorsys, json, os, re

HEX = re.compile(r'^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$')
PAPER = '#F3ECDF'                 # --paper-coldpress(화면 종이) — 인쇄 흰 바탕은 이보다 밝아 대비가 더 큼
MIN_DARK, MIN_MID, MIN_ACCENT = 7.0, 4.5, 3.0
# 진한 글 자리(--night-river)는 바탕으로도 쓰임 — 그 위 등불 금빛 글(트랙 띠 · 해 시각 · 인쇄 단추 글)과 탕위안 흰 글도 읽히게(261211 검증)
LANTERN_GOLD, TANGYUAN_WHITE = '#C9A15A', '#F5EFE4'      # 기본판 base.css 값(테마가 바꾸지 않는 색)
MIN_ON_GOLD = 4.5
# 제목 글꼴 허용 목록 — 한글 글리프가 있는 제목 글꼴만(라틴 전용 글꼴은 한글 제목이 다른 서체로 섞여 보임 · 261211 검증)
KO_TITLE_FONTS = ('Gowun Batang', 'Casa Pen')
ROLE_VARS = ('night-river', 'river-silt', 'tamsui-dusk', 'guanyin-violet')
CONCEPT_MAX, NAME_MAX = 60, 14
KO_COUNT = {3: '셋', 4: '넷', 5: '다섯'}


def norm_hex(s):
    s = str(s or '').strip()
    if not HEX.match(s):
        return None
    if len(s) == 4:
        s = '#' + ''.join(ch * 2 for ch in s[1:])
    return s.upper()


def _rgb(hx):
    return tuple(int(hx[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _hex(rgb):
    return '#%02X%02X%02X' % tuple(max(0, min(255, int(round(c * 255)))) for c in rgb)


def lum(hx):
    def ch(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in _rgb(hx))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b=PAPER):
    la, lb = lum(a), lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def sat(hx):
    return colorsys.rgb_to_hls(*_rgb(hx))[2]


def darken_to(hx, target, bg=PAPER):
    """색상 · 채도는 두고 명도만 낮춰 bg 대비 target 이상이 되는 가장 밝은 색."""
    h, l, s = colorsys.rgb_to_hls(*_rgb(hx))
    while l > 0 and contrast(_hex(colorsys.hls_to_rgb(h, l, s)), bg) < target:
        l = max(0.0, l - 0.01)
    return _hex(colorsys.hls_to_rgb(h, l, s))


_FACE = re.compile(r'@font-face\s*\{([^}]*)\}')


def pack_faces(pack_dir):
    """판 fonts.css 에 실제로 실린 면 → {가족 이름: [굵기 범위(lo, hi)]}."""
    p = os.path.join(pack_dir, 'fonts.css')
    out = {}
    if not os.path.isfile(p):
        return out
    for m in _FACE.finditer(open(p, encoding='utf-8').read()):
        f = re.search(r'font-family:\s*([^;]+)', m.group(1))
        w = re.search(r'font-weight:\s*([^;]+)', m.group(1))
        if not f:
            continue
        nums = [int(x) for x in re.findall(r'\d+', w.group(1))] if w else [400]
        out.setdefault(f.group(1).strip().strip('\'"'), []).append((min(nums or [400]), max(nums or [400])))
    return out


def title_fonts(pack_dir):
    """제목에 쓸 수 있는 글꼴(허용 목록) — pack.json fonts 의 display · serif_ko · hand 가운데 fonts.css 에 실린 것만."""
    try:
        meta = json.load(open(os.path.join(pack_dir, 'pack.json'), encoding='utf-8'))
    except Exception:
        return []
    fs = meta.get('fonts') or {}
    names = []
    for k in ('display', 'serif_ko', 'hand'):
        v = fs.get(k)
        for n in (v if isinstance(v, list) else [v]):
            n = re.sub(r'(\s+[\d/]+)+$', '', str(n or '')).strip()
            if n and n not in names:
                names.append(n)
    faces = pack_faces(pack_dir)
    return [n for n in names if n in faces and n in KO_TITLE_FONTS]


def title_weight(pack_dir, font):
    """표지 제목 굵기 — 그 글꼴에 700 면이 있으면 700, 없으면 실린 면 굵기(가짜 굵게 방지)."""
    rngs = pack_faces(pack_dir).get(font) or [(400, 400)]
    if any(lo <= 700 <= hi for lo, hi in rngs):
        return 700
    return rngs[0][0]


def _one_line(s, cap):
    s = re.sub(r'\s+', ' ', str(s or '')).strip()
    return s[:cap].rstrip() if len(s) > cap else s


def cut_words(s, cap):
    """cap 자 안에서 마지막 어절 경계까지(어절 중간에서 자르지 않음) · 끝 구두점 정리."""
    if len(s) <= cap:
        return s
    i = s[:cap + 1].rfind(' ')
    out = s[:i] if i > 0 else s[:cap]
    return out.rstrip(' ·,、—–-:;')


def normalize(raw, pd, warn):
    """브리프 trip.theme → 정규화한 dict 또는 None(칸 없음 · 쓸 것 없음). 다시 읽어도 같은 값(고쳐 찍기)."""
    if raw in (None, '', {}, []):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {'concept': raw}
    if not isinstance(raw, dict):
        warn('trip.theme: 모양이 틀림 — 무시(기대 {concept, palette, font})')
        return None
    if not pd.meta.get('generic'):
        warn('trip.theme: 완성 자료(%s)는 자체 디자인이라 테마를 쓰지 않음' % pd.meta.get('id', ''))
        return None
    for k in raw:
        if k not in ('concept', 'palette', 'font'):
            warn('trip.theme.%s: 모르는 칸 무시' % str(k)[:16])
    out = {}
    cv = raw.get('concept')
    c = ''
    if cv not in (None, '') and not isinstance(cv, str):
        warn('trip.theme.concept: 글이 아님(%s) — 뺌' % type(cv).__name__)
    elif cv:
        c = _one_line(cv, 400)
    if c:
        from . import banned     # 콘셉트는 손님 말 그대로 싣는 줄 — 금칙어는 여기서만 거름(내보내기 관문은 이 줄을 건드리지 않음)
        hit = banned.find(c)
        if hit:
            c = re.sub(r'\s+', ' ', banned._fix_str(c)).strip()
            warn('trip.theme.concept: 금칙어 「%s」가 든 마디를 뺌' % hit[0][0])
    if c:
        if len(c) > CONCEPT_MAX:
            c2 = cut_words(c, CONCEPT_MAX)
            warn('trip.theme.concept: %d자 → 어절 경계에서 %d자로 자름' % (len(c), len(c2)))
            c = c2
        out['concept'] = c
    pal, seen = [], set()
    pv = raw.get('palette')
    for i, x in enumerate(pv if isinstance(pv, list) else []):
        if isinstance(x, (list, tuple)) and len(x) >= 2:
            hx, nm = x[0], x[1]
        elif isinstance(x, dict):
            hx, nm = x.get('hex'), x.get('name')
        else:
            warn('trip.theme.palette[%d]: 모양이 틀림 — 뺌(기대 {hex, name})' % i)
            continue
        h = norm_hex(hx) if isinstance(hx, str) else None
        if not h:
            warn('trip.theme.palette[%d]: 「%s」는 색 값(#RRGGBB)이 아님 — 뺌' % (i, str(hx)[:12]))
            continue
        if nm not in (None, '') and not isinstance(nm, str):
            warn('trip.theme.palette[%d]: 색 이름이 글이 아님 — 뺌' % i)
            continue
        nm = _one_line(nm, 400)
        if not nm:
            warn('trip.theme.palette[%d]: 색 이름이 없음 — 뺌' % i)
            continue
        if len(nm) > NAME_MAX:   # 색 이름은 자르면 다른 말이 됨 — 통째로 뺌
            warn('trip.theme.palette[%d]: 색 이름 「%s」이 %d자 — %d자 안이어야 해 뺌' % (i, nm[:20], len(nm), NAME_MAX))
            continue
        if h in seen:
            continue
        seen.add(h)
        pal.append({'hex': h, 'name': nm})
    if pv not in (None, '', []) and not isinstance(pv, list):
        warn('trip.theme.palette: 목록이 아님 — 무시')
    if len(pal) > 5:
        warn('trip.theme.palette: %d색 → 앞 5색만 씀' % len(pal))
        pal = pal[:5]
    if pal and len(pal) < 3:
        warn('trip.theme.palette: 쓸 수 있는 색이 %d개뿐(3~5색 필요) — 기본 색 유지' % len(pal))
        pal = []
    if pal:
        out['palette'] = pal
    f = raw.get('font')
    if f not in (None, ''):
        allow = title_fonts(pd.dir)
        name = re.sub(r'(\s+[\d/]+)+$', '', str(f)).strip()
        hit = next((a for a in allow if a.lower() == name.lower()), None)
        if hit:
            out['font'] = hit
        else:
            warn('trip.theme.font: 「%s」는 판에 실린 제목 글꼴이 아님 — 무시(쓸 수 있는 글꼴 %s)' % (str(f)[:24], ' · '.join(allow)))
    return out or None


def build(theme, pd, warn):
    """정규화한 테마 → {vars, font, font_w, concept, accents, palette} (렌더 · 크레딧용). theme 없으면 None."""
    if not theme:
        return None
    out = {}
    pal = theme.get('palette') or []
    if pal:
        cols = sorted(pal, key=lambda x: lum(x['hex']))
        v = {}
        dark, mid, rest = cols[0], cols[1], cols[2:]
        d = dark['hex']
        if contrast(d) < MIN_DARK or contrast(d, LANTERN_GOLD) < MIN_ON_GOLD or contrast(d, TANGYUAN_WHITE) < MIN_DARK:
            d = darken_to(d, MIN_DARK)
            if contrast(d, LANTERN_GOLD) < MIN_ON_GOLD:
                d = darken_to(d, MIN_ON_GOLD, LANTERN_GOLD)
            if contrast(d, TANGYUAN_WHITE) < MIN_DARK:
                d = darken_to(d, MIN_DARK, TANGYUAN_WHITE)
            warn('trip.theme.palette: 「%s」(%s)는 종이 바탕과 대비 %.1f:1 · 금빛 글과 %.1f:1 — 진한 글 · 띠 바탕 자리라 %s 로 어둡게 맞춤'
                 % (dark['name'], dark['hex'], contrast(dark['hex']), contrast(dark['hex'], LANTERN_GOLD), d))
        m = mid['hex']
        if contrast(m) < MIN_MID:
            m = darken_to(m, MIN_MID)
            warn('trip.theme.palette: 「%s」(%s)는 종이 바탕과 대비 %.1f:1 — 보조 글 자리라 %s 로 어둡게 맞춤'
                 % (mid['name'], mid['hex'], contrast(mid['hex']), m))
        acc = sorted(rest, key=lambda x: (-sat(x['hex']), -lum(x['hex'])))
        v['night-river'], v['river-silt'] = d, m
        v['tamsui-dusk'] = acc[0]['hex']
        v['guanyin-violet'] = acc[1]['hex'] if len(acc) > 1 else m
        out['vars'] = v
        # 날 강조(트랙 번호 큰 글 · 위 띠) — 종이 바탕과 3:1 이상인 색만 · 모자라면 그 색을 어둡게
        days = [m] + [a['hex'] if contrast(a['hex']) >= MIN_ACCENT else darken_to(a['hex'], MIN_ACCENT) for a in acc] + [d]
        out['accents'] = [x for i, x in enumerate(days) if x not in days[:i]]
        out['palette'] = [[x['hex'], x['name']] for x in pal]      # 크레딧 견본은 손님이 고른 그 색 그대로
    if theme.get('font'):
        out['font'] = theme['font']
        out['font_w'] = title_weight(pd.dir, theme['font'])
    if theme.get('concept'):
        out['concept'] = theme['concept']
    return out or None


def plan_theme(t):
    """기획 JSON 의 theme 칸(렌더가 읽음) — 색 변수 · 제목 글꼴만."""
    if not t:
        return None
    o = {}
    if t.get('vars'):
        o['vars'] = dict(t['vars'])
    if t.get('font'):
        o['font'] = t['font']
    return o or None
