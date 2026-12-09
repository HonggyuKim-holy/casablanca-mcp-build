"""같은 장소 반복 · 빈약한 날 찾기(261209 팀 테스트: 하루에 호텔 3~4번 · 같은 카페 조식 사흘 연속 · 하루 종일 호텔).

compose 가 만든 브리프(plan.compose.brief)를 보고 문제 문장 목록을 돌려준다. 판을 막지 않는다 —
server 가 의뢰마다 한 번만 모델에게 돌려보내고, 다시 오면 경고로만 남긴다.
"""
import re

HUB_WORDS = re.compile(r'역(?![사])|station|터미널|terminal|quay|(?<=\s)키(?=\s|$)|(?<![a-z])pier(?![a-z])|부두|선착장|공항|airport|港|駅|站', re.I)
HOTEL_WORDS = re.compile(r'호텔|숙소|체크인|체크아웃|hotel|check-?in|check-?out|ホテル|酒店|飯店|饭店', re.I)


KINDS = (   # 같은 종류가 하루에 줄줄이 이어지면 여행 코스가 아님(261209 대표: 차 여행이라고 아침부터 차만 마시면 이상)
    ('찻집 · 차 체험', re.compile(r'찻집|차관|다원|다예|다도|다실|차밭|티\s?하우스|티\s?카페|티룸|(?<![a-z])tea(?:house|room|s)?(?![a-z])|茶|차 체험|차 시음', re.I)),
    ('카페', re.compile(r'카페|cafe|café|coffee|커피|珈琲|咖啡', re.I)),
    ('시장 · 야시장', re.compile(r'시장|market|夜市|市場', re.I)),
    ('절 · 사원', re.compile(r'(?<![가-힣])절(?![가-힣])|사원|사찰|(?<![a-z])temple(?!\s*st)|shrine|신사(?!동)|[寺廟]', re.I)),
    ('쇼핑', re.compile(r'백화점|쇼핑|아울렛|(?<![a-z])mall(?![a-z])|outlet|department', re.I)),
    ('박물관 · 미술관', re.compile(r'박물관|박물원|미술관|museum|gallery|갤러리|美術館|博物', re.I)),
)


def _kind(nm):
    for label, rx in KINDS:
        if rx.search(nm):
            return label
    return None


def _timed(day):
    """들르는 곳 + 들르는 곳에 없는 끼니를 시각 순으로(이름만)."""
    rows, stop_keys = [], set()
    for x in day.get('stops') or []:
        if isinstance(x, dict) and x.get('p'):
            rows.append((str(x.get('t') or ''), str(x.get('name') or x.get('p'))))
            stop_keys.add(x.get('p'))
    for x in day.get('meals') or []:
        if isinstance(x, dict) and x.get('p') and x.get('p') not in stop_keys:
            rows.append((str(x.get('t') or ''), str(x.get('name') or x.get('p'))))
    return [nm for _, nm in sorted(rows, key=lambda r: r[0])]


def _entries(day):
    """그날 일정 칸 — 들르는 곳 + 들르는 곳에 없는 끼니(끼니 카드가 들르는 곳을 가리키는 건 한 칸)."""
    out, stop_keys = [], set()
    for x in day.get('stops') or []:
        if isinstance(x, dict) and isinstance(x.get('p'), str) and x['p'].strip():
            out.append((x['p'].strip(), str(x.get('name') or x['p']), 'stops'))
            stop_keys.add(x['p'].strip())
    for x in day.get('meals') or []:
        if isinstance(x, dict) and isinstance(x.get('p'), str) and x['p'].strip() and x['p'].strip() not in stop_keys:
            out.append((x['p'].strip(), str(x.get('name') or x['p']), 'meals'))
    return out


def _stay_keys(trip):
    st = trip.get('stay')
    vals = st if isinstance(st, list) else [st]
    return {v.strip() for v in vals if isinstance(v, str) and v.strip()}


STOP_TOK = {'the', 'hotel', 'grand', 'royal', 'park', 'city', 'new', 'café', 'cafe', 'villa', 'resort', 'seoul', 'tokyo', 'osaka', 'taipei',
            '호텔', '그랜드', '로열', '파크', '카페', '빌라', '리조트'}


def _tokens(days, stays, city=()):
    """숙소 이름의 첫 낱말(2자 이상) — 「Café ○○(만다린 조식)」처럼 숙소 안 식당을 숙소로 묶는다."""
    tok = set()
    for d in days:
        for k, nm, _ in _entries(d):
            if k in stays:
                w = re.split(r'[\s·(]', nm.strip())[0]
                if len(w) >= 3 and w.lower() not in STOP_TOK and w not in city:   # 「서울 신라호텔」의 서울 · 「The ○○」의 The 는 숙소 표시가 아님
                    tok.add(w)
    return tok


def issues(brief):
    if not isinstance(brief, dict):
        return []
    days = [d for d in (brief.get('days') or []) if isinstance(d, dict)]
    trip = brief.get('trip') if isinstance(brief.get('trip'), dict) else {}
    stays = _stay_keys(trip)
    cty = brief.get('city') if isinstance(brief.get('city'), dict) else {}
    city = {str(cty.get(k)) for k in ('name', 'local', 'en') if cty.get(k)}
    tok = _tokens(days, stays, city)

    def hotel(k, nm):
        return k in stays or bool(HOTEL_WORDS.search(nm)) or any(t.lower() in nm.lower() for t in tok)

    out, runs = [], {}
    for i, d in enumerate(days):
        ents = _entries(d)
        seen, dup = {}, []
        for k, nm, kind in ents:
            if hotel(k, nm) or HUB_WORDS.search(nm):   # 역 · 선착장처럼 지나가는 곳은 두 번 나와도 자연스럽다
                continue
            seen[(k, kind)] = seen.get((k, kind), 0) + 1
            if seen[(k, kind)] == 2:
                dup.append(nm)
        if dup:
            out.append('%d일: 같은 곳이 하루에 두 번(%s) — 한 번만 두고 다른 곳으로' % (i + 1, ' · '.join(dup[:3])))
        h = [nm for k, nm, _ in ents if hotel(k, nm)]
        if len(h) >= 3 and 0 < i < len(days) - 1:   # 도착 · 떠나는 날은 체크인 · 짐 맡기기로 숙소가 많은 게 자연스럽다
            out.append('%d일: 숙소 · 숙소 안 식당이 %d칸 — 숙소 조식은 일정 칸에서 빼고 끼니 · 쉼 하나만 숙소로, 나머지는 바깥 장소로' % (i + 1, len(h)))
        seq = [_kind(nm) for nm in _timed(d)]
        worst, run, prev = (0, None), 0, None
        for kd in seq:
            run = run + 1 if kd and kd == prev else (1 if kd else 0)
            prev = kd
            if run > worst[0]:
                worst = (run, kd)
        cnt = {}
        for kd in seq:
            if kd:
                cnt[kd] = cnt.get(kd, 0) + 1
        many = max(cnt.items(), key=lambda x: x[1]) if cnt else (None, 0)
        if worst[0] >= 3 or (many[1] >= 3 and many[1] * 2 >= len(seq)):
            kd = worst[1] if worst[0] >= 3 else many[0]
            out.append('%d일: 「%s」가 하루에 %d번 — 여행 주제라도 하루 1~2번 핵심 장면으로만, 그 사이는 볼거리 · 산책 · 다른 끼니로 섞을 것'
                       % (i + 1, kd, max(worst[0], many[1])))
        outside = {k for k, nm, _ in ents if not hotel(k, nm)}
        if 0 < i < len(days) - 1 and len(outside) < 2:
            out.append('%d일: 숙소 밖 장소가 %d곳뿐 — 쉬는 날이라도 가까운 곳 1~2곳(카페 · 공원 · 실내)을 넣을 것' % (i + 1, len(outside)))
        for k in outside:
            if any(HUB_WORDS.search(nm) for kk, nm, _ in ents if kk == k):
                continue
            runs[k] = runs.get(k, (0, -2))
            n, last = runs[k]
            runs[k] = (n + 1 if last == i - 1 else 1, i)
            if runs[k][0] == 3:
                nm = next(nm for kk, nm, _ in ents if kk == k)
                out.append('%s: 사흘 연속(%d~%d일) — 손님이 원한 곳이 아니면 하루는 다른 곳으로' % (nm, i - 1, i + 1))
    return out[:8]
