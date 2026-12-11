# -*- coding: utf-8 -*-
"""브리프(casablanca.brief/1) 정규화 — 모델이 흔히 틀리는 모양은 조용히 고치고, 못 고치는 것은 경로와 함께 한 번에 알린다.

normalize(raw, pd) → (brief dict, warnings[]) · 못 쓰면 BriefError(ValueError).
정규화한 브리프는 JSON 으로 저장된다(plan.compose.brief) — 같은 입력이면 같은 결과."""
import datetime as _dt
import difflib, json, re

from .packdata import fold
from .text import tmin, hm, cut, closed_words, alt_is_text, eun


MAX_BRIEF = 60_000
# 그림 기획서로 펼치는 날 수 — 5 → 7(261211 영상 시험 이스탄불 5박 6일의 6일째가 「5일까지라 요약」).
# 7일로 재 보니 조립 2~7초 · 그림은 15장 상한 안(음식 그림 예산이 줄 뿐) · 보이는 본문 약 2만3천 자(상한 3만8천) · 점검 통과.
MAX_DAYS_BUILT = 7
# days 를 5일 이상 주고 trip.days 가 더 크면 여행 날 수는 trip.days(예전 5일 상한에 맞춰 「6일째는 요약」으로 5일만 준 브리프 — 261211 뉴욕 재현)
TRUST_TRIP_DAYS_FROM = 5
MAX_DAYS_TAKEN = 9      # 읽는 날 수(그림 기획서 7일 + 넘친 날 제목 2일)
_NATIVE_DAYS = {1: '하루', 2: '이틀', 3: '사흘', 4: '나흘', 5: '닷새', 6: '엿새', 7: '이레', 8: '여드레', 9: '아흐레', 10: '열흘'}
_NATIVE_RX = re.compile(r'(?<![가-힣])(하루|이틀|사흘|나흘|닷새|엿새|이레|여드레|아흐레|열흘)(?![가-힣])')
_NIGHTS_RX = re.compile(r'(\d{1,2})\s*박\s*(\d{1,2})\s*일')


def _fix_day_words(s, days):
    """제목 · 머리글의 날 수(「나흘」 · 「3박4일」)가 여행 날 수와 다르면 고친 글 · 같으면 None(261212 독립 검증 v1: 하루 더 붙인 5일 판 제목이 「나흘」)."""
    if not s or not days:
        return None
    out = s
    m = _NIGHTS_RX.search(out)
    if m and (int(m.group(1)) != days - 1 or int(m.group(2)) != days) and days >= 2:
        out = out[:m.start()] + '%d박%s%d일' % (days - 1, ' ' if ' ' in m.group(0) else '', days) + out[m.end():]
    m = _NATIVE_RX.search(out)
    if m and days in _NATIVE_DAYS and m.group(1) != _NATIVE_DAYS[days] and not (m.group(1) == '하루' and days > 1 and re.search(r'하루\s*(?:더|씩|만|쯤|종일|코스)', out)):
        out = out[:m.start()] + _NATIVE_DAYS[days] + out[m.end():]
    return out if out != s else None


_LEAVE_RX = re.compile(r'출국|귀국|귀가|집으로')


def _departure_mid(days, cx, pd):
    """마지막 날이 아닌 날이 출국 · 귀가로 끝남 — 그 뒤에 날이 더 있으면 잘못(「하루 더」를 끝에 붙인 판 · 261212 독립 검증 v1 하노이)."""
    real = [i for i, d in enumerate(days) if d]
    for i in real[:-1]:
        st = days[i].get('stops') or []
        if not st:
            continue
        last = max(st, key=lambda s: tmin(s.get('t')) or 0)
        p = pd.places.get(last.get('p')) or {}
        nm_ = str(p.get('name') or last.get('name') or '')
        hub = p.get('cat') == 'hub' or (p.get('cat') != 'stay' and re.search(r'(?:공항|airport|역)\s*(?:\(.*\))?\s*$', nm_, re.I))
        if hub and _LEAVE_RX.search(str(last.get('n') or '')):
            cx.err('days[%d]' % i, '%d일이 %s(%s)로 끝나는데 뒤에 %d일이 더 있음 — 돌아가는 구간(그 줄부터 끝까지)을 마지막 날로 옮겨 다시 부를 것'
                   ' · 하루를 더하면 새 날은 끝에서 둘째 자리(/days/%d)에'
                   % (i + 1, (p.get('name') or last.get('name') or '?')[:14], _s(last.get('n'), 10), len(real) - 1 - real.index(i), len(real) - 1))
            return


def _star_day(text, days, pd):
    """star 글(「오르세 시계창」) → 그 장면이 있는 날 번호(1부터) · 못 찾으면 None. 날 큰 장면 · 제목 · 코디 제목 · 들르는 곳 이름에서 낱말을 맞춤."""
    toks = [w for w in re.findall(r'[가-힣A-Za-z0-9]{2,}', str(text)) if w not in ('여행', '장면', '노을', '아침', '저녁')]
    if not toks:
        return None
    best, score = None, 0
    for i, d in enumerate(days):
        if not d:
            continue
        hay = ' '.join([str(d.get('big') or ''), str(d.get('title') or ''), str((d.get('look') or {}).get('title') or '')]
                       + [str(s.get('name') or (pd.places.get(s.get('p')) or {}).get('name') or '') for s in d.get('stops') or []])
        sc = sum(2 if w in str(d.get('big') or '') else 1 for w in toks if w in hay)
        if sc > score:
            best, score = i + 1, sc
    return best


ERR_LINES = 6
ERR_CHARS = 480
KNOWN_TAGS = ('knee', 'no_oily', 'no_sweet', 'no_spicy', 'no_alcohol', 'no_crowd', 'photo', 'kids')
MODES = ('taxi', 'car', 'walk', 'mrt', 'bus', 'ferry', 'drive', 'train', 'tram', 'tour', 'flight', 'bike')
MODE_ALIAS = {'택시': 'taxi', 'cab': 'taxi', '대절': 'car', '대절 차': 'car', '차': 'car', 'driver': 'car', 'charter': 'car',
              '걷기': 'walk', '도보': 'walk', '걸어서': 'walk', 'foot': 'walk', 'metro': 'mrt', 'subway': 'mrt', '지하철': 'mrt',
              'mrt': 'mrt', '버스': 'bus',
              '페리': 'ferry', '배': 'ferry', '배편': 'ferry', '유람선': 'ferry', 'boat': 'ferry', 'ship': 'ferry', 'cruise': 'ferry',
              '렌터카': 'drive', '렌트카': 'drive', '자가운전': 'drive', '운전': 'drive', 'rental': 'drive', 'rent': 'drive',
              'self-drive': 'drive', 'selfdrive': 'drive', 'driving': 'drive',
              '기차': 'train', '열차': 'train', '철도': 'train', '전철': 'train', 'rail': 'train', 'jr': 'train', 'ktx': 'train',
              '신칸센': 'train', '트램': 'tram', '전차': 'tram', '노면전차': 'tram', 'streetcar': 'tram', '케이블카': 'tram',
              'cablecar': 'tram', 'cable car': 'tram', 'uber': 'taxi', '우버': 'taxi', '그랩': 'taxi', 'grab': 'taxi',
              '비행기': 'flight', '비행': 'flight', '항공': 'flight', '항공편': 'flight', '국내선': 'flight', 'plane': 'flight',
              'air': 'flight', 'airplane': 'flight', 'fly': 'flight', 'flights': 'flight',
              '자전거': 'bike', 'bicycle': 'bike', 'cycle': 'bike', 'cycling': 'bike', 'biking': 'bike',
              '투어': 'tour', '투어 차량': 'tour', '투어차량': 'tour', '투어 버스': 'tour', 'tour bus': 'tour', 'guided tour': 'tour'}
COUPLE_WORDS = ('연인', '부부', '커플', '남편', '아내', '신혼')
SCREEN_KEYS = ('장면', '판단', '예약', '옷', '비')

TOP_KEYS = {'pack', 'trip', 'rules', 'risks', 'decide', 'ask', 'assume', 'days', 'schema', 'city', 'places', 'dropped'}
TRIP_KEYS = {'start', 'days', 'who', 'rel', 'party', 'couple', 'visits', 'stay', 'flights', 'budget', 'steps', 'tags',
             'headline', 'title', 'wish', 'star', 'city', 'nights', 'end', 'avoid', 'theme'}
DAY_KEYS = {'title', 'mood', 'big', 'screen', 'move', 'stops', 'meals', 'look', 'alt', 'cost', 'opt', 'date', 'n', 'day', 'sun_ll', 'sun_p', 'notag', 'look_text', 'look_text_title', 'look_given'}
STOP_ALIAS = {'time': 't', 't': 't', 'place': 'p', 'key': 'p', 'p': 'p', 'note': 'n', 'memo': 'n', 'n': 'n',
              'stay': 'stay', 'walk': 'w', 'w': 'w', 'mode': 'm', 'm': 'm'}
MEAL_ALIAS = {'time': 't', 't': 't', 'place': 'p', 'p': 'p', 'key': 'p', 'dish': 'dish', 'food': 'dish', 'must': 'must',
              'order': 'must', 'no': 'no', 'avoid': 'no', 'why': 'why', 'want': 'want', 'alt': 'alt', 'backup': 'alt',
              'title': 'title', 'price': 'price', 'local': 'local', 'meal': 'char', 'char': 'char'}
LOOK_ALIAS = {'card': 'card', 'id': 'card', 'look': 'card', 'p': 'p', 'place': 'p', 't': 't', 'time': 't', 'title': 'title',
              'level': 'level', 'scene': 'scene', 'mom': 'mom', 'each': 'each', 'party': 'each', 'members': 'each',
              'tod': 'tod', 'light': 'light', 'drawn': 'drawn'}      # 여행 중 반영(react)이 코디를 옮겼을 때만 — 그림의 시간대 · 빛 · 배경 글
# 기본판: 찍은 판의 브리프(서버가 채운 칸 포함)를 다시 읽을 때만 쓰는 칸 — 고쳐 찍기(base + ops)가 같은 판을 다시 만들게
GEN_MEAL_ALIAS = {'dish_name': 'dish_name', 'dish_local': 'local', 'dish_auto': 'dish_auto', 'name': None, 'gyeol': None,
                  'gyeol_same': None, 'gyeol_prev': None}
GEN_LOOK_ALIAS = {'auto': 'auto', 'night': 'night', 'wind': 'wind', 'wx': 'wx'}


class BriefError(ValueError):
    pass


class _Ctx:
    def __init__(self):
        self.errors, self.warnings = [], []

    def err(self, path, what):
        self.errors.append('%s: %s' % (path, what))

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)


def _maybe_json(v):
    if isinstance(v, str):
        s = v.strip()
        if (s.startswith('{') and s.endswith('}')) or (s.startswith('[') and s.endswith(']')):
            try:
                return json.loads(s)
            except ValueError:
                return v
    return v


def _s(v, n=200):
    if v is None:
        return ''
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    if not isinstance(v, str):
        return ''
    return cut(v, n) if len(v.strip()) > n else re.sub(r'\s+', ' ', v).strip()


def _list(v):
    v = _maybe_json(v)
    if v is None or v == '':
        return []
    if isinstance(v, list):
        return v
    return [v]


_NUM = re.compile(r'(\d[\d,]*(?:\.\d+)?)\s*(만|천)?')


def parse_amounts(v):
    """「2000~3000」 「NT$2,000–3,000」 「280만~380만 원」 [a,b] 3000 → [a,b] · 못 읽으면 None."""
    v = _maybe_json(v)
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return [int(v), int(v)]
    if isinstance(v, list):
        nums = []
        for x in v[:2]:
            r = parse_amounts(x)
            if r is None:
                return None
            nums.append(r[0])
        if not nums:
            return None
        if len(nums) == 1:
            nums.append(nums[0])
        return sorted(nums)
    if isinstance(v, str):
        out = []
        for m in _NUM.finditer(v):
            n = float(m.group(1).replace(',', ''))
            if m.group(2) == '만':
                n *= 10000
            elif m.group(2) == '천':
                n *= 1000
            out.append(int(n))
        if not out:
            return None
        # 「280만~380」 처럼 뒤 단위를 빼먹은 것: 뒤가 훨씬 작으면 앞 단위로 맞춤
        if len(out) >= 2 and out[1] * 100 < out[0]:
            out[1] *= 10000
        return sorted(out[:2]) if len(out) >= 2 else [out[0], out[0]]
    return None


def parse_int(v):
    r = parse_amounts(v)
    return r[0] if r else None


def norm_time(v):
    """「9:30」 → 09:30 · 「16:45~17:35」 → 16:45–17:35 · 못 읽으면 None."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    if not isinstance(v, str):
        return None
    ts = re.findall(r'(\d{1,2})\s*[:시]\s*(\d{2})?', v)
    out = []
    for h, m in ts[:2]:
        h, m = int(h), int(m or 0)
        if h > 24 or m > 59:
            return None
        out.append('%02d:%02d' % (h % 24, m))
    if not out:
        return None
    return '–'.join(out)


def parse_date(v, year_hint):
    if not isinstance(v, str):
        return None
    s = v.strip()
    m = re.match(r'^(\d{4})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})\s*일?', s)
    if m:
        y, mo, d = (int(x) for x in m.groups())
    else:
        m = re.match(r'^(\d{1,2})\s*[/.월]\s*(\d{1,2})\s*일?\s*$', s)
        if not m:
            return None
        y, (mo, d) = year_hint, (int(x) for x in m.groups())
    try:
        return _dt.date(y, mo, d)
    except ValueError:
        return None


def _similar(word, choices):
    got = difflib.get_close_matches(str(word), list(choices), n=1, cutoff=0.6)
    return got[0] if got else None


def resolve_place(v, path, cx, pd):
    """→ (키 | None, 이름 | None). 팩 밖 이름은 (None, 이름) · 키 모양인데 없으면 오류."""
    if isinstance(v, dict):
        v = v.get('key') or v.get('p') or v.get('name')
    if not isinstance(v, str) or not v.strip():
        cx.err(path, '장소가 비었음 · 기대 팩 장소 키(get_pack view="brief")')
        return None, None
    s = v.strip()
    if s in pd.places:
        k = s
    else:
        k = pd.by_name.get(fold(s))
        if k:
            cx.warn('%s: 「%s」를 이름으로 찾아 장소 키 %s 로 받음' % (path, cut(s, 20), k))
        elif re.match(r'^[a-z0-9_]+$', s):
            close = difflib.get_close_matches(s, list(pd.places.keys()), n=2, cutoff=0.6)
            sc = [difflib.SequenceMatcher(None, s, c).ratio() for c in close]
            if close and sc[0] >= 0.9 and (len(sc) < 2 or sc[1] < 0.8) and len(s) >= 6:
                k = close[0]
                cx.warn('%s: 「%s」를 비슷한 장소 키 %s 로 받음' % (path, s[:30], k))
            else:
                cx.err(path, '「%s」은 장소 키가 아님%s' % (s[:30], (' · 비슷한 키 %s' % close[0]) if close else ' · get_pack(view="brief") 의 key'))
                return None, None
        else:
            cx.warn('%s: 「%s」은 이 도시 목록에 없는 곳 — 지도 밖 「⏳ 확인 필요」로 둠' % (path, cut(s, 20)))
            return None, cut(s, 30)
    p = pd.places[k]
    if '폐업' in (p.get('name') or '') or (p.get('role') == 'excluded' and '폐업' in (p.get('note') or '')):
        cx.err(path, '%s 는 폐업한 곳 · 다른 곳으로' % k)
        return None, None
    if p.get('role') == 'excluded':
        cx.warn('%s: %s 는 목록에서 「쓰지 말 것」으로 둔 곳(%s)' % (path, k, cut(p.get('note') or '', 30)))
    return k, p.get('name')


def _each(v):
    """일행 코디 — 일행 전원 한 세트(같은 톤) 차림 1–3줄 ["모두 카멜 · 크림 톤 울 코트", "발은 모두 굽 낮은 방수 신발(엄마 무릎)"]
    (12/11 대표: 한 사람씩 나누지 않음 · 예전 꼴 「엄마: …」 줄 · [{"who", "wear"}] 도 그대로 받음) · 최대 4줄 · 줄마다 80자."""
    v = _maybe_json(v)
    if isinstance(v, (str, dict)):
        v = [v]
    out = []
    for x in v if isinstance(v, list) else []:
        if isinstance(x, dict):
            who, wear = _s(x.get('who') or x.get('name'), 12), _s(x.get('wear') or x.get('look') or x.get('outfit'), 70)
            line = ('%s: %s' % (who, wear)) if who and wear else (wear or '')
        else:
            line = _s(x, 80)
        if line:
            out.append(line[:80])
    return out[:4]


def resolve_look(v, path, cx, pd):
    s = str(v or '').strip()
    m = re.match(r'^(?:look_)?[sScC](\d+[a-z]?)$', s)
    key = 'look_s' + m.group(1) if m else s
    use = ' '.join(k.replace('look_', '') for k in pd.usable_looks)
    if key not in pd.looks:
        cx.err(path, '「%s」은 코디 키가 아님 · 쓸 수 있는 키 %s' % (s[:20], use))
        return None
    if key not in pd.usable_looks:
        cx.warn('%s: %s 은 인물만 판이 없어 그 장면에 맞는 코디를 서버가 골라 씀(쓸 수 있는 키 %s)' % (path, key, use))
        return 'auto'   # 카드만 서버가 고른다 — 장소 · 시각 · 제목 · 일행 한 세트(each)는 살림(261211 독립 검증 타이베이 3일)
    return key


def resolve_dish(v, path, cx, pd):
    if v in (None, ''):
        return None
    s = str(v).strip()
    k = pd.food_by.get(s) or pd.food_by.get(fold(s))
    if k:
        return k
    if re.match(r'^(food_)?m\d+$', s):
        cx.err(path, '「%s」은 음식 그림 키가 아님 · 있는 키 %s' % (s[:20], ' '.join(sorted(pd.foods))[:120]))
    else:
        cx.warn('%s: 「%s」에 맞는 음식 그림이 없어 그림 없이 둠' % (path, cut(s, 20)))
    return None


def _rows(v, path, cx, width, maxn, name):
    """[[a,b,c], …] · [{…}] · 「a | b | c」 글 → 글 칸 width 개 목록."""
    out = []
    for i, r in enumerate(_list(v)):
        r = _maybe_json(r)
        if isinstance(r, dict):
            r = list(r.values())
        elif isinstance(r, str):
            r = [x.strip() for x in re.split(r'\s*[|]\s*', r)]
        if not isinstance(r, list):
            cx.err('%s[%d]' % (path, i), '%s 줄 모양이 아님 · 기대 [%s]' % (name, ', '.join(['글'] * width)))
            continue
        cells = [_s(x, 120) for x in r[:width]] + [''] * (width - len(r[:width]))
        if any(cells):
            out.append(cells)
    if len(out) > maxn:
        cx.warn('%s: %d줄 가운데 앞 %d줄만 씀' % (path, len(out), maxn))
    return out[:maxn]


def _strs(v, n, maxn):
    return [x for x in (_s(_maybe_json(x) if not isinstance(x, (dict, list)) else '', n) for x in _list(v)) if x][:maxn]


def _tokens(s):
    return [t for t in (re.sub(r'(?:은|는|이|가|을|를|도|과|와)$', '', w) for w in re.split(r'[\s·,/+()·—\-]+', s or '')) if len(t) >= 2]


# 들름 메모의 이동 분(「택시 30분」) — 서버가 따로 셈해 이동 줄에 적으므로 메모에선 뺌(261212 독립 검증: 「≈40분」 바로 다음 줄
# 「쑹산 공항 — 택시 30분 · 출국」). 배차 간격(「버스 15분 간격」)은 남김.
_MOVE_MIN_RX = re.compile(r'(?<![가-힣A-Za-z])(?:택시|버스|지하철|전철|기차|열차|KTX|SRT|차|차로|대절\s*차|렌터카|운전|도보|걸어서|배|페리|트램)'
                          r'\s*(?:로|으로)?\s*(?:약\s*|≈\s*)?\d{1,3}\s*(?:[~–-]\s*\d{1,3}\s*)?분(?:\s*거리)?(?!\s*(?:간격|마다|배차))')


def _drop_move_min(n):
    if not n or not _MOVE_MIN_RX.search(n):
        return n
    out = _MOVE_MIN_RX.sub('', n)
    return re.sub(r'\s*·\s*(?:·\s*)+', ' · ', re.sub(r'\s{2,}', ' ', out)).strip(' ·,')


def _stop(raw, path, cx, pd):
    raw = _maybe_json(raw)
    if isinstance(raw, dict):
        d = {}
        for k, v in raw.items():
            kk = STOP_ALIAS.get(k)
            if kk:
                d[kk] = v
            else:
                cx.warn('%s.%s: 모르는 칸 무시' % (path, k))
    elif isinstance(raw, list):
        names = ('t', 'p', 'n', 'stay', 'w', 'm')
        d = {names[i]: raw[i] for i in range(min(len(raw), 6))}
    elif isinstance(raw, str):
        d = {'p': raw}
    else:
        cx.err(path, '들르는 곳 모양이 아님 · 기대 [시각, 장소키, 메모, 머묾분?, 걷는분?, 수단?]')
        return None
    t = norm_time(d.get('t'))
    if not t:
        cx.err(path + '[0]', '시각 「%s」을 못 읽음 · 기대 HH:MM' % str(d.get('t'))[:12])
        return None
    k, name = resolve_place(d.get('p'), path + '[1]', cx, pd)
    if k is None and name is None:
        return None
    m = d.get('m')
    m = MODE_ALIAS.get(str(m).strip().lower(), str(m).strip().lower()) if m not in (None, '') else None
    if m and m not in MODES:
        cx.warn('%s: 수단 「%s」 모름 — 그날 기본 수단으로' % (path, str(m)[:10]))
        m = None
    w = parse_int(d.get('w'))
    ride = m in ('taxi', 'car', 'drive', 'bus', 'mrt', 'train', 'tram', 'ferry', 'tour', 'flight', 'bike')
    st_ = parse_int(d.get('stay'))
    # 탈것 + 60 이상을 거리(m)로 보는 것은 w 가 그 곳 머묾보다 클 때만(261211 독립 검증 4차: 발랏 머묾 90 · 걷기 60 · taxi 를 「1분」으로)
    # · 머묾이 없으면 예전처럼 · 200 넘으면 늘 거리
    if w is not None and (w >= 200 or (ride and w >= 60 and (st_ is None or w > st_))):   # 걷는 「분」 칸에 거리(m)를 넣은 것(261209: 택시 250 · 150 → 하루 4만9천 보) · 숲길 100분 같은 진짜 걷기는 둠 — 분당 70m 로 바꿈
        w2 = max(1, round(w / 70))
        cx.warn('%s: 걷기 %d 는 분이 아니라 거리(m)로 보고 %d분으로 바꿈 · w 칸은 걷는 「분」' % (path, w, w2))
        w = w2
    return {'t': t.split('–')[0], 'p': k, 'name': name, 'n': closed_words(_drop_move_min(_s(d.get('n'), 60))),   # 「휴무 일」 → 「일요일 휴무」(261211 이스탄불)
            'stay': parse_int(d.get('stay')), 'w': w, 'm': m}


LIGHT_MEAL_RX = re.compile(r'차$|차\s|커피|카페|찻집|디저트|간식|빵|베이커리|아이스크림|빙수|쌍화|젤라또|tea|coffee|cafe|café|dessert|snack|bakery|gelato', re.I)


def _light_meal(m, pd):
    """찻집 · 간식 같은 가벼운 끼니인가 — 장소 종류(cafe 등)나 제목 · 요리 이름으로."""
    p = pd.places.get(m.get('p')) or {}
    if str(p.get('kind') or '').lower() in ('cafe', 'coffee', 'tea', 'dessert', 'bakery') or p.get('cat') == 'cafe':
        return True
    return bool(LIGHT_MEAL_RX.search(' '.join(str(m.get(k) or '') for k in ('title', 'dish_name', 'dish', 'name')) + ' ' + str(p.get('name') or '')))



def _meal(raw, path, cx, pd):

    raw = _maybe_json(raw)
    if isinstance(raw, list) and raw and not isinstance(raw[0], dict):
        raw = dict(zip(('t', 'p', 'dish', 'must', 'no', 'why'), raw))
    if not isinstance(raw, dict):
        cx.err(path, '끼니 모양이 아님 · 기대 {t, p, dish?, must[], no?, why?}')
        return None
    d = {}
    gen = bool(pd.meta.get('generic'))
    for k, v in raw.items():
        kk = MEAL_ALIAS.get(k)
        if kk:
            d[kk] = v
        elif gen and k in GEN_MEAL_ALIAS:
            if GEN_MEAL_ALIAS[k] and d.get(GEN_MEAL_ALIAS[k]) in (None, ''):
                d[GEN_MEAL_ALIAS[k]] = v
        else:
            cx.warn('%s.%s: 모르는 칸 무시' % (path, k))
    t = norm_time(d.get('t'))
    if not t:
        cx.err(path + '.t', '시각 「%s」을 못 읽음 · 기대 HH:MM' % str(d.get('t'))[:12])
        return None
    k, name = resolve_place(d.get('p'), path + '.p', cx, pd)
    if k is None and name is None:
        return None
    must = [x for x in (_s(x, 90) for x in _list(d.get('must'))) if x][:6]
    no = '·'.join(x for x in (_s(x, 40) for x in _list(d.get('no'))) if x)[:60]
    clash = sorted({t2 for t2 in _tokens(no) if any(t2 in mm for mm in must)})
    if clash:
        cx.warn('%s: must 와 no 에 같은 말 「%s」 — no 가 우선, must 에서 뺌' % (path, clash[0][:12]))
        must = [mm for mm in must if not any(c in mm for c in clash)]
    alt_k = None
    if isinstance(d.get('alt'), str) and d['alt'].strip() not in pd.places and alt_is_text(d['alt']):
        alt_k = _s(d['alt'], 60)   # 한 사람 메뉴 같은 글 대안 — 장소로 찾지 않음(지도 밖 「⏳」 식당으로 읽지 않게 · 261211 독립 검증)
    elif d.get('alt') not in (None, ''):
        alt_k, alt_name = resolve_place(d.get('alt'), path + '.alt', cx, pd)
        if alt_k is None:
            alt_k = alt_name
    price = parse_amounts(d.get('price')) if d.get('price') not in (None, '') else None
    if pd.meta.get('generic'):
        # 기본판: dish 는 실제 요리 이름 — 그림(비슷한 요리)은 서버가 고른다(generic.assign_foods)
        from .generic import meal_char
        # dish 가 그림 키면: 서버가 골랐던 것(dish_auto)은 다시 고르고, 모델이 직접 준 것만 그대로 둔다
        is_key = isinstance(d.get('dish'), str) and d['dish'].strip() in pd.foods
        dk = d['dish'].strip() if is_key and not d.get('dish_auto') else None
        dish_name = _s(d.get('dish_name'), 40) if is_key else (_s(d.get('dish'), 40) or _s(d.get('dish_name'), 40))
        local = _s(d.get('local'), 30)
        if local:
            from .generic import drawable, can_draw
            if not can_draw(local, drawable(pd.dir)):
                cx.warn('%s.local: 서체에 없는 글자 — 요리 현지 표기를 뺌' % path)
                local = ''
        return {'t': t.split('–')[0], 'p': k, 'name': name, 'dish': dk,
                'dish_name': dish_name, 'dish_local': local,
                'char': meal_char(d.get('char')),
                'must': must, 'no': no, 'why': _s(d.get('why'), 90), 'want': _s(d.get('want'), 60), 'alt': alt_k,
                'title': _s(d.get('title'), 40), 'price': price}
    dish = resolve_dish(d.get('dish'), path + '.dish', cx, pd)
    if dish and no:
        dd = (pd.foods.get(dish) or {}).get('dish') or {}
        names = [x for x in (dd.get('zh'), dd.get('ko')) if isinstance(x, str) and x.strip()]
        if any(tok in nm for tok in _tokens(no) for nm in names if len(tok) >= 2):
            cx.warn('%s.dish: no 가 이 음식(%s)을 빼라 함 — 음식 그림 없이 글 카드로' % (path, names[0][:12]))
            dish = None
    return {'t': t.split('–')[0], 'p': k, 'name': name, 'dish': dish,
            'must': must, 'no': no, 'why': _s(d.get('why'), 90), 'want': _s(d.get('want'), 60), 'alt': alt_k,
            'title': _s(d.get('title'), 40), 'price': price}


def _look(raw, path, cx, pd):
    raw = _maybe_json(raw)
    if isinstance(raw, str):
        raw = {'card': raw}
    if not isinstance(raw, dict):
        cx.err(path, '코디 모양이 아님 · 기대 {card, p?, t, title?}')
        return None
    d = {}
    gen = bool(pd.meta.get('generic'))
    for k, v in raw.items():
        kk = LOOK_ALIAS.get(k) or (GEN_LOOK_ALIAS.get(k) if gen else None)
        if kk:
            d[kk] = v
        else:
            cx.warn('%s.%s: 모르는 칸 무시' % (path, k))
    if gen and d.get('auto') == 'all':
        return None            # 서버가 통째로 골랐던 코디 — 다시 고른다
    if gen and (d.get('card') in (None, '') or d.get('auto') == 'card' or str(d.get('card')) not in pd.looks):
        card = 'auto'          # 기본판: 그림은 서버가 기온 · 빛 · 동행으로 고른다
    elif d.get('card') in (None, ''):
        cx.warn('%s.card: 비었음 — 이날 코디 카드는 넣지 않음' % path)
        return None            # 완성 자료에서 코디를 비워 보내면 판을 버리지 않고 코디만 뺀다(261209)
    else:
        card = resolve_look(d.get('card'), path + '.card', cx, pd)
    if not card:
        return None
    p = None
    if d.get('p') not in (None, ''):
        p, nm = resolve_place(d.get('p'), path + '.p', cx, pd)
    t = norm_time(d.get('t')) if d.get('t') not in (None, '') else None
    if d.get('t') not in (None, '') and not t:
        cx.err(path + '.t', '시각 「%s」을 못 읽음 · 기대 HH:MM–HH:MM' % str(d.get('t'))[:16])
    lv = _s(d.get('level'), 4)
    out = {'card': card, 'p': p, 't': t, 'title': _s(d.get('title'), 40), 'level': lv if lv in ('☆', '★', '★★') else '',
           'scene': _s(d.get('scene'), 90), 'mom': _s(d.get('mom'), 70)}
    each = _each(d.get('each'))
    if each:                                     # 일행 한 세트 코디(261209 팀: 엄마 · 이모 · 나에게 젊은 여자 한 벌만 → 12/11 전원 한 세트) — 있을 때만 칸
        out['each'] = each
    for k in ('tod', 'light', 'drawn'):          # 있을 때만 칸을 둔다(없는 판은 그대로)
        if _s(d.get(k), 60):
            out[k] = _s(d.get(k), 60)
    if gen and d.get('night') is True:
        out['night'] = True                      # 기본판 · 여행 중 반영이 다시 고른 코디(해 진 뒤면 선글라스 든 그림을 피하고 옷 목록을 한 번씩만)
    if gen and d.get('wind') is True:
        out['wind'] = True                       # 기본판 · 바람 반영으로 다시 고른 코디(망토처럼 걸치거나 날리는 옷을 피함)
    if gen and d.get('wx') in ('추위', '더위'):
        out['wx'] = d['wx']                      # 기본판 · 추위 · 더위 반영으로 다시 고른 코디(그 날씨에 맞는 기온대 · 반대 옷을 피함)
    return out


def _screen(v):
    v = _maybe_json(v)
    if isinstance(v, dict):
        vals = [v.get(k) for k in SCREEN_KEYS]
        if not any(vals):
            vals = list(v.values())
    else:
        vals = _list(v)
    out = [_s(x, 120) for x in vals[:5]]
    return out + ['—'] * (5 - len(out))


def _alt(v, path, cx):
    v = _maybe_json(v)
    if isinstance(v, dict):
        if set(v) >= {'k', 'v'}:
            v = [[v['k'], v['v']]]
        else:
            v = [[k, x] for k, x in v.items()]
    rows = []
    for i, r in enumerate(_list(v)):
        r = _maybe_json(r)
        if isinstance(r, dict):
            r = [r.get('k') or r.get('신호') or '', r.get('v') or r.get('대안') or '']
        if isinstance(r, str):
            r = re.split(r'\s*(?:[:|→]|->)\s*', r, maxsplit=1)
        if isinstance(r, list) and len(r) >= 2 and _s(r[0]) and _s(r[1]):
            rows.append([_s(r[0], 16), _s(r[1], 120)])
        else:
            cx.warn('%s[%d]: 차선책 줄 모양이 아님 — 뺌(기대 [신호, 대안])' % (path, i))
    return rows[:6]


def _day(raw, i, cx, pd):
    path = 'days[%d]' % i
    raw = _maybe_json(raw)
    if not isinstance(raw, dict):
        cx.err(path, '날 모양이 아님 · 기대 {title, mood, screen, stops, meals, look?, alt, cost}')
        return None
    for k in raw:
        if k not in DAY_KEYS:
            near = _similar(k, DAY_KEYS)
            cx.warn('%s.%s: 모르는 칸 무시%s' % (path, k, (' (혹시 %s?)' % near) if near else ''))
    title = _s(raw.get('title'), 40)
    if not title:
        cx.err(path + '.title', '하루 제목이 없음 · 기대 글 30자 안')
    move = raw.get('move')
    move = MODE_ALIAS.get(str(move).strip().lower(), str(move).strip().lower()) if move not in (None, '') else 'taxi'
    if move not in MODES:
        cx.warn('%s.move: 「%s」 모름 — taxi 로' % (path, str(raw.get('move'))[:10]))
        move = 'taxi'
    stops = [s for s in (_stop(x, '%s.stops[%d]' % (path, j), cx, pd) for j, x in enumerate(_list(raw.get('stops')))) if s]
    meals_raw = _list(raw.get('meals'))
    if isinstance(_maybe_json(raw.get('meals')), dict):
        meals_raw = [_maybe_json(raw.get('meals'))]
    meals = [m for m in (_meal(x, '%s.meals[%d]' % (path, j), cx, pd) for j, x in enumerate(meals_raw)) if m]
    if len(meals) > 3:
        # 찻집 · 간식 같은 가벼운 끼니부터 들르는 곳으로 돌림 — 아침 · 점심 · 저녁을 남긴다(261211 독립 검증 3차 전주:
        # 콩나물국밥 · 비빔밥 · 쌍화차 · 떡갈비에서 저녁 떡갈비를 버리고 쌍화차를 남기던 것)
        light = [j for j, m in enumerate(meals) if _light_meal(m, pd)]
        drop = set(light[::-1][:len(meals) - 3])
        while len(meals) - len(drop) > 3:
            drop.add(max(set(range(len(meals))) - drop))
        moved = [meals[j] for j in sorted(drop)]
        nms = ' · '.join(m['title'] or m['name'] or m['p'] or '?' for m in moved)
        cx.warn('%s.meals: 끼니는 날마다 3개까지 — %s%s 들르는 곳으로만 둠' % (path, nms, eun(nms)))
        for m in moved:
            stops.append({'t': m['t'], 'p': m['p'], 'name': m['name'], 'n': m['title'] or m.get('dish_name') or '', 'stay': None, 'w': 0, 'm': None})
        stops.sort(key=lambda s: tmin(s['t']) if tmin(s['t']) is not None else 9999)
        meals = [m for j, m in enumerate(meals) if j not in drop]

    if not stops and not meals and not _list(raw.get('stops')) and not meals_raw:
        cx.err(path, 'stops 와 meals 가 모두 비었음 · 기대 들르는 곳 1개 이상')
    rl = raw.get('look')
    if rl in (None, '', {}) and isinstance(raw.get('look_given'), dict):   # 맞는 그림이 없던 날 — 처음 준 장면 그대로 다시 고름
        rl = raw['look_given']
    look = _look(rl, path + '.look', cx, pd) if rl not in (None, '', {}) else None
    screen = _screen(raw.get('screen'))
    if raw.get('screen') in (None, '', [], {}):
        cx.warn('%s: 「오늘 한 화면」(screen)이 없음 — 「—」로 채움' % path)
    alt = _alt(raw.get('alt'), path + '.alt', cx)
    if not any(r[0].startswith('비') or r[0] in ('개면', '그치면', '잦아들면') for r in alt):   # 날씨를 이미 반영한 날은 「개면」 줄이 그 자리
        cx.warn('%s.alt: 「비」 줄이 없음' % path)
    cost = None
    if raw.get('cost') not in (None, ''):
        cost = parse_amounts(raw.get('cost'))
        if cost is None:
            cx.warn('%s.cost: 금액 「%s」을 못 읽음 — ⏳ 로' % (path, str(raw.get('cost'))[:20]))
    else:
        cx.warn('%s.cost: 비용이 없음 — 「⏳ 확인 필요」로' % path)
    mood = _s(raw.get('mood'), 80)
    big = _s(raw.get('big'), 90) or (screen[0] if screen[0] != '—' else '') or mood or title
    out = {'title': title, 'mood': mood or big, 'big': big, 'screen': screen, 'move': move, 'stops': stops,
           'meals': meals, 'look': look, 'alt': alt, 'cost': cost, 'opt': _s(raw.get('opt'), 100)}
    lt = raw.get('look_text')   # 그림 없는 글 코디(남성만 일행) — 고쳐 찍기 · 여행 중 반영으로 다시 조립해도 남게(261210 독립 검증)
    if isinstance(lt, list) and lt and all(isinstance(x, str) for x in lt):
        out['look_text'] = [_s(x, 80) for x in lt][:6]
        if _s(raw.get('look_text_title'), 40):
            out['look_text_title'] = _s(raw.get('look_text_title'), 40)
    ll = raw.get('sun_ll')        # 여행 중 반영(react)이 해 시각을 잰 자리를 고정한 날만 — 장소를 바꿔도 일몰 시각이 1분씩 흔들리지 않게
    if isinstance(ll, (list, tuple)) and len(ll) == 2 and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in ll)             and -90 <= ll[0] <= 90 and -180 <= ll[1] <= 180:
        out['sun_ll'] = [float(ll[0]), float(ll[1])]
    sp = raw.get('sun_p')         # 여행 중 반영(react)이 해 장면 기준 들름을 코디 들름으로 고정한 날만
    if isinstance(sp, str) and sp in pd.places:
        out['sun_p'] = sp
    nt = raw.get('notag')         # 여행 중 반영이 그날 머리에서 뺀 제철 꼬리표(비가 아닌 반영으로 바꿔 넣은 곳의 비 꼬리표)
    if isinstance(nt, list) and nt and all(isinstance(x, str) for x in nt):
        out['notag'] = [x[:40] for x in nt[:8]]
    return out


def _stay(v, nights, cx, pd):
    v = _maybe_json(v)
    if v in (None, '', [], {}):
        return [], True
    keys = []
    if isinstance(v, dict):
        per = {}
        for k, ns in v.items():
            for n in _list(ns):
                n = parse_int(n)
                if n:
                    per[n] = k
        keys = [per.get(i) for i in range(1, nights + 1)]
        last = None
        for i, k in enumerate(keys):
            keys[i] = k or last
            last = keys[i]
        keys = [k for k in keys if k]
    else:
        keys = [x for x in _list(v) if x]
    out = []
    for j, k in enumerate(keys):
        kk, nm = resolve_place(k, 'trip.stay[%d]' % j, cx, pd)
        if kk and pd.places[kk].get('cat') != 'stay':
            cx.warn('trip.stay[%d]: %s 는 숙소가 아님' % (j, kk))
        if kk:
            out.append(kk)
    if not out:
        return [], True
    while len(out) < nights:
        out.append(out[-1])
    return out[:max(nights, 1)], False


def _rel_of(who):
    """rel 을 안 주면 동행 한 줄의 첫 마디(「·」 · 「,」 · 괄호 앞)를 쓴다 — 말줄임 없이 어절 경계로 16자 안."""
    head = re.split(r'\s*[·,(（/]\s*', who or '')[0].strip() or (who or '')
    if len(head) <= 16:
        return head
    words, out = head.split(' '), ''
    for w in words:
        if len(out) + len(w) + (1 if out else 0) > 16:
            break
        out = (out + ' ' + w) if out else w
    return out or head[:16]


def _own_keys(raw, places_raw):
    """브리프가 places 칸에 직접 정의하고 일정(days) 어디엔가 실제로 쓴 장소 키 — 칸 별칭 · JSON 문자열 · 배열 형식 모두(글자 검색)."""
    places_raw = _maybe_json(places_raw)
    if not isinstance(places_raw, list):
        return set()
    defined = {str(p.get('key')).strip() for p in places_raw if isinstance(p, dict) and p.get('key')}
    try:
        days_s = json.dumps(_maybe_json(raw.get('days')), ensure_ascii=False, default=str)
    except Exception:
        days_s = str(raw.get('days'))
    return {k for k in defined if k and re.search(r'(?<![\w])' + re.escape(k) + r'(?![\w])', days_s)}


NUM_KO = {'둘': 2, '두': 2, '셋': 3, '세': 3, '넷': 4, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7, '여덟': 8}


def party_in_words(who):
    """동행 글이 인원을 분명히 말하면 그 수(「세 분」 · 「3명」 · 「4인」 · 「셋이」 · 「둘이」) · 아니면 None. 혼자는 1."""
    w = str(who or '')
    m = re.search(r'(\d{1,2})\s*(?:명|인|분)(?![가-힣])|(\d{1,2})\s*(?:명|인)', w)
    if m:
        n = int(m.group(1) or m.group(2))
        return n if 1 <= n <= 12 else None
    m = re.search(r'(둘|두|셋|세|넷|네|다섯|여섯|일곱|여덟)\s*(?:명|분|사람|이서|이(?=[\s·,)]|$))', w)
    if m:
        return NUM_KO[m.group(1)]
    if re.search(r'혼자|나\s?홀로|솔로|(?<!\d)1인', w):
        return 1
    return None


# 261211 국내 첫 판 시험 ③: 「여자 넷」 · 「부모님 두 분과 자녀」 · 「부모와 아이 둘」 을 못 읽어 인원이 기본값 2로 잡힘 — 국내 판에서만 쓴다
KO_NUM = {'하나': 1, '한': 1, '둘': 2, '두': 2, '셋': 3, '세': 3, '넷': 4, '네': 4, '다섯': 5, '여섯': 6, '일곱': 7,
          '여덟': 8, '아홉': 9, '열': 10}
_KO_CNT = re.compile(r'(?<![가-힣\d])(?:(\d{1,2})\s*(?:명|인|분|사람)'
                     r'|(한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(?:명|분|사람)'
                     r'|(하나|둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)(?=$|[^가-힣]|이서|이|과|와|하고|랑|이랑))')
_KO_PAIR = re.compile(r'부모님|부모|부부|커플|양친|형제|자매|남매')          # 두 사람을 가리키는 말
_KO_ONE = re.compile(r'어머님|어머니|엄마|아버님|아버지|아빠|할머니|할아버지|시어머니|시아버지|장모님|장인어른|남편|아내|와이프|'
                     r'남자친구|여자친구|남친|여친|아들|딸|자녀|아이|아기|동생|언니|누나|오빠|형|이모|고모|삼촌|조카|손주|손녀|손자|친구|'
                     r'(?<![가-힣])(?:나|저|본인)(?![가-힣])')
_KO_MANY = re.compile(r'아이들|애들|자녀들|친구들|가족|일행|식구|동기들|단체')     # 수를 모르는 여럿


def _ko_count(seg):
    m = _KO_CNT.search(seg)
    if not m:
        return None, m
    n = int(m.group(1)) if m.group(1) else KO_NUM[m.group(2) or m.group(3)]
    return n, m


# 261211 지적: 「엄마 모시고」→1 · 「세 자매」→2 · 「부부 두 쌍」→2 · 「엄마랑 딸 둘이서」→3 으로 읽어 모델 party 를 덮어씀 —
# 「○이서 · 단둘이」=전체 인원 · 「모시고 · 데리고」=말하는 사람 더함 · 「세 자매 · 삼남매」=그 수 · 「두 쌍 · 두 부부」=×2 · 모호하면 None(모델 값 둠)
_KO_WHOLE = re.compile(r'(?<![가-힣\d])(?:(\d{1,2})\s*(?:명|사람)?|(둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열))\s*이서|단\s?(둘)이')
_KO_SINO = {'이': 2, '삼': 3, '사': 4, '오': 5, '육': 6, '칠': 7, '팔': 8}
_KO_SIB = r'자매|형제|남매'
_KO_TAKE = re.compile(r'모시고|모셔|데리고|데려')            # 말하는 사람이 누구를 모시고 · 데리고 감
_KO_SELF = re.compile(r'(?<![가-힣])(?:나|저|본인|우리|저희)(?![가-힣])|부부|커플|남편|아내|와이프|일행|가족')
_KO_ODD = re.compile(r'동반')                                # 「아이 동반」 — 몇 명 · 누가 데려가는지 모름
# 261211 검증 지적 2: 「3세 딸」 · 「70세 엄마」의 「세」를 수(3)로 읽어 마디 전체가 모호 · 「3대」(세대)를 1로 읽음
_KO_AGE = re.compile(r'(?:만\s*)?(?<![가-힣\d])\d{1,3}\s*(?:세|살)(?![가-힣])|(?<![가-힣])(?:한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*살(?![가-힣])')
_KO_GEN = re.compile(r'(?<![가-힣\d])(?:[2-5]|삼|사)\s*대(?:가|가족|째)?(?![가-힣])')      # 「3대 · 삼대」 = 세대 수 — 사람 수 모름
# 261211 검증 2차 지적 2: 「차 2대」를 세대 수로 읽어 「친구 6명 · 차 2대」를 None 으로 둠 — 탈것 · 물건 대수는 사람 수가 아니라 먼저 지움
_KO_THING = re.compile(r'(?<![가-힣])(?:차|차량|자동차|승용차|승합차|렌터카|렌트카|캠핑카|버스|택시|오토바이|자전거|카트)\s*(?:\d{1,2}|한|두|세|네|다섯)\s*대(?![가-힣])')


def _ko_seg(seg):
    """한 마디의 사람 수 — (수, 확실함). 수가 붙은 낱말(「아이 둘」 · 「세 자매」 · 「부부 두 쌍」)은 그 수 · 나머지 사람 말은 하나씩 · 짝말은 둘."""
    s = seg
    n, c = 0, None
    m = re.search(r'(?<![가-힣])(이|삼|사|오|육|칠|팔)(' + _KO_SIB + r')', s)       # 삼남매 · 사자매
    if m:
        return _KO_SINO[m.group(1)], not re.sub(r'\s+', '', s[:m.start()] + s[m.end():])
    m = re.search(r'(?<![가-힣\d])(\d{1,2}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|하나|둘|셋|넷)\s*쌍', s)   # 「부부 두 쌍」
    if m:
        k = int(m.group(1)) if m.group(1).isdigit() else KO_NUM[m.group(1)]
        rest = s[:m.start()] + s[m.end():]
        rest = re.sub(r'부부|커플|의', ' ', rest)
        return 2 * k, not (_KO_ONE.search(rest) or _KO_PAIR.search(rest))
    m = re.search(r'(?<![가-힣\d])(두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s+([가-힣]+)', s)   # 수가 앞에 오는 말(「세 자매」 · 「두 부부」)
    if m and not re.match(r'(?:명|분|사람)(?![가-힣])', m.group(2)):
        k, noun = KO_NUM[m.group(1)], m.group(2)
        rest = s[:m.start()] + s[m.end():]
        if re.match(r'(?:' + _KO_SIB + r')', noun):
            per = 1
        elif re.match(r'부부|커플', noun):
            per = 2
        elif _KO_ONE.fullmatch(noun) or _KO_ONE.fullmatch(re.sub(r'(?:이|가|와|과|랑|이랑|하고|들)$', '', noun)):   # 「아들 · 아이」의 끝 글자는 조사 아님
            per = 1
        else:
            return None, False                                # 「세 가족」 · 「두 팀」 — 사람 수 모름
        r, ok = _ko_seg(rest) if re.sub(r'\s+', '', rest) else (0, True)
        return k * per + (r or 0), ok and r is not None
    c, m = _ko_count(s)
    if c is not None:
        before = s[:m.start()].rstrip()
        bw = re.search(r'(\S+)$', before)
        rest = (before[:bw.start()] if bw else before) + ' ' + s[m.end():]      # 수 바로 앞 낱말이 그 수의 주인(「아이 둘」 · 「부모님 두 분」)
        n = c
        s = rest
    if _KO_MANY.search(s):
        if c is not None and not (_KO_ONE.search(s) or _KO_PAIR.search(s)):
            return n, True                                    # 「4인 가족」 · 「가족 4명」
        return None, False
    s2 = re.sub(r'(?:' + _KO_ONE.pattern + r')\s*(?=' + _KO_PAIR.pattern + r')', ' ', s)    # 「친구 부부」 · 「언니 부부」 = 둘
    k = 2 * len(_KO_PAIR.findall(s2)) + len(_KO_ONE.findall(_KO_PAIR.sub(' ', s2)))
    n += k
    return (n if n else None), bool(n)


def party_ko(who):
    """국내 판 동행 글의 인원 — 확실히 읽힐 때만 수 · 모호하면 None(모델 trip.party 를 둔다).
    「· 2인」 · 「넷이서」 · 「둘이서」 · 「단둘이」 = 전체 인원 · 「모시고 · 데리고」 = 말하는 사람 더함 · 「세 자매 · 삼남매」 = 그 수 ·
    「부부 두 쌍 · 두 부부」 = 넷 · 「부모님+나」 같은 조합은 더함 · 수를 모르는 말(가족 · 아이들 · 동반)이 끼면 None · 읽을 말이 없으면 party_in_words 로."""
    w = str(who or '').strip()
    if not w:
        return None
    paren = ' '.join(re.findall(r'[(（]([^)）]*)[)）]', w))
    main = re.sub(r'[(（][^)）]*[)）]?', '', w)
    main = _KO_THING.sub(' ', main)                           # 「차 2대 · 렌터카 한 대」 — 탈것 수
    if _KO_GEN.search(main):
        return None                                           # 「할머니 모시고 3대」 — 몇 명인지 모름
    main = _KO_AGE.sub(' ', main)                             # 「66세 엄마」 · 「세 살 아이」 — 나이는 사람 수가 아님
    if re.search(r'혼자|나\s?홀로|솔로', main) and not _KO_PAIR.search(main) and not _KO_CNT.search(main):
        return 1
    m = _KO_WHOLE.search(main)
    if m:                                                     # 「엄마랑 딸 둘이서」 = 둘
        n = int(m.group(1)) if m.group(1) else KO_NUM[m.group(2) or m.group(3)]
        return n if 1 <= n <= 12 else None
    segs = [x.strip() for x in re.split(r'\s*(?:[·,+/&]|(?<=[가-힣)])(?:와|과|하고|이랑|랑)(?=\s|$)|\s및\s|\s그리고\s)\s*', main) if x and x.strip()]
    for seg in segs:
        n, m = _ko_count(seg)
        if n is not None and not re.sub(r'\s+', '', seg[:m.start()] + seg[m.end():]).strip('이서'):
            return n if 1 <= n <= 12 else None      # 수만 있는 마디(「2인」 · 「넷이」) = 전체 인원
    if _KO_ODD.search(main):                                  # 「아이 동반」 — 수가 없거나 누구 수인지 모르면 None
        cnt = [m for m in _KO_CNT.finditer(main) if m.group(1) or m.group(2)]      # 「6명 · 6인」처럼 단위가 붙은 수만
        if len(cnt) == 1:
            bw = re.search(r'(\S+)\s*$', main[:cnt[0].start()])
            owner = bw.group(1) if bw else ''
            if not (_KO_ONE.search(owner) or _KO_PAIR.search(owner) or _KO_MANY.search(owner) or re.search(r'어린이|아동|유아|초등', owner)):
                n = int(cnt[0].group(1)) if cnt[0].group(1) else KO_NUM[cnt[0].group(2)]
                return n if 1 <= n <= 12 else None            # 「부부 동반 모임 6명」 = 전체 인원
        return None
    take = _KO_TAKE.search(main)
    if take and _KO_SELF.search(main):
        return None                                           # 「부부가 부모님 모시고」 — 누가 가는지 글만으로 모름
    total, known = 0, True
    for seg in segs:
        part = _KO_TAKE.sub(' ', seg)
        n, ok = _ko_seg(part)
        if n is None or not ok:
            known = False
            break
        total += n
    if take and known:
        total += 1                                            # 「엄마 모시고」 = 엄마 + 말하는 사람
    if known and 1 <= total <= 12 and segs:
        return total
    if take:
        return None
    n, _m = _ko_count(paren)
    if n is not None and 1 <= n <= 12:      # 「엄마 · 이모 · 나 (세 분)」
        return n
    return party_in_words(who)


REL_KO = {'couple': '두 사람', 'couples': '두 사람', 'solo': '혼자', 'alone': '혼자', 'family': '가족', 'friends': '친구', 'friend': '친구'}


def rel_ko(rel):
    """trip.rel 의 영어 코드(couple · solo · family · friends)를 손님 말로 — 「💞 couple 이유」가 찍히던 것(261211 국내 · 해외 첫 판 시험)."""
    r = str(rel or '').strip()
    return REL_KO.get(r.lower(), r)


def normalize(raw, pd_loader, packs_available, lenient=False):
    """raw → (brief, warnings). pd_loader(pack_id) → PackData."""
    cx = _Ctx()
    raw = _maybe_json(raw)
    if isinstance(raw, str):
        where = ''
        try:
            json.loads(raw.strip())
        except ValueError as e:
            pos = getattr(e, 'pos', None)
            if pos is not None:
                n = len(raw.strip())
                where = ' — %d자 중 %d자(%d줄 %d칸)에서 막힘%s' % (n, pos, getattr(e, 'lineno', 0), getattr(e, 'colno', 0),
                                                         ' · 끝이 잘린 듯' if pos >= n - 2 else '')
        raise BriefError('브리프 오류 1곳 — 고쳐서 compose_plan 을 다시 부르세요:\n- brief: JSON 객체로 못 읽음%s · 기대 {"pack", "trip", "days", …}' % where)
    if isinstance(raw, dict) and set(raw) == {'brief'}:
        raw = _maybe_json(raw['brief'])
    if not isinstance(raw, dict):
        raise BriefError('브리프 오류 1곳 — 고쳐서 compose_plan 을 다시 부르세요:\n- brief: 객체가 아님 · 기대 {"pack", "trip", "days", …}')
    size = len(json.dumps(raw, ensure_ascii=False))
    if size > MAX_BRIEF:
        raise BriefError('브리프 오류 1곳 — 고쳐서 compose_plan 을 다시 부르세요:\n- brief: %d자 — %d자 안으로(판단만)' % (size, MAX_BRIEF))
    for k in raw:
        if k not in TOP_KEYS:
            cx.warn('%s: 모르는 칸 무시' % k)
    from . import generic as _gen
    pack = raw.get('pack')
    trip = _maybe_json(raw.get('trip'))
    if not isinstance(trip, dict):
        cx.err('trip', '없음 · 기대 {start, who, …}')
        trip = {}
    city_raw, places_raw = _maybe_json(raw.get('city')), _maybe_json(raw.get('places'))
    complete = [p for p in packs_available if p != _gen.WORLD]
    want_generic = pack == _gen.WORLD or (pack in (None, '') and (city_raw not in (None, '', {}) or places_raw not in (None, '', [])))
    start_guess = parse_date(str(trip.get('start') or ''), _dt.date.today().year)
    if want_generic:
        m = _gen.match_complete(city_raw, start_guess, complete, pd_loader)
        own = _own_keys(raw, places_raw)
        if m and own:
            try:
                miss = sorted(own - set(pd_loader(m).places))
            except Exception:
                miss = sorted(own)
            if miss:   # 모델이 직접 정의한 장소로 짠 판 — 완성 자료로 바꾸면 그 장소가 다 「키 아님」이 되어 판이 버려진다(261209 의뢰)
                cx.warn('city: 완성 자료(%s)가 있지만 직접 정의한 장소 %d곳(%s…)으로 짠 일정이라 그대로 기본판으로 짬'
                        % (m, len(miss), ', '.join(miss[:3])))
                m = None
        if m:
            cx.warn('city: 이 도시·달은 완성 자료(%s)가 있어 그 자료로 짬 — places 대신 get_pack(view="brief") 장소 키를 쓰면 더 정확' % m)
            pack = m
        elif _gen.WORLD in packs_available:
            pack = _gen.WORLD
    elif pack in (None, '') and len(complete) == 1:
        pack = complete[0]
    if not isinstance(pack, str) or pack not in packs_available:
        _raise(['pack: 「%s」 모름 · 있는 팩 %s · 자료가 없는 도시·달이면 city · places 칸으로(기본판)' % (str(pack)[:30], ', '.join(packs_available))])
    if pack == _gen.WORLD:
        if start_guess is None:
            _raise(['trip.start: 「%s」을 날짜로 못 읽음 · 기대 YYYY-MM-DD' % str(trip.get('start'))[:20]])
        try:
            pd = _gen.build(pd_loader(pack), city_raw, places_raw, start_guess, cx.warn)
        except _gen.GenericError as e:
            _raise([str(x) for x in str(e).split('; ')])
    else:
        pd = pd_loader(pack)
    year = int(str(pd.meta.get('month') or '2026-12')[:4])
    for k in trip:
        if k not in TRIP_KEYS:
            cx.warn('trip.%s: 모르는 칸 무시' % k)
    start = None
    if trip.get('start') in (None, ''):
        cx.err('trip.start', '없음 · 기대 YYYY-MM-DD')
    else:
        start = parse_date(str(trip.get('start')), year)
        if not start:
            cx.err('trip.start', '「%s」을 날짜로 못 읽음 · 기대 YYYY-MM-DD' % str(trip.get('start'))[:20])
        else:
            pm = str(pd.meta.get('month') or '')
            if re.match(r'^\d{4}-\d{2}$', pm) and start.strftime('%Y-%m') != pm:
                cx.err('trip.start', '%s 은 이 도시·달 자료(%s) 밖 · 이 자료는 %d년 %d월에 떠나는 여행만(list_packs 로 다른 달 확인)'
                       % (start.isoformat(), pm, int(pm[:4]), int(pm[5:])))
                start = None
    who = _s(trip.get('who'), 60)
    if not who:
        cx.err('trip.who', '동행 한 줄이 없음 · 기대 「어머니(68) · 딸」')
    days_raw = _list(raw.get('days'))
    if not days_raw:
        cx.err('days', '비었음 · 기대 날 1~5개')
    if len(days_raw) > MAX_DAYS_TAKEN:
        cx.warn('days: %d일 가운데 %d일까지만 읽음' % (len(days_raw), MAX_DAYS_TAKEN))
        days_raw = days_raw[:MAX_DAYS_TAKEN]
    days = [_day(d, i, cx, pd) for i, d in enumerate(days_raw)]
    if lenient and any(d is None for d in days) and any(days):   # 빼고 찍기: 모양이 틀린 날은 자리를 남긴 빈 날로(날짜 · 박 수가 줄지 않게 · 261211 3차 독립 검증)
        cx0 = _Ctx()   # 빈 날 자체의 경고는 버린다
        for i, d in enumerate(days):
            if d is None:
                st = trip.get('stay')
                st = st[min(i, len(st) - 1)] if isinstance(st, list) and st else st
                days[i] = _day({'title': '자유 일정', 'mood': '쉬어 가는 날', 'big': '숙소 근처에서 쉬며 다음 일정 ⏳ 확인',
                                'stops': [{'t': '10:00', 'p': st if isinstance(st, str) and st else '자유 시간', 'stay': 300}]}, i, cx0, pd)
        days = [d for d in days if d]
    total_days = len(days_raw)
    if trip.get('days') not in (None, ''):
        td = parse_int(trip.get('days'))
        if td and td > total_days >= TRUST_TRIP_DAYS_FROM and td <= 30:
            cx.warn('trip.days(%d)가 days 개수(%d)보다 큼 — 여행은 %d일 · 이 판은 앞 %d일만' % (td, total_days, td, min(total_days, MAX_DAYS_BUILT)))
            total_days = td
        elif td and td != total_days and days_raw:
            cx.warn('trip.days(%s)와 days 개수(%d)가 다름 — days 개수로' % (td, total_days))
    dropped = []
    if total_days > MAX_DAYS_BUILT:
        dropped = [d['title'] if d else '' for d in days[MAX_DAYS_BUILT:]]
        if not dropped and isinstance(raw.get('dropped'), list):   # 고쳐 찍기: 저장 브리프의 넘친 날 제목을 되살린다(261210 독립 검증)
            dropped = [_s(x, 40) for x in raw['dropped'] if isinstance(x, str)][:max(0, total_days - MAX_DAYS_BUILT)]
        cx.warn('days: 그림 기획서는 %d일까지 — %d일째부터는 제목만 노트에 적음' % (MAX_DAYS_BUILT, MAX_DAYS_BUILT + 1))
        days = days[:MAX_DAYS_BUILT]
    nights = max(0, min(total_days, MAX_DAYS_BUILT) - 1)
    if start is not None:
        last = start + _dt.timedelta(days=max(0, min(total_days, MAX_DAYS_BUILT) - 1))
        if last.month != start.month:
            cx.warn('trip: %d/1 부터는 이 도시·달 자료(%d월) 밖 — 제철·날씨 글은 %d월 기준 · 그 뒤 사정은 ⏳ 로 적으세요'
                    % (last.month, start.month, start.month))
    all_nights = max(0, total_days - 1)            # 앞 7일만 찍어도 숙소 박 수는 여행 전체
    stay, stay_assumed = _stay(trip.get('stay'), max(all_nights, 1), cx, pd)
    if stay_assumed:
        ds = pd.cfg.get('default_stay')
        stay = [ds] * max(all_nights, 1) if ds in pd.places else []
    flights = _maybe_json(trip.get('flights'))
    if isinstance(flights, str) and flights.strip():
        flights = {'out': _s(flights, 60), 'back': ''}
    elif isinstance(flights, dict):
        flights = {'out': _s(flights.get('out'), 60), 'back': _s(flights.get('back'), 60)}
        if not flights['out'] and not flights['back']:
            flights = None
    else:
        flights = None
    budget = None
    if trip.get('budget') not in (None, ''):
        budget = parse_amounts(trip.get('budget'))
        if budget is None:
            cx.warn('trip.budget: 「%s」을 못 읽음 — 표시하지 않음' % str(trip.get('budget'))[:20])
    steps = parse_int(trip.get('steps')) if trip.get('steps') not in (None, '') else None
    tags = []
    tv = _maybe_json(trip.get('tags'))
    if isinstance(tv, str):
        tv = re.split(r'[\s,]+', tv)
    for t in _list(tv):
        t = str(t).strip().lower()
        if t in KNOWN_TAGS:
            if t not in tags:
                tags.append(t)
        elif t:
            cx.warn('trip.tags: 「%s」 모름 — 무시(아는 태그 %s)' % (t[:12], ' '.join(KNOWN_TAGS)))
    couple = trip.get('couple')
    if not isinstance(couple, bool):
        couple = any(w in who for w in COUPLE_WORDS)
    party = parse_int(trip.get('party')) or 2
    dom = bool(pd.cfg.get('domestic'))
    told = party_ko(who) if dom else party_in_words(who)
    if not isinstance(trip.get('couple'), bool) and str(trip.get('rel') or '').strip().lower() in ('couple', 'couples'):
        couple = True     # rel 「couple」 도 짝 여행(국내 · 해외)
    if told and told != party:   # 261210 호주 「엄마 · 이모 · 나 (세 분)」인데 party 2 → 「두 분 중」 · 일행 코디 · 비용이 두 사람 기준
        if trip.get('party') not in (None, ''):
            cx.warn('trip.party: %s 인데 동행 글은 %d명 — 동행 글을 따름' % (trip.get('party'), told))
        party = told
    star = parse_int(trip.get('star')) if trip.get('star') not in (None, '') else None
    sv = trip.get('star')
    if star is None and isinstance(sv, str) and sv.strip():
        # 지시문은 「star(이 여행의 한 장면)」 글 — 그 장면이 있는 날을 찾음(261212 독립 검증 v1: 글이면 버려지고 ★★ 날 · 표지가 엉뚱한 날로)
        star = _star_day(sv, days, pd)
        if star is None:
            cx.warn('trip.star: 「%s」 장면이 있는 날을 못 찾음 — ★★ 날은 서버가 고름(날 번호로 줘도 됨)' % _s(sv, 20))
    nb = len([d for d in days if d])
    _departure_mid(days, cx, pd)
    if star is not None and not (1 <= star <= max(nb, 1)):
        cx.warn('trip.star: %s 는 날 범위 밖 — 무시' % star)
        star = None
    rules = _rows(raw.get('rules'), 'rules', cx, 3, 6, '[조건, 기준, 지키는 방법]')
    risks = _rows(raw.get('risks'), 'risks', cx, 3, 4, '[위험, 판단 시각, 대안]')
    if not rules:
        cx.warn('rules: 의뢰 제약표가 없음 — 한 장 요약에 표를 만들지 않음')
    if not risks:
        cx.warn('risks: 위험 예견이 없음 — 한 장 요약에 표를 만들지 않음')
    if cx.errors:
        if not (lenient and any(days)):   # lenient: 같은 의뢰가 두 번째 실패 — 틀린 칸을 빼고라도 판을 찍는다(결과 없음 금지 · 261209 팀 테스트 A1)
            _raise(cx.errors)
        cx.warnings.extend('빼고 찍음 · ' + e for e in cx.errors[:12])
    brief = {
        'pack': pack,
        'trip': {'start': start.isoformat(), 'days': nb, 'total_days': total_days, 'who': who,
                 'rel': rel_ko(_s(trip.get('rel'), 16)) or _rel_of(who), 'party': max(1, min(party, 12)), 'couple': couple,
                 'visits': _s(trip.get('visits'), 30), 'stay': stay, 'stay_assumed': stay_assumed, 'flights': flights,
                 'budget': budget, 'steps': steps, 'tags': tags, 'headline': _s(trip.get('headline'), 60),
                 'title': _s(trip.get('title'), 60), 'wish': _s(trip.get('wish'), 80), 'star': star},
        'rules': rules, 'risks': risks,
        'decide': _rows(raw.get('decide'), 'decide', cx, 3, 6, '[시각·날, 신호, 결정]'),
        'ask': _strs(raw.get('ask'), 90, 3), 'assume': _strs(raw.get('assume'), 90, 6),
        'days': days, 'dropped': dropped,
    }
    avoid = _strs(trip.get('avoid'), 20, 8)      # 여행 중 「이건 빼 주세요」 누적(react) — 없으면 칸 자체를 안 둔다(기존 판 불변)
    if avoid:
        brief['trip']['avoid'] = avoid
    from . import theme as _theme      # 여행별 가벼운 테마(261211) — 없으면 칸 자체를 안 둔다(기존 판 불변)
    th = _theme.normalize(trip.get('theme'), pd, cx.warn)
    if th:
        brief['trip']['theme'] = th
    if pd.meta.get('generic'):      # 기본판: 도시 · 장소 칸을 브리프에 남긴다(고쳐 찍기 때 다시 읽음)
        brief['city'] = city_raw if isinstance(city_raw, dict) else {'name': str(city_raw or '')[:24]}
        brief['places'] = places_raw if isinstance(places_raw, list) else []
    return brief, pd, cx.warnings


def _raise(errors):
    head = '브리프 오류 %d곳 — 고쳐서 compose_plan 을 다시 부르세요:' % len(errors)
    lines = []
    total = len(head)
    for e in errors[:ERR_LINES]:
        ln = '\n- ' + e
        if total + len(ln) > ERR_CHARS - 12:
            ln = ln[:max(0, ERR_CHARS - 12 - total)]
            if len(ln) > 8:
                lines.append(ln.rstrip() + '…')
            break
        lines.append(ln)
        total += len(ln)
    more = len(errors) - len(lines)
    msg = head + ''.join(lines) + ('\n(외 %d곳)' % more if more > 0 else '')
    raise BriefError(msg[:ERR_CHARS])
