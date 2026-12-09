# -*- coding: utf-8 -*-
"""코디·음식 카드 조립 — 팩 catalog.json 을 읽어 「그림 = 글」(A41)을 지키며 새 장면에 카드를 쓴다.

장면 블록(scene):
  "look": "look_s6"                         팩 카드 그대로(그림에 견본 장면 글자가 박혀 있음 → 견본과 같은 장면일 때만)
  "look_card": {"id": "look_s6",            catalog looks[].look — figure_only.usable=true 인 카드만
                "code": "C3", "level": "★", "title": "강가 해 질 녘", "time": "16:40–17:30", "place": "단수이 강변"}
      → 인물만 판(배경·레코드·글자 뺌 · tools/figure_variant.figure_only) + 오른쪽 빈 자리에 HTML 글자
        (카드 번호 · 장면 제목 · 시각 · 장소 · 그림 속 옷(catalog woman.items · shoes · palette)).
        옷 글은 그림에서 온다 — 장면 글(cols)의 The Look 도 이 옷과 같게 쓴다(A41).
끼니 블록(meal):
  "food": "food_m3"                         팩 그림 그대로(TRACK 줄 · 가게 줄이 견본 끼니 → 견본과 같은 끼니일 때만)
  "food_card": {"id": "food_m3", "track": "TRACK M2 · 12/25 FRI · 08:30", "place": "민러 … · 융러시장 입구", "code": "M2",
                "note": ["손글씨 메모 첫 줄", "둘째 줄"], "foot": "각주 한 줄"}
      → 그림 맨 위 두 줄(TRACK 줄 · 가게 줄) · 카드 번호 · 그림 제목(alt)의 번호 · 손글씨 메모 줄 · 각주 줄을
        이 글로 바꿔 그린다(이스케이프한 SVG 글자). note · foot 을 안 주면 그 줄은 비운다 —
        견본 메모(견본 날짜·계절·일정에 묶인 글)는 어떤 경우에도 새 끼니에 남기지 않는다.
        접시 그림과 요리 이름(dish.zh)은 그대로 — 그 요리를 실제로 시키는 끼니에만 쓴다(check_plan A41).
"""
import copy, functools, json, os, re
from html import escape

from bs4 import BeautifulSoup

from .figure_variant import figure_only
from .sanitize import S

MAX_TXT = 120
MAX_NOTE_LINES = 4          # 견본 음식 그림의 손글씨 메모 칸 수(3~4줄)


@functools.lru_cache(maxsize=4)
def _cat(path, _mtime):
    c = json.load(open(path, encoding='utf-8'))
    return {'looks': {x['look']: x for x in c.get('looks', [])},
            'foods': {x['food']: x for x in c.get('foods', [])},
            'covers': {x['art']: x for x in c.get('covers', [])},
            'rules': c.get('rules', [])}


def catalog(pack_dir):
    p = os.path.join(pack_dir, 'catalog.json') if pack_dir else ''
    return _cat(p, os.path.getmtime(p)) if p and os.path.isfile(p) else None


def _t(v, n=MAX_TXT):
    s = v if isinstance(v, str) else '' if v is None else str(v)
    return escape(re.sub(r'\s+', ' ', s).strip()[:n], quote=True)


def _tail_nw(s, max_chars=6, max_words=3):
    """끝의 짧은 어절(「한 번 두름」 · 「한 겹 더」)을 빈칸 없는 띄어쓰기(&nbsp;)로 묶는다 — 고아 줄바꿈·의미 단위 끊김 방지.
    s 는 이미 이스케이프한 글."""
    w = s.split(' ')
    if len(w) < 3:
        return s
    k, n = 1, len(w[-1])
    while k < max_words and k < len(w) - 1 and n + len(w[-k - 1]) <= max_chars:
        k += 1; n += len(w[-k])
    return ' '.join(w[:-k]) + ' ' + '&nbsp;'.join(w[-k:]) if k > 1 else s


def _short(item):
    return re.split(r'\s+—\s+|\s+-\s+', (item or '').replace('\xa0', ' '), maxsplit=1)[0].strip()


_OTHER_LOOK = re.compile(r'(?<![A-Za-z])C\d+[a-z]?(?![A-Za-z0-9])|그대로')


def _same_item(a, b):
    """「주황 케이블 니트」 · 「주황 케이블 피셔맨 니트」처럼 짧은 이름의 낱말이 모두 긴 이름에 들어 있으면 같은 옷."""
    wa, wb = set(a.split()), set(b.split())
    return len(wa) >= 2 and wa <= wb


def look_lines(ent, n=4, same=True):
    """코디 카드 글(옷 목록 · 신발) — 다른 카드를 가리키는 줄(「C8 룩 그대로」 · 「비니 그대로」)은 빼고,
    모자라면 그 카드의 옷 계열(outfit_family)로 채운다. 신발 앞 「같은」도 뺀다(앞 장면이 없을 수 있음)."""
    w = (ent or {}).get('woman') or {}
    items = []
    for x in w.get('items') or []:
        x = re.sub(r'^같은\s+', '', _short(x))
        if x and not _OTHER_LOOK.search(x):
            items.append(x)
    if len(items) < 3:
        fam = re.sub(r'^[A-Z]\d+[a-z]?\s*', '', str((ent or {}).get('outfit_family') or '').replace('\xa0', ' '))
        for part in re.split(r'\s*\+\s*', fam):
            part = part.strip()
            if part and not _OTHER_LOOK.search(part) and not any(part in x or (same and _same_item(part, x)) for x in items):
                items.append(part)
    shoes = re.sub(r'^같은\s+', '', _short(w.get('shoes') or ''))
    return items[:n], shoes


@functools.lru_cache(maxsize=64)
def _variant(svg_path, mtime, suffix):
    raw = open(svg_path, encoding='utf-8').read()
    root = BeautifulSoup(raw, 'xml').find('svg')
    pref, left = figure_only(root)
    if left:
        raise ValueError('인물만 판에 글자가 %d개 남음' % left)
    for a in ('width', 'height'):
        if root.has_attr(a):
            del root[a]
    t, d = root.find('title'), root.find('desc')
    if t:
        t.string = '코디 그림 — 인물만(배경·장소·글자 없음)'
    if d:
        d.string = '이 장면에 입을 옷을 그린 인물 그림. 날짜·시각·장소는 그림 옆 글로 적었습니다.'
    out = str(root)
    rid = root.get('id') or ''
    if suffix:
        out = re.sub(r'(?<![\w-])' + re.escape(pref) + r'-', pref + suffix + '-', out)
        out = out.replace('id="%s"' % rid, 'id="%s-%s"' % (rid, suffix), 1)
        rid = '%s-%s' % (rid, suffix)
    return out, rid


def look_card(pack, b, raw_looks):
    """→ (figure 안 HTML, ok). 못 쓰면 경고 + 빈 그림 자리."""
    lc = b.get('look_card') if isinstance(b.get('look_card'), dict) else {}
    lid = lc.get('id') if isinstance(lc.get('id'), str) else ''
    cat = catalog(pack.dir)
    ent = (cat or {}).get('looks', {}).get(lid) if cat else None
    why = None
    if cat is None:
        why = '팩에 catalog.json 이 없음'
    elif ent is None:
        why = 'catalog 에 없는 코디 카드(%s)' % lid[:40]
    elif not (ent.get('figure_only') or {}).get('usable'):
        why = '%s 는 인물만 판을 쓸 수 없는 카드(%s)' % (lid, ' · '.join((ent.get('figure_only') or {}).get('why_not', []))[:160])
    if why:
        pack.warnings.append('코디 카드 %s: %s — 그림 자리를 비움' % (_t(b.get('id'), 20), why))
        pack.used.append(('look_card:' + (lid or '?')[:40], False))
        return '<div class="missing-art"></div>'
    rid0 = ent.get('svg_root_id') or ''
    n = pack.card_ids.get(rid0, 0) + (1 if lid in raw_looks else 0)
    pack.card_ids[rid0] = pack.card_ids.get(rid0, 0) + 1
    suffix = 'c%d' % (n + 1) if n else ''
    p = os.path.join(pack.dir, 'svg', lid + '.svg')
    svg, rid = _variant(p, os.path.getmtime(p), suffix)
    pack.count_insert(svg)
    pack.used.append(('look_card:' + lid, True))
    w = ent.get('woman') or {}
    its, shoes = look_lines(ent, same=bool(lc.get('same')))
    items = ''.join('<li>%s</li>' % _tail_nw(_t(x, 60)) for x in its)
    pal = ''.join('<span class="lc-sw"><i style="--c:%s"></i>%s</span>' % (x.get('hex'), _t(x.get('name'), 24))
                  for x in (w.get('palette') or [])[:5] if re.match(r'^#[0-9A-Fa-f]{3,8}$', str(x.get('hex', ''))))
    lv = _t(lc.get('level'), 12)
    txt = ('<div class="lc-txt">'
           '<p class="lc-code">%s%s</p><p class="lc-title">%s</p>%s%s'
           '<ul class="lc-items">%s%s</ul><p class="lc-pal">%s</p></div>'
           % (_t(lc.get('code'), 20), (' <b>%s</b>' % lv) if lv else '', _t(lc.get('title'), 80),
              '<p class="lc-time">%s</p>' % _t(lc.get('time'), 40) if lc.get('time') else '',
              '<p class="lc-place">%s</p>' % _t(lc.get('place'), 80) if lc.get('place') else '',
              items, '<li>%s</li>' % _tail_nw(_t(shoes, 60)) if shoes else '', pal))
    return '<div class="lc" data-look="%s">%s%s</div>' % (_t(lid, 40), svg, txt)


_TRACK_TEXT = re.compile(r'(<text\b[^>]*>)(TRACK [^<]*)(</text>)(<text\b[^>]*>)([^<]*)(</text>)')
_NOTE_TEXT = re.compile(r'(<text\b[^>]*class="f-hand[^"]*"[^>]*font-size="38"[^>]*>)([^<]*)(</text>)')
_FOOT_TEXT = re.compile(r'(<text\b[^>]*class="f-body[^"]*"[^>]*font-size="15"[^>]*>)([^<]*)(</text>)')
_TITLE = re.compile(r'(<title\b[^>]*>)([^<]*)(</title>)')
_DISH_SLOT = {  # 기본판 음식 그림의 요리 이름 칸(class · 글 크기) — food_card.dish 로 채운다
    'title': re.compile(r'(<text\b[^>]*class="f-kai[^"]*"[^>]*font-size=")74("[^>]*>)([^<]*)(</text>)'),
    'ko': re.compile(r'(<text\b[^>]*class="f-hand[^"]*"[^>]*font-size=")50("[^>]*>)([^<]*)(</text>)'),
    'like': re.compile(r'(<text\b[^>]*class="f-hand[^"]*"[^>]*font-size=")32("[^>]*>)([^<]*)(</text>)')}
DISH_W = 772   # 요리 이름 줄 폭(그림 좌표 · 좌우 여백 64)


def _fill_dish(out, dd):
    # 요리 이름 칸(큰 이름 두 벌 · 한국어 · 「=」 줄)을 채운다 — 폭이 넘치면 글 크기를 줄인다
    from .maps import text_w
    for k, fam, size in (('title', 'kai', 74), ('ko', 'hand', 50), ('like', 'hand', 32)):
        v = re.sub(r'\s+', ' ', S(dd.get(k))).strip()[:40]
        w = text_w(v, fam, size) if v else 0
        sz = size if w <= DISH_W else max(int(size * 0.45), int(size * DISH_W / w))
        out = _DISH_SLOT[k].sub(lambda m: m.group(1) + str(sz) + m.group(2) + escape(v, quote=False) + m.group(4), out)
    return out
_DESC = re.compile(r'(<desc\b[^>]*>)([^<]*)(</desc>)')


@functools.lru_cache(maxsize=64)
def _food_raw(svg_path, mtime):
    return open(svg_path, encoding='utf-8').read()


def _note_lines(v):
    if isinstance(v, str):
        v = [x for x in re.split(r'\s*\n\s*', v) if x.strip()]
    return [x for x in v if isinstance(x, str)][:MAX_NOTE_LINES] if isinstance(v, list) else []


NOTE_W, FOOT_W = 456, 456   # 메모 종이 · 각주 줄 폭(px · 그림 좌표)


def _too_wide(lines, fam, size, w):
    from .maps import text_w
    return [x for x in lines if text_w(re.sub(r'\s+', ' ', x).strip(), fam, size) > w]


def food_card(pack, b, raw_foods=frozenset()):
    fc = b.get('food_card') if isinstance(b.get('food_card'), dict) else {}
    fid = fc.get('id') if isinstance(fc.get('id'), str) else ''
    cat = catalog(pack.dir)
    ent = (cat or {}).get('foods', {}).get(fid) if cat else None
    p = os.path.join(pack.dir, 'svg', fid + '.svg') if re.match(r'^[a-z0-9_]+$', fid or '') else ''
    if ent is None or not p or not os.path.isfile(p):
        pack.warnings.append('음식 카드 %s: catalog 에 없는 음식 그림(%s) — 그림 자리를 비움' % (_t(b.get('id'), 20), _t(fid, 40)))
        pack.used.append(('food_card:' + (fid or '?')[:40], False))
        return '<div class="missing-art"></div>'
    raw = _food_raw(p, os.path.getmtime(p))
    m = _TRACK_TEXT.search(raw)
    if not m:
        pack.warnings.append('음식 카드 %s: 그림에서 TRACK 줄을 못 찾음 — 그림 자리를 비움' % _t(b.get('id'), 20))
        pack.used.append(('food_card:' + fid, False))
        return '<div class="missing-art"></div>'
    out = raw[:m.start()] + m.group(1) + _t(fc.get('track'), 60) + m.group(3) + m.group(4) + _t(fc.get('place'), 70) + m.group(6) + raw[m.end():]
    old_code = (ent.get('meal_code') or '').strip()
    new_code = _t(fc.get('code'), 6)
    if old_code:
        out = re.sub(r'(<text\b[^>]*>)%s(</text>)' % re.escape(old_code), lambda k: k.group(1) + new_code + k.group(2), out)
        # 그림 제목(화면 읽기 alt)의 견본 번호 「M11 · …」 → 이 끼니 번호(없으면 번호를 뺌)
        out = _TITLE.sub(lambda k: k.group(1) + re.sub(r'^\s*%s\s*·\s*' % re.escape(old_code), (new_code + ' · ') if new_code else '', k.group(2)) + k.group(3), out, count=1)
    # 그림 설명(desc)의 첫 문장은 견본 장면(「동지 날 한 그릇」 등)을 말한다 → 요리 이름으로 바꾸고 접시 묘사만 남긴다
    dish = ent.get('dish') if isinstance(ent.get('dish'), dict) else {}
    rest = re.split(r'(?<=\.)\s+', S(ent.get('drawn')).strip(), maxsplit=1)
    desc = '수채로 그린 %s(%s) 한 접시.%s' % (S(dish.get('ko')), S(dish.get('zh')), (' ' + rest[1]) if len(rest) > 1 else '')
    dd = fc.get('dish') if isinstance(fc.get('dish'), dict) else None
    if dd:
        out = _fill_dish(out, dd)
        desc = '수채로 그린 한 접시 — 비슷한 요리 그림(실제 요리: %s).' % re.sub(r'\s+', ' ', S(dd.get('ko') or dd.get('title'))).strip()[:40]
    out = _DESC.sub(lambda k: k.group(1) + escape(desc, quote=False) + k.group(3), out, count=1)
    # 손글씨 메모 · 각주: 견본 글은 견본 날짜·일정에 묶여 있다 → 기획 글로 바꾸고, 안 주면 비운다
    nl = _note_lines(fc.get('note'))
    slots = len(_NOTE_TEXT.findall(out))
    if len(nl) > slots:
        pack.warnings.append('음식 카드 %s: %s 그림의 메모 칸은 %d줄 — 넘친 %d줄(%s…)은 빠짐'
                             % (_t(b.get('id'), 20), fid, slots, len(nl) - slots, _t(nl[slots], 20)))
    notes = iter(nl)
    out = _NOTE_TEXT.sub(lambda k: k.group(1) + _t(next(notes, ''), 40) + k.group(3), out)
    out = _FOOT_TEXT.sub(lambda k: k.group(1) + _t(fc.get('foot'), 70) + k.group(3), out, count=1)
    wide = _too_wide(_note_lines(fc.get('note')), 'hand', 38, NOTE_W) + _too_wide([S(fc.get('foot'))], 'body', 15, FOOT_W)
    if wide:
        pack.warnings.append('음식 카드 %s: 그림 칸보다 긴 줄 %d개(%s) — 메모는 한 줄 약 18자 · 각주는 약 34자로 줄이세요'
                             % (_t(b.get('id'), 20), len(wide), _t(wide[0], 30)))
    if not _note_lines(fc.get('note')) and not S(fc.get('foot')).strip():
        pack.warnings.append('음식 카드 %s: note · foot 이 없어 그림의 손글씨 메모와 각주를 비움 — 이 끼니 글로 채우세요' % _t(b.get('id'), 20))
    # 같은 음식 그림을 두 번 넣으면 id 가 겹친다 → 두 번째부터 머리 글자를 바꾼다(원본 food_* 를 그대로 쓴 것도 센다)
    rid = ent.get('svg_root_id') or ''
    n = pack.card_ids.get(rid, 0) + (1 if fid in raw_foods else 0)
    pack.card_ids[rid] = pack.card_ids.get(rid, 0) + 1
    if n:
        out = re.sub(r'(?<![\w-])' + re.escape(rid) + r'-', '%sc%d-' % (rid, n + 1), out)
        out = out.replace('id="%s"' % rid, 'id="%sc%d"' % (rid, n + 1), 1)
    pack.count_insert(out)
    pack.used.append(('food_card:' + fid, True))
    return out


# ---------------------------------------------------------------- A41 점검(check_plan)
# LLM 이 쓴 JSON 은 칸 형식이 틀릴 수 있다(fields: null · id: [..]) → 점검이 죽지 않고 A41 문제로 알린다.
def _L(v):
    return v if isinstance(v, list) else []


def _D(v):
    return v if isinstance(v, dict) else {}


def _sid(v):
    return v if isinstance(v, str) else None


def _plain(h):
    return re.sub(r'\s+', '', re.sub(r'<[^>]+>', '', h if isinstance(h, str) else ''))


def _vis(h):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', S(h))).strip()


def _han_tokens(s):
    return [t for t in re.findall(r'[㐀-鿿]{2,}', s or '')]


_SKIP = re.compile(r'((?:[^\s·—,()]+\s)?[^\s·—,()]+)\s*(?:패스|빼고|빼기|건너뜀|안 시킴|시키지 않)')
_PARTICLE = re.compile(r'(?:은|는|이|가|을|를|도)$')


def _skipped_words(text):
    """「단 탕위안은 패스」 「튀김 곁들이는 빼고」 → 빼라고 한 낱말(2자 이상)."""
    out = []
    for m in _SKIP.finditer(text or ''):
        for w in m.group(1).split():
            w = _PARTICLE.sub('', w)
            if len(w) >= 2:
                out.append(w)
    return out


def a41_problems(plan, pack_dir):
    """그림 = 글 점검. 돌려줌: [(블록 id, 문제 한 줄)]. 비면 통과.
    - 팩 카드를 그대로(look · food) 쓰면 그 카드가 그려진 견본 장면·끼니와 같은 장면이어야 한다(그림 글자가 그 장면을 말함).
    - look_card 는 figure_only.usable 카드만 · food_card 는 그 요리(dish.zh)를 실제로 시키는 끼니에만(Must Order · 제목 · 1순위 글에 요리 한자).
    - food_card 메모·각주가 「○○는 패스/빼고」라고 한 것을 Must Order 가 시키면 모순."""
    cat = catalog(pack_dir)
    if not cat:
        return []
    out = []
    for s in _L(_D(plan).get('sections')):
        if not isinstance(s, dict) or s.get('type') != 'day':
            continue
        for b in _L(s.get('body')):
            if not isinstance(b, dict):
                continue
            bid = S(b.get('id'))[:40]
            if b.get('kind') == 'scene':
                if b.get('look_card') is not None:
                    lid = _sid(_D(b.get('look_card')).get('id'))
                    ent = cat['looks'].get(lid) if lid else None
                    if ent is None:
                        out.append((bid, 'look_card.id %r 가 catalog 에 없음(글자 하나여야 함)' % S(_D(b.get('look_card')).get('id'))[:40]))
                    elif not _D(ent.get('figure_only')).get('usable'):
                        out.append((bid, '%s 는 인물만 판을 쓸 수 없음(%s) — 다른 카드를 고른다' % (lid, ' · '.join(_L(_D(ent.get('figure_only')).get('why_not')))[:120])))
                    continue
                lid = _sid(b.get('look'))
                ent = cat['looks'].get(lid) if lid else None
                if ent and _D(ent.get('reuse')).get('scene_only'):
                    if _plain(b.get('line_html')) != _plain(ent.get('scene_line')):
                        out.append((bid, '%s 는 그림 글자가 견본 장면(%s) 전용 — 이 장면(%s)에 그대로 못 씀 · look_card(인물만 판)나 다른 그림'
                                    % (lid, S(ent.get('scene_line'))[:60], _vis(b.get('line_html'))[:60])))
            elif b.get('kind') == 'meal':
                flds = [f for f in _L(b.get('fields')) if isinstance(f, dict)]
                fields = ' '.join('%s %s' % (S(f.get('k')), S(f.get('v'))) for f in flds)
                text = '%s %s %s' % (S(b.get('title')), S(b.get('tags_html')), fields)
                if b.get('food_card') is not None:
                    fc = _D(b.get('food_card'))
                    fid = _sid(fc.get('id'))
                    ent = cat['foods'].get(fid) if fid else None
                    if ent is None:
                        out.append((bid, 'food_card.id %r 가 catalog 에 없음(글자 하나여야 함)' % S(fc.get('id'))[:40]))
                        continue
                    dish = _D(ent.get('dish'))
                    toks = _han_tokens(S(dish.get('zh')))
                    if toks and not any(t in text for t in toks):
                        out.append((bid, '%s 접시(%s)를 이 끼니 글이 시키지 않음 — 그 요리를 Must Order·1순위에 쓰거나 다른 그림'
                                    % (fid, S(dish.get('zh')))))
                    must = ' '.join(_vis(f.get('v')) for f in flds if 'must' in S(f.get('k')).lower())
                    card_txt = ' '.join(_vis(x) for x in _note_lines(fc.get('note')) + [S(fc.get('foot'))])
                    clash = sorted({w for w in _skipped_words(card_txt) if w in must})
                    if clash:
                        out.append((bid, '음식 카드 메모·각주는 「%s」를 빼라는데 Must Order 는 시킴 — 둘 중 하나로 맞춘다' % ' · '.join(clash)[:60]))
                    continue
                fid = _sid(b.get('food'))
                ent = cat['foods'].get(fid) if fid else None
                if ent and _D(ent.get('reuse')).get('scene_only'):
                    if _plain(b.get('title')) != _plain(ent.get('meal_title_v5')):
                        out.append((bid, '%s 는 그림 글자(%s)가 견본 끼니 전용 — 이 끼니에 그대로 못 씀 · food_card(TRACK·가게 줄 다시 그림)나 다른 그림'
                                    % (fid, ' · '.join(S(x) for x in _L(_D(ent.get('reuse')).get('scene_named_in_art')))[:80])))
    return out
