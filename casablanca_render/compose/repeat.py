"""같은 장소 반복 · 빈약한 날 찾기(261209 팀 테스트: 하루에 호텔 3~4번 · 같은 카페 조식 사흘 연속 · 하루 종일 호텔).

compose 가 만든 브리프(plan.compose.brief)를 보고 문제 문장 목록을 돌려준다. 판을 막지 않는다 —
server 가 의뢰마다 한 번만 모델에게 돌려보내고, 다시 오면 경고로만 남긴다.
"""
import re

HUB_WORDS = re.compile(r'역(?![사])|station|터미널|terminal|quay|(?<=\s)키(?=\s|$)|(?<![a-z])pier(?![a-z])|부두|선착장|공항|airport|港|駅|站', re.I)
# 배 타는 항구 · 여객선 · 나루(「성산포항」 왕복은 섬 배 오가기 — 261212 독립 검증 v2 제주) · 장소 종류도 함께 본다
PORT_WORDS = re.compile(r'항(?=$|\s|\(|·)|항구|여객|나루|ferry|(?<![a-z])port(?![a-z])', re.I)
HUB_KINDS = ('station', 'airport', 'terminal', 'pier', 'port', 'ferry', 'hub')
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
    """그날 일정 칸 — 들르는 곳 + 들르는 곳에 없는 끼니(끼니 카드가 들르는 곳을 가리키는 건 한 칸).
    시각 순으로 바로 이어지는 같은 곳 들름(남부시장 국밥 10:10 → 시장 구경 10:50)은 한 칸 — 판에도 한 줄(261211 독립 검증 3차 전주)."""
    out, stop_keys = [], set()
    st = [x for x in day.get('stops') or [] if isinstance(x, dict) and isinstance(x.get('p'), str) and x['p'].strip()]
    st = sorted(enumerate(st), key=lambda jx: (str(jx[1].get('t') or ''), jx[0]))
    prev = None
    for _, x in st:
        if x['p'].strip() == prev:
            continue
        prev = x['p'].strip()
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


STAY_KINDS = ('hotel', 'stay', '숙소')
# 261211 지적: 국내 숙소 판정이 「호텔」 · hanok · guesthouse · 민박 · 펜션 · 리조트 를 빼먹음 — 숙소류 종류 이름 전부(국내 분기에서만 씀)
STAY_KINDS_KO = set(STAY_KINDS) | {'호텔', 'hanok', '한옥', '한옥스테이', 'guesthouse', 'guest_house', '게스트하우스', '민박', 'minbak',
                                   'pension', '펜션', 'resort', '리조트', 'motel', '모텔', 'hostel', '호스텔', 'inn', 'lodge', 'lodging',
                                   'accommodation', '콘도', 'condo', '풀빌라', 'glamping', '글램핑', 'ryokan', '료칸', 'bnb', 'b&b', '스테이'}


IN_HOTEL = re.compile(r'조식|라운지|룸서비스|스파|breakfast|lounge|room\s*service|朝食', re.I)


def _stay_kind(v):
    return str(v or '').strip().lower() in STAY_KINDS_KO


def _domestic(cty):
    """국내 판 — 통화 KRW 이거나 시간대 Asia/Seoul."""
    return str(cty.get('currency') or '').upper() == 'KRW' or str(cty.get('tz') or '') == 'Asia/Seoul'


def issues(brief, kinds=None):
    if not isinstance(brief, dict):
        return []
    days = [d for d in (brief.get('days') or []) if isinstance(d, dict)]
    trip = brief.get('trip') if isinstance(brief.get('trip'), dict) else {}
    stays = _stay_keys(trip)
    cty = brief.get('city') if isinstance(brief.get('city'), dict) else {}
    city = {str(cty.get(k)) for k in ('name', 'local', 'en') if cty.get(k)}
    tok = _tokens(days, stays, city)
    pk = dict(kinds or {})
    raw = {}
    for p in brief.get('places') or []:
        if isinstance(p, dict) and isinstance(p.get('key'), str):
            raw[p['key']] = str(p.get('kind') or p.get('cat') or '')
    if _domestic(cty):
        # 국내: 숙소 이름 첫 낱말이 지역명(「서귀포 시내 숙소」의 서귀포)이라 같은 지역 식당 · 시장까지 숙소로 잡혔다(261211 제주).
        # 숙소는 stay 키이거나 장소 종류가 숙소(hotel · stay)인 곳만.
        # 정규화 값(보고서 place_kinds · 「호텔」→stay)이 먼저 — 브리프 원래 kind 는 덮어쓰지 않고 함께 본다(「hanok」은 정규화하면 landmark).
        pk = dict(kinds or {})
        raw = {}
        for p in brief.get('places') or []:
            if isinstance(p, dict) and isinstance(p.get('key'), str):
                raw[p['key']] = str(p.get('kind') or p.get('cat') or '')

        def hotel(k, nm):
            return k in stays or _stay_kind(pk.get(k)) or _stay_kind(raw.get(k))
    else:
        def hotel(k, nm):
            # 숙소 이름 첫 낱말 묶음(「Café ○○(만다린 조식)」)은 장소 종류가 숙소이거나 이름에 조식 · 라운지가 든 곳만 —
            # 「JBR 해변 숙소」의 JBR 로 JBR 해변 · 식당가까지 숙소로 세던 것(261211 독립 검증 4차 두바이)
            # 괄호 안에 숙소 이름이 든 곳(「Bencotto(만다린 이탈리아)」)도 숙소 안 식당
            return k in stays or bool(HOTEL_WORDS.search(nm)) or (
                any(t.lower() in nm.lower() for t in tok)
                and (_stay_kind(pk.get(k)) or _stay_kind(raw.get(k)) or bool(IN_HOTEL.search(nm))
                     or any(re.search(r'\([^)]*' + re.escape(t), nm, re.I) for t in tok)))

    def hub(k, nm):   # 역 · 공항 · 터미널 · 선착장 · 항구처럼 지나가는 곳(itinerary._hubby · day.HUB_KINDS 와 같은 기준 + 배 타는 곳)
        return bool(HUB_WORDS.search(nm) or PORT_WORDS.search(nm)) or any(
            str(v.get(k) or '').lower() in HUB_KINDS for v in (pk, raw))

    out, runs = [], {}
    for i, d in enumerate(days):
        ents = _entries(d)
        seen, dup = {}, []
        for k, nm, kind in ents:
            if hotel(k, nm) or hub(k, nm):   # 역 · 선착장처럼 지나가는 곳은 두 번 나와도 자연스럽다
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
            if any(hub(kk, nm) for kk, nm, _ in ents if kk == k):
                continue
            runs[k] = runs.get(k, (0, -2))
            n, last = runs[k]
            runs[k] = (n + 1 if last == i - 1 else 1, i)
            if runs[k][0] == 3:
                nm = next(nm for kk, nm, _ in ents if kk == k)
                out.append('%s: 사흘 연속(%d~%d일) — 손님이 원한 곳이 아니면 하루는 다른 곳으로' % (nm, i - 1, i + 1))
    # 다른 날과 장소 · 순서가 똑같은 날(7일 판 6일째 「구시가 한 번 더」가 2일과 같음 · 261211 독립 검증 3차)
    sigs, same = {}, []
    for i, d in enumerate(days):
        sig = tuple(k for k, nm, _ in _entries(d) if not hotel(k, nm) and not hub(k, nm))
        if len(sig) >= 3:
            if sig in sigs:
                same.append('%d일: %d일과 들르는 곳 · 순서가 같음 — 손님이 원한 게 아니면 다른 곳 · 다른 결의 하루로' % (i + 1, sigs[sig] + 1))
            else:
                sigs[sig] = i
    out += _template_and_pace(brief, days, trip, stays, hotel, kinds, hub)
    if not any('같은 틀' in x for x in out):     # 「날마다 같은 틀」이 이미 잡았으면 겹쳐 말하지 않음
        out += same
    return out[:8]




PASS_KINDS = {'airport', 'stay', 'station', 'hub', 'pier', 'port', 'transit'}
# 손님 말에서 속도 읽기 — 낱말이 나온 구(쉼표 · 마침표 · 「~는데 · ~지만」까지) 안에서 뒤집는 말을 본다(261211 2차 독립 검증)
BODY_WORDS = (r'무릎|허리(?!케인)\S{0,2}\s*(?:아프|안\s*좋|불편)|관절|다리\S{0,2}\s*(?:아프|불편|안\s*좋)|발목'
              r'|걷(?:기|는\s*(?:걸|것|게|건))?\S{0,3}\s*(?:힘들|힘드|힘겨|어려|불편|무리|최소)|걸으시면\s*안|(?:많이|오래)\s*(?:못|안)\s*걷|못\s*걸|조금만\s*걷'
              r'|(?:계단|오르막|언덕)[^,.]{0,8}(?:힘들|힘드|못|어려|무리)'
              r'|휠체어|유모차|지팡이|임산|임신|노약|체력\S{0,2}\s*(?:약|없|안\s*좋|이\s*안|떨어|예전\s*같지\s*않)|오래\s*서\s*(?:계시|있)\S{0,3}\s*(?:힘들|힘드|어려|못)'
              r'|도보[^,.]{0,6}최소|걷는\s*걸\s*싫|아기|영아|돌\s*지난|\bbaby\b|\binfant\b'
              r'|bad\s*knees?|knee|wheelchair|stroller|\bcane\b|pregnan|toddler|limited\s*mobility|can\'?t\s*walk|minimal\s*walking'
              r'|not\s*(?:too\s*much\s*)?walk(?:ing)?\s*(?:a\s*lot|much)?')
BODY_RX = re.compile(BODY_WORDS, re.I)
SLOW_WORDS = re.compile(r'느긋|여유롭|여유\s*있게|천천히|쉬엄쉬엄|낮잠|쉬는\s*(?:시간|날|칸)|쉬면서|힐링|휴식|편안한\s*일정|편하게'
                        r'|무리하지\s*않|무리\s*없|휴양|호캉스|쉬는\s*게|(?:두세|한두|두|세)\s*(?:군데|곳)만|관광은\s*조금'
                        r'|relax|slow(?!\s*food)(?:\s*pace)?|take\s*it\s*easy|leisurely|easy\s*pace|chill|(?:not|nothing|don\'?t(?!\s*(?:\w+\s+)?(?:mind|care(?!\s+for))))\s*(?:\w+\s+){0,3}(?:too\s*)?(?:busy|rushed|hectic|packed)|hate\s*rushing|' + BODY_WORDS, re.I)
FULL_WORDS = re.compile(r'알차|알뜰히|빡빡|부지런|최대한\s*많이|많이\s*(?:보|돌|다니|걸어도)|꽉\s*채|구석구석|packed|pack\s*it|as\s*much\s*as', re.I)
CLAUSE_END = re.compile(r'[,.!?;\n·]|(?:는|은|ㄴ)데\s|지만\s|but\b', re.I)
NEG_ANY = re.compile(r'없|말고|말아|않|싫|지\s*마|별로|아니|빼|보다|기보다|\bno\b|\bnot\b|n\'t\b|isn\'t', re.I)
NEG_FULL = re.compile(r'부담|욕심|무리|힘들|힘드|힘겨|벅차')   # 알차게 쪽만 뒤집는 말(「알차게 하면 엄마가 힘드실 듯」)
NEG_BEFORE = re.compile(r'(?:\bdon\'?t(?!\s*(?:\w+\s+)?(?:mind|care(?!\s+for)))|\bnot|\bno|\bnever|\bnothing(?!\s+(?:but|more|else|better|beats))|\bwithout)\b[^,.!?]{0,22}$', re.I)


def _clause_after(text, end):
    rest = text[end:end + 24]
    m = CLAUSE_END.search(rest)
    return rest[:m.start()] if m else rest


_ALLOW_AFTER = re.compile(r'도\s*(?:상관\s*없|괜찮|돼|되|좋|ok)|기만\s*하면|상관\s*없', re.I)   # 「빡빡해도 상관없어요」는 허용(261211 3차 독립 검증)


def _negated(m, text, full=False):
    after = _clause_after(text, m.end())
    if _ALLOW_AFTER.search(after) and not _ALLOW_AFTER.search(text[max(0, m.start() - 4):m.start()]):
        return False
    if NEG_ANY.search(after) or (full and NEG_FULL.search(after)):
        return True
    return bool(NEG_BEFORE.search(text[max(0, m.start() - 30):m.start()]))


def said(rx, text):
    """rx 가 뒤집는 말 없이 나오면 True."""
    text = text or ''
    return any(not _negated(m, text, rx is FULL_WORDS) for m in rx.finditer(text))


def unsaid(rx, text):
    """rx 가 뒤집는 말과 함께 나오면 True(「빡빡하게 말고」 · 「휴식보다는」)."""
    text = text or ''
    return any(_negated(m, text, rx is FULL_WORDS) for m in rx.finditer(text))


def pace_text(text, tags=()):
    """글에서 속도 — 'slow' · 'full' · None. 둘 다 잡히면 몸 근거(무릎 · 휠체어 …)가 있을 때만 slow, 없으면 None."""
    text = text or ''
    body = 'knee' in (tags or ()) or said(BODY_RX, text)
    slow = said(SLOW_WORDS, text) or unsaid(FULL_WORDS, text)
    full = said(FULL_WORDS, text) or unsaid(SLOW_WORDS, text)
    if body:
        return 'slow'
    if slow and full:
        return None
    return 'slow' if slow else ('full' if full else None)


# 손님이 숫자로 준 걸음 한도 — 숫자+단위(보 · 걸음 · steps · km · 분 · 시간)와 한도 말(이내 · 이하 · 만 · under …)이 함께 있을 때만
_NUM = r'(?:\d[\d,.]*\s*(?:천|만|k)?|(?<![가-힣])(?:천|만|한|두|세))'
_STEP_UNIT = re.compile(_NUM + r'\s*(?:보(?![가-힣]*(?:다|기|러|고|여|며|면|는|이[는고]))|걸음|steps?\b)', re.I)
_DIST_UNIT = re.compile(_NUM + r'\s*(?:km|킬로|키로|분|시간|minutes?|hours?|mi(?:les?)?\b)', re.I)
_CAP_AFTER = re.compile(r'^\s*(?:만(?![가-힣]{2})|이내|이하|까지|안쪽|안으로|안\b|미만|아래|넘지|넘으면|넘게|정도|내외|max|or\s*less|tops|a\s*day\s*max'
                        r'|이상\S{0,3}\s*(?:\S+\s+){0,2}(?:힘들|힘드|무리|안\s*돼|안\s*되|않|싫|못))', re.I)
_CAP_BEFORE = re.compile(r'(?:under|below|less\s*than|no\s*more\s*than|(?:can\'?t|cannot|don\'?t|not)\s*(?:\w+\s+){0,2}more\s*than|at\s*most|max(?:imum)?|up\s*to|about|around|keep\s*it\s*(?:to|at|around|under)|최대|많아야)\s*$', re.I)
_ALLOW = re.compile(r'도\s*(?:괜찮|돼|되|좋|ok)|걸어도\s*(?:돼|되|괜찮|좋)|이상\s*(?:도|걸어도|걷고|이면\s*좋)|넘어도|상관\s*없|or\s*more|plus|\+', re.I)
_WALK_CTX = re.compile(r'걷|걸|도보|walk', re.I)
_PLACE_CTX = re.compile(r'역|숙소|호텔|공항|station|hotel|airport|from\s+the', re.I)


def step_cap_said(text):
    """손님이 걸음 · 걷는 거리 · 걷는 시간에 숫자 한도를 줬으면 True(「8천보만」 · 「하루 4천걸음 이하」 · 「under 10k steps」 · 「하루 5km 이내로 걷고」)."""
    text = text or ''
    for rx, need_walk in ((_STEP_UNIT, False), (_DIST_UNIT, True)):
        for m in rx.finditer(text):
            after = _clause_after(text, m.end())
            if _ALLOW.search(after[:12]):
                continue
            if need_walk:
                cl0 = max(0, text.rfind(',', 0, m.start()) + 1)
                clause = text[cl0:m.end()] + after
                if not _WALK_CTX.search(clause) or _PLACE_CTX.search(clause):
                    continue
            if _CAP_AFTER.match(text[m.end():m.end() + 12]) or _CAP_BEFORE.search(text[max(0, m.start() - 30):m.start()]):
                return True
    return False


def pace_of(trip):
    """손님이 원한 속도 — 'slow' · 'full' · None(말 안 함). 동행 · 바람 · 머리말 · 태그 낱말로만."""
    t = ' '.join(str(trip.get(k) or '') for k in ('wish', 'headline', 'who', 'rel', 'title'))
    tags = trip.get('tags') if isinstance(trip.get('tags'), list) else []
    return pace_text(t, tags)


def _template_and_pace(brief, days, trip, stays, hotel, extra=None, hub=None):
    hub = hub or (lambda k, nm: bool(HUB_WORDS.search(nm)))
    """261210 대표 「지루하게 비슷한 게 반복되면 안 되고 · 여유를 원하면 빡빡하지 않게, 그 반대도 안 됨」.
    ① 가운데 날 3일 이상이 같은 장소 종류 순서(틀) ② 손님 속도와 어긋난 하루 장소 수."""
    kinds = dict(extra or {})   # 팩 장소 종류(compose 보고서 place_kinds) — 팩 도시도 같은 틀 점검(261210 독립 검증)
    for p in brief.get('places') or []:
        if isinstance(p, dict) and isinstance(p.get('key'), str):
            kinds[p['key']] = str(p.get('kind') or '')
    out, sigs = [], {}
    pace = pace_of(trip)
    for i, d in enumerate(days):
        if not (0 < i < len(days) - 1):
            continue
        ents = [(k, nm) for k, nm, _ in _entries(d) if not hotel(k, nm) and not hub(k, nm)
                and kinds.get(k) not in PASS_KINDS]
        sig = tuple(kinds.get(k) or '?' for k, _ in ents)
        if len(sig) >= 3 and '?' not in sig:
            sigs.setdefault(sig, []).append(i + 1)
        n = len(ents)
        if pace == 'slow' and n >= 7:
            out.append('%d일: 여유를 원한 손님인데 바깥 장소 %d곳 — 5곳 안팎으로 줄이고 쉬는 칸(숙소 · 카페 · 공원)을 넣을 것' % (i + 1, n))
        elif pace == 'full' and n <= 3:
            out.append('%d일: 알차게를 원한 손님인데 바깥 장소 %d곳뿐 — 걸어서 이어지는 볼거리를 더 넣을 것(이런 손님은 하루 3~4만 보도 좋음 · 걸음 상한 없음)' % (i + 1, n))
    for sig, ds in sigs.items():
        if len(ds) >= 3:
            out.append('%s일: 날마다 같은 틀(%s) — 날마다 하루의 결(아침 · 낮 · 저녁 장면 종류)을 다르게' % (' · '.join(map(str, ds)), ' → '.join(sig)))
    return out
