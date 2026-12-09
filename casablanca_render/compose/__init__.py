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
from . import brief as _brief, itinerary, day as _day, sheets, fit, generic as _generic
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
        self.end_date = start + _dt.timedelta(days=self.total - 1)       # 손님 여행의 진짜 끝날(앞 5일만 찍어도)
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
        acc = self.pd.cfg.get('day_accents') or ['var(--river-silt)']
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
    budget = max(0, 15 - (1 + N + looks))
    alloc, plan = set(), []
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
            if len(alloc) < budget:
                alloc.add((i, j))
                plan.append({'day': i + 1, 'dish': ml['dish'], 'card': True})
            else:
                plan.append({'day': i + 1, 'dish': ml['dish'], 'card': False, 'why': '그림 상한'})
    figs = 1 + N + looks + len(alloc)
    from ..volume import figures_range
    lo, _ = figures_range(N)
    if figs < lo:
        cx.warn('그림 %d장 — 하한 %d장: look·dish 를 더 주세요' % (figs, lo))
    return alloc, plan, figs


def _auto_look(cx, i, d, used):
    """look 을 안 준 날 — 해 지는 곳(없으면 자연)에 도착 시각의 빛과 맞는 팩 코디(인물만 판)를 고른다.
    그림 속 장소 이름이 그 장소와 겹치는 카드를 먼저 · 이미 쓴 카드는 뒤로. 맞는 것이 없으면 None(장면 없이)."""
    pd = cx.pd
    rank = {'sun': 0, 'nature': 1, 'landmark': 2}
    stops = [s for s in d['stops'] if s.get('p') and (pd.places.get(s['p']) or {}).get('cat') in rank]
    stops.sort(key=lambda s: rank[pd.places[s['p']].get('cat')])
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
        cx.warn('%d일: look 이 없어 %s 의 %s 빛에 맞는 코디 %s 을 넣음 — 다른 옷이면 look 을 주세요'
                % (i + 1, cut_(p.get('name'), 14), pd.looks[k].get('light'), k))
        return {'card': k, 'p': s['p'], 't': s['t'], 'title': '', 'level': '', 'scene': '', 'mom': '', 'auto': True}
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
    return {'taxi': '택시', 'car': '차', 'drive': '차', 'bus': '버스', 'mrt': '지하철', 'tram': '트램', 'walk': '도보'}.get(m, '이동')


def compose(raw, packs_dir, today=None):
    """→ (plan, report). 브리프가 틀리면 BriefError(경로가 든 짧은 문구)."""
    packs = sorted(d for d in os.listdir(packs_dir) if os.path.isfile(os.path.join(packs_dir, d, 'compose.json')))
    brief_chars = len(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))
    brief, pd, bw = _brief.normalize(raw, lambda pid: _load_pack(os.path.join(packs_dir, pid)), packs)
    today = today or _today_seoul()
    cx = Ctx(brief, pd, today)
    for w in bw:
        cx.warn(w)
    N = len(brief['days'])
    cx.items, cx.legs, cx.mins, cx.steps, cx.walks = [], [], [], [], []
    cx.long_rides = []
    slow = bool(set(brief['trip'].get('tags') or []) & {'knee', 'kids'})
    used_looks = {d['look']['card'] for d in brief['days'] if d.get('look') and d['look']['card'] != 'auto'}
    gen = bool(pd.meta.get('generic'))
    for i, d in enumerate(brief['days']):
        if gen and (not d.get('look') or d['look']['card'] == 'auto'):
            d['look'] = _generic.auto_look(cx, i, d, used_looks, given=d.get('look'))
            if d['look']:
                used_looks.add(d['look']['card'])
        elif not d.get('look'):
            d['look'] = _auto_look(cx, i, d, used_looks)
            if d['look']:
                used_looks.add(d['look']['card'])
    if gen:
        _generic.assign_foods(cx)
    for i, d in enumerate(brief['days']):
        its = itinerary.merge_day(d, pd)
        lg = itinerary.legs(its, d, pd, cx.warn, i + 1)
        cx.items.append(its)
        cx.legs.append(lg)
        cx.mins.append(itinerary.stay_minutes(its, lg))
        st, walks = itinerary.steps(its, lg, pd)
        cx.steps.append(st)
        cx.walks.append(walks)
        if slow:   # 이동 약자(무릎 · 아이)인데 한 번에 오래 타는 구간(261209: 무릎 불편한 엄마에게 차로 76분 · 110분)
            for j, l in enumerate(lg):
                if (l and not l.get('same') and (l.get('minutes') or 0) >= LONG_RIDE and l.get('mode') not in ('ferry', 'train')
                        and not any(AIRPORT.search(str(its[x]['name'] or '') + ' ' + str(its[x]['key'] or '')) for x in (j, j + 1))):   # 공항 오가기는 피할 수 없음
                    cx.long_rides.append('%d일: %s → %s %s %d분 — 몸이 불편한 동행에겐 길음 · 가까운 곳으로 바꾸거나 중간에 쉬는 곳을 넣을 것'
                                         % (i + 1, its[j]['name'] or '?', its[j + 1]['name'] or '?', mode_word(l['mode']), l['minutes']))
    cx.sun = [_sun_for(cx, i) for i in range(N)]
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
                                               brief['days'][i - 1]['title'] if i else '서울', cx.warn))
        _map_fallback(cx, i)
    meta, nav, cover, art = sheets.front(cx)
    days = [_day.build_day(cx, i) for i in range(N)]
    back = sheets.back(cx)          # has_assume 를 정함 → credits 가 링크를 건다
    plan = {'schema': SCHEMA, 'pack': brief['pack'], 'meta': meta, 'art_brief': art, 'nav_label': '%s %d월' % (pd.meta.get('city'), cx.dates[0].month),
            'nav': nav,
            'trip': {'city': pd.meta.get('city'), 'travelers': brief['trip']['who'], 'start': brief['trip']['start'],
                     'days': brief['trip']['total_days']},
            'cover': cover,
            'sections': [back, sheets.season(cx)] + days + [sheets.notes(cx), sheets.alt(cx), sheets.credits(cx)],
            'compose': {'v': 1, 'brief': brief, 'today': today}}
    plan['trip']['residue_ok'] = fit.residue_ok(plan, brief, pd, sorted(cx.gen_dates))
    for w in fit.self_check(plan):
        cx.warn(w)
    report = {'brief_chars': brief_chars, 'who': brief['trip']['who'], 'days': N, 'dropped': brief['dropped'],
              'steps': cx.steps if brief['trip'].get('steps') else None, 'figures_plan': {'expected': figs, 'foods': figures_plan},
              'residue_ok': plan['trip']['residue_ok'], 'warnings': cx.warnings, 'long_rides': cx.long_rides[:6]}
    return plan, report
