# -*- coding: utf-8 -*-
"""하루 일정 줄 — stops · meals · look 을 시각순으로 합치고, 구간(수단·분·출발 시각) · 걸음 추정 · 지도 칸(map_spec)을 만든다."""
import re

from ..caps import geo as capgeo
from .text import tmin, hm, cut

GEO_MODE = {'walk': 'walk', 'taxi': 'taxi', 'car': 'taxi', 'mrt': 'metro', 'bus': 'bus', 'drive': 'taxi', 'tram': 'bus'}
MAP_MODE = {'walk': 'walk', 'taxi': 'car', 'car': 'car', 'mrt': 'train', 'bus': 'train',
            'ferry': 'train', 'drive': 'car', 'train': 'train', 'tram': 'train'}
# 팩 compose.json 에 없는 수단의 한국어 이름 · 요금 칸(팩 값이 먼저)
MODE_KO = {'taxi': '택시', 'car': '대절 차', 'walk': '걸어서', 'mrt': '지하철', 'bus': '버스',
           'ferry': '페리', 'drive': '운전', 'train': '기차', 'tram': '트램'}
FARES = {'ferry': '요금 ⏳', 'drive': '주차 · 기름 ⏳', 'train': '요금 ⏳', 'tram': '요금 ⏳'}
# 도시 속도표에 없는 수단 — 직선 km × 굴곡 ÷ 평균 시속 + 타고 내리는 분(가정값 · 추정)
OWN_SPEED = {'ferry': (28.0, 1.15, 20), 'train': (70.0, 1.25, 15)}
WALK_MAX = 35          # 그날 기본 수단이 walk 여도, 한 구간이 이보다 길게 나오면 걷는 길로 보지 않는다
FERRY_WORDS = ('페리', '선착장', '여객선', '유람선', '배편', '부두', 'ferry', 'pier', 'boat')


def mode_ko(pd, mode):
    return (pd.cfg.get('mode_ko') or {}).get(mode) or MODE_KO.get(mode, mode)


def fare(pd, mode):
    return (pd.cfg.get('fares') or {}).get(mode) or FARES.get(mode, '⏳')


def _estimate(km, mode, city):
    """→ 이동 분(0 = 같은 자리)."""
    if mode in OWN_SPEED:
        if km < 0.03:
            return 0
        kmh, detour, fixed = OWN_SPEED[mode]
        return max(1, int(round(km * detour / kmh * 60 + fixed)))
    return capgeo.travel_minutes(km, GEO_MODE.get(mode, 'taxi'), city).get('minutes')


def _ferryish(a, b):
    txt = ' '.join('%s %s' % (x.get('name') or '', x.get('note') or '') for x in (a, b)).lower()
    return any(w in txt for w in FERRY_WORDS)
MAX_MAP_PLACES = 12
MAX_MAP_SEGS = 14


def merge_day(day, pd):
    """→ [item] · item = {t, ts, key, place, name, zh, note, stay, w, m, kinds:set, meal:idx|None, look:bool}"""
    items = []

    def add(ts, key, name, note, kind, stay=None, w=None, m=None, meal=None):
        p = pd.places.get(key) if key else None
        items.append({'t': tmin(ts), 'ts': ts, 'key': key, 'place': p, 'name': (p or {}).get('name') or name or '',
                      'zh': (p or {}).get('zh') or '', 'note': note or '', 'stay': stay, 'w': w, 'm': m,
                      'kinds': {kind}, 'meal': meal, 'look': False, 'order': len(items)})

    for s in day['stops']:
        add(s['t'], s['p'], s['name'], s['n'], 'stop', s['stay'], s['w'], s['m'])
    for j, ml in enumerate(day['meals']):
        add(ml['t'], ml['p'], ml['name'], ml['title'] or (ml['must'][0] if ml['must'] else ml.get('dish_name') or ''), 'meal', meal=j)
    items.sort(key=lambda x: (x['t'], x['order']))
    merged = []
    for it in items:
        if merged and merged[-1]['key'] and merged[-1]['key'] == it['key'] and merged[-1]['t'] == it['t']:
            prev = merged[-1]
            prev['kinds'] |= it['kinds']
            if it['meal'] is not None:
                prev['meal'] = it['meal']
            if it['note'] and it['note'] not in prev['note']:
                prev['note'] = (prev['note'] + ' · ' + it['note']).strip(' ·')
            for f in ('stay', 'w', 'm'):
                prev[f] = prev[f] if prev[f] is not None else it[f]
            continue
        merged.append(it)
    lk = day.get('look')
    if lk:
        t0 = tmin(lk['t']) if lk.get('t') else None
        target = None
        cands = [it for it in merged if lk.get('p') and it['key'] == lk['p']]
        if lk.get('p') and not cands:
            ts = (lk.get('t') or '').split('–')[0] or (merged[-1]['ts'] if merged else '12:00')
            p = pd.places.get(lk['p'])
            it = {'t': tmin(ts), 'ts': ts, 'key': lk['p'], 'place': p, 'name': (p or {}).get('name') or '', 'zh': (p or {}).get('zh') or '',
                  'note': lk.get('title') or '', 'stay': None, 'w': None, 'm': None, 'kinds': {'look'}, 'meal': None,
                  'look': True, 'order': 999}
            merged.append(it)
            merged.sort(key=lambda x: (x['t'], x['order']))
            target = it
        else:
            pool = cands or [it for it in merged if (it['place'] or {}).get('cat') == 'sun'] or merged
            if pool:
                target = min(pool, key=lambda it: abs(it['t'] - t0)) if t0 is not None else pool[0]
        if target:
            target['look'] = True
    return merged


def _with_parent(pd, k):
    p = pd.places.get(k) or {}
    par = p.get('parent')
    return [k, par] if p.get('parent_coord') and par in pd.places else [k]


def _hint_minutes(pd, a, b, mode):
    """팩 이동 힌트(같은 좌표를 쓰는 부모 장소 힌트까지)."""
    for aa in _with_parent(pd, a):
        for bb in _with_parent(pd, b):
            if aa == bb:
                continue
            for h in pd.hint(aa, bb):
                hm_ = h.get('mode')
                ok = (hm_ in ('car', 'taxi') and mode in ('taxi', 'car')) or (hm_ == 'walk' and mode == 'walk')
                if ok and isinstance(h.get('min'), (int, float)):
                    lo, hi = int(h['min']), int(h.get('max') or h['min'])
                    return hi, lo, bool(h.get('approx'))
    return None


def legs(items, day, pd, warn, n):
    """이웃 두 곳 사이 구간 → [leg | None] (len = len(items)-1)."""
    city = pd.cfg.get('geo_city')
    out = []
    for i in range(1, len(items)):
        a, b = items[i - 1], items[i]
        if a['key'] and a['key'] == b['key']:
            out.append(None)
            continue
        mode = b['m'] or day['move'] or 'taxi'
        mk = mode_ko(pd, mode)
        minutes, label = None, None
        hint = _hint_minutes(pd, a['key'], b['key'], mode) if a['key'] and b['key'] else None
        la, lb = (a['place'] or {}).get('ll'), (b['place'] or {}).get('ll')
        if hint:
            hi, lo, approx = hint
            minutes = hi
            label = '%s %d~%d분' % (mk, lo, hi) if (lo != hi and not approx) else '%s ≈%d분' % (mk, hi)
        elif la and lb:
            km = capgeo.haversine_km(la, lb)
            minutes = _estimate(km, mode, city)
            if minutes == 0:
                out.append({'mode': mode, 'minutes': 0, 'label': '같은 건물', 'same': True, 'dep': None})
                continue
            if mode == 'walk' and minutes > WALK_MAX and pd.cfg.get('generic'):
                # 걸어서 못 갈 거리 — 수단을 안 준 구간(그날 기본 walk)은 서버가 고쳐 잡고, 걸음 수에 넣지 않는다
                was = minutes
                mode = 'ferry' if (_ferryish(a, b) and km > 2) else 'taxi'
                mk = mode_ko(pd, mode)
                minutes = _estimate(km, mode, city)
                warn('%d일 %s→%s: 걸어서 ≈%d분 거리 — %s(≈%d분)로 잡음 · 맞는 수단인지 확인'
                     % (n, cut(a['name'], 10), cut(b['name'], 10), was, mk, minutes))
            label = '%s ≈%d분' % (mk, minutes)
        else:
            label = '%s · 이동 ⏳ 확인 필요' % mk
        if minutes is not None:
            # 출발 = 다음 곳 시각 − 이동 분(거꾸로 잡음) — 도착지에서 몇 시간씩 비어 기다리지 않게
            dep = b['t'] - minutes
            if dep < a['t']:
                warn('%d일 %s→%s 시간이 모자람(%s 도착 뒤 이동 ≈%d분이면 %s 도착 · 일정은 %s)'
                     % (n, cut(a['name'], 10), cut(b['name'], 10), a['ts'], minutes, hm(a['t'] + minutes), b['ts']))
                dep = a['t']
            elif a['stay'] is not None and a['t'] + a['stay'] > dep:
                warn('%d일 %s 머묾 %d분이면 %s에 늦음 — %s 출발(머묾 %d분)로 잡음'
                     % (n, cut(a['name'], 10), a['stay'], b['ts'], hm(dep), dep - a['t']))
            elif a['stay'] is not None and dep - (a['t'] + a['stay']) > 90:
                warn('%d일 %s 머묾 %d분 뒤 %s 출발까지 %d분이 빔 — 일정이나 머묾을 채우세요'
                     % (n, cut(a['name'], 10), a['stay'], hm(dep), dep - a['t'] - a['stay']))
        elif a['stay'] is not None:
            dep = a['t'] + a['stay']
        else:
            dep = a['t']
        out.append({'mode': mode, 'minutes': minutes, 'label': label, 'same': False, 'dep': dep})
    return out


MEAL_CAP = 90      # 머묾분을 안 준 끼니는 다음 일정까지 비어 있어도 90분까지만 체류로 셈


def stay_minutes(items, lg):
    """머무는 분(주어진 값 → 다음 출발 − 도착 · 끼니는 90분까지)."""
    out = []
    for i, it in enumerate(items):
        if it['stay'] is not None:
            dep = lg[i].get('dep') if i < len(lg) and lg[i] and not lg[i].get('same') else None
            out.append(min(it['stay'], max(0, dep - it['t'])) if dep is not None else it['stay'])
        elif i < len(lg) and lg[i] and lg[i].get('dep') is not None:
            out.append(max(0, lg[i]['dep'] - it['t']))
        elif i + 1 < len(items) and (i >= len(lg) or lg[i] is None or lg[i].get('same')):
            out.append(max(0, items[i + 1]['t'] - it['t']))
        else:
            out.append(None)
        if it['stay'] is None and it['meal'] is not None and out[-1]:
            out[-1] = min(out[-1], MEAL_CAP)
    return out


def steps(items, lg, pd):
    cfg = pd.cfg
    spm = cfg.get('steps_per_min', 100)
    wd = cfg.get('walk_default', {})
    total = cfg.get('base_steps', 1500)
    walks = []
    for it in items:
        w = it['w'] if it['w'] is not None else wd.get((it['place'] or {}).get('cat'), 0) if it['place'] else 0
        total += w * spm
        if it['w']:
            walks.append(it['name'])
    for l in lg:
        if l and l['mode'] == 'walk' and l['minutes']:
            total += l['minutes'] * spm
    return int(round(total, -2)), walks


def _map_key(it, pd):
    p = it['place']
    if not p or not p.get('ll'):
        return None
    par = p.get('parent')
    if p.get('parent_coord') and par in pd.places and pd.places[par].get('ll'):
        return par
    return it['key']


def map_spec(n, side, day, items, lg, pd, sun, date_line, prev_title, warn):
    places, segs, order = {}, [], 0
    dropped = []
    for it in items:
        k = _map_key(it, pd)
        if not k:
            if it['key'] or it['name']:
                dropped.append(it['name'])
            continue
        p = pd.places[k]
        if k not in places:
            if len(places) >= MAX_MAP_PLACES:
                dropped.append(it['name'])
                continue
            e = {'lines': []}
            if p.get('cat') == 'stay':
                nm = p.get('name') or k
                e['name'] = '★ 숙소 · ' + (nm if len(nm) <= 8 else nm.split(' ')[0])
            else:
                order += 1
                e['no'] = str(order)
            places[k] = e
        e = places[k]
        if pd.meta.get('generic') and 'll' not in e:      # 기본판: 팩 places.json 에 없는 곳 — 지도 칸을 직접 준다
            from .generic import KINDS
            kd = KINDS.get(p.get('kind'), KINDS['landmark'])
            e.update({'ll': p['ll'], 'name': e.get('name') or cut(p.get('name') or k, 12), 'icon': kd[2], 'cat': kd[1]})
            if p.get('zh') and re.search(r'[぀-ヿ㐀-鿿]', p['zh']):
                e['zh'] = cut(p['zh'], 10)
        if (p.get('cat') == 'sun' or it['look']) and p.get('cat') != 'stay':
            e['sun'] = True
        if len(e['lines']) < 6:
            e['lines'].append([it['ts'], cut(it['note'] or it['name'], 16)])
    for nm in dropped:
        if nm:
            warn('%d일 지도: %s은 좌표가 없어 지도에서 뺌' % (n, cut(nm, 16)))
    for i, l in enumerate(lg):
        if not l or l.get('same'):
            continue
        a, b = _map_key(items[i], pd), _map_key(items[i + 1], pd)
        if not a or not b or a == b or a not in places or b not in places:
            continue
        if len(segs) >= MAX_MAP_SEGS:
            warn('%d일 지도: 선이 %d개를 넘어 뒤를 뺌' % (n, MAX_MAP_SEGS))
            break
        segs.append({'a': a, 'b': b, 'label': cut(l['label'].replace(' · 이동 ⏳ 확인 필요', ' ⏳'), 18),
                     'mode': MAP_MODE.get(l['mode'], 'car')})
    out = {'track': 'TRACK %d · %s' % (n, side), 'head': cut(day['title'], 24),
            'relay': cut('%s → %s' % (cut(prev_title, 10), cut(day['big'], 16)), 30),
            'date_line': date_line, 'sun': [sun['sunrise'][:5], sun['sunset'][:5]],
            'places': places, 'segs': segs}
    if pd.meta.get('generic') and (pd.geo or {}).get('sunset_bearing') is not None:
        out['sunset_bearing'] = pd.geo['sunset_bearing']
    return out
