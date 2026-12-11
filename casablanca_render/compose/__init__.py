# -*- coding: utf-8 -*-
"""compose — 짧은 브리프(casablanca.brief/1) → 전체 기획 JSON(casablanca.plan/1).

모델은 여행자에게만 해당하는 판단(동행 · 제약 · 위험 · 날마다 장소 키 · 시각 · 끼니 · 코디)만 쓰고,
서버가 팩 재료(places · catalog · compose.json) + 계산(해 시각 · 이동 분 · 날짜)으로 나머지를 결정적으로 채운다.
같은 브리프 + 같은 today → 같은 plan(바이트까지).

    from casablanca_render.compose import compose
    plan, report = compose(brief, packs_dir, today='2026-12-05')
"""
import datetime as _dt
import json, os, re

from ..caps import sun as capsun
from . import brief as _brief, itinerary, day as _day, sheets, fit, generic as _generic, banned as _banned, theme as _theme
from .brief import BriefError  # noqa: F401
from .packdata import load as _load_pack

SCHEMA = 'casablanca.plan/1'


def _today_seoul():
    try:
        from zoneinfo import ZoneInfo
        return _dt.datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
    except Exception:
        return _dt.date.today().isoformat()


class Ctx:
    def __init__(self, brief, pd, today):
        self.brief, self.pd, self.today = brief, pd, today
        self.warnings = []
        start = _dt.date.fromisoformat(brief['trip']['start'])
        self.dates = [start + _dt.timedelta(days=i) for i in range(len(brief['days']))]
        self.sym = (pd.cfg.get('currency') or {}).get('sym', '')
        self.bearing = (pd.geo or {}).get('sunset_bearing', '')
        self.total = max(len(self.dates), int(brief['trip'].get('total_days') or len(self.dates)))
        self.end_date = start + _dt.timedelta(days=self.total - 1)       # 손님 여행의 진짜 끝날(앞 7일만 찍어도)
        self.pending = {}
        self._s = self._m = 0
        self.has_assume = False
        self.noted = set()
        self.gen_dates = set()       # 서버가 계산해 넣은 여행 밖 날짜 글(결정 기한 · 등록 창) — 견본 날짜 점검에서 풀어 줌
        self.season_by = {e['id']: e for e in pd.cfg.get('season', [])}
        self.avoid = None            # 여행 중 「빼 주세요」 한 재료(trip.avoid) — 없으면 None(기존 판 불변)
        av = [w for w in (brief['trip'].get('avoid') or []) if isinstance(w, str) and w.strip()]
        if av:
            from . import react as _react
            self.avoid = _react._word_re([x for w in av for x in _react.synonyms(pd, w.strip())])
        self.today_d = _dt.date.fromisoformat(today)
        self.theme = None            # 여행별 테마(trip.theme · 261211) — 없으면 None(기존 판 불변)

    def gen_date(self, d):
        """여행 밖 날짜(결정 기한 등)를 「12/11(금)」로 · 견본 날짜 점검 예외로 기록."""
        from .text import ko_md
        s = ko_md(d)
        if d not in self.dates:
            self.gen_dates.add(s)
        return s

    def deadline(self, booking):
        """예약 결정 기한 = 출발 − 1주(「2주」면 2주) · 이미 지났거나 오늘이면 (오늘, True) — 예약 마감표와 같은 규칙."""
        d = self.dates[0] - _dt.timedelta(days=14 if '2주' in (booking or '') else 7)
        if d <= self.today_d:
            return self.today_d, True
        return d, False

    def in_season(self, e, d):
        md_ = (d.month, d.day)
        a = tuple(int(x) for x in e['from'].split('-'))
        z = tuple(int(x) for x in e['to'].split('-'))
        return a <= md_ <= z

    def is_solstice(self, d):
        sol = (self.pd.cfg.get('solstice') or {}).get('date')
        return bool(sol) and d.isoformat() == sol

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def next_scene(self):
        self._s += 1
        return self._s

    def next_meal(self):
        self._m += 1
        return self._m

    def accent(self, i):
        acc = (self.theme or {}).get('accents') or self.pd.cfg.get('day_accents') or ['var(--river-silt)']
        return acc[i % len(acc)]

    def night_stay(self, i):
        st = self.brief['trip']['stay']
        if not st:
            return None
        return st[min(i, len(st) - 1)]

    def sun_item(self, i):
        return _day._sun_item(self.items[i], self.pd, self.dates[i], self.brief['days'][i].get('sun_p'))

    def solstice_day(self):
        sol = (self.pd.cfg.get('solstice') or {}).get('date')
        if not sol:
            return None
        d = _dt.date.fromisoformat(sol)
        return (d - self.dates[0]).days + 1 if d in self.dates else None

    def local_cost(self):
        cs = [d['cost'] for d in self.brief['days'] if d.get('cost')]
        if not cs:
            return None
        return [sum(c[0] for c in cs), sum(c[1] for c in cs)]


def _sun_for(cx, i):
    pd = cx.pd
    it = _day._sun_item(cx.items[i], pd, cx.dates[i], cx.brief['days'][i].get('sun_p'))
    ll = cx.brief['days'][i].get('sun_ll') or ((it or {}).get('place') or {}).get('ll')
    if not ll:
        k = cx.night_stay(i)
        ll = (pd.places.get(k) or {}).get('ll') if k else None
    if not ll:
        ll = pd.cfg.get('center')
    r = capsun.compute(ll[0], ll[1], cx.dates[i].isoformat(), pd.cfg.get('tz', 'UTC'))
    return {k: (r.get(k) or '')[:5] for k in ('sunrise', 'sunset', 'civil_dusk', 'golden_start')} | {'day_length_min': r.get('day_length_min') or 0}


def _star(cx):
    b = cx.brief
    if b['trip'].get('star'):
        return b['trip']['star']
    for i, d in enumerate(b['days']):
        if d.get('look') and d['look'].get('level') == '★★':
            return i + 1
    N = len(b['days'])
    for i in range(N - 2, -1, -1):
        if any((it['place'] or {}).get('cat') == 'sun' for it in cx.items[i]):
            return i + 1
    return 1


def _food_alloc(cx):
    """음식 그림 예산 = 15 − (표지 1 + 지도 N + 코디 수). 태그와 부딪히는 그림은 글 카드(경고)."""
    b = cx.brief
    tags = set(b['trip']['tags'])
    N = len(b['days'])
    looks = sum(1 for d in b['days'] if d.get('look'))
    from ..volume import figures_range
    lo, hi = figures_range(N)
    budget = max(0, hi - (1 + N + looks))
    alloc, plan, ok = set(), [], []
    for i, d in enumerate(b['days']):
        for j, ml in enumerate(d['meals']):
            if not ml.get('dish'):
                continue
            fl = (cx.pd.foods.get(ml['dish']) or {}).get('flags') or {}
            clash = [t for t, f in (('no_oily', 'oily_or_rich'), ('no_sweet', 'sweet'), ('no_alcohol', 'alcohol')) if t in tags and fl.get(f)]
            if clash:
                cx.warn('%d일 끼니 %s: 그림 %s 이 의뢰 조건(%s)과 부딪혀 글 카드로' % (i + 1, ml['t'], ml['dish'], clash[0]))
                plan.append({'day': i + 1, 'dish': ml['dish'], 'card': False, 'why': clash[0]})
                continue
            ok.append((i, j))
            plan.append({'day': i + 1, 'dish': ml['dish'], 'card': None, '_ij': (i, j)})
    # 날마다 고르게 — 한 바퀴에 날마다 한 장씩(앞날이 예산을 다 써 뒷날은 글 카드만 나오던 것 · 261211 독립 검증 3차 이스탄불 · 다낭)
    by_day = {}
    for ij in ok:
        by_day.setdefault(ij[0], []).append(ij)
    rnd = 0
    while len(alloc) < budget and any(len(v) > rnd for v in by_day.values()):
        ds = [i for i in sorted(by_day) if len(by_day[i]) > rnd]
        left = budget - len(alloc)
        if left < len(ds):    # 남은 장수가 날 수보다 적으면 앞날에 몰지 않고 고르게 띄워서(6일에 2장 → 1 · 4일째)
            ds = [ds[int(j * len(ds) / left)] for j in range(left)]
        for i in ds:
            alloc.add(by_day[i][rnd])
        rnd += 1

    capped = []
    for e in plan:
        if 'card' in e and e['card'] is None:
            ij = e.pop('_ij')
            e['card'] = ij in alloc
            if not e['card']:
                e['why'] = '그림 상한'
                capped.append(str(e['day']))
    if capped:
        cx.warn('음식 그림 상한(%d장): %s일째 끼니 일부는 글 카드로' % (hi, ' · '.join(sorted(set(capped), key=int))))
    figs = 1 + N + looks + len(alloc)

    if figs < lo:
        cx.warn('그림 %d장 — 하한 %d장: look·dish 를 더 주세요' % (figs, lo))
    return alloc, plan, figs


def _auto_look(cx, i, d, used, given=None):
    """look 을 안 준 날 — 해 지는 곳(없으면 자연)에 도착 시각의 빛과 맞는 팩 코디(인물만 판)를 고른다.
    그림 속 장소 이름이 그 장소와 겹치는 카드를 먼저 · 이미 쓴 카드는 뒤로. 맞는 것이 없으면 None(장면 없이).
    given: 브리프가 준 look(카드만 쓸 수 없음) — 그 장소 · 시각을 먼저 보고, 고른 카드에 장소 · 시각 · 제목 · each 를 그대로 얹는다."""
    pd = cx.pd
    rank = {'sun': 0, 'nature': 1, 'landmark': 2}
    stops = [s for s in d['stops'] if s.get('p') and (pd.places.get(s['p']) or {}).get('cat') in rank]
    stops.sort(key=lambda s: rank[pd.places[s['p']].get('cat')])
    if given and given.get('p') in pd.places:
        gt = (given.get('t') or '').split('–')[0] or next((s['t'] for s in d['stops'] + d['meals'] if s.get('p') == given['p']), None)
        if gt:
            stops.insert(0, {'p': given['p'], 't': gt})
    from .text import tmin
    for s in stops:
        p = pd.places[s['p']]
        ll = p.get('ll') or pd.cfg.get('center')       # 좌표 없는 곳은 도시 가운데로 해 시각만 잰다
        r = capsun.compute(ll[0], ll[1], cx.dates[i].isoformat(), pd.cfg.get('tz', 'UTC'))
        ss, cd, gs = (tmin((r.get(k) or '')[:5]) for k in ('sunset', 'civil_dusk', 'golden_start'))
        t = tmin(s['t'])
        if t is None or ss is None:
            continue
        lights = []
        if ss - 10 <= t <= (cd or ss) + 15:
            lights.append('blue_hour')
        if ss - 90 <= t <= ss + 10:
            lights.append('sunset')
        if gs is not None and t < gs:
            lights.append('day')
        if not lights:
            continue
        words = [w for w in re.split(r'[\s·()]+', re.sub(r'\(.*?\)', '', p.get('name') or '')) if len(w) >= 2]
        pool = [k for k in pd.usable_looks if pd.looks[k].get('light') in lights]
        if not pool:
            continue
        drawn = lambda k: (pd.looks[k].get('setting') or {}).get('drawn_place') or ''
        pool.sort(key=lambda k: (0 if any(w in drawn(k) for w in words) else 1, 1 if k in used else 0,
                                 lights.index(pd.looks[k].get('light')), k))
        k = pool[0]
        out = {'card': k, 'p': s['p'], 't': s['t'], 'title': '', 'level': '', 'scene': '', 'mom': '', 'auto': True}
        if given:
            out.update({f: v for f, v in given.items() if f not in ('card', 'auto') and v not in (None, '', [])})
            cx.warn('%d일: 쓸 수 없는 코디 카드 대신 %s(%s 빛)을 넣음 — 장소 · 제목 · 일행 한 세트는 브리프 그대로' % (i + 1, k, pd.looks[k].get('light')))
        else:
            cx.warn('%d일: look 이 없어 %s 의 %s 빛에 맞는 코디 %s 을 넣음 — 다른 옷이면 look 을 주세요'
                    % (i + 1, cut_(p.get('name'), 14), pd.looks[k].get('light'), k))
        return out
    return _auto_look_any(cx, i, d, used, given)


def _auto_look_any(cx, i, d, used, given=None):
    """두 번째 단계 — 해 · 자연 · 명소에서 못 찾은 날(숙소 · 식당 · 목록 밖 곳으로 짠 날)도 코디 칸이 비지 않게
    그날 바깥 들르는 곳 → 끼니 곳 순으로 그 시각 빛에 맞는 카드를 고른다(261211 독립 검증: 타이베이 4일 중 3일 코디 없음).
    실내(실내 · 숙소)는 낮 빛 카드만 · 해 진 뒤 시각은 건너뜀."""
    from .text import tmin
    pd = cx.pd
    cands = [s for s in d['stops'] if s.get('p') in pd.places and pd.places[s['p']].get('cat') not in ('hub',)]
    cands += [m for m in d['meals'] if m.get('p') in pd.places]
    big = str(d.get('big') or '')

    def in_big(p):      # 그날 큰 장면 글에 이름이 나오는 곳을 먼저(★★ 날 「Villa 32 객실 온천탕」인데 아침 체크아웃 코디 · 261211 독립 검증 3차)
        return _day.place_in_text(p.get('name'), big)

    cands.sort(key=lambda s: (0 if in_big(pd.places[s['p']]) else 1,
                              1 if pd.places[s['p']].get('cat') in ('stay', 'food') else 0, tmin(s['t']) or 0))
    worn = {_generic._outfit(u) for u in used}     # 같은 옷의 한 사람 · 두 사람 그림은 한 벌로 셈(look_s12 · look_s12p)
    for s in cands:
        p = pd.places[s['p']]
        ll = p.get('ll') or pd.cfg.get('center')
        if not ll:
            continue
        r = capsun.compute(ll[0], ll[1], cx.dates[i].isoformat(), pd.cfg.get('tz', 'UTC'))
        ss, cd, gs, sr = (tmin((r.get(k) or '')[:5]) for k in ('sunset', 'civil_dusk', 'golden_start', 'sunrise'))
        t = tmin(s['t'])
        if t is None or ss is None or (sr is not None and t < sr):
            continue
        lights = []
        if ss - 10 <= t <= (cd or ss) + 15:
            lights.append('blue_hour')
        if ss - 90 <= t <= ss + 10:
            lights.append('sunset')
        if gs is not None and t < gs:
            lights.append('day')
        if p.get('indoor') or p.get('cat') in ('stay', 'food'):
            lights = [x for x in lights if x == 'day'] or lights[:1]
        pool = [k for k in pd.usable_looks if pd.looks[k].get('light') in lights]
        if not pool:
            continue
        pool.sort(key=lambda k: (1 if _generic._outfit(k) in worn else 0, lights.index(pd.looks[k].get('light')), k))
        k = pool[0]
        # 제목은 곳 이름만 · 장면 칸은 비워 둠 — 곳 줄(이름 · 일정 글)과 같은 글이 세 번 나오지 않게(261211 독립 검증 3차) ·
        # 장면 칸은 카드 쪽(day._scene_text)이 그 곳이 큰 장면이면 큰 장면 글 · 아니면 「그날 큰 장면은 …」으로
        what = cut_(re.sub(r'\(.*?\)', '', p.get('name') or '').strip(), 30)
        out = {'card': k, 'p': s['p'], 't': s['t'], 'title': what, 'level': '', 'scene': '', 'mom': '', 'auto': True}

        # 그림에 그려 둔 시간대 · 빛(「이른 오후」 등)이 이 시각과 다를 수 있어 실제 시각의 빛 글로 적음
        out['tod'], out['light'] = _generic.scene_light({x: (r.get(x) or '')[:5] for x in ('sunrise', 'sunset', 'civil_dusk', 'golden_start')},
                                                        t, bool(p.get('indoor')) or p.get('cat') == 'stay')
        if given:
            out.update({f: v for f, v in given.items() if f not in ('card', 'auto', 'p', 't') and v not in (None, '', [])})
        cx.warn('%d일: 해 · 자연 · 명소에 맞는 코디가 없어 %s(%s) 의 %s 빛 코디 %s 을 넣음 — 다른 곳 · 옷이면 look 을 주세요'
                % (i + 1, cut_(p.get('name'), 14), s['t'], pd.looks[k].get('light'), k))
        return out
    return None


def cut_(s, n):
    from .text import cut
    return cut(s or '', n)


def _map_fallback(cx, i):
    """그날 좌표 있는 곳이 하나도 없으면(팩 밖 이름 · 「지도X」 장소만) 그날 숙소 한 점으로 지도를 세운다(빈 지도 오류 대신)."""
    spec = cx.map_specs[i]
    if spec['places']:
        return
    pd = cx.pd
    k = cx.night_stay(i) or cx.night_stay(i - 1) if i else cx.night_stay(i)
    k = k or pd.cfg.get('default_stay')
    p = pd.places.get(k) or {}
    if not p.get('ll'):
        return
    nm = p.get('name') or k
    spec['places'][k] = {'lines': [], 'name': '★ 숙소 · ' + (nm if len(nm) <= 8 else nm.split(' ')[0])}
    cx.warn('%d일 지도: 좌표 있는 장소가 없어 숙소 한 점만 — 장소 키(get_pack view="brief")를 주면 동선이 그려짐' % (i + 1))


LONG_RIDE = 70   # 분
AIRPORT = re.compile(r'공항|airport|空港|机场|機場|(?<![a-z])(?:tpe|tsa|icn|gmp|kix|nrt|hnd|hgh|syd)(?![a-z])', re.I)


def mode_word(m):
    return {'taxi': '택시', 'car': '차', 'drive': '차', 'bus': '버스', 'mrt': '지하철', 'tram': '트램', 'tour': '투어 차량', 'walk': '도보'}.get(m, '이동')


ODD_DEG = 0.8


def _drop_odd_ll(its, warn, day):
    """기본판: 앞뒤 장소는 서로 가까운데(15km 안) 가운데 한 곳만 양쪽에서 40km 넘게 떨어지면 모델이 좌표를 잘못 적은 것 —
    그 좌표를 지도·이동 분에서 뺀다(261210: 에코 포인트 경도 1도 틀려 카툼바 역 → 에코 포인트 택시 160분). 지어내지 않음(헌법 제5조)."""
    hk = itinerary.capgeo.haversine_km
    for j in range(1, len(its) - 1):
        a, b, c = ((its[x].get('place') or {}).get('ll') for x in (j - 1, j, j + 1))
        # 숙소에서 다녀오는 당일 외출(사막 · 국립공원 · 섬)은 딱 이 모양이라 좁힘 — 위도나 경도가 양쪽과 0.8도 넘게 튀고
        # 오가는 수단이 차 · 투어 · 기차 · 배가 아닐 때만(261211 독립 검증 4차: 두바이 JBR → 사막 사파리 49km 를 지도에서 뺌)
        jump = lambda p, q: abs(p[0] - q[0]) >= ODD_DEG or abs(p[1] - q[1]) >= ODD_DEG
        ride = {its[x].get('m') for x in (j, j + 1)} & {'drive', 'tour', 'train', 'ferry', 'car'}
        if a and b and c and hk(a, c) < 15 and hk(a, b) > 40 and hk(b, c) > 40 and jump(a, b) and jump(b, c) and not ride:
            its[j]['place']['ll'] = None
            warn('%d일: %s 좌표가 앞뒤 장소와 %dkm 떨어져 잘못 적은 것으로 보고 지도에서 뺌 · 이동 분은 ⏳'
                 % (day, its[j].get('name') or its[j]['place'].get('name') or '?', round(hk(a, b))))


def _fix_nights(brief, N, warn):
    """제목 · headline 의 「3박4일」이 실제 날 수와 다르면 날 수에 맞춰 고치고 경고(261212 독립 검증: 「하루 더」 판도 「천천히 3박4일 · 12.16–12.20」).
    당일(「당일치기」)은 건드리지 않음."""
    tr = brief['trip']
    for k in ('title', 'headline'):
        v = tr.get(k)
        if not isinstance(v, str):
            continue
        # 「3박4일」뿐 아니라 「나흘 · 닷새」 같은 고유어 날 수도(261212 독립 검증 v1: 하루 더 붙인 5일 판 제목이 「나흘」)
        v2 = _brief._fix_day_words(v, N)
        if v2 is not None:
            tr[k] = v2
            warn('제목 날 수: trip.%s 「%s」를 날 수(%d일)에 맞춰 「%s」로 고침 — 날을 늘리거나 줄이면 /trip/%s 도 함께'
                 % (k, v, N, v2, k))


def _inherit_each(brief):
    """일행(둘 이상) 여행에서 look 을 안 준 날(서버가 코디를 넣는 날 · 대개 떠나는 날) — 가장 가까운 날의 일행 한 세트(each)를
    물려받아 한 사람 그림 · 「남자: …」 줄만 남지 않게(261211 독립 검증 4차: 5개 판 모두 되돌림 한 번 더). 준 look 은 건드리지 않음."""
    days = brief['days']
    if int(brief['trip'].get('party') or 1) < 2:
        return
    have = [i for i, d in enumerate(days) if (d.get('look') or {}).get('each')]
    # 밤 · 격식 장면(루프탑 · 공연 · 18시 넘은 코디) 날의 톤 줄은 물려주지 않음 — 방콕 출국일 아침 국수에 「블랙 · 와인 원피스」(261212 독립 검증 v2)
    have = [i for i in have if not _dressy(days[i]['look'])]
    if not have:
        return
    for i, d in enumerate(days):
        lk = d.get('look')
        if lk and lk.get('card') != 'auto':
            continue
        if lk and (lk.get('each') or lk.get('p')):
            continue
        j = min(have, key=lambda x: (abs(x - i), x))
        # 일행 톤 줄(첫 줄)만 — 「대성당은 여성 머릿수건」 같은 그날 장소 · 옷 문화 줄은 다른 날로 옮기지 않음(261212 독립 검증 카헤티 떠나는 날)
        keep = [x for x in days[j]['look']['each'][:1] if not re.search(_generic.COVER_RX + '|' + _generic.SWIM_RX + r'|해변|비치|수영복', str(x), re.I)]
        if keep:
            d['look'] = dict(lk or {}, card='auto', each=keep)


def _dressy(lk):
    t = str(lk.get('t') or '')
    late = bool(re.match(r'^(1[89]|2\d)[:시]', t))
    txt = ' '.join([str(lk.get('title') or ''), str(lk.get('p') or '')] + [str(x) for x in (lk.get('each') or [])[:1]])
    return late or bool(re.search(_generic.FORMAL_RX + r'|파티|원피스|드레스|굽|힐|밤|야경|night', txt, re.I))


_COVER_SAID = r'가림|가리|머릿수건|히잡|스카프|어깨|무릎|긴\s*(?:바지|치마|소매|옷|팔)|긴팔|노출|맨발|신발\s*벗'


def _text_look(cx, i, d):
    """그림이 없는 날 — 남성만 일행이면 글 코디가 비지 않게 기후 자료로 공용 한 줄(261210 독립 검증: 그림도 글도 없이 사라짐)."""
    if d.get('look_text') or not _generic.male_only(cx.brief['trip']):
        return
    tp = cx.pd.cfg.get('temp') or {}
    hi, lo = tp.get('hi'), tp.get('lo')
    who = '' if int(cx.brief['trip'].get('party') or 2) <= 1 else '모두 '   # 쌍점 없이(사람마다 나눈 옷 줄로 읽히지 않게)
    if isinstance(hi, (int, float)) and isinstance(lo, (int, float)):
        d['look_text'] = ['%s겹쳐 입기 — 낮 %d° · 밤 %d° 평년 기준 · 오래 걸어도 편한 신발' % (who, round(hi), round(lo))]
    else:   # 평년 기온이 없어도 비우지 않는다(261211 2차 독립 검증)
        d['look_text'] = ['%s겹쳐 입기 · 오래 걸어도 편한 신발 · 출발 전 날씨 예보로 두께 맞추기 ⏳' % who]
    cx.warn('%d일 코디: 남성만 일행이라 그림 대신 글 — look.each 에 일행 전원 한 세트(같은 톤) 차림을 1–3줄로 적으면 그대로 실림' % (i + 1))


_HAN = re.compile(r'[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')


def _han_used(cx, parts):
    """판에 한자 · 가나 글자가 나오는가(글 · 실린 그림 속 글 · 지도 이름) — 서체 줄에 실제 쓴 서체만 올리려고(261211)."""
    from .. import residue
    if _HAN.search(json.dumps([parts, cx.map_specs], ensure_ascii=False, default=str)):
        return True
    names = residue._art_names({'cover': parts[0], 'sections': parts[1:]})
    for n in names:
        f = os.path.join(cx.pd.dir, 'svg', '%s.svg' % n)
        if os.path.isfile(f):
            txt = ' '.join(re.findall(r'>([^<>]+)<', open(f, encoding='utf-8').read()))
            if _HAN.search(txt):
                return True
    return False


def compose(raw, packs_dir, today=None, lenient=False):
    """→ (plan, report). 브리프가 틀리면 BriefError(경로가 든 짧은 문구)."""
    packs = sorted(d for d in os.listdir(packs_dir) if os.path.isfile(os.path.join(packs_dir, d, 'compose.json')))
    brief_chars = len(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))
    brief, pd, bw = _brief.normalize(raw, lambda pid: _load_pack(os.path.join(packs_dir, pid)), packs, lenient=lenient)
    today = today or _today_seoul()
    cx = Ctx(brief, pd, today)
    for w in bw:
        cx.warn(w)
    cx.theme = _theme.build(brief['trip'].get('theme'), pd, cx.warn)
    N = len(brief['days'])
    _fix_nights(brief, N, cx.warn)
    cx.items, cx.legs, cx.mins, cx.steps, cx.walks = [], [], [], [], []
    cx.long_rides = []
    slow = bool(set(brief['trip'].get('tags') or []) & {'knee', 'kids'})
    used_looks = {d['look']['card'] for d in brief['days'] if d.get('look') and d['look']['card'] != 'auto'}
    # 같은 옷을 몇 번 썼나 — 두 번째 다시 쓸 때부터 더 뒤로(이스탄불 6일 중 4일 look_w01 · 261211 독립 검증 3차)
    cx.look_uses = {}
    for d in brief['days']:
        if d.get('look') and d['look']['card'] != 'auto':
            o = _generic._outfit(d['look']['card'])
            cx.look_uses[o] = cx.look_uses.get(o, 0) + 1
    gen = bool(pd.meta.get('generic'))
    if gen:
        _inherit_each(brief)
    for i, d in enumerate(brief['days']):
        if (gen and d.get('look') and d['look']['card'] != 'auto' and _generic.male_only(brief['trip'])
                and not (pd.looks.get(d['look']['card']) or {}).get('man')):   # 남성만 일행에 여성 예시 그림 — 글 코디로(261210 B6)
            if d['look'].get('each'):
                d['look_text'] = list(d['look']['each'])
                d['look_text_title'] = d['look'].get('title') or ''
            d['look'] = None
            _text_look(cx, i, d)
            continue
        if gen and (not d.get('look') or d['look']['card'] == 'auto'):
            given = d.get('look')
            d['look'] = _generic.auto_look(cx, i, d, used_looks, given=given)
            if not d['look'] and given:
                d['look_given'] = given   # 맞는 그림이 없던 날의 장면(장소 · 시각) — 고쳐 찍기로 다시 읽어도 같은 장면에서 고르게(되읽기에서 다른 곳 그림이 생기던 것)
            if not d['look'] and (given or {}).get('each'):
                d['look_text'] = list(given['each'])
                d['look_text_title'] = given.get('title') or ''
            if not d['look']:
                _text_look(cx, i, d)
            if d['look']:
                used_looks.add(d['look']['card'])
                o = _generic._outfit(d['look']['card'])
                cx.look_uses[o] = cx.look_uses.get(o, 0) + 1
        elif not d.get('look') or d['look']['card'] == 'auto':

            given = d.get('look')
            d['look'] = _auto_look(cx, i, d, used_looks, given=given)
            if not d['look'] and given:
                d['look_given'] = given
            if not d['look'] and (given or {}).get('each'):
                d['look_text'] = list(given['each'])   # 맞는 그림이 없어도 일행 한 세트 글은 살림(글 코디 카드)
                d['look_text_title'] = given.get('title') or ''
            if d['look']:
                used_looks.add(d['look']['card'])
    for i, d in enumerate(brief['days']):   # 사원 · 성당 · 모스크에 가는 날 each 에 옷 가림 말이 없음(261212 독립 검증: 이스탄불 쉴레이마니예)
        each = list((d.get('look') or {}).get('each') or d.get('look_text') or [])
        if not each or re.search(_COVER_SAID, ' '.join(each)):
            continue
        for s in d['stops']:
            p = pd.places.get(s.get('p')) or {}
            if p.get('kind') in _generic.COVER_KINDS or (p.get('cat') != 'food' and re.search(_generic.COVER_RX, str(p.get('name') or ''))):
                cx.warn('%d일 코디: %s에 가는데 look.each 에 옷 가림 말이 없음 — 3줄째에 「어깨 · 무릎 가림」처럼 적으면 실림' % (i + 1, cut_(p.get('name') or '', 14)))
                break
    for i, d in enumerate(brief['days']):   # 코디가 빠진 날을 조용히 두지 않는다(261211 독립 검증 타이베이 1 · 4 · 5일)
        if not d.get('look') and not d.get('look_text'):
            cx.warn('%d일: 코디 카드 없음(이 날 맞는 빛의 코디를 못 찾음) — 넣으려면 그 날 look{card, p, t%s}을 주세요'
                    % (i + 1, ', each' if int(brief['trip'].get('party') or 1) >= 2 else ''))
    for i, d in enumerate(brief['days']):   # 일행 한 세트가 사람마다 다른 옷 줄(261211 독립 검증 방콕 「친구1: … / 친구2: …」)
        if _day.each_by_person((d.get('look') or {}).get('each') or d.get('look_text')):   # 그림 없는 글 코디 날도(261212 v2)
            cx.warn('코디 사람별: %d일 look.each 가 사람마다 다른 옷 줄(「이름:」 · 3줄 넘음) — 일행 전원 같은 톤 한 세트 1–3줄로 '
                    '(예: 「모두 크림 · 네이비 톤 · 얇은 겉옷」) · 판 제목은 「일행 차림」으로 둠' % (i + 1))
    if int(brief['trip'].get('party') or 1) >= 2 and any((d.get('look') or {}).get('each') or d.get('look_text') for d in brief['days']):
        bare = [str(i + 1) for i, d in enumerate(brief['days'])   # 그림이 없어 글 코디로 간 날(look_given)도 each 가 없으면
                if (d.get('look') or d.get('look_given')) and not (d.get('look') or {}).get('each') and not d.get('look_text')]
        if bare:   # 일행 한 세트를 어떤 날은 적고 어떤 날은 빠뜨림 — 그날 카드는 한 사람 예시뿐(261211 독립 검증 이스탄불 3 · 5일)
            cx.warn('코디: %s일째는 look.each(일행 전원 한 세트)가 없어 그 날 카드는 한 사람 예시뿐 — 그 날 look 에도 each 1–3줄' % ' · '.join(bare))
    if gen:
        _generic.assign_foods(cx)
    for i, d in enumerate(brief['days']):
        its = itinerary.merge_day(d, pd)
        if gen:
            _drop_odd_ll(its, cx.warn, i + 1)
        lg = itinerary.legs(its, d, pd, cx.warn, i + 1, trip=brief['trip'])
        cx.items.append(its)
        cx.legs.append(lg)
        cx.mins.append(itinerary.stay_minutes(its, lg))
        st, walks = itinerary.steps(its, lg, pd)
        cx.steps.append(st)
        cx.walks.append(walks)
        if slow:   # 이동 약자(무릎 · 아이)인데 한 번에 오래 타는 구간(261209: 무릎 불편한 엄마에게 차로 76분 · 110분)
            for j, l in enumerate(lg):
                hubs = [((its[x].get('place') or {}).get('cat') == 'hub') for x in (j, j + 1)]
                edge = (i == 0 and j == 0) or (i == N - 1 and j == len(lg) - 1)
                long_ = (l and not l.get('same') and (l.get('minutes') or 0) >= LONG_RIDE and l.get('mode') not in ('ferry', 'train')
                         and not any(AIRPORT.search(str(its[x]['name'] or '') + ' ' + str(its[x]['key'] or '')) for x in (j, j + 1)))   # 공항 오가기는 피할 수 없음
                if long_ and edge and not all(hubs):
                    # 집 → 첫 곳 · 마지막 곳 → 집은 피할 수 없는 길 — 여행지를 바꾸라고 되돌리지 않고 손님 경고 한 줄(261212 독립 검증 v2 평창 서울 집 → 진부)
                    cx.warn('%d일: %s → %s %s ≈%d분 — 오가는 길이 길어 중간 휴게소에서 한 번 쉬어 가기'
                            % (i + 1, its[j]['name'] or '?', its[j + 1]['name'] or '?', mode_word(l['mode']), l['minutes']))
                elif long_ and not all(hubs) and not (edge and any(hubs)):      # 터미널 ↔ 터미널 고속버스 · 집 쪽 출발 · 귀가 구간은 여행지를 바꿀 일이 아님(261212 속초)
                    cx.long_rides.append('%d일: %s → %s %s %d분 — 몸이 불편한 동행에겐 길음 · 가까운 곳으로 바꾸거나 중간에 쉬는 곳을 넣을 것'
                                         % (i + 1, its[j]['name'] or '?', its[j + 1]['name'] or '?', mode_word(l['mode']), l['minutes']))
    if pd.cfg.get('domestic') and cx.items and cx.items[0] and cx.items[-1]:
        # 국내 끝날 마지막 칸이 첫날 첫 칸(집 쪽 「서울 출발」)과 같은 곳이면 「도착」으로(261211 시험판 1 「17:00 서울 출발 — 귀가」)
        first, last = cx.items[0][0], cx.items[-1][-1]
        if last is not first and itinerary.same_place(first, last) and '출발' in (last['name'] or ''):
            last['name'] = last['name'].replace('출발', '도착')
    cx.sun = [_sun_for(cx, i) for i in range(N)]
    # 전날 숙소 → 그날 첫 곳(오래 걸리면 「숙소 출발」 줄) — 표 · 요약 · 라이너 노트가 같은 값을 쓰게 한 번만 셈
    from .text import tmin

    cx.leads = [itinerary.lead_leg(pd, cx.night_stay(i - 1) if i else None, cx.items[i][0] if cx.items[i] else None,
                                   brief['days'][i], sunrise=tmin(cx.sun[i].get('sunrise') or ''))
                for i in range(N)]

    cx.star = _star(cx)
    cx.season_list = sheets.pick_season(cx)
    cx.season_ids = {e['id'] for e in cx.season_list}
    cx.season_short = {e['id']: e['short'] for e in pd.cfg.get('season', [])}
    cx.food_alloc, figures_plan, figs = _food_alloc(cx)
    cx.map_specs = []
    for i, d in enumerate(brief['days']):
        dt_ = cx.dates[i]
        side = 'SIDE A' if i + 1 <= -(-N // 2) else 'SIDE B'
        cx.map_specs.append(itinerary.map_spec(i + 1, side, d, cx.items[i], cx.legs[i], pd, cx.sun[i],
                                               '%04d.%02d.%02d (%s)' % (dt_.year, dt_.month, dt_.day, '월화수목금토일'[dt_.weekday()]),
                                               brief['days'][i - 1]['title'] if i else _day.first_from(cx), cx.warn))
        _map_fallback(cx, i)
    meta, nav, cover, art = sheets.front(cx)
    days = [_day.build_day(cx, i) for i in range(N)]
    back = sheets.back(cx)          # has_assume 를 정함 → credits 가 링크를 건다
    mid = [back, sheets.season(cx)] + days + [sheets.notes(cx), sheets.alt(cx)]
    cx.han_used = _han_used(cx, [cover] + mid)
    plan = {'schema': SCHEMA, 'pack': brief['pack'], 'meta': meta, 'art_brief': art, 'nav_label': '%s %d월' % (pd.meta.get('city'), cx.dates[0].month),
            'nav': nav,
            'trip': {'city': pd.meta.get('city'), 'travelers': brief['trip']['who'], 'start': brief['trip']['start'],
                     'days': brief['trip']['total_days']},
            'cover': cover,
            'sections': mid + [sheets.credits(cx)],
            'compose': {'v': 1, 'brief': brief, 'today': today}}
    pt = _theme.plan_theme(cx.theme)
    if pt:
        plan['theme'] = pt
    for w in _banned.scrub(plan):   # 내보내기 전 금칙어 관문 — 만드는 과정 흔적 · 내부 값 줄은 지우고 경고(261211)
        cx.warn(w)
    plan['trip']['residue_ok'] = fit.residue_ok(plan, brief, pd, sorted(cx.gen_dates))
    for w in fit.self_check(plan):
        cx.warn(w)
    report = {'brief_chars': brief_chars, 'who': brief['trip']['who'], 'days': N, 'dropped': brief['dropped'],
              'steps': cx.steps if brief['trip'].get('steps') else None, 'figures_plan': {'expected': figs, 'foods': figures_plan},
              'residue_ok': plan['trip']['residue_ok'], 'warnings': cx.warnings, 'long_rides': cx.long_rides[:6],
              'place_kinds': {k: str(p.get('kind') or p.get('cat') or '') for k, p in pd.places.items() if isinstance(p, dict)}}
    return plan, report
