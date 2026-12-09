# -*- coding: utf-8 -*-
"""날 지면(sections[d{n}]) — 브리프 판단 + 팩 사실 + 계산 값으로 블록을 만든다."""
import math
import re

from . import itinerary
from .text import (esc, nw, bold_times, tmin, hm, dur, md, dow, dotted, mmdd_dot, cut, wrap_lines, money_range,
                   won_range, DOW_EN)


def _pill(booking):
    b = booking or ''
    if 'TO-BOOK' in b or '예약' in b and 'WALK' not in b:
        return '<span class="pill p-book">📞 예약 필요</span>'
    if 'WALK-IN' in b:
        return '<span class="pill p-walk">🚶 그냥 가도 됨</span>'
    return '<span class="pill p-need">⏳ 예약 방식 확인</span>'


def _closed_today(place, date):
    c = (place or {}).get('closed') or ''
    m = re.match(r'^(?:매주\s*)?([월화수목금토일])요일', c.strip())
    return bool(m and m.group(1) == dow(date))


def season_words(e):
    """제철 항목의 음식 낱말(한자 · 짧은 이름 첫 낱말) — 끼니 ⛔ 와 부딪히는지 볼 때."""
    ws = re.findall(r'[㐀-鿿]{2,}', e.get('h3') or '')
    first = (e.get('short') or '').split(' ')[0]
    if len(first) >= 2:
        ws.append(first)
    return ws


def season_fits(cx, sid, date, no=''):
    """제철 sid 를 이 날(date) · 이 끼니(⛔ no)에 붙여도 되나 — 이번 판에 실림 · 그날이 기간 안 · ⛔ 에 그 음식이 없음."""
    e = cx.season_by.get(sid)
    if not e or sid not in cx.season_ids:
        return False
    if date is not None and not cx.in_season(e, date):
        return False
    if no and any(w in no for w in season_words(e)):
        return False
    return True


def _season_tags(cx, places, limit=2, date=None, no=''):
    seen = []
    for p in places:
        for sid in (p or {}).get('season') or []:
            if sid not in seen and season_fits(cx, sid, date, no):
                seen.append(sid)
    return ''.join('<a class="tag" href="#%s">🌿 %s</a>' % (sid, esc(cx.season_short[sid])) for sid in seen[:limit])


def _sun_item(items, pd=None, date=None, pin=None):
    if pin:                      # 여행 중 반영이 고정한 해 장면 기준 들름(코디 들름) — 그날 그 곳이 남아 있을 때만
        c = [it for it in items if it.get('key') == pin and 'stop' in (it.get('kinds') or ())]
        if c:
            return next((it for it in c if it.get('look')), c[0])
    if pd is not None and date is not None and (pd.meta or {}).get('generic'):
        return _generic_sun_item(items, pd, date)
    for it in items:
        if it['look']:
            return it
    for it in items:
        if (it['place'] or {}).get('cat') == 'sun':
            return it
    return None


def _generic_sun_item(items, pd, date):
    """기본판: 코디 장소가 아니라 그날 일몰 무렵(일몰 2시간 전 ~ 박명 끝 45분 뒤)에 닿는 바깥 장소를 해 보는 곳으로 본다."""
    from ..caps import sun as capsun
    c = pd.cfg.get('center')
    if not c:
        return None
    r = capsun.compute(c[0], c[1], date.isoformat(), pd.cfg.get('tz', 'UTC'))
    ss, cd = tmin((r.get('sunset') or '')[:5]), tmin((r.get('civil_dusk') or '')[:5])
    if ss is None:
        return None
    pool = [it for it in items if it.get('place') and it['t'] is not None and 'stop' in it['kinds']
            and it['place'].get('cat') not in ('food', 'stay', 'hub') and not it['place'].get('indoor')
            and ss - 120 <= it['t'] <= (cd or ss) + 45]
    if pool:
        return min(pool, key=lambda it: abs(it['t'] - ss))
    return next((it for it in items if (it.get('place') or {}).get('cat') == 'sun'), None)


_INTERNAL = re.compile(r'v\d|r_[a-z]+|\bF\d+|food\.md|plan|facts|guide|brief|days\.py|(?<![A-Za-z])[MDSC]\d+\b|\d{1,2}/\d{1,2}|BR\d|빌더|견본|좌표|bella|§|grandview|「센과|OPTION|차선책|대체지|백업|후보|\d+차')


_UNSURE = re.compile(r'출처|재확인|미조회|확인 못|확인 안 됨|블로그|보도 표기|검증 안')
# 글쓴이 · 사실 확인 메모(고객 글이 아님) — 12/5 검수: 「절정」 금지 · 미확인 · 장소 재료 · 「가 아니라」 · 대체 · 방문 안 함
_WRITER = re.compile(r'폐업|대체|방문 안 함|지도 방향|금지|미확인|재료|가 아니라|쓰지 않|넣지 말|일부러 뺀|손님|📺|세계테마기행|'
                     r'\d{4}-\d{2}|⚠|△|◎|표지 장면|컷\b|컷\.|요청해 볼|확정 메뉴 아님|만실이면')
_WEEKDAY = re.compile(r'([월화수목금토일])요일')
_SOLSTICE = re.compile(r'동지|冬至')


def _scrub_paren(s):
    return re.sub(r'\(([^()]*)\)', lambda m: '' if (_INTERNAL.search(m.group(1)) or _UNSURE.search(m.group(1))
                                                     or _WRITER.search(m.group(1)) or '재조회' in m.group(1)) else m.group(0), s)


def clean_note(p, n=220, date=None, solstice=False):
    """팩 장소 메모 → 고객에게 보여도 되는 문장만. 내부 참조 · 견본 날짜 · 편명 · 출처 메모 · 글쓴이 메모(금지 · 미확인 ·
    재료 · 대체 · 폐업 · 방문 안 함) 문장은 뺀다. date 를 주면 다른 요일 이야기(「일요일 붐빔」)를, solstice=False 면
    동지 문장을 뺀다(동지가 여행 안에 없을 때)."""
    sents = re.split(r'(?<=[.。])\s+', ((p or {}).get('note') or '').replace('\xa0', ' '))
    keep = []
    for x in sents:
        x = re.sub(r'\s*[✔✓○]', '', _scrub_paren(x.strip())).strip()
        if not x or _INTERNAL.search(x) or _UNSURE.search(x) or _WRITER.search(x):
            continue
        if not solstice and _SOLSTICE.search(x):
            continue
        if date is not None:
            wd = _WEEKDAY.findall(x)
            if wd and dow(date) not in wd:
                continue
        keep.append(re.sub(r'\s{2,}', ' ', x))
    return cut(' '.join(keep), n)


def booking_ko(v):
    """팩 예약 칸 → 고객 말(TO-BOOK · WALK-IN 같은 내부 표기와 ✔ 를 뺀다)."""
    s = re.sub(r'\s*[✔✓]', '', str(v or '')).strip()
    s = re.sub(r'TO-BOOK(?=\s*·\s*예약 권장)\s*·\s*', '', s)
    s = s.replace('TO-BOOK', '예약 필요').replace('WALK-IN', '예약 없이')
    return _scrub_paren(s).strip(' ·')


_FLIGHT_URL = re.compile(r'/flight/[^/]*?_([A-Z0-9]{2})_(\d{2,4})\b')


def place_sources(p, flights, n=2):
    """장소 출처 URL — 편명 페이지(…/flight/EVA_Air_BR_155)는 그 편을 손님이 탈 때만."""
    fl = re.sub(r'[\s_\-]', '', json_dumps(flights or {})).upper()
    out = []
    for x in (p or {}).get('sources') or []:
        if not (isinstance(x, str) and x.startswith('https://')):
            continue
        m = _FLIGHT_URL.search(x)
        if m and (m.group(1) + m.group(2)) not in fl:
            continue
        out.append(x)
    return out[:n]


def json_dumps(v):
    import json
    return json.dumps(v, ensure_ascii=False)


def short_name(name):
    return cut(re.sub(r'\(.*?\)', '', name or '').strip() or (name or ''), 18)


def scrub(v):
    """팩 칸 값의 괄호 메모 가운데 내부 말이 든 것을 뺀다(「17:00–24:00(plan 값 …)」) · 「— 2026-12는 12/7」 같은 제작 주석도."""
    s = re.sub(r'\s*[—–-]\s*\d{4}-\d{2}는\s*[\d/ ·,]+$', '', str(v or '').replace('\xa0', ' '))
    s = re.sub(r'\s*[✔✓]', '', s)
    return _scrub_paren(s).strip()


def josa_ro(word):
    ch = (word or ' ')[-1]
    if '가' <= ch <= '힣':
        jong = (ord(ch) - 0xAC00) % 28
        return '으로' if jong not in (0, 8) else '로'
    return '로'


def place_line(p, name):
    """1순위 칸: 이름 · 한자 · 미쉐린 · 주소 · 시간 · 휴무 · 전화(빈 칸은 뺌)."""
    if not p:
        return '<b>%s</b> ⏳ 확인 필요' % esc(name)
    parts = ['<b>%s %s</b>' % (esc(p.get('name')), esc(p.get('zh') or ''))]
    for k, pre in (('michelin', '미쉐린 '), ('address', ''), ('hours', ''), ('closed', '휴무 '), ('phone', '☎ ')):
        v = p.get(k)
        if k == 'michelin' and isinstance(v, str):
            v = re.sub(r'\(.*?\)', '', v).strip()
            pre = '' if v.startswith('미쉐린') else pre
        if isinstance(v, str) and scrub(v):
            parts.append(pre + esc(scrub(v)))
    return ' · '.join(parts)


def build_day(cx, i):
    b = cx.brief
    trip = b['trip']
    day = b['days'][i]
    n = i + 1
    N = len(b['days'])
    date = cx.dates[i]
    items, lg, mins = cx.items[i], cx.legs[i], cx.mins[i]
    sun = cx.sun[i]
    pd = cx.pd
    mode_ko = pd.cfg.get('mode_ko', {})
    side = 'SIDE A' if n <= math.ceil(N / 2) else 'SIDE B'
    moves = sum(1 for l in lg if l and not l.get('same'))
    date_line = 'TRACK %d · %s %s · 이동 %d회' % (n, dotted(date), DOW_EN[date.weekday()], moves)
    prev_title = b['days'][i - 1]['title'] if i else '서울'
    pend = cx.pending.setdefault(n, [])
    tags_day, seen_t = [], set()
    for it in items:      # 끼니면 그 끼니 ⛔ 와 부딪히는 제철은 빼고(명푸 ⛔ 烏魚子 → 숭어 어기 안 붙임)
        no_ = (day['meals'][it['meal']].get('no') or '') if it['meal'] is not None else ''
        for t_ in re.findall(r'<a class="tag"[^>]*>.*?</a>', _season_tags(cx, [it['place']], date=date, no=no_)):
            if day.get('notag') and any('href="#%s"' % x in t_ for x in day['notag']):
                continue
            if t_ not in seen_t:
                seen_t.add(t_)
                tags_day.append(t_)
    tags_day = ''.join(tags_day[:2])
    sec = {'type': 'day', 'id': 'd%d' % n, 'style': '--track-accent:%s' % cx.accent(i), 'no': '%02d' % n, 'side': side,
           'date_line': date_line, 'title': esc(day['title']), 'mood': esc(day['mood']),
           'transition_html': '어제 → 오늘: %s → %s%s' % (esc(cut(prev_title, 24)), esc(cut(day['big'], 40)), (' · ' + tags_day) if tags_day else ''),
           'sun_html': '☀ <b>%s</b> · ☾ <b>%s</b><span>골든아워 %s–%s · 시민박명 끝 %s · 해 지는 쪽 %s°</span>'
                       % (sun['sunrise'], sun['sunset'], sun.get('golden_start') or '⏳', sun['sunset'], sun['civil_dusk'], cx.bearing)}
    body = []
    # ① 오늘 한 화면
    rows = ''.join('<tr><th>%s</th><td>%s</td></tr>' % (k, bold_times(esc(v))) for k, v in zip(('장면', '판단', '예약', '옷', '비'), day['screen']))
    body.append({'kind': 'html', 'html': '<div class="box"><b>오늘 한 화면</b><table class="grid-t mini"><tbody>%s</tbody></table></div>' % rows})
    # ③ daytop
    rain = next((v for k, v in day['alt'] if k.startswith('비')), '') or (day['screen'][4] if day['screen'][4] not in ('', '—') else '')
    fixed = next(((k, v) for k, v in day['alt'] if k in ('개면', '그치면', '잦아들면')), None)
    if fixed:                       # 여행 중 날씨를 이미 반영한 날 — 비 판정 문장 대신 바꾼 사실과 되돌리는 길
        side_html = ['<div class="sem caution"><b>날씨</b> — 이미 바꾼 일정입니다. <a href="#d%d-rain">%s</a> %s.</div>'
                     % (n, esc(fixed[0]), esc(fixed[1].rstrip('.')))]
    elif rain:
        side_html = ['<div class="sem caution"><b>비 판정</b> — %s <a href="#d%d-rain">비 판</a>으로: %s.</div>'
                     % (esc(pd.cfg.get('rain_rule', '')), n, esc(rain.rstrip('.')))]
    else:
        side_html = ['<div class="sem caution"><b>비 판정</b> — %s <a href="#d%d-rain">오늘의 차선책</a>을 봅니다.</div>'
                     % (esc(pd.cfg.get('rain_rule', '')), n)]
    lad = ['<tr><td>%s</td><td>%s</td></tr>' % (it['ts'], esc(cut(it['name'] + (' · ' + it['note'] if it['note'] else ''), 40))) for it in items[:6]]
    si = _sun_item(items, cx.pd, date, day.get('sun_p'))
    if si and ((si.get('place') or {}).get('cat') == 'stay'):
        # 해 장면을 숙소(이른 체크인)로 바꾼 날 — 객실 체크인을 일몰과 견주지 않고 체크인 시각만
        if not any(it is si for it in items[:6]):
            lad.append('<tr><td>%s</td><td>%s 체크인</td></tr>' % (si['ts'], esc(cut(si['name'], 16))))
        si = None
    if si:
        a, ss, cd = si['t'], tmin(sun['sunset']), tmin(sun['civil_dusk'])
        if a <= ss:
            lad.append('<tr><td>%s</td><td>%s 도착 = 일몰 %s보다 %d분 앞</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['sunset'], ss - a))
        elif a <= cd:
            lad.append('<tr><td>%s</td><td>%s 도착 = 해 진 뒤 %d분 · 박명 끝 %s까지</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), a - ss, sun['civil_dusk']))
        else:
            lad.append('<tr><td>%s</td><td>%s 도착은 박명 끝 %s 뒤 — 야경 장면</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['civil_dusk']))
            cx.warn('%d일: %s 도착 %s 이 박명 끝 %s 뒤' % (n, cut(si['name'], 12), si['ts'], sun['civil_dusk']))
    side_html.append('<h3>경계 조건</h3><table class="ladder"><tbody>%s</tbody></table>' % ''.join(lad))
    mv_total = sum(l['minutes'] or 0 for l in lg if l and not l.get('same'))
    if moves:
        side_html.append('<p class="small">이동 %d회 · 합 ≈%d분(추정) · 장소 사이는 %s</p>'
                         % (moves, mv_total, esc(itinerary.mode_ko(pd, day['move']))))
    st = cx.steps[i]
    if trip.get('steps'):
        over = st > trip['steps']
        side_html.append('<p class="small">걸음 ≈%s보(추정) · 하루 상한 %s보%s</p>'
                         % (format(st, ','), format(trip['steps'], ','), ' — ⚠ 상한을 넘음' if over else ''))
        if over:
            cx.warn('%d일 걸음 ≈%s보 — 상한 %s보를 넘음' % (n, format(st, ','), format(trip['steps'], ',')))
    if 'knee' in trip['tags']:
        walks = cx.walks[i]
        mk_ = itinerary.mode_ko(pd, day['move'])
        if walks:
            line = pd.cfg.get('tag_lines', {}).get('knee', '').format(mode=mk_, walks=' · '.join(esc(cut(w, 14)) for w in walks))
        else:
            line = '장소 사이는 모두 %s · 오늘은 오래 걷는 곳이 없습니다.' % mk_
        side_html.append('<div class="sem caution"><b>무릎</b> — %s</div>' % line)
    stay_key = cx.night_stay(i)
    stay_name = (pd.places.get(stay_key) or {}).get('name') if stay_key else None
    body.append({'kind': 'daytop', 'flip': False,
                 'map_spec': cx.map_specs[i],
                 'map_caption': 'Track %d 지도 · %s이동 분은 추정(≈)' % (n, ('숙소(%s) · ' % esc(stay_name)) if stay_name else ''),
                 'side_html': '\n'.join(side_html)})
    # ④ timeline + 장면 · 끼니 번호(문서 순번)
    events = []
    codes = {}
    for j, it in enumerate(items):
        if it['look'] and day.get('look'):
            k = cx.next_scene()
            codes[(j, 'look')] = k
            events.append((it['t'], 0, 'look', j, k))
        if it['meal'] is not None:
            k = cx.next_meal()
            codes[(j, 'meal')] = k
            events.append((it['t'], 1, 'meal', j, k))
    events.sort()
    rows = []
    fares = pd.cfg.get('fares', {})
    for j, it in enumerate(items):
        p = it['place']
        cat = (p or {}).get('cat')
        note_bits, links = [], []
        tn = ''
        if (j, 'look') in codes:
            tn = 'S%d' % codes[(j, 'look')]
            links.append('<a href="#s%d">코디 C%d</a>' % (codes[(j, 'look')], codes[(j, 'look')]))
        if (j, 'meal') in codes:
            tn = (tn + ' ' if tn else '') + 'M%d' % codes[(j, 'meal')]
            links.append('<a href="#m%d">끼니 M%d</a>' % (codes[(j, 'meal')], codes[(j, 'meal')]))
        if cat == 'stay' and '체크인' in it['note']:
            tn = tn or '체크인'
        if p:
            what = '<b class="nm">%s %s</b>' % (esc(it['name']), esc(it['zh']))
        else:
            what = '<b class="nm">%s</b> ⏳ 확인 필요' % esc(it['name'])
            pend.append('%s 위치·영업' % cut(it['name'], 14))
        if it['note']:
            what += ' — ' + esc(it['note'])
        if links:
            what += ' ' + ' · '.join(links)
        if p and it['key'] not in cx.noted:
            cx.noted.add(it['key'])
            bits = []
            cn = clean_note(p, date=date, solstice=cx.is_solstice(date))
            if cn and getattr(cx, 'avoid', None) and cx.avoid.search(cn):      # 빼 달라고 한 재료를 권하는 문장은 싣지 않는다
                cn = ' '.join(x for x in re.split(r'(?<=[.。])\s+', cn) if not cx.avoid.search(x))
            if cn:
                bits.append(esc(cn))
            if it['meal'] is None and cat in ('nature', 'sun', 'food'):
                for k2, pre in (('hours', '시간 '), ('closed', '휴무 ')):
                    if isinstance(p.get(k2), str) and scrub(p[k2]):
                        bits.append(pre + esc(cut(scrub(p[k2]), 40)))
            if bits:
                what += '<br/><span class="hist">%s</span>' % ' · '.join(bits)
        if cat == 'stay' and '체크인' in it['note']:
            what += '<div class="inbox">%s</div>' % pd.cfg.get('checkin_check', '')
        cost = []
        if mins[j]:
            cost.append('체류 <span class="dur">%s</span>' % dur(mins[j]))
        if it['meal'] is not None:
            ml = day['meals'][it['meal']]
            if ml.get('price'):
                cost.append('<span class="money">%s</span>' % money_range(cx.sym, *ml['price']))
            elif p and p.get('price'):
                cost.append(esc(p['price']))
            else:
                cost.append('금액 ⏳')
                pend.append('%s 가격대' % cut(it['name'], 14))
            if p and not p.get('booking'):
                pend.append('%s 예약 방식' % cut(it['name'], 14))
        elif cat in ('nature', 'sun') and not (p or {}).get('price'):
            cost.append('입장 ⏳')
        rows.append({'kind': 'stay', 'time': it['ts'], 'time_note': tn, 'what_html': what,
                     'what_cls': 'a' if ((j, 'look') in codes or (j, 'meal') in codes) else '', 'cost_html': ' · '.join(cost) or '—'})
        if j < len(lg) and lg[j] and not lg[j].get('same'):
            l = lg[j]
            nxt = items[j + 1]
            mk = itinerary.mode_ko(pd, l['mode'])
            d = l['label'][len(mk):].strip() if l['label'].startswith(mk) else l['label']
            if l['minutes'] is None:
                pend.append('%s→%s 이동' % (cut(it['name'], 8), cut(nxt['name'], 8)))
            say = ''
            if l['mode'] in ('taxi', 'car') and nxt['zh'] and nxt['key'] != (items[0]['key'] if items else None):
                zh0 = nxt['zh'].split(' · ')[0].split('(')[0].strip()
                if pd.cfg.get('say_taxi'):          # 기본판: 현지 말 문장은 짓지 않고 현지 표기만 보여 준다
                    say = ' <span class="say">%s</span>' % pd.cfg['say_taxi'].format(local=esc(zh0))
                else:
                    say = (' <span class="say">기사님께: <span class="kai">請到%s</span> — %s%s 가 주세요</span>'
                           % (esc(zh0), esc(cut(nxt['name'], 16)), josa_ro(cut(nxt['name'], 16))))
            rows.append({'kind': 'mv', 'time': hm(l['dep']) if l.get('dep') is not None else it['ts'], 'time_note': '',
                         'what_html': '%s → %s%s' % (esc(mk), esc(nxt['name']), say), 'what_cls': '',
                         'cost_html': '%s <span class="dur">%s</span> · %s' % (esc(mk), esc(d), itinerary.fare(pd, l['mode']))})
    if day.get('opt'):
        rows.append({'kind': 'opt', 'time': 'OPTION', 'time_note': '', 'what_html': esc(day['opt']), 'what_cls': '', 'cost_html': '—'})
    if day['move'] == 'car':
        pend.append('대절 차 요금')
    body.append({'kind': 'timeline', 'head': ['시각', '장면 · 할 일', '이동 · 비용'], 'rows': rows})
    # ⑤ ⑥ 장면 · 끼니(시각 순서)
    for t, _, kind, j, k in events:
        it = items[j]
        if kind == 'look':
            body.append(_scene(cx, n, date, day, it, k, sun))
        else:
            prev = items[j - 1]['name'] if j else '숙소'
            it['_j'] = j
            body.append(_meal(cx, n, i, date, day, it, k, prev))
    # ⑦ 장소 출처
    # ⑥-2 오늘 가는 곳 — 주소(한자) · 영업 · 전화 · 예약(팩 값 그대로 · 없으면 ⏳)
    cards, seen_c = [], set()
    for it in items:
        p = it['place']
        if not p or it['key'] in seen_c or p.get('cat') in ('hub', 'stay', 'landmark'):
            continue
        seen_c.add(it['key'])
        bits = []
        if p.get('address'):
            bits.append(esc(scrub(p['address'])))
        elif p.get('cat') == 'food':
            bits.append('주소 ⏳')
        if scrub(p.get('hours') or ''):
            bits.append('영업 ' + nw(esc(scrub(p['hours']))))
        if p.get('closed'):
            bits.append('휴무 ' + esc(cut(scrub(str(p['closed'])), 20)))
        if p.get('phone'):
            bits.append('📞 ' + nw(esc(p['phone'])))
        if p.get('booking'):
            bits.append(esc(cut(booking_ko(re.split(r'\s*·\s*', str(p['booking']).replace('TO-BOOK · 예약 권장', '예약 권장'))[0]), 20)))
        if not bits:
            continue
        cards.append('<tr><th>%s%s</th><td>%s</td></tr>' % (esc(short_name(it['name'])), (' <span class="han">%s</span>' % esc(p['zh'])) if p.get('zh') else '', ' · '.join(bits)))
    if cards:
        body.append({'kind': 'html', 'html': '<div class="box"><b>오늘 가는 곳 — 주소 · 영업 · 연락</b><table class="grid-t mini"><tbody>%s</tbody></table><span class="small">가게 사정으로 바뀔 수 있어 전날 한 번 더 확인합니다.</span></div>' % ''.join(cards)})
    src = []
    seen = set()
    for it in items:
        p = it['place']
        if not p or it['key'] in seen:
            continue
        seen.add(it['key'])
        u = place_sources(p, trip.get('flights'))
        if u:
            src.append('<b>%s</b> — %s' % (esc(p.get('name')), ' · '.join(esc(x) for x in u)))
    if src:
        body.append({'kind': 'appendix', 'title': '장소 출처', 'html': '<p class="small">%s</p>' % '<br/>'.join(src)})
    # ⑧ 차선책
    arows = [{'k': esc(k), 'v': esc(v)} for k, v in day['alt']]
    for ml in day['meals']:
        if ml.get('alt'):
            a = ml['alt']
            an = (pd.places.get(a) or {}).get('name') or a
            arows.append({'k': '식당 자리 없음', 'v': '%s 자리 없음 → %s' % (esc((pd.places.get(ml['p']) or {}).get('name') or ml['name'] or ''), esc(an))})
    for r in b['risks']:
        when = r[1]
        if md(date) in when or '%d월 %d일' % (date.month, date.day) in when or '날마다' in when or '매일' in when or ('%d일' % n) in when.replace(' ', ''):
            arows.append({'k': esc(cut(r[0], 18)), 'v': '%s — %s' % (esc(r[1]), esc(r[2]))})
    body.append({'kind': 'alts', 'id': 'd%d-rain' % n, 'title': '🔁 오늘의 차선책 — Track %d' % n, 'rows': arows or [{'k': '비', 'v': '⏳ 그날 아침 예보를 보고 정합니다'}]})
    # ⑨ 비용
    who = {1: '한 분', 2: '두 분', 3: '세 분', 4: '네 분'}.get(trip['party'], '%d명' % trip['party'])
    if day.get('cost'):
        a, c = day['cost']
        fx = pd.cfg.get('fx', {}).get('krw_per_unit')
        wr = ('(≈ %s)' % won_range(a * fx, c * fx)) if fx else ''
        html = ('<b>Track %d 예상 비용</b> — %s 약 <span class="money">%s</span>%s · 추정 · 근거: 일반 시세. 항공·숙소 제외.'
                % (n, who, nw(money_range(cx.sym, a, c)), wr))
    else:
        html = '<b>Track %d 예상 비용</b> — 금액 ⏳ 확인 필요. 항공·숙소 제외.' % n
    body.append({'kind': 'cost', 'html': html})
    sec['body'] = body
    return sec


WX_LINE = {'더위': '이 날은 더위가 심함 — 얇게 입고 모자 · 물 · 그늘에서 쉬기',
           '추위': '이 날은 추위가 심함 — 한 겹 더 · 장갑 · 핫팩'}


def _scene(cx, n, date, day, it, k, sun):
    pd = cx.pd
    lk = day['look']
    ent = pd.looks[lk['card']]
    star = cx.star == n
    lvl = lk.get('level') or ('★★' if star else '★')
    t = lk.get('t') or it['ts']
    pl = it['name']
    gen = bool(pd.meta.get('generic'))
    tod, light_note, weather = ent.get('time_of_day') or '', ent.get('light_note') or '', '그림 속 날씨: %s' % (ent.get('weather_drawn') or '⏳')
    if gen:     # 기본판: 그림은 인물만(빛 · 배경 없음) — 빛과 기온 글은 그날 그 시각으로 쓴다
        from . import generic as _g
        t_ = tmin((t or '').split('–')[0])
        tod, light_note = _g.scene_light(sun, t_, bool((it['place'] or {}).get('indoor')))
        tc = _g.temp_at(pd, t_, tmin(sun.get('sunrise') or ''))
        weather = ('이 시각 평년 기온 어림 %d° 안팎 ⏳ · %s 옷차림' % (round(tc), _g.BAND_KO[_g.band(tc)])) if tc is not None else '기온은 출발 전 예보로 ⏳'
        if lk.get('wx') in WX_LINE:     # 여행 중 반영 · 추위 · 더위 — 평년 기온 말 대신 손님이 겪는 날씨(띠 「챙길 것」과 같은 말)
            weather = WX_LINE[lk['wx']]
        weather += ' · 그림은 옷차림 참고용'
    if lk.get('tod'):               # 여행 중 반영으로 코디를 다른 곳 · 시각으로 옮긴 판 — 그림 대신 실제 시간대 · 빛을 적는다
        tod = lk['tod']
    if lk.get('light'):
        light_note = lk['light']
    if lk.get('drawn'):
        weather = lk['drawn']
    line = '%s · %s %s · %s <span class="lv">%s</span>' % (esc(tod), md(date), esc(t), esc(pl), esc(lvl))
    if (it['place'] or {}).get('cat') == 'sun' and 'sz-shortday' in cx.season_ids:
        line += ' <a class="tag" href="#sz-shortday">🌿 일몰 %s</a>' % sun['sunset']
    # 빛 맞춤(경고만)
    t0 = tmin(t)
    light = ent.get('light')
    ss, cd, gs = tmin(sun['sunset']), tmin(sun['civil_dusk']), tmin(sun.get('golden_start') or '')
    bad = False
    if light == 'blue_hour':
        bad = not (ss - 10 <= t0 <= cd + 15)
    elif light == 'sunset':
        bad = not (ss - 90 <= t0 <= ss + 10)
    elif light == 'day' and gs:
        bad = t0 >= gs
    if bad and not gen:
        cx.warn('%d일 코디 %s: 그림의 빛(%s)과 시각 %s 이 안 맞음' % (n, lk['card'], light, t))
    w = ent.get('woman') or {}
    from ..cards import look_lines
    its, shoes = look_lines(ent, same=bool(lk.get('night')))   # 첫 판의 글은 그대로(바이트 불변) · 다시 고른 코디만 같은 옷을 한 번씩
    items = ''.join('<li>%s</li>' % esc(x) for x in its)
    pal = ''.join('<span class="sw" style="--c:%s">%s</span>' % (x.get('hex'), esc(x.get('name')))
                  for x in (w.get('palette') or [])[:5] if re.match(r'^#[0-9A-Fa-f]{3,8}$', str(x.get('hex', ''))))
    c3 = '<h4>신발 먼저</h4><p class="shoe">%s</p><p>%s</p>' % (esc(shoes), esc(w.get('extras') or ''))
    if lk.get('mom'):
        c3 += '<p class="small">%s</p>' % esc(lk['mom'])
    if lk.get('each'):   # 일행 각자 — 그림은 한 사람 예시라 구성원별 옷은 글로
        c3 += '<h4>우리 일행</h4><ul class="each">%s</ul><p class="small">그림은 옷 고르는 예시 한 벌</p>' % ''.join('<li>%s</li>' % esc(x) for x in lk['each'])
    if 'knee' in cx.brief['trip']['tags']:
        c3 += '<p class="small">굽 낮고 미끄럽지 않은 신발이 먼저 — 그림은 비슷한 코디</p>'
    if pal:
        c3 += '<details class="appx"><summary>팔레트</summary><div class="swatches">%s</div></details>' % pal
    return {'kind': 'scene', 'id': 's%d' % k, 'variant': ['r', 'star2'] if star else ['r'], 'code': 'S%d · C%d' % (k, k),
            'line_html': line,
            'look_card': {'id': lk['card'], 'code': 'C%d' % k, 'level': lvl, 'title': cut(lk.get('title') or day['big'], 30),
                          'time': '%s %s · %s' % (mmdd_dot(date).replace('.', '/'), DOW_EN[date.weekday()], t),
                          'place': cut(pl + (' · ' + it['note'] if it['note'] and it['note'] != lk.get('title') else ''), 40),
                          **({'same': True} if lk.get('night') else {})},
            'cols': ['<h4>장면</h4><p>%s</p><h4>빛</h4><p>%s</p><p class="small">%s</p>' % (
                         esc(lk.get('scene') or day['big']), esc(light_note), esc(weather)),
                     '<h4>The Look</h4><ol>%s</ol>' % items, c3]}


def today_md(cx):
    import datetime as _dt
    t = _dt.date.fromisoformat(cx.today)
    return (t.month, t.day)


def _meal(cx, n, i, date, day, it, k, prev_name):
    pd = cx.pd
    ml = day['meals'][it['meal']]
    p = it['place']
    rel = cx.brief['trip']['rel']
    dish = pd.foods.get(ml['dish']) if ml.get('dish') else None
    dz = (dish or {}).get('dish') or {}
    title = ml.get('title') or cut(ml.get('dish_name') or dz.get('ko') or (ml['must'][0] if ml['must'] else short_name(it['name'])), 30)
    fields = []
    if ml.get('want'):
        fields.append({'k': '원하는 경험', 'v': esc(ml['want'])})
    if ml.get('why'):
        fields.append({'k': '💞 %s 이유' % esc(rel), 'v': esc(ml['why'])})
    first = place_line(p, it['name'])
    if p:
        first += ' ' + _pill(p.get('booking'))
        if _closed_today(p, date):
            first += ' · ⚠ %s(%s)은 휴무일 — 날을 바꾸세요' % (md(date), dow(date))
            cx.warn('%d일 %s: %s(%s)은 휴무일' % (n, it['name'], md(date), dow(date)))
    fields.append({'k': '1순위', 'v': first})
    must = list(ml['must'])
    if not must and ml.get('dish_name'):        # 기본판: 요리 이름(+ 현지 표기)이 곧 ★필수
        must = ['%s%s' % (ml['dish_name'], (' ' + ml['dish_local']) if ml.get('dish_local') else '')]
    lis = []
    use_card = (i, it['meal']) in cx.food_alloc and dish is not None
    dish_star = False
    if dish is not None:
        toks = re.findall(r'[㐀-鿿]{2,}', dz.get('zh') or '')
        if toks and not any(tk in ' '.join(must) for tk in toks):
            dish_star = True
            like = re.sub(r'^=\s*', '', dz.get('like') or '')
            lis.append('<li class="star">%s %s — 「%s」 ★필수</li>' % (esc(dz.get('zh')), esc(dz.get('ko')), esc(cut(like, 30))))
    for j, m in enumerate(must):
        star = not lis and j == 0
        lis.append('<li%s>%s%s</li>' % (' class="star"' if star else '', esc(m), ' ★필수' if star else ''))
    if not lis:
        lis.append('<li>⏳ 메뉴는 가게에서 확인</li>')
    fields.append({'k': 'Must Order', 'v': '<ul class="must">%s</ul>' % ''.join(lis)})
    # 주문 한 줄 — ★필수 항목(요리 그림이 따로 ★면 그 요리 · 아니면 must 첫 줄)의 한자 + 의뢰 조건 말. 한자가 없으면 줄을 뺀다.
    dzh = re.findall(r'[㐀-鿿]{2,}', dz.get('zh') or '') if dish is not None else []
    if dzh and (dish_star or (must and any(tk in must[0] for tk in dzh))):
        zh_, ko_ = dzh[:1], cut(dz.get('ko') or '', 20)
    elif must:
        zh_ = re.findall(r'[㐀-鿿]{2,}', must[0])[:1]
        ko_ = cut(re.split(r'\s+—\s+|\s+-\s+', re.sub(r'[㐀-鿿，、]+', ' ', must[0]))[0].strip(' ·,'), 20)
    else:
        zh_, ko_ = [], ''
    # 여행 중 「빼 주세요」 한 재료(trip.avoid)가 이 끼니 ⛔ 에 있으면 주문 줄에 빼 달라는 말을 넣는다 — avoid 가 없는 판은 그대로
    av = [w for w in (cx.brief['trip'].get('avoid') or []) if isinstance(w, str) and w and w in (ml.get('no') or '')]
    av_zh, av_ko = [], []
    if av:
        from . import react as _react
        for w in av:
            loc = [x for x in _react.synonyms(pd, w) if re.fullmatch(r'[㐀-鿿]{1,6}', x)]
            loc = [x for x in loc if len(x) >= 2] or loc
            if loc and not pd.meta.get('generic'):
                av_zh.append(loc[0])
            av_ko.append(w)
    if zh_ and not pd.meta.get('generic'):     # 기본판: 현지 말 주문 문장은 짓지 않음
        tags = cx.brief['trip']['tags']
        add_zh = ('，少油' if 'no_oily' in tags else '') + ('，不要辣' if 'no_spicy' in tags else '') + ''.join('，不要%s' % x for x in av_zh)
        add_ko = ' · '.join(x for x in (('기름 적게' if 'no_oily' in tags else ''), ('맵지 않게' if 'no_spicy' in tags else ''))
                            + tuple('%s 빼고' % w for w in av_ko) if x)
        fields.append({'k': '주문 한 줄', 'v': '<span class="say">請給我%s%s，謝謝。</span>%s%s' % (
            esc(zh_[0]), esc(add_zh), (' — %s 주세요' % esc(ko_)) if ko_ else '', (' (%s)' % esc(add_ko)) if add_ko else '')})
    elif av_zh:                                # 요리 한자는 없지만 뺄 재료의 현지 표기가 있으면 그 말만
        fields.append({'k': '주문 한 줄', 'v': '<span class="say">請不要加%s，謝謝。</span> — %s 빼 주세요' % (
            esc('、'.join(av_zh)), esc(' · '.join(av_ko)))})
    elif av_ko:                                # 현지 말을 모르면 한국어 칸만 — 현지 말 문장을 지어내지 않는다
        fields.append({'k': '빼 달라는 말', 'v': '%s 빼 주세요 — 현지 말 표현은 ⏳ 확인 필요' % esc(' · '.join(av_ko))})
    if ml.get('gyeol'):                         # 기본판: 끼니의 결(앞 끼니와 다른지)
        fields.append({'k': '결', 'v': esc(ml['gyeol']) + (' — 앞 끼니와 같은 결' if ml.get('gyeol_same') else
                                                          (' <span class="small">← 앞 끼니(%s)와 다른 결</span>' % esc(ml['gyeol_prev'])) if ml.get('gyeol_prev') else '')})
    if ml.get('no'):
        fields.append({'k': '⛔', 'v': esc(ml['no'])})
    if ml.get('price'):
        fields.append({'k': '금액', 'v': '<span class="money">%s</span> · 추정' % nw(money_range(cx.sym, *ml['price']))})
    elif p and p.get('price'):
        fields.append({'k': '금액', 'v': esc(p['price'])})
    else:
        fields.append({'k': '금액', 'v': '⏳ 가격대 예약 때 확인'})
    bk = (p or {}).get('booking') or ''
    if 'TO-BOOK' in bk:
        dd, now = cx.deadline(bk)
        an = (pd.places.get(ml['alt']) or {}).get('name') if ml.get('alt') else None
        then = ('백업 %s%s 바꿉니다' % (esc(an), josa_ro(an))) if an else '같은 날 다른 시각을 여쭙니다'
        if now:
            fields.append({'k': '결정 기한', 'v': '<b class="nw">오늘 바로</b> 예약합니다 — 확답이 없으면 %s' % then})
        else:
            fields.append({'k': '결정 기한', 'v': '<b class="nw">%s</b>까지 확답이 없으면 %s' % (cx.gen_date(dd), then)})
        # 「오늘 한 화면」 예약 칸에 브리프가 적은 날짜가 계산한 기한과 다르면 알린다
        scr = day['screen'][2]
        nm_ = short_name(it['name'])
        if nm_[:2] and nm_[:2] in scr:
            for m_ in re.finditer(r'(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])', scr):
                want = (today_md(cx) if now else (dd.month, dd.day))
                if (int(m_.group(1)), int(m_.group(2))) != want:
                    cx.warn('%d일 screen 예약 칸 「%s」의 %s 이 계산한 결정 기한(%s)과 다름 — 한쪽으로 맞추세요'
                            % (n, cut(scr, 20), m_.group(0), '오늘 바로' if now else '%d/%d' % (dd.month, dd.day)))
    if cx.mins[i][it['_j']]:
        fields.append({'k': '시간 상한', 'v': '<span class="dur">%s</span>' % dur(cx.mins[i][it['_j']])})
    if ml.get('alt'):
        ap = pd.places.get(ml['alt'])
        v = ('<b>%s %s</b>%s · %s' % (esc(ap.get('name')), esc(ap.get('zh') or ''), (' · ' + esc(scrub(ap['hours']))) if ap.get('hours') else '',
                                    _pill(ap.get('booking')))) if ap else '<b>%s</b> ⏳ 확인 필요' % esc(ml['alt'])
        if ap:
            extra = [esc(scrub(ap['address'])) if ap.get('address') else '', ('휴무 ' + esc(cut(scrub(str(ap['closed'])), 16))) if ap.get('closed') else '',
                     esc(clean_note(ap, 60, date=date, solstice=cx.is_solstice(date)))]
            extra = [x for x in extra if x]
            if extra:
                v += '<br><span class="small">%s</span>' % ' · '.join(extra)
        fields.append({'k': '백업', 'v': v})
    blk = {'kind': 'meal', 'id': 'm%d' % k, 'variant': [], 'code': 'M%d' % k, 'title': esc(cut(title, 40)),
           'tags_html': _season_tags(cx, [p], date=date, no=ml.get('no') or ''), 'relay': esc('%s → %s' % (short_name(prev_name), short_name(it['name']))),
           'fields': fields, 'after_html': ''}
    if use_card:
        like = re.sub(r'^=\s*', '', dz.get('like') or '')
        note = wrap_lines(ml.get('why') or '', 18, 2) + ([cut(like, 18)] if like else [])
        foot = ('⛔ %s 빼고' % cut(ml['no'], 26)) if ml.get('no') else ''
        blk['food_card'] = {'id': ml['dish'], 'track': 'TRACK M%d · %s %s · %s' % (k, mmdd_dot(date).replace('.', '/'), DOW_EN[date.weekday()], it['ts']),
                            'place': cut('%s %s' % (it['name'], it['zh']), 34), 'code': 'M%d' % k, 'note': note[:3], 'foot': foot}
        if ml.get('dish_name'):                 # 기본판: 그림은 비슷한 요리 — 이름 줄은 실제 요리로 채우고 그렇다고 적는다
            blk['food_card']['dish'] = {'title': ml.get('dish_local') or ml['dish_name'],
                                        'ko': ml['dish_name'] if ml.get('dish_local') else '', 'like': '그림은 비슷한 요리'}
            blk['food_card']['note'] = wrap_lines(ml.get('why') or ml.get('gyeol') or '', 18, 2)
    return blk
