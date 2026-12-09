# -*- coding: utf-8 -*-
"""표지·목차·메타(front) · 한 장 요약(back) · 제철(season) · 라이너 노트(notes) · 차선책(alt) · 크레딧(credits)."""
import datetime as _dt
import re

from .text import (esc, nw, md, ko_md, dow, dotted, mmdd_dot, add_days, cut, strip_tags, safe_inline, won, won_range,
                   money_range, num, tmin, DOW_EN)
from .day import booking_ko, place_sources, josa_ro, season_fits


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
        foot = '마지막 날 새벽' if k == N else '첫날 새벽' if k == 1 else '%d일째 새벽' % k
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
        'edition': '%s-%02d%02d · 33⅓ R.P.M. · 첫 판 · %s' % (pd.cfg.get('city_code'), d0.month, d0.day, cx.today),
        'badge': badge, 'record_time': ssun['sunset'],
        'record_arc': 'SIDE %s · TRACK %d · %s %s · %s · 33⅓ R.P.M. ·' % (side, star, mmdd_dot(cx.dates[star - 1]), DOW_EN[cx.dates[star - 1].weekday()], zh_star),
        'seal': 'PRIVATE PRESSING · %s · %02d%02d ·' % (pd.cfg.get('city_en'), d0.month, d0.day),
    })
    if pd.meta.get('generic'):
        cover['city_mark'] = city_mark(cx)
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
    tracks = ''.join('<li><span class="tn">%d</span><span class="tt"><a href="#d%d">%s</a><small>%s</small></span><span class="tm">%s %s · ☾ %s</span></li>'
                     % (i + 1, i + 1, esc(d['title']), esc(cut(d['big'], 50) + ((' — ' + cut(d['mood'], 30)) if d['mood'] else '')), md(cx.dates[i]), dow(cx.dates[i]), cx.sun[i]['sunset'])
                     for i, d in enumerate(b['days']))
    asm = '<span class="tag as">⚠ 가정</span>'
    visits = esc(trip['visits']) if trip['visits'] else '처음 %s' % asm
    if trip['flights']:
        fl = ' · '.join(esc(x) for x in (trip['flights']['out'], trip['flights']['back']) if x)
    else:
        fl = '미정 — 첫날 오후 도착 · 마지막 날(%s) 오후 출발로 가정 %s · 편명 ⏳' % (md(cx.end_date), asm)
    stay = _stay_line(cx) + ((' ' + asm) if trip['stay_assumed'] else '')
    local = cx.local_cost()
    fx = pd.cfg.get('fx', {}).get('krw_per_unit')
    if trip['budget']:
        bud = '%s · 추정 · 항공 ⏳ · 숙소 ⏳' % nw('약 ' + won_range(*trip['budget']))
    else:
        bud = '항공·숙소 별도 ⏳'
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
    glance = [('동행', '%s · %s' % (esc(trip['who']), visits)),
              ('날짜', '%s · %s%s' % (nw('%s(%s) – %s(%s)' % (d0.isoformat(), dow(d0), cx.end_date.strftime('%m-%d'), dow(cx.end_date))),
                                     nights_days(cx), (' · 이 판은 앞 %d일' % N) if cx.total > N else '')),
              ('항공', fl), ('숙소', stay), ('예산', bud),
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
        if not trip['flights']:
            assume.append('항공 미정 → 첫날 오후 도착 · 마지막 날 오후 출발로 가정')
        if trip['stay_assumed']:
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
    html = ('<div class="kick">Obi Notes · 이 시기 이 땅에서만</div>\n<h2 class="sheet-title">이 %d일에만 있는 것</h2>\n<p class="lead">%s</p>\n<div class="sz-list">\n%s\n</div>'
            % (N, pd.cfg.get('season_lead', ''), '\n'.join(items)))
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
        h.append('<div class="box">그림 기획서는 5일까지입니다 — 그 뒤 날: %s. 다음 판에서 따로 짭니다.</div>' % esc(' · '.join(cut(t, 20) for t in b['dropped'])))
    h.append('<div class="box asof"><b>기준 시각</b> — 이 판은 %s에 만들었습니다. 가게 영업·항공 시간표는 바뀔 수 있어 출발 전 다시 확인합니다.</div>'
             % nw('%s(%s)' % (cx.today, dow(today))))
    # 날짜별 한 줄 — 출발 전 전체 흐름(계산 값: 일몰 · 이동 횟수 · 걸음 추정)
    flow = []
    for i, d in enumerate(b['days']):
        moves = sum(1 for l in cx.legs[i] if l and not l.get('same'))
        flow.append('<tr><td class="nw"><a href="#d%d">%s</a></td><td>%s</td><td>%s</td><td class="nw">일몰 %s</td><td class="nw">이동 %d회 · ≈%s보</td></tr>'
                    % (i + 1, ko_md(cx.dates[i]), esc(cut(d['title'], 24)), esc(cut(d['big'], 30)), cx.sun[i]['sunset'], moves, num(cx.steps[i])))
    h.append('<h3>날짜별 한 줄</h3><div class="tblwrap"><table class="grid-t mini"><thead><tr><th>날짜</th><th>트랙</th><th>큰 장면</th><th>해</th><th>움직임(추정)</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(flow))
    rows = []

    def due(days_before):
        d = add_days(start, -days_before)
        return ('🔥', '오늘 바로') if d <= today else ('⚠' if (d - today).days <= 7 else '✅', cx.gen_date(d))

    if not trip['flights']:
        rows.append(('🔥', '<b>항공</b> — 아직 미정', '오늘 바로', '편명·시각이 정해지면 첫날·마지막 날을 다시 맞춥니다'))
    else:
        rows.append(('⚠', '<b>항공</b> %s' % esc(' · '.join(x for x in (trip['flights']['out'], trip['flights']['back']) if x)), '좌석 확인', '항공사 앱에서 시간표 재확인 ⏳'))
    stays = []
    for k in trip['stay']:
        if k not in stays:
            stays.append(k)
    if stays and len(cx.dates) > 1:
        names = ' · '.join(esc(pd.places[k]['name']) for k in stays if k in pd.places)
        rows.append(('🔥' if trip['stay_assumed'] else '⚠', '<b>숙소</b> %s%s' % (names, ' — 가정' if trip['stay_assumed'] else ''), '오늘 바로' if trip['stay_assumed'] else '예약 확인',
                     esc(' · '.join(cut(booking_ko(pd.places[k].get('booking')) or '예약 방식 ⏳', 30) for k in stays if k in pd.places))))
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
        h.append('<h3>마지막 날 흐름 — %s</h3><ol class="flow">%s</ol><p class="small">체크아웃 뒤 큰 짐은 숙소에 맡기고, 공항 가기 전에 찾습니다.</p>' % (ko_md(cx.dates[-1]), ''.join(
            '<li><b>%s</b> %s%s</li>' % (it['ts'], esc(it['name']), (' — ' + esc(it['note'])) if it['note'] else '') for it in last[:6])))
    chk = list(pd.cfg.get('leave_checklist', []))
    d1look = b['days'][0].get('look')
    if d1look:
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
    boxes.append('<b>%d · 날짜별 현지 비용(추정)</b><table class="grid-t mini"><tbody>%s</tbody></table><span class="small">항공·숙소는 넣지 않았습니다. 금액이 없는 날은 ⏳.</span>'
                 % (len(boxes) + 1, ''.join('<tr><td>%s</td><td class="nw">%s</td></tr>' % (ko_md(d), money_range(cx.sym, *c) if c else '⏳') for d, c in per)))
    if trip['budget'] or local:
        rows2 = ['<tr><th>항공</th><td>⏳</td></tr>', '<tr><th>숙소</th><td>⏳</td></tr>']
        if local:
            rows2.append('<tr><th>현지 비용(날마다 합)</th><td class="nw">%s%s</td></tr>' % (money_range(cx.sym, *local), (' ≈ ' + won_range(local[0] * rate, local[1] * rate)) if rate else ''))
        boxes.append('<b>%d · 예산</b><br/>%s<table class="grid-t mini"><tbody>%s</tbody></table>'
                     % (len(boxes) + 1, ('동행 합계 %s · 추정 · 근거: 일반 시세' % nw('약 ' + won_range(*trip['budget']))) if trip['budget'] else '동행 합계 ⏳', ''.join(rows2)))
    h.append('<h3 id="money">돈</h3><div class="money-grid">%s</div>' % ''.join('<div class="box">%s</div>' % x for x in boxes))
    con = [list(r) for r in pd.cfg.get('contacts', [])]
    for k in stays:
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
    app = [{'title': '들고 나고 — 반입 · 면세',
            'html': '<div class="box">%s</div>' % re.sub(r'\s*[✔✓]', '', pd.cfg.get('carry_rules', ''))}]
    return {'type': 'sheet', 'id': 'notes', 'cls': ['notes'], 'style': '', 'html': '\n'.join(h), 'appendix': app}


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
    has_backup = [any(ml.get('alt') for ml in d['meals']) for d in b['days']]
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
                alts = [(pd.places.get(ml['alt']) or {}).get('name') or ml['alt'] for ml in d['meals'] if ml.get('alt')]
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


def credits(cx):
    pd = cx.pd
    c = pd.cfg.get('credits', {})
    ed = '첫 판 · %s — 출발 전 판. 고객 답%s이 오면 다음 판으로 고칩니다.' % (cx.today, '(<a href="#assume">가정 · 질문</a>)' if cx.has_assume else '')
    rows = [('만든 곳', '<span class="wl-empty">(이름 · 로고 자리 — 비어 있음)</span>'), ('판', ed),
            ('콘셉트 씨앗', esc(c.get('seed', ''))), ('그림 제작 방식', esc(c.get('making', '')))]
    h = ['<div class="kick">CREDITS · COLOPHON</div><h2 class="sheet-title">크레딧</h2>',
         '<div class="tblwrap"><table class="grid-t"><tbody>%s</tbody></table></div>' % ''.join('<tr><th>%s</th><td>%s</td></tr>' % r for r in rows),
         '<h3>Art Direction</h3><div class="tblwrap"><table class="grid-t"><tbody>%s</tbody></table></div>'
         % ''.join('<tr><th>%s</th><td>%s</td></tr>' % (esc(a), esc(b_)) for a, b_ in c.get('art_rows', [])),
         '<h3>서체</h3><div class="tblwrap"><table class="grid-t"><thead><tr><th>역할</th><th>설계한 서체</th><th>이 파일에 실은 것</th></tr></thead><tbody>%s</tbody></table></div><p class="small">%s</p>'
         % (''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % tuple(esc(x) for x in r) for r in c.get('font_rows', [])), esc(c.get('fonts_note', ''))),
         '<h3>알려 드릴 것</h3><ul class="small">%s</ul>' % ''.join('<li>%s</li>' % x for x in c.get('notices', [])),
         '<p class="small">%s</p>' % esc(DATA_NOTICE)]
    pal = ''.join('<span class="sw" style="--c:%s">%s</span>' % (hx, esc(nm)) for hx, nm in c.get('palette', []))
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
    src_rows = list(c.get('sources_general', [])) + src_rows
    app = [{'title': '팔레트 — 이 여행의 색 여덟', 'html': '<div class="swatches">%s</div>' % pal},
           {'title': '출처', 'html': '<div class="tblwrap"><table class="grid-t src-t"><thead><tr><th>무엇</th><th>출처</th></tr></thead><tbody>%s</tbody></table></div>'
                                     % ''.join('<tr><td>%s</td><td class="src-list">%s</td></tr>' % (esc(a), esc(u)) for a, u in src_rows)},
           {'title': '자체 점검', 'html': '<ul class="small">%s</ul>' % ''.join('<li>%s</li>' % esc(x) for x in c.get('selfcheck', []))}]
    return {'type': 'sheet', 'id': 'credits', 'cls': ['credits'], 'style': '', 'html': '\n'.join(h), 'appendix': app}
