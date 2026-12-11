# -*- coding: utf-8 -*-
"""표지·목차·메타(front) · 한 장 요약(back) · 제철(season) · 라이너 노트(notes) · 차선책(alt) · 크레딧(credits)."""
import datetime as _dt
import re

from .text import (esc, nw, md, ko_md, dow, dotted, mmdd_dot, add_days, cut, strip_tags, safe_inline, won, won_range,
                   money_range, num, tmin, hm, DOW_EN, meal_alt)
from .brief import MAX_DAYS_BUILT

from . import itinerary

from .day import booking_ko, place_sources, josa_ro, season_fits, by_air, ride_short, by_car, hub_ride_text, sun_mark, city_day, edge_hubs, day_words



def time_gap(tz, date):
    """서울과의 시차(출발일 정오 기준 · 서머타임 반영) → 「서울보다 9시간 늦음」 · 「서울과 같음」 · 모르면 ''(계산값 · 지어내지 않음)."""
    import datetime as _dt
    from zoneinfo import ZoneInfo
    try:
        z = ZoneInfo(str(tz))
        t = _dt.datetime(date.year, date.month, date.day, 12)
        mins = int((z.utcoffset(t) - ZoneInfo('Asia/Seoul').utcoffset(t)).total_seconds() // 60)
        dst = bool(z.dst(t))
    except Exception:
        return ''
    if mins == 0:
        return '서울과 같음'
    h, m = divmod(abs(mins), 60)
    gap = ('%d시간' % h if h else '') + (' %d분' % m if m else '')
    return '서울보다 %s %s%s' % (gap.strip(), '늦음' if mins < 0 else '빠름', ' · 서머타임' if dst else '')


def _sun_glyph(mark):
    """sun_mark('일출 06:58' · '일몰 17:21') → 「☀ 06:58」 · 「☾ 17:21」(해돋이 날은 일출 · 261211 독립 검증 4차 여수)."""
    return ('☀ ' if mark.startswith('일출') else '☾ ') + mark.split(' ', 1)[-1]


def _stay_booking(pd, keys):
    """숙소 예약 칸 — 국내는 같은 말(「예약 방식 ⏳」)을 숙소마다 겹쳐 찍지 않는다(261211 ⑪ 제주 · 순천담양)."""
    vals = [cut(booking_ko(pd.places[k].get('booking')) or '예약 방식 ⏳', 30) for k in keys]
    if pd.cfg.get('domestic'):
        vals = list(dict.fromkeys(vals))
    return ' · '.join(vals)


def _span_end(cx):
    return cx.end_date


def nights_days(cx):
    T = cx.total
    return ('%d박 %d일' % (T - 1, T)) if T > 1 else '당일'


# ---------------------------------------------------------------- front
def front(cx):
    b, pd, trip = cx.brief, cx.pd, cx.brief['trip']
    N = len(b['days'])
    d0, d1 = cx.dates[0], cx.dates[-1]
    city = pd.meta.get('city') or pd.cfg.get('city')
    rel = trip['rel']
    headline_html = safe_inline(trip['headline']) if trip['headline'] else '%s의 <em>%d일</em>' % (esc(rel), N)
    star = cx.star
    sd = b['days'][star - 1]
    # 별 날이 첫날이면 같은 제목이 두 번 나오지 않게 마지막 날과 잇는다
    sd2 = sd if star > 1 or N == 1 else b['days'][-1]
    title = trip['title'] or ('%s, %s 그리고 %s' % (city, cut(b['days'][0]['title'], 16), cut(sd2['title'], 16)) if sd2 is not b['days'][0]
                              else '%s, %s' % (city, cut(b['days'][0]['title'], 16)))
    d1 = cx.end_date
    span = '%s–%s' % (dotted(d0), mmdd_dot(d1)) if cx.total > 1 else dotted(d0)
    meta_title = '%s — %s · %s' % (strip_tags(headline_html), title, span)
    meta = {'title': meta_title,
            'description': '%s %d월 %s 맞춤 여행서 · 출발 전 첫 판 · %s' % (city, d0.month, nights_days(cx), cx.today),
            'lang': 'ko'}
    nav = [{'href': '#back', 'html': '한눈에'}, {'href': '#season', 'html': '🌿 제철'}]
    for i, d in enumerate(cx.dates):
        nav.append({'href': '#d%d' % (i + 1), 'html': '<b>%d일</b>%s %s%s' % (i + 1, md(d), dow(d), ' ★★' if star == i + 1 else '')})
    nav += [{'href': '#notes', 'html': '예약 · 돈 · 짐'}, {'href': '#alt', 'html': '비 올 때 · 틀어질 때'}, {'href': '#credits', 'html': '출처'}]
    # 표지
    s0 = cx.sun[0]
    ssun = cx.sun[star - 1]
    si = cx.sun_item(star - 1)
    sp = (si or {}).get('place') or {}
    zh_star = sp.get('zh') or pd.cfg.get('city_zh')
    if pd.cfg.get('domestic') and re.search(r'[\u3400-\u9fff\uf900-\ufaff]', zh_star or ''):   # 국내 판 표지엔 한자 표기를 쓰지 않음(261211)
        zh_star = pd.cfg.get('city_zh')
    areas = []
    order = [star - 1] + [i for i in range(N) if i != star - 1]
    for i in order:
        for it in cx.items[i]:
            a = pd.cfg.get('areas', {}).get(((it['place'] or {}).get('area')) or '')
            if a and a not in areas:
                areas.append(a)
    place_line = ' · '.join(x for x in [pd.cfg.get('city_zh')] + areas[:1] if x)
    dl = s0['day_length_min']
    side = 'A' if star <= -(-N // 2) else 'B'
    sol = cx.solstice_day()
    if sol:
        k = sol
        foot = '그날 새벽' if N == 1 else '마지막 날 새벽' if k == N else '첫날 새벽' if k == 1 else '%d일째 새벽' % k
        badge = {'head': '冬至', 'lines': [md(cx.dates[k - 1]), pd.cfg['solstice']['time']], 'foot': foot}
    else:
        badge = {'head': pd.cfg.get('badge_sunset', '日落'), 'lines': [md(cx.dates[star - 1]), ssun['sunset']], 'foot': '★★ 날의 일몰'}
    cover = dict(pd.cfg.get('climate', {}))
    cover.update({
        'sr_title': meta_title,
        'svg_desk': ('cover_desk_plain' if trip['couple'] else 'cover_desk_scenery') + pd.cfg.get('cover_suffix', ''),
        'svg_mob': ('cover_mob_plain' if trip['couple'] else 'cover_mob_scenery') + pd.cfg.get('cover_suffix', ''),
        'headline_html': headline_html, 'title': esc(title),
        'dates': '%s — %s' % (dotted(d0), mmdd_dot(d1)) if cx.total > 1 else dotted(d0),
        'place_line': place_line,
        'sun_line': '☀ %s · ☾ %s · 낮 %dh %02dm' % (s0['sunrise'], s0['sunset'], dl // 60, dl % 60),
        'scene_line': '%s %s · %s %s · ↓ SIDE %s' % (mmdd_dot(cx.dates[star - 1]), DOW_EN[cx.dates[star - 1].weekday()], zh_star,
                                                     (si or {}).get('name') or '', side),
        'edition': ('첫 판 · %s' % cx.today) if _abroad(pd) else '%s-%02d%02d · 33⅓ R.P.M. · 첫 판 · %s' % (pd.cfg.get('city_code'), d0.month, d0.day, cx.today),
        'badge': badge, 'record_time': ssun['sunset'],
        'record_arc': 'SIDE %s · TRACK %d · %s %s · %s · 33⅓ R.P.M. ·' % (side, star, mmdd_dot(cx.dates[star - 1]), DOW_EN[cx.dates[star - 1].weekday()], zh_star),
        'seal': 'PRIVATE PRESSING · %s · %02d%02d ·' % (pd.cfg.get('city_en'), d0.month, d0.day),
    })
    if pd.meta.get('generic'):
        cover['city_mark'] = city_mark(cx)
    if (getattr(cx, 'theme', None) or {}).get('concept'):   # 여행별 테마 콘셉트 한 줄(261211) — 제목 아래 작은 줄
        cover['concept'] = cx.theme['concept']
    art = {'pack': ('공용 그림 · %s %s' if pd.meta.get('generic') else '오리지널 · %s %s') % (city, pd.meta.get('month')), 'fonts': pd.meta.get('fonts'), 'palette': pd.meta.get('palette')}
    return meta, nav, cover, art


def _is_cjk(s):
    return bool(s) and all(0x3040 <= ord(ch) <= 0x30ff or 0x3400 <= ord(ch) <= 0x9fff or 0xac00 <= ord(ch) <= 0xd7a3 for ch in s if not ch.isspace())


def city_mark(cx):
    """기본판 표지의 도시 표식 — 그림은 공용이어도 표지가 도시마다 달라지게 하는 것들(전부 계산 · 새 그림 없음).

    big = 현지 글자 도시 이름(한자 · 가나) 또는 영문 대문자 · sub = 위도 · 경도 · days = 날마다 들르는 곳을 실제 좌표로 찍은 별자리
    (0~1000 × 0~460 칸) · star = ★★ 날의 해 지는 곳 · hue = 도시 이름에서 정한 색조(도)."""
    pd = cx.pd
    local = (pd.cfg.get('city_zh') or '').strip()
    en = (pd.cfg.get('city_en') or '').strip()
    if _is_cjk(local) and len(local) <= 6:
        big, script = local, 'han'
    else:
        big, script = (en if en and en != 'TRAVEL' else local or pd.cfg.get('city') or '')[:18].upper(), 'lat'
    lat, lng = (pd.cfg.get('center') or [0, 0])[:2]
    sub = '%.2f°%s · %.2f°%s' % (abs(lat), 'N' if lat >= 0 else 'S', abs(lng), 'E' if lng >= 0 else 'W')
    # 별자리 — 공항·역은 빼고, 혼자 멀리 떨어진 점(근교 당일치기)은 나머지를 뭉개지 않게 뺀다
    days = []
    for its in cx.items:
        row = []
        for it in its:
            p = it.get('place') or {}
            if p.get('ll') and p.get('cat') != 'hub' and p.get('kind') != 'airport' and (not row or row[-1][0] != it['key']):
                row.append((it['key'], p['ll'][0], p['ll'][1]))
        days.append(row)
    pts = {k: (a, b) for row in days for k, a, b in row}
    out = {'big': big, 'script': script, 'sub': sub, 'days': [], 'star': None, 'hue': _hue(big + sub)}
    if len(pts) >= 3:
        import math
        la = sorted(v[0] for v in pts.values())[len(pts) // 2]
        lo = sorted(v[1] for v in pts.values())[len(pts) // 2]
        kx = math.cos(math.radians(la))
        dist = {k: math.hypot((v[1] - lo) * kx, v[0] - la) for k, v in pts.items()}
        med = sorted(dist.values())[len(dist) // 2] or 1e-6
        keep = {k for k, d in dist.items() if d <= 4 * med} if len(pts) > 4 else set(pts)
        if len(keep) >= 3:
            xs = [(pts[k][1] - lo) * kx for k in keep]
            ys = [pts[k][0] - la for k in keep]
            w, h = (max(xs) - min(xs)) or 1e-6, (max(ys) - min(ys)) or 1e-6
            sc = min(880 / w, 360 / h)
            ox, oy = 500 - (max(xs) + min(xs)) / 2 * sc, 230 + (max(ys) + min(ys)) / 2 * sc

            def xy(k):
                return [int(round(ox + (pts[k][1] - lo) * kx * sc)), int(round(oy - (pts[k][0] - la) * sc))]
            out['days'] = [[xy(k) for k, _, _ in row if k in keep] for row in days]
            si = cx.sun_item(cx.star - 1)
            if si and si.get('key') in keep:
                out['star'] = xy(si['key'])
    return out


def _hue(seed):
    """도시마다 다른 색조 — 이름과 좌표에서 정한다(같은 도시는 늘 같은 색)."""
    import hashlib
    return (-24, -16, -8, 0, 8, 16, 24)[int(hashlib.sha1(seed.encode('utf-8')).hexdigest(), 16) % 7]


# ---------------------------------------------------------------- back
WHY_HEAD = {'knee': '무릎이 편하게', 'no_oily': '기름진 것은 뺐습니다', 'no_crowd': '붐비는 때는 피했습니다', 'no_sweet': '단 것은 적게',
            'no_spicy': '맵지 않게', 'no_alcohol': '술 없이', 'photo': '사진은 해 질 녘에', 'kids': '아이 걸음에 맞춰'}
def _stay_line(cx):
    trip = cx.brief['trip']
    runs = []
    for k in trip['stay'][:max(1, cx.total - 1)]:
        if runs and runs[-1][0] == k:
            runs[-1][1] += 1
        else:
            runs.append([k, 1])
    txt = ' → '.join('%s %d박' % (esc((cx.pd.places.get(k) or {}).get('name') or k), c) for k, c in runs)
    if cx.total == 1:
        txt = '숙박 없음'
    return txt


def back(cx):
    b, pd, trip = cx.brief, cx.pd, cx.brief['trip']
    N = len(b['days'])
    d0, d1 = cx.dates[0], cx.dates[-1]
    lead = ('바라는 것 — %s. ' % esc(trip['wish'])) if trip['wish'] else ''
    lead += '날마다 해 지는 시각과 큰 장면 하나를 가운데 두고, 의뢰 조건을 먼저 지키도록 짰습니다.'
    if b['dropped']:
        lead += ' 이 판은 앞 %d일(%s–%s)을 자세히 짰습니다 — 그 뒤 날: %s.' % (
            N, md(cx.dates[0]), md(cx.dates[-1]), esc(' · '.join(cut(t, 16) for t in b['dropped'])))
    tracks = ''.join('<li><span class="tn">%d</span><span class="tt"><a href="#d%d">%s</a><small>%s</small></span><span class="tm">%s %s · %s</span></li>'
                     % (i + 1, i + 1, esc(d['title']), esc(cut(d['big'], 50) + ((' — ' + cut(d['mood'], 30)) if d['mood'] else '')), md(cx.dates[i]), dow(cx.dates[i]),
                        _sun_glyph(sun_mark(cx, i)))
                     for i, d in enumerate(b['days']))
    asm = '<span class="tag as">⚠ 가정</span>'
    visits = esc(trip['visits']) if trip['visits'] else '처음 %s' % asm
    dom = pd.cfg.get('domestic')
    t0 = cx.items[0][0]['ts'] if cx.items and cx.items[0] else ''
    if trip['flights']:
        fl = ' · '.join(esc(x) for x in (trip['flights']['out'], trip['flights']['back']) if x)
    elif dom and by_car(cx):   # 국내 자차: 오가는 편이 없다 — 집에서 떠나는 시각만 모름(첫 줄이 「출발」이면 그 시각 · 261211 독립 검증 4차 아산)
        it0 = cx.items[0][0] if cx.items and cx.items[0] else None
        fl = ('자차 — %s %s 출발' % (esc(t0), esc(it0['name']))) if (it0 and t0 and re.search(r'출발', it0.get('note') or '')) else '자차 — 출발 시각 ⏳'
    elif city_day(cx):         # 국내 당일 · 시내만 — 도시 사이 교통편이 없음
        fl = '시내 지하철 · 버스 — 교통카드'
    else:                      # 「첫날 오후 도착」을 짓지 않고 일정의 첫 · 끝 역 · 공항 · 터미널 시각을 쓴다(국내 · 해외 같은 함수)
        fl = _ride_assumed(cx, asm)[0]
    stay = _stay_line(cx) + ((' ' + asm) if (trip['stay_assumed'] and cx.total > 1) else '')   # 당일은 숙박 없음이 가정이 아님
    local = cx.local_cost()
    fx = pd.cfg.get('fx', {}).get('krw_per_unit')
    if trip['budget']:
        bud = '%s · 추정 · %s ⏳%s' % (nw('약 ' + won_range(*trip['budget'])), ride_short(cx), ' · 숙소 ⏳' if cx.total > 1 else '')
    else:
        bud = ('%s·숙소 별도 ⏳' % ride_short(cx)) if cx.total > 1 else '%s ⏳' % ride_short(cx)
    if local:
        bud += ' · 현지 비용 %s%s' % (nw(money_range(cx.sym, *local)), ('(≈ %s)' % won_range(local[0] * fx, local[1] * fx)) if fx else '')
    foods = []
    for d in b['days']:
        for ml in d['meals']:
            dz = (pd.foods.get(ml['dish']) or {}).get('dish', {}) if ml.get('dish') else {}
            foods.append(esc(cut(ml.get('dish_name') or dz.get('ko') or (ml['must'][0] if ml['must'] else (ml['title'] or '')), 16)))
    books = []
    for d in b['days']:
        for ml in d['meals']:
            p = pd.places.get(ml['p']) if ml['p'] else None
            if p and 'TO-BOOK' in (p.get('booking') or '') and p['name'] not in books:
                books.append(p['name'])
    now = '📞 %s — <a href="#notes">예약 마감표</a>' % esc(' · '.join(books[:5])) if books else '<a href="#notes">예약 마감표</a>'
    if re.fullmatch(r'\s*\d+\s*', str(trip['visits'] or '')):   # visits 에 수만 온 것(「· 1」)은 찍지 않는다(261211 국내 · 해외 첫 판 시험)
        visits = ''
    glance = [('동행', ('%s · %s' % (esc(trip['who']), visits)) if visits else esc(trip['who'])),
              ('날짜', '%s · %s%s' % (nw(('%s(%s) – %s(%s)' % (d0.isoformat(), dow(d0), cx.end_date.strftime('%m-%d'), dow(cx.end_date)))
                                         if cx.total > 1 else '%s(%s)' % (d0.isoformat(), dow(d0))),
                                     nights_days(cx), (' · 이 판은 앞 %d일' % N) if cx.total > N else '')),
              *([('시차', time_gap(pd.cfg.get('tz'), d0))] if (not dom and pd.cfg.get('tz') and time_gap(pd.cfg.get('tz'), d0)) else []),
              (_ride_word(cx), fl), ('숙소', stay), ('예산', bud),
              ('식사 흐름', ' → '.join(f for f in foods if f) or '⏳'),
              ('지금 할 일', now), ('비 오면', '날마다 비 판이 있습니다 — <a href="#alt">차선책</a>')]
    gl = ''.join('<dt>%s</dt><dd>%s</dd>' % (k, v) for k, v in glance)
    h = ['<div class="kick">한 장 요약 · 출발 전 첫 판</div>',
         '<div class="back-grid">\n<div>\n<h2 class="sheet-title">%d일, %d 트랙</h2>\n<p class="lead">%s</p>\n<ol class="tracks">%s</ol>\n</div>' % (N, N, lead, tracks),
         '<div>\n<h3>한눈 요약</h3>\n<dl class="glance">%s</dl>\n</div>\n</div>' % gl]
    if b['rules']:
        h.append('<h3>꼭 지킬 것 — 의뢰 조건</h3><div class="tblwrap"><table class="grid-t mini"><thead><tr><th>조건</th><th>기준</th><th>이렇게 지킵니다</th></tr></thead><tbody>%s</tbody></table></div>'
                 % ''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % tuple(esc(x) for x in r) for r in b['rules']))
    if b['risks']:
        h.append('<h3>미리 짚는 위험 %s</h3><div class="tblwrap"><table class="grid-t mini"><thead><tr><th>위험</th><th>판단 시각</th><th>그때 이렇게</th></tr></thead><tbody>%s</tbody></table></div>'
                 % ({1: '하나', 2: '둘', 3: '셋', 4: '넷'}.get(len(b['risks']), ''),
                    ''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % tuple(esc(x) for x in r) for r in b['risks'])))
    if b['ask']:
        h.append('<div class="ask" id="ask"><div class="k">BEFORE WE PRESS · 먼저 여쭐게요</div><ol>%s</ol><p>지금 판은 아래 가정으로 짰습니다. 답을 주시면 다음 판에서 고칩니다.</p></div>'
                 % ''.join('<li><b>%s</b></li>' % esc(q) for q in b['ask']))
    tl = pd.cfg.get('tag_lines', {})
    whys = [(WHY_HEAD.get(t), tl.get(t)) for t in trip['tags'] if t != 'knee' and WHY_HEAD.get(t) and tl.get(t)]
    if 'knee' in trip['tags']:
        whys.insert(0, (WHY_HEAD['knee'], '장소 사이는 차로 옮기고, 걷는 곳은 날마다 한두 곳으로 줄였습니다.'))
    if whys:
        h.append('<div class="why">%s</div>' % ''.join('<div><b>%s</b>%s</div>' % (esc(a), esc(c)) for a, c in whys[:3]))
    legend = '읽는 법 — 📞 지금 예약 · 🚶 예약 없이 · ⏳ 확인할 것 · ⛔ 이 메뉴는 빼기 · 🌿 제철(누르면 제철 지면)'
    if 'no_oily' in trip['tags']:
        legend += ' · ⛔ 기름·튀김은 뺌'
    h.append('<p class="small muted">%s</p>' % legend)
    assume = list(b['assume'])
    if not assume:
        if not trip['flights'] and not (dom and (by_car(cx) or city_day(cx))):
            assume.append(_ride_assumed(cx)[1])
        if trip['stay_assumed'] and cx.total > 1:   # 당일은 숙박 없음이 가정이 아님(261212 독립 검증: 「숙소 미정 → 숙박 없음으로 가정」)
            sl = strip_tags(_stay_line(cx))
            assume.append('숙소 미정 → %s%s 가정' % (sl, josa_ro(sl)))
        if not trip['visits']:
            assume.append('이 도시는 처음이라고 가정')
    app = []
    if assume or b['ask']:
        inner = '<div id="assume">'
        if assume:
            inner += '<table><thead><tr><th>#</th><th>정한 것</th></tr></thead><tbody>%s</tbody></table>' % ''.join(
                '<tr><td>%d</td><td>%s</td></tr>' % (i + 1, esc(a)) for i, a in enumerate(assume))
        if b['ask']:
            inner += '<h4>여쭤볼 것</h4><ol>%s</ol>' % ''.join('<li>%s</li>' % esc(q) for q in b['ask'])
        inner += '</div>'
        app.append({'title': '⚠ 가정 · 여쭤볼 것', 'html': inner})
        cx.has_assume = True
    return {'type': 'sheet', 'id': 'back', 'cls': ['back'], 'style': '', 'html': '\n'.join(h), 'appendix': app}


# ---------------------------------------------------------------- season
def _in_range(d, frm, to):
    md_ = (d.month, d.day)
    a = tuple(int(x) for x in frm.split('-'))
    z = tuple(int(x) for x in to.split('-'))
    return a <= md_ <= z


def _avoided(cx, e):
    """손님이 빼 달라고 한 재료(trip.avoid)의 제철 항목인가 — 계산 항목(해 · 달 · 절기)은 해당 없음."""
    if not getattr(cx, 'avoid', None) or e.get('computed'):
        return False
    return bool(cx.avoid.search(re.sub(r'<[^>]*>', ' ', '%s %s %s' % (e.get('h3') or '', e.get('short') or '', e.get('text') or ''))))


def pick_season(cx):
    """실릴 제철 id(날 지면이 링크를 걸기 전에 정함)."""
    pd = cx.pd
    used = set()
    for its in cx.items:
        for it in its:
            used |= set((it['place'] or {}).get('season') or [])
    out = []
    for e in pd.cfg.get('season', []):
        if not any(_in_range(d, e['from'], e['to']) for d in cx.dates):
            continue
        if e.get('computed') == 'solstice' and not cx.solstice_day():
            continue
        if e.get('computed') == 'moon' and not _moon_text(cx)[1]:
            continue
        if _avoided(cx, e):
            continue
        if e.get('always') or e['id'] in used or e.get('text'):
            out.append(e)
    return out[:9]


MOON_NEAR = 2      # 보름 앞뒤 이 날 수 안일 때만 달 항목을 싣는다(멀면 달이 작거나 늦게 떠 장면이 안 됨)


def _moon_text(cx):
    """보름이 여행 안이면 「보름달」 · 여행 끝 바로 뒤(2일 안)면 「거의 찬 달」 · 여행 시작 바로 앞이면 「막 기운 달」 · 아니면 싣지 않음."""
    fm = cx.pd.cfg.get('full_moon') or {}
    if not fm:
        return '', ''
    d = _dt.date.fromisoformat(fm['date'])
    s, e = cx.dates[0], cx.dates[-1]
    if s <= d <= e:
        k = (d - s).days + 1
        note = (fm.get('note') or '').strip()
        return '보름달', '%s %s(현지)이 보름 — 여행 %d일째입니다.%s' % (nw(md(d)), fm['time'], k, (' %s.' % note) if note else '')
    if e < d and (d - e).days <= MOON_NEAR:
        return '거의 찬 달', '보름(%s) 바로 앞이라 밤마다 거의 둥근 달이 뜹니다.' % nw(md(d))
    if s > d and (s - d).days <= MOON_NEAR:
        return '막 기운 달', '보름(%s)을 막 지나 해 진 뒤 조금 늦게 둥근 달이 떠오릅니다.' % nw(md(d))
    return '', ''


def season(cx):
    pd = cx.pd
    items = []
    for e in cx.season_list:
        h3, text = e['h3'], e.get('text', '')
        if e.get('computed') == 'shortday':
            rs = [s['sunrise'] for s in cx.sun]
            ss = [s['sunset'] for s in cx.sun]
            dl = min(s['day_length_min'] for s in cx.sun)
            r = lambda xs: nw(min(xs) if min(xs) == max(xs) else '%s–%s' % (min(xs), max(xs)))
            text = '일출 %s · 일몰 %s · 낮 %s · 해는 %s°로 집니다. 날마다 해 지는 자리를 하나씩 둡니다.' % (
                r(rs), r(ss), nw('%d시간 %d분' % (dl // 60, dl % 60)), cx.bearing)
        elif e.get('computed') == 'solstice':
            k = cx.solstice_day()
            sol = pd.cfg['solstice']
            d = cx.dates[k - 1]
            text = '%s · %s. 여행 %d일째 새벽입니다. 탕위안을 먹는 날 — %s' % (
                '<b class="nw">%s %s</b>' % (ko_md(d), sol['time']), sol['lunar'], k,
                '단 것을 적게 드시니 <b>짠 탕위안</b>으로.' if 'no_sweet' in cx.brief['trip']['tags'] else '짠 탕위안·단 탕위안 가운데 고릅니다.')
        elif e.get('computed') == 'moon':
            h3, text = _moon_text(cx)
            if not text:
                continue
        meet = []
        for i, its in enumerate(cx.items):
            names = []
            for it in its:
                no = (cx.brief['days'][i]['meals'][it['meal']].get('no') or '') if it['meal'] is not None else ''
                if (e['id'] in ((it['place'] or {}).get('season') or []) and (it['place'] or {}).get('cat') != 'hub'
                        and season_fits(cx, e['id'], cx.dates[i], no)):
                    nm = cut(re.sub(r'\(.*?\)', '', it['name']).strip(), 16)
                    if nm not in names:
                        names.append(nm)
            if names and e.get('computed') not in ('shortday', 'moon'):
                meet.append('<a href="#d%d">%d일째</a> %s' % (i + 1, i + 1, esc(' · '.join(names[:2]))))
        if meet:
            text += '<br><span class="small">이번 여행에서 만나는 곳 — %s</span>' % ' · '.join(meet[:4])
        items.append('<div class="sz" id="%s"><h3>%s</h3><p>%s</p><details class="src"><summary>출처</summary>%s</details></div>'
                     % (e['id'], h3, text, esc(e.get('src', ''))))
    N = len(cx.dates)
    html = ('<div class="kick">%s</div>\n<h2 class="sheet-title">이 %d일에만 있는 것</h2>\n<p class="lead">%s</p>\n<div class="sz-list">\n%s\n</div>'
            % ('이 시기 이 땅에서만' if _abroad(pd) else 'Obi Notes · 이 시기 이 땅에서만', N, pd.cfg.get('season_lead', ''), '\n'.join(items)))
    unused = [e for e in pd.cfg.get('season', []) if e not in cx.season_list and e.get('text') and any(_in_range(d, e['from'], e['to']) for d in cx.dates)
              and not _avoided(cx, e)]
    app = []
    if unused:
        app.append({'title': '이번엔 쓰지 않은 제철',
                    'html': '<div class="sz-list">%s</div>' % ''.join('<div class="sz unused"><h3>%s</h3><p>%s</p></div>' % (e['h3'], e['text']) for e in unused)})
    return {'type': 'sheet', 'id': 'season', 'cls': ['obi'], 'style': '', 'html': html, 'appendix': app}


# ---------------------------------------------------------------- notes
def notes(cx):
    b, pd, trip = cx.brief, cx.pd, cx.brief['trip']
    today = _dt.date.fromisoformat(cx.today)
    start = cx.dates[0]
    h = ['<div class="kick">LINER NOTES · 출발 전에 읽는 면</div>', '<h2 class="sheet-title">라이너 노트 — 예약 · 돈 · 짐 · 연락처</h2>']
    if b['dropped']:
        h.append('<div class="box">그림 기획서는 %d일까지입니다 — 그 뒤 날: %s. 다음 판에서 따로 짭니다.</div>' % (MAX_DAYS_BUILT, esc(' · '.join(cut(t, 20) for t in b['dropped']))))
    # 국내: 「에」를 날짜 덩어리 안에 붙여 글만 뽑아 읽을 때 「(금) 에」로 벌어지지 않게(261211)
    asof = nw('%s(%s)에' % (cx.today, dow(today))) if pd.cfg.get('domestic') else nw('%s(%s)' % (cx.today, dow(today))) + '에'
    h.append('<div class="box asof"><b>기준 시각</b> — 이 판은 %s 만들었습니다. 가게 영업·%s 시간표는 바뀔 수 있어 출발 전 다시 확인합니다.</div>'
             % (asof, ride_short(cx)))
    # 날짜별 한 줄 — 출발 전 전체 흐름(계산 값: 일몰 · 이동 횟수 · 걸음 추정)
    flow = []
    for i, d in enumerate(b['days']):
        moves = itinerary.day_moves(cx.legs[i], cx.leads[i] if i < len(getattr(cx, 'leads', [])) else None)[0]

        flow.append('<tr><td class="nw"><a href="#d%d">%s</a></td><td>%s</td><td>%s</td><td class="nw">%s</td><td class="nw">이동 %d회 · ≈%s보</td></tr>'
                    % (i + 1, ko_md(cx.dates[i]), esc(cut(d['title'], 24)), esc(cut(d['big'], 30)), sun_mark(cx, i), moves, num(cx.steps[i])))
    h.append('<h3>날짜별 한 줄</h3><div class="tblwrap"><table class="grid-t mini"><thead><tr><th>날짜</th><th>트랙</th><th>큰 장면</th><th>해</th><th>움직임(추정)</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(flow))
    rows = []

    def due(days_before):
        d = add_days(start, -days_before)
        return ('🔥', '오늘 바로') if d <= today else ('⚠' if (d - today).days <= 7 else '✅', cx.gen_date(d))

    hub = hub_ride_text(cx) if (pd.cfg.get('domestic') and not trip['flights'] and not by_car(cx)) else None
    if hub:   # 국내 · 일정에 역 · 공항 · 터미널 시각이 있으면 「아직 미정」이 아니라 그 시각에 맞는 표를 잡을 일
        st, when = due(7)
        rows.append((st, '<b>%s</b> %s' % (_ride_word(cx), hub), when, '항공사 앱에서 이 시각에 맞는 편 예매 ⏳' if _by_air(cx) else '코레일 · 버스 앱에서 이 시각에 맞는 표 예매 ⏳'))
    elif not trip['flights'] and not by_car(cx) and not city_day(cx):   # 자차 · 시내 당일은 미리 정할 표가 없다
        rows.append(('🔥', '<b>%s</b> — 아직 미정' % _ride_word(cx), '오늘 바로', '%s 정해지면 %s 다시 맞춥니다' % ('편명·시각이' if _by_air(cx) else '열차 · 버스 시각이', '오가는 시각을' if cx.total == 1 else '첫날·마지막 날을')))
    elif trip['flights']:
        rows.append(('⚠', '<b>%s</b> %s' % (ride_short(cx), esc(' · '.join(x for x in (trip['flights']['out'], trip['flights']['back']) if x))), '좌석 확인', '항공사 앱에서 시간표 재확인 ⏳' if by_air(cx) else '코레일 · 버스 앱에서 시간표 재확인 ⏳'))
    stays = []
    for k in trip['stay']:
        if k not in stays:
            stays.append(k)
    if stays and len(cx.dates) > 1:
        names = ' · '.join(esc(pd.places[k]['name']) for k in stays if k in pd.places)
        rows.append(('🔥' if trip['stay_assumed'] else '⚠', '<b>숙소</b> %s%s' % (names, ' — 가정' if trip['stay_assumed'] else ''), '오늘 바로' if trip['stay_assumed'] else '예약 확인',
                     esc(_stay_booking(pd, [k for k in stays if k in pd.places]))))
    seen = set()
    for i, d in enumerate(b['days']):
        for ml in d['meals']:
            p = pd.places.get(ml['p']) if ml['p'] else None
            if not p or (ml['p'], i) in seen:
                continue
            seen.add((ml['p'], i))
            bk = p.get('booking') or ''
            if 'TO-BOOK' not in bk:
                continue
            st, when = due(14 if '2주' in bk else 7)
            rows.append((st, '<b>%s</b> %s %s · %d인' % (esc(p['name']), md(cx.dates[i]), ml['t'], trip['party']), when,
                         esc(cut(booking_ko(bk), 40)) + ((' · ☎ ' + esc(p['phone'])) if p.get('phone') else '')))
    car_days = [md(cx.dates[i]) for i, d in enumerate(b['days']) if d['move'] == 'car']
    if car_days:
        st, when = due(7)
        rows.append((st, '대절 차 %s' % ' · '.join(car_days), when, '업체·요금 ⏳ — 숙소 컨시어지에 견적 요청'))
    for st, what, rng, how in pd.cfg.get('entry_rows', []):
        a = add_days(start, -3)
        z = add_days(start, -1)
        rng = rng.replace('{start-3}', cx.gen_date(a)).replace('{start-1}', cx.gen_date(z))
        rows.append((st, what, rng, esc(how)))
    h.append('<h3>예약 마감표</h3><p class="small">🔥 오늘 바로 · ⚠ 일주일 안 · ✅ 여유 있음</p>')
    h.append('<div class="tblwrap"><table class="grid-t"><thead><tr><th>상태</th><th>무엇</th><th>언제까지</th><th>어떻게 · 비고</th></tr></thead><tbody>%s</tbody></table></div>'
             % ''.join('<tr><td>%s</td><td>%s</td><td class="nw">%s</td><td>%s</td></tr>' % r for r in rows))
    pend = [(n, sorted(set(v), key=v.index)) for n, v in sorted(cx.pending.items()) if v]
    if pend:
        h.append('<h3 id="pending">확인할 것 ⏳ — 예약하면서 한 번에</h3><div class="tblwrap"><table class="grid-t mini"><tbody>%s</tbody></table></div>'
                 % ''.join('<tr><th class="nw">%d일</th><td>%s</td></tr>' % (n, esc(' · '.join(v[:8]))) for n, v in pend))
    first = cx.items[0][:4]
    if first:
        h.append('<h3>출발 당일 흐름 — %s</h3><ol class="flow">%s</ol>' % (ko_md(start), ''.join(
            '<li><b>%s</b> %s%s</li>' % (it['ts'], esc(it['name']), (' — ' + esc(it['note'])) if it['note'] else '') for it in first)))
    last = cx.items[-1] if len(cx.items) > 1 and cx.total == len(cx.items) else []   # 앞 5일만 찍은 긴 여행은 마지막 날이 아님
    if last:
        h.append('<h3>마지막 날 흐름 — %s</h3><ol class="flow">%s</ol><p class="small">체크아웃 뒤 큰 짐은 숙소에 맡기고, %s 가기 전에 찾습니다.</p>' % (ko_md(cx.dates[-1]), ''.join(
            '<li><b>%s</b> %s%s</li>' % (it['ts'], esc(it['name']), (' — ' + esc(it['note'])) if it['note'] else '') for it in last[:6]), '공항' if _by_air(cx) else '역 · 터미널'))
        if by_car(cx):
            h[-1] = h[-1].replace('체크아웃 뒤 큰 짐은 숙소에 맡기고, 역 · 터미널 가기 전에 찾습니다.', '체크아웃 때 큰 짐은 차에 실어 두고 가볍게 다닙니다.')
    chk = list(pd.cfg.get('leave_checklist', []))
    if pd.cfg.get('domestic') and _by_air(cx):   # 국내: 비행기로 오갈 때만 탑승 신분증 줄(261211)
        chk = ['신분증(숙소 체크인 · 비행기 탑승)' if x == '신분증(숙소 체크인)' else x for x in chk]
    elif pd.cfg.get('domestic') and cx.total == 1:   # 국내 당일 · 숙박 없음 — 체크인 신분증 줄 없음(261211 독립 검증 4차 아산 · 서울)
        chk = [x for x in chk if x != '신분증(숙소 체크인)']
    d1look = b['days'][0].get('look')
    each1 = (d1look or {}).get('each') or next((d['look']['each'] for d in b['days'] if (d.get('look') or {}).get('each')), None)
    if each1:   # 일행 한 세트 글의 신발(그림 신발이 일행 신발과 다름 · 261211 독립 검증 4차 인제 「코랄 트레일 운동화」)
        from .day import each_shoes
        if each_shoes(each1):
            chk.append('%s — 신발 가방 맨 위' % each_shoes(each1))
    elif d1look:
        from ..cards import _short
        shoes = _short(((pd.looks.get(d1look['card']) or {}).get('woman') or {}).get('shoes') or '')
        if shoes:
            chk.append('%s — 신발 가방 맨 위' % shoes)
    h.append('<div class="box"><b>나서기 직전</b><ul class="chk">%s</ul></div>' % ''.join('<li>%s</li>' % esc(x) for x in chk))
    fx = pd.cfg.get('fx', {})
    rate = fx.get('krw_per_unit')
    table = ' · '.join(nw('%s ≈ %s' % (money_range(cx.sym, v, v), won(v * rate))) for v in (100, 500, 1000, 5000)) if rate else '환율 ⏳'
    boxes = [x.replace('{fx_as_of}', esc(fx.get('as_of', '⏳'))).replace('{fx_src}', esc(fx.get('src', ''))).replace('{fx}', str(rate or '⏳')).replace('{fx_table}', table)
             for x in pd.cfg.get('money_boxes', [])]
    local = cx.local_cost()
    per = [(cx.dates[i], d['cost']) for i, d in enumerate(b['days'])]
    boxes.append('<b>%d · 날짜별 현지 비용(추정)</b><table class="grid-t mini"><tbody>%s</tbody></table><span class="small">%s·숙소는 넣지 않았습니다. 금액이 없는 날은 ⏳.</span>'
                 % (len(boxes) + 1, ''.join('<tr><td>%s</td><td class="nw">%s</td></tr>' % (ko_md(d), money_range(cx.sym, *c) if c else '⏳') for d, c in per), ride_short(cx)))
    tot = '1인 합계' if (pd.cfg.get('domestic') and trip['party'] == 1) else '동행 합계'   # 국내 혼자 여행은 「동행」이 아님(261211)
    if trip['budget'] or local:
        rows2 = ['<tr><th>%s</th><td>⏳</td></tr>' % _ride_word(cx)] + (['<tr><th>숙소</th><td>⏳</td></tr>'] if cx.total > 1 else [])
        if local:
            rows2.append('<tr><th>현지 비용(날마다 합)</th><td class="nw">%s%s</td></tr>' % (money_range(cx.sym, *local), (' ≈ ' + won_range(local[0] * rate, local[1] * rate)) if rate else ''))
        boxes.append('<b>%d · 예산</b><br/>%s<table class="grid-t mini"><tbody>%s</tbody></table>'
                     % (len(boxes) + 1, ('%s %s · 추정 · 근거: 일반 시세' % (tot, nw('약 ' + won_range(*trip['budget'])))) if trip['budget'] else '%s ⏳' % tot, ''.join(rows2)))
    h.append('<h3 id="money">돈</h3><div class="money-grid">%s</div>' % ''.join('<div class="box">%s</div>' % x for x in boxes))
    con = [list(r) for r in pd.cfg.get('contacts', [])]
    for k in (stays if cx.total > 1 else []):   # 당일 — 출발지(집)는 연락처가 아님
        p = pd.places.get(k)
        if p:
            con.append([esc(p['name']), esc(p.get('phone') or '⏳'), esc(p.get('address') or '예약 때 받기')])
    h.append('<h3 id="contacts">연락처</h3><div class="tblwrap"><table class="grid-t"><tbody>%s</tbody></table></div>'
             % ''.join('<tr><th>%s</th><td class="nw">%s</td><td>%s</td></tr>' % tuple(r) for r in con))
    prep = [list(r) for r in pd.cfg.get('prep_rows', [])]
    for t in trip['tags']:
        v = pd.cfg.get('tag_prep', {}).get(t)
        if v:
            prep.append([v, '의뢰 조건'])
    # 짐 — 챙길 것(근거 한 줄씩) + 날마다 옷(브리프 「옷」 칸)
    wear = [(cx.dates[i], d['screen'][3]) for i, d in enumerate(b['days']) if d['screen'][3] and d['screen'][3] != '—']
    pk = '<h3 id="pack">짐 — 챙길 것</h3><div class="tblwrap"><table class="grid-t mini"><thead><tr><th>물건</th><th>왜</th></tr></thead><tbody>%s</tbody></table></div>' % (
        ''.join('<tr><td>%s</td><td>%s</td></tr>' % (esc(a), esc(re.sub(r'\s*✔', '', c))) for a, c in prep))
    if wear:
        pk += '<div class="box"><b>날마다 옷</b> — %s · %s<table class="grid-t mini"><tbody>%s</tbody></table></div>' % (
            esc(pd.cfg.get('climate_mob') or pd.cfg.get('climate', {}).get('climate_mob', '')), esc(pd.cfg.get('climate', {}).get('climate_note', '')) if isinstance(pd.cfg.get('climate'), dict) else '',
            ''.join('<tr><td class="nw">%s</td><td>%s</td></tr>' % (ko_md(d), esc(w)) for d, w in wear))
    h.insert(len(h) - 1, pk)
    app = [] if pd.cfg.get('domestic') else [{'title': '들고 나고 — 반입 · 면세',   # 국내 여행엔 반입 · 면세 칸 없음
            'html': '<div class="box">%s</div>' % re.sub(r'\s*[✔✓]', '', pd.cfg.get('carry_rules', ''))}]
    return {'type': 'sheet', 'id': 'notes', 'cls': ['notes'], 'style': '', 'html': '\n'.join(h), 'appendix': app}



def _by_air(cx):
    return by_air(cx)


def _ride_assumed(cx, asm=''):
    """오가는 편이 없을 때 → (한눈 요약 줄 HTML, 가정 목록 글). 국내 · 해외 모두 일정의 첫 · 끝 역 · 공항 · 터미널 시각을 쓴다 —
    해외만 「첫날 오후 도착 · 마지막 날 오후 출발」 고정 문구가 남아 08:00 공항 도착 판에도 찍히던 것(261212 독립 검증 아부다비 · 카헤티)."""
    t0 = cx.items[0][0]['ts'] if cx.items and cx.items[0] else ''
    if cx.pd.cfg.get('domestic'):
        hub = hub_ride_text(cx)
    else:   # 해외: 첫 공항 · 역은 늘 도착 · 끝 공항 · 역은 도착 뒤 출국(국내의 「집 쪽 역」 판단을 쓰지 않음)
        a, z = edge_hubs(cx)
        hub = None
        d1, dz = day_words(cx)
        if a or z:
            one = ('%s%s %s 도착' % (d1, hm(a['t']), esc(a['name']))) if a else '%s도착 시각 ⏳' % d1
            zt = (('≈' + hm(z['late_t'])) if z.get('late_t') is not None else hm(z['t'])) if z else ''
            two = ('%s%s %s 도착 뒤 출발' % (dz, zt, esc(z['name']))) if z else '%s출발 시각 ⏳' % dz
            hub = '%s · %s(예정 · %s ⏳)' % (one, two, '편명' if _by_air(cx) else '표')
    d1 = day_words(cx)[0]
    if cx.pd.cfg.get('domestic'):
        line = hub or ('미정 — %s%s 첫 일정에 맞춰 도착으로 가정 %s · %s' % (d1, esc(t0) or '⏳', asm, '편명 ⏳' if _by_air(cx) else '기차 · 버스 시각 ⏳'))
    else:
        tail = ' · 편명 ⏳' if _by_air(cx) else (' · 출발 시각 ⏳' if by_car(cx) else ' · 기차 · 버스 시각 ⏳')
        line = ('미정 — %s %s' % (hub, asm)) if hub else \
            ('미정 — 첫날 %s 첫 일정에 맞춰 도착 · 마지막 날(%s) 출발 시각 ⏳ %s%s' % (esc(t0) or '⏳', md(cx.end_date), asm, tail))
    said = ('%s 편 미정 → 일정대로 %s' % (_ride_word(cx), strip_tags(hub))) if hub \
        else '%s 미정 → %s%s 첫 일정에 맞춰 도착으로 가정' % (_ride_word(cx), d1, t0 or '⏳')
    return line, said


def _ride_word(cx):
    return '항공' if _by_air(cx) else ('교통(자차)' if by_car(cx) else '교통(시내)' if city_day(cx) else '교통(기차 · 버스)')

# ---------------------------------------------------------------- alt
def alt(cx):
    b, pd = cx.brief, cx.pd
    h = ['<div class="kick">ALTERNATE TAKES · 차선책 지도</div>', '<h2 class="sheet-title">일이 틀어지면 — 신호별로 한눈에</h2>',
         '<p class="lead">%s</p>' % esc(pd.cfg.get('rain_rule_lead', ''))]
    dec = b['decide'] or b['risks']
    if dec:
        heads = ('시각 · 날', '신호', '결정') if b['decide'] else ('위험', '판단 시각', '그때 이렇게')
        h.append('<h3>현장 결정표</h3><div class="tblwrap"><table class="grid-t mini"><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>'
                 % (''.join('<th>%s</th>' % x for x in heads), ''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % tuple(esc(x) for x in r) for r in dec)))
    sig = []
    for d in b['days']:
        for k, _ in d['alt']:
            if k not in sig:
                sig.append(k)
    sig.sort(key=lambda k: (0 if k.startswith('비') else 1))
    dom = pd.cfg.get('domestic')
    # 글 대안(한 사람 메뉴 · 조건 글)은 「식당 자리 없음」이 아님 — 그날 차선책과 같은 판단(meal_alt · 261211 독립 검증 3차 전주)
    has_backup = [any((meal_alt(ml, pd.places, dom) or ('',))[0] == 'place' for ml in d['meals']) for d in b['days']]
    if any(has_backup) and '식당 자리 없음' not in sig:
        sig.append('식당 자리 없음')
    sig = sig[:8]
    head = ''.join('<th>%s%s</th>' % (md(cx.dates[i]), ' ★★' if cx.star == i + 1 else '') for i in range(len(b['days'])))
    rows = []
    for k in sig:
        cells = []
        for i, d in enumerate(b['days']):
            v = dict(d['alt']).get(k)
            if k == '식당 자리 없음' and not v:
                alts = [(pd.places.get(ml['alt']) or {}).get('name') or ml['alt'] for ml in d['meals']
                        if (meal_alt(ml, pd.places, dom) or ('',))[0] == 'place']

                v = ' · '.join(alts)
            c = esc(v) if v else '—'
            if k.startswith('비') and v:
                c += ' <a href="#d%d-rain">→</a>' % (i + 1)
            cells.append('<td>%s</td>' % c)
        rows.append('<tr><th>%s</th>%s</tr>' % (esc(k), ''.join(cells)))
    if rows:
        h.append('<div class="tblwrap"><table class="grid-t alt-map"><thead><tr><th>신호</th>%s</tr></thead><tbody>%s</tbody></table></div>' % (head, ''.join(rows)))
    return {'type': 'sheet', 'id': 'alt', 'cls': [], 'style': '', 'html': '\n'.join(h)}


# ---------------------------------------------------------------- credits
DATA_NOTICE = '입력하신 여행 내용(요청 · 취향 · 바뀐 사항)은 더 나은 일정을 위해 저장해 활용합니다. 이름 · 연락처 · 여권 · 카드 번호 같은 식별 정보는 걸러 내고 저장합니다.'


def _no_air(x):
    """항공편이 없는 판: 「항공사」 → 「교통편」 · 받침이 없어지니 뒤 조사 「와」도 「과」로(「교통편와」 오류 261211)."""
    return x.replace('항공사와', '교통편과').replace('항공사', '교통편').replace('항공 시간표', '교통 시간표')


# 현지 글자(한자 · 가나)가 판에 있을 때만 실제로 쓰이는 서체 — 없으면 서체 줄에 올리지 않는다(261211 해외 첫 판 시험:
# 방콕 · 시드니 · 뉴욕 판에 「Noto Serif TC 한자 · 가나」).
HAN_ONLY_FONTS = ('Noto Serif TC', 'LXGW WenKai TC')


def _font_line(c, han=True):
    """서체 한 줄 — 설계한 서체의 원래 이름(굵기 숫자 뺌)과 라이선스만. 바꾼 이름(Casa …)은 내지 않는다.
    han=False(판에 한자 · 가나가 없음)면 한자 · 가나에만 쓰이는 서체는 뺀다."""
    names = []
    for r in c.get('font_rows', []):
        n = re.sub(r'(\s+[\d/]+)+$', '', str(r[1] if len(r) > 1 else '')).strip()
        if n and not han and n in HAN_ONLY_FONTS:
            continue
        if n and n not in names:
            names.append(n)
    return ('글꼴: %s — 모두 SIL Open Font License 1.1' % ' · '.join(names)) if names else ''


def theme_count(n):
    from .theme import KO_COUNT
    return KO_COUNT.get(n, str(n))


def _abroad(pd):
    """기본판 해외 판인가 — 손님 화면 정리(261211 해외 검증 ③)는 여기만 · 국내 판 · 완성 자료(타이베이)는 그대로."""
    return bool(pd.meta.get('generic')) and not pd.cfg.get('domestic')


ART_MAKING = ('매체', '빛', '구도')    # 그림 제작 지시(만드는 쪽 말) — 해외 판 크레딧에서 뺌


def credits(cx):
    pd = cx.pd
    c = pd.cfg.get('credits', {})
    dom = pd.cfg.get('domestic')
    abroad = _abroad(pd)
    # 261211 국내 · 해외 첫 판 시험: 손님 말로 · 빈 「만든 곳」 자리 · 내부 점검표 · 서체 이름 바꿈 설명은 내지 않는다
    ed = '첫 판 · %s — 출발 전에 만든 판입니다.%s' % (
        cx.today, (' <a href="#assume">가정 · 질문</a>에 답을 주시면 다음 판에서 고칩니다.' if cx.has_assume else ' 바꿀 것을 알려 주시면 다음 판에서 고칩니다.'))
    maker = (c.get('maker') or '').strip()
    rows = ([('만든 곳', esc(maker))] if maker else []) + [
        ('판', ed), ('콘셉트 씨앗', esc(c.get('seed', ''))), ('그림 제작 방식', esc(c.get('making', '')))]
    th = getattr(cx, 'theme', None) or {}
    fonts_line = _font_line(c, han=True if dom or th.get('font') in HAN_ONLY_FONTS else getattr(cx, 'han_used', True))   # 국내 판 서체 줄은 그대로(지금 동작 유지)
    art_rows = [x for x in c.get('art_rows', []) if not (abroad and x and x[0] in ART_MAKING)]
    concept_row = ('<tr class="th-concept"><th>콘셉트</th><td>%s</td></tr>' % esc(th['concept'])) if th.get('concept') else ''   # 테마 콘셉트는 손님 말 그대로(261211)
    h = ['<div class="kick">CREDITS · COLOPHON</div><h2 class="sheet-title">크레딧</h2>',
         '<div class="tblwrap"><table class="grid-t"><tbody>%s</tbody></table></div>' % ''.join('<tr><th>%s</th><td>%s</td></tr>' % r for r in rows),
         '<h3>Art Direction</h3><div class="tblwrap"><table class="grid-t"><tbody>%s</tbody></table></div>'
         % (concept_row + ''.join('<tr><th>%s</th><td>%s</td></tr>' % (esc(a), esc(b_)) for a, b_ in art_rows)),
         '<p class="small">%s</p>' % esc(fonts_line),
         '<h3>알려 드릴 것</h3><ul class="small">%s</ul>' % ''.join('<li>%s</li>' % (x if by_air(cx) else _no_air(x)) for x in c.get('notices', [])),
         '<p class="small">%s</p>' % esc(DATA_NOTICE)]
    pal_rows = th.get('palette') or c.get('palette', [])
    pal = ''.join('<span class="sw" style="--c:%s">%s</span>' % (hx, esc(nm)) for hx, nm in pal_rows)
    src_rows = []
    seen = set()
    for its in cx.items:
        for it in its:
            p = it['place']
            if not p or it['key'] in seen:
                continue
            seen.add(it['key'])
            u = place_sources(p, cx.brief['trip'].get('flights'))
            if u:
                src_rows.append((p['name'], ' · '.join(u)))
    gen = list(c.get('sources_general', []))
    # 출처의 서체 줄도 원래 이름 · 라이선스 한 줄로(바꾼 이름은 내지 않는다)
    gen = [(a, fonts_line.replace('글꼴: ', '', 1)) if str(a) == '서체' else (a, u) for a, u in gen]
    src_rows = gen + src_rows
    pal_title = '팔레트 — 이 여행의 색 %s' % theme_count(len(pal_rows)) if th.get('palette') else '팔레트 — 이 여행의 색 여덟'
    app = ([] if abroad and not th.get('palette') else [{'title': pal_title, 'html': '<div class="swatches">%s</div>' % pal}]) + [   # 해외: 테마 없으면 고정 견본(익은 감빛 …)은 뺌
           {'title': '출처', 'html': '<div class="tblwrap"><table class="grid-t src-t"><thead><tr><th>무엇</th><th>출처</th></tr></thead><tbody>%s</tbody></table></div>'
                                     % ''.join('<tr><td>%s</td><td class="src-list">%s</td></tr>' % (esc(a), esc(u)) for a, u in src_rows)},
           ]   # 자체 점검(줄바꿈 · 인쇄 규칙)은 만드는 쪽 점검표라 손님 화면에 내지 않는다(국내 · 해외)
    return {'type': 'sheet', 'id': 'credits', 'cls': ['credits'], 'style': '', 'html': '\n'.join(h), 'appendix': app}
