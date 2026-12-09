# -*- coding: utf-8 -*-
"""기본판 — 완성 자료(팩)가 없는 도시·달도 compose_plan 한 번으로 우리 형식의 그림 여행기획서가 나오게.

공용 재료(packs/world: 도시 없는 표지 · 인물만 코디 · 비슷한 요리 그림 · 서체)에 브리프의 city · places 칸을 얹어
「가상 팩」(PackData)을 만든다. 도시 사실은 모델이 주고(평년 기준 · ⏳ 확인 표시), 서버는 계산만 한다:
해 시각 · 해 지는 방위 · 날짜 · 이동 분(직선 거리) · 지도 · 카드 고르기 · 분량 · 점검. 외부 호출 없음.

    city   {name, local?, en?, lat, lng, tz, currency?{code,sym}|"JPY", fx_krw?, climate?, temp?{hi,lo},
            season?[{name, local?, text, at?[장소]}], emergency?, embassy?, entry?, plug?, tip?}
    places [{key?, name, local?, latin?, lat, lng, kind, indoor?, hours?, closed?, booking?, price?, note?,
             meal?{raw|cooked, temp(hot|cold), weight(light|heavy), cook, base}}]
"""
import datetime as _dt
import functools, json, math, os, re

from .packdata import PackData, fold
from .text import esc, cut

WORLD = 'world'
MAX_PLACES = 40
FAR_KM = 400          # 도시 가운데서 이만큼 넘게 떨어진 좌표는 잘못 준 것으로 보고 지도에서 뺀다

# 장소 종류 → (팩 장소 분류, 지도 분류, 지도 아이콘, 코디 장면 낱말)
KINDS = {
    'sun': ('sun', 'sun', 'wharf', ['sunset', 'view', 'waterfront']),
    'sunset': ('sun', 'sun', 'wharf', ['sunset', 'view', 'waterfront']),
    'view': ('sun', 'sun', 'peak', ['view', 'sunset', 'city']),
    'nature': ('nature', 'nature', 'peak', ['nature', 'walk']),
    'park': ('nature', 'nature', 'garden', ['park', 'garden', 'walk']),
    'garden': ('nature', 'nature', 'garden', ['garden', 'park']),
    'mountain': ('nature', 'nature', 'peak', ['mountain', 'hike', 'nature']),
    'beach': ('nature', 'nature', 'wharf', ['beach', 'sea']),
    'sea': ('nature', 'nature', 'lighthouse', ['sea', 'harbor']),
    'river': ('nature', 'nature', 'bridge', ['river', 'waterfront', 'walk']),
    'lake': ('nature', 'nature', 'wharf', ['lake', 'waterfront']),
    'landmark': ('landmark', 'nature', 'fort', ['landmark', 'city', 'walk']),
    'museum': ('landmark', 'nature', 'museum', ['museum', 'indoor', 'city']),
    'temple': ('landmark', 'nature', 'temple', ['landmark', 'walk']),
    'church': ('landmark', 'nature', 'temple', ['landmark', 'city']),
    'bridge': ('landmark', 'nature', 'bridge', ['bridge', 'waterfront']),
    'market': ('food', 'food', 'market', ['market', 'city']),
    'street': ('landmark', 'nature', 'alley', ['walk', 'city', 'market']),
    'shopping': ('landmark', 'nature', 'arcade', ['city', 'walk']),
    'food': ('food', 'food', 'hotpot', ['lunch', 'dinner']),
    'restaurant': ('food', 'food', 'hotpot', ['lunch', 'dinner']),
    'cafe': ('food', 'food', 'tangyuan', ['cafe', 'breakfast']),
    'bar': ('food', 'food', 'tangyuan', ['evening', 'dinner', 'wine']),
    'stay': ('stay', 'stay', 'hotel', ['hotel']),
    'hotel': ('stay', 'stay', 'hotel', ['hotel']),
    'airport': ('hub', 'hub', 'airport', ['travel', 'arrival', 'departure']),
    'station': ('hub', 'hub', 'pin', ['travel']),
    'hub': ('hub', 'hub', 'pin', ['travel']),
}
KIND_ALIAS = {'해': 'sun', '노을': 'sun', '일몰': 'sun', '전망': 'view', '자연': 'nature', '공원': 'park', '정원': 'garden',
              '산': 'mountain', '해변': 'beach', '바다': 'sea', '강': 'river', '호수': 'lake', '명소': 'landmark',
              '박물관': 'museum', '미술관': 'museum', '절': 'temple', '사원': 'temple', '신사': 'temple', '성당': 'church',
              '교회': 'church', '다리': 'bridge', '시장': 'market', '거리': 'street', '쇼핑': 'shopping', '식당': 'food',
              '음식': 'food', '카페': 'cafe', '술집': 'bar', '숙소': 'stay', '호텔': 'stay', '공항': 'airport', '역': 'station',
              'restaurant': 'food', 'gallery': 'museum', 'shrine': 'temple', 'castle': 'landmark', 'palace': 'landmark',
              'viewpoint': 'view', 'harbor': 'sea', 'port': 'sea', 'waterfront': 'river', 'forest': 'nature', 'night_market': 'market'}

SYMS = {'JPY': '¥', 'USD': 'US$', 'EUR': '€', 'GBP': '£', 'VND': '₫', 'THB': 'THB ', 'AUD': 'A$', 'CAD': 'C$', 'NZD': 'NZ$',
        'TWD': 'NT$', 'HKD': 'HK$', 'SGD': 'S$', 'CNY': 'CN¥', 'KRW': '₩', 'CHF': 'CHF ', 'MYR': 'RM', 'PHP': '₱', 'IDR': 'Rp',
        'MAD': 'MAD ', 'TRY': '₺', 'MXN': 'MX$', 'CZK': 'Kč ', 'HUF': 'Ft ', 'SEK': 'kr ', 'NOK': 'kr ', 'DKK': 'kr '}

BANDS = ('cold', 'cool', 'mild', 'warm', 'hot')
BAND_KO = {'hot': '더운 날', 'warm': '따뜻한 날', 'mild': '선선한 날', 'cool': '쌀쌀한 날', 'cold': '추운 날'}


def band(t):
    """기온(°C) → 옷 기온대."""
    if t is None:
        return None
    return 'hot' if t >= 27 else 'warm' if t >= 21 else 'mild' if t >= 15 else 'cool' if t >= 9 else 'cold'


def wear_line(hi):
    """낮 평년 최고 기온 → 서울 옷차림 한 줄(서버 판단 · 표지 띠)."""
    if hi is None:
        return '옷차림은 출발 전 예보로 ⏳'
    for lim, s in ((28, '서울 한여름'), (23, '서울 초여름'), (17, '서울 봄·가을'), (10, '서울 늦가을'), (3, '서울 초겨울')):
        if hi >= lim:
            return s + ' 옷차림이면 됩니다'
    return '서울 한겨울 옷차림이면 됩니다'


# ---------------------------------------------------------------- 서체가 그릴 수 있는 글자
@functools.lru_cache(maxsize=2)
def _cmap_union(css_path, _mtime):
    from ..glyphs import css_cmaps
    cm = css_cmaps(open(css_path, encoding='utf-8').read())
    return frozenset().union(*cm.values()) if cm else frozenset()


def drawable(world_dir):
    p = os.path.join(world_dir, 'fonts.css')
    if not os.path.isfile(p):
        return None
    return _cmap_union(p, os.path.getmtime(p))


def can_draw(s, cmap):
    if not s:
        return False
    if cmap is None:
        return True
    return all(ord(c) in cmap or c.isspace() for c in s)


# ---------------------------------------------------------------- 작은 읽기 도우미
def _s(v, n=80):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        v = str(v)
    if not isinstance(v, str):
        return ''
    return cut(v, n)


def _f(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _ll(d):
    if not isinstance(d, dict):
        return None
    ll = d.get('ll') or d.get('coord') or d.get('coords')
    if isinstance(ll, (list, tuple)) and len(ll) == 2:
        lat, lng = _f(ll[0]), _f(ll[1])
    else:
        lat, lng = _f(d.get('lat')), _f(d.get('lng', d.get('lon')))
    if lat is None or lng is None or not (-90 <= lat <= 90) or not (-180 <= lng <= 180):
        return None
    return [round(lat, 5), round(lng, 5)]


def _km(a, b):
    from ..caps import geo as capgeo
    return capgeo.haversine_km(a, b)


def _tz_ok(tz):
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
        return True
    except Exception:
        return False


def sunset_bearing(lat, date):
    """해 지는 방위(북에서 시계 방향 °) — 적위 근사(오프라인). 극지방(해가 안 지거나 안 뜸)은 None."""
    n = date.timetuple().tm_yday
    decl = math.radians(23.44) * math.sin(math.radians(360.0 * (284 + n) / 365.0))
    c = math.sin(decl) / math.cos(math.radians(lat))
    if not -1 <= c <= 1:
        return None
    return int(round(360 - math.degrees(math.acos(c))))


def tone_of(lat, month, hi):
    if abs(lat) < 23.5 and (hi is None or hi >= 25):
        return 'tropic'
    m = month if lat >= 0 else (month + 5) % 12 + 1
    return {12: 'winter', 1: 'winter', 2: 'winter', 3: 'spring', 4: 'spring', 5: 'spring',
            6: 'summer', 7: 'summer', 8: 'summer'}.get(m, 'autumn')


# ---------------------------------------------------------------- 끼니의 결(식사 성격)
MEAL_WORDS = {
    'temp': {'hot': '따뜻한', 'cold': '찬'},
    'weight': {'light': '가벼운', 'heavy': '든든한'},
    'cook': {'raw': '날것', 'grill': '구이', 'fried': '튀김', 'steamed': '찜', 'boiled': '삶음', 'braised': '조림',
             'baked': '구운 빵·오븐', 'stew': '끓임', 'soup': '국물', 'none': ''},
    'base': {'noodle': '면', 'rice': '밥', 'bread': '빵', 'meat': '고기', 'fish': '생선', 'seafood': '해산물', 'veg': '채소',
             'soup': '국물', 'sweet': '단것', 'coffee': '커피', 'tea': '차', 'cheese': '치즈'},
}
_ALIAS_V = {'뜨거운': 'hot', '따뜻': 'hot', 'warm': 'hot', '찬': 'cold', '차가운': 'cold', 'cool': 'cold',
            '가벼운': 'light', '가볍게': 'light', 'heavy': 'heavy', '든든': 'heavy', '무거운': 'heavy', 'rich': 'heavy',
            '날것': 'raw', '생': 'raw', 'raw': 'raw', '익힌': 'cooked', 'cooked': 'cooked', '구이': 'grill', 'grilled': 'grill',
            'bbq': 'grill', '튀김': 'fried', 'fry': 'fried', '찜': 'steamed', 'steam': 'steamed', '삶은': 'boiled', 'boil': 'boiled',
            '조림': 'braised', 'braise': 'braised', 'roast': 'grill', 'roasted': 'grill', 'bake': 'baked', '오븐': 'baked',
            '면': 'noodle', 'noodles': 'noodle', '밥': 'rice', '빵': 'bread', '고기': 'meat', '생선': 'fish', '해산물': 'seafood',
            '채소': 'veg', 'vegetable': 'veg', '국물': 'soup', '디저트': 'sweet', 'dessert': 'sweet', '커피': 'coffee', '차': 'tea'}


def meal_char(v):
    """식사 성격 → {raw, temp, weight, cook, base} (모르는 칸은 뺌)."""
    if isinstance(v, str):
        v = {'_': v}
    if not isinstance(v, dict):
        return {}
    out = {}
    words = []
    for k, x in v.items():
        if isinstance(x, bool):
            if k == 'raw':
                out['raw'] = x
            elif k == 'hot':
                out['temp'] = 'hot' if x else 'cold'
            continue
        for w in re.split(r'[\s,·/]+', str(x or '').lower()):
            if w:
                words.append((k, _ALIAS_V.get(w, w)))
    for k, w in words:
        if w in ('raw', 'cooked') and 'raw' not in out:
            out['raw'] = w == 'raw'
        if w in MEAL_WORDS['temp'] and 'temp' not in out:
            out['temp'] = w
        elif w in MEAL_WORDS['weight'] and 'weight' not in out:
            out['weight'] = w
        elif w in MEAL_WORDS['cook'] and 'cook' not in out and w != 'none':
            out['cook'] = w
        elif w in MEAL_WORDS['base'] and 'base' not in out:
            out['base'] = w
    if out.get('raw') and 'cook' not in out:
        out['cook'] = 'raw'
    return out


def meal_words(ch):
    bits = [MEAL_WORDS['temp'].get(ch.get('temp')), MEAL_WORDS['weight'].get(ch.get('weight')),
            MEAL_WORDS['cook'].get(ch.get('cook')), MEAL_WORDS['base'].get(ch.get('base'))]
    return ' · '.join(b for b in bits if b)


def meal_sig(ch):
    return tuple(ch.get(k) for k in ('temp', 'weight', 'cook', 'base'))


# 요리 이름 낱말 → 그림 태그(비슷한 요리 고르기)
DISH_WORDS = [
    (r'라멘|라면|ramen|tonkotsu|돈코츠', ['ramen', 'noodle', 'soup', 'rich']),
    (r'우동|udon|소바|soba|쌀국수|pho|퍼\b|분짜|국수|noodle|미엔|면\b|칼국수|laksa|락사', ['noodle', 'soup']),
    (r'파스타|pasta|스파게티|spaghetti|링귀니|리소토|risotto|라자냐', ['pasta', 'western']),
    (r'스테이크|steak|비프|소고기|beef|와규|wagyu', ['steak', 'meat', 'grill']),
    (r'치킨|닭|chicken|로스트|roast|poulet|코코뱅', ['chicken', 'roast', 'meat']),
    (r'바비큐|bbq|야키니쿠|yakiniku|숯불|그릴|grill|케밥|kebab|양고기|lamb', ['grill', 'meat']),
    (r'연어|salmon|대구|\bcod\b|생선|fish|도미|농어|광어|송어|trout|참치|tuna|구이', ['fish', 'grill']),
    (r'초밥|스시|sushi|사시미|sashimi|(?<![가-힣])회(?![가-힣]{2})|세비체|ceviche|포케|poke|카이센|해산물 덮밥', ['fish', 'raw', 'fine', 'bowl']),
    (r'생굴|석굴|(?<![가-힣])굴(?![가-힣])|oyster|홍합|mussel|moules|조개|clam|vongole|봉골레|가리비|scallop|전복|abalone', ['shellfish', 'seafood', 'steamed']),
    (r'(?<![가-힣])게(?![가-힣])|꽃게|대게|킹크랩|crab|랍스터|lobster|새우|shrimp|prawn', ['seafood', 'crab']),
    (r'해산물|seafood|부야베스|bouillabaisse|파에야|paella', ['seafood']),
    (r'덮밥|돈부리|(?<![가-힣])동(?![가-힣])|규동|텐동|오야코동|가츠동|don\b|규동|카츠동|비빔|카레|curry|커리|오므라이스|bowl|밥|rice|나시|nasi', ['rice', 'bowl']),
    (r'볶음밥|fried rice|차오판', ['rice', 'fried_rice']),
    (r'죽|congee|porridge|오트밀|oatmeal|오카유', ['porridge', 'breakfast']),
    (r'크루아상|croissant|빵|bread|bakery|베이커리|바게트|baguette|브리오슈|페이스트리|pastry|bagel|베이글|토스트|toast', ['bread', 'pastry', 'bakery']),
    (r'샌드위치|sandwich|반미|banh mi|버거|burger|핫도그|파니니|panini', ['sandwich', 'bread']),
    (r'커피|coffee|카페|latte|라테|에스프레소|espresso|flat white', ['coffee', 'cafe']),
    (r'디저트|dessert|케이크|cake|파르페|parfait|아이스크림|ice cream|젤라토|gelato|타르트|tart|크레프|crêpe|crepe|마카롱|와플|waffle|빙수|푸딩|pudding|떡|mochi|모찌', ['dessert', 'sweet']),
    (r'치즈|cheese|샤퀴테리|charcuterie|와인바|wine bar|플래터|platter', ['cheese', 'wine', 'board']),
    (r'와인|wine|샴페인|champagne', ['wine']),
    (r'타코|taco|부리토|burrito|퀘사디야|quesadilla|나초', ['taco', 'street', 'spicy']),
    (r'튀김|덴푸라|tempura|피시 ?앤 ?칩스|fish and chips|fish & chips|가라아게|karaage|돈가스|돈카츠|tonkatsu|프라이|fried|슈니첼|schnitzel', ['fried']),
    (r'수프|soup|스프|차우더|chowder|포타주|potage|굴라시|goulash|보르시', ['soup']),
    (r'샐러드|salad|니수아즈', ['salad', 'veg', 'light']),
    (r'전골|훠궈|hot ?pot|샤브|shabu|스키야키|sukiyaki|나베|nabe|퐁뒤|fondue|스튜|stew', ['hotpot', 'stew']),
    (r'만두|dumpling|딤섬|dim sum|교자|gyoza|샤오룽바오|소룡포|xiaolongbao|완탕|wonton|경단|완자', ['dumpling']),
    (r'오코노미야키|okonomiyaki|타코야키|takoyaki|꼬치|야키토리|yakitori|꼬치구이|타파스|tapas|핀초|pintxo|메제|meze|안주|이자카야|izakaya|작은 접시', ['small', 'bites', 'share']),
    (r'코스|course|오마카세|omakase|가이세키|kaiseki|tasting|테이스팅|파인 다이닝|fine dining|비스트로|bistro|브라스리|brasserie', ['fine', 'course']),
    (r'브런치|brunch|아침|breakfast|에그|egg|팬케이크|pancake|프렌치토스트|french toast|그래놀라|granola', ['breakfast']),
    (r'과일|fruit|망고|mango|딸기|strawberry', ['fruit']),
    (r'차\b|tea|말차|matcha|찻집', ['tea']),
    (r'조림|braised|찜\b|조리|니모노', ['braised']),
]
BASE_TAGS = {'noodle': ['noodle'], 'rice': ['rice', 'bowl'], 'bread': ['bread', 'sandwich'], 'meat': ['meat'],
             'fish': ['fish'], 'seafood': ['seafood'], 'veg': ['veg', 'salad'], 'soup': ['soup'], 'sweet': ['dessert', 'sweet'],
             'coffee': ['coffee'], 'tea': ['tea'], 'cheese': ['cheese']}
COOK_TAGS = {'grill': ['grill'], 'fried': ['fried'], 'steamed': ['steamed'], 'boiled': ['boiled'], 'braised': ['braised'],
             'baked': ['bread', 'pastry'], 'stew': ['stew', 'hotpot'], 'soup': ['soup'], 'raw': ['raw']}


def dish_tags(name):
    s = (name or '').lower()
    out = []
    for pat, tags in DISH_WORDS:
        if re.search(pat, s):
            out += [t for t in tags if t not in out]
    return out


# 그림에서 한눈에 보이는 요리 모양 — 요리에 없는 모양이 그려진 그림은 감점
FORM = {'noodle', 'ramen', 'rice', 'porridge', 'dumpling', 'crab', 'pasta', 'taco', 'hotpot', 'sandwich', 'steak'}


def pick_food(foods, name, ch, t_min, used, tags_block=()):
    """요리 이름 · 식사 성격 · 시각 → 비슷한 요리 그림 키(없으면 None) · 점수."""
    want = dish_tags(name)
    core = set(want)
    for k in ('base', 'cook'):
        v = ch.get(k)
        core |= set((BASE_TAGS if k == 'base' else COOK_TAGS).get(v, []))
    soft = set()
    if ch.get('temp') == 'hot':
        soft.add('hot')
    if ch.get('temp') == 'cold':
        soft.add('cold')
    if ch.get('weight') == 'light':
        soft.add('light')
    if ch.get('weight') == 'heavy':
        soft.add('rich')
    if t_min is not None and t_min < 10 * 60 + 30:
        soft.add('breakfast')
    elif t_min is not None and t_min >= 17 * 60:
        soft.add('dinner')
    best, score = None, 0
    for k in sorted(foods):
        f = foods[k]
        tg = set(f.get('tags') or [])
        fl = f.get('flags') or {}
        if any(fl.get(x) for x in tags_block):
            continue
        hit = len(core & tg)
        if not hit:
            continue
        sc = hit * 3 + len(set(want[:2]) & tg) * 2 + len(soft & tg) - (3 if k in used else 0)
        sc -= 3 * len((FORM & tg) - core)                            # 면 · 밥 · 만두처럼 모양이 다른 그림은 뒤로
        if 'raw' in core and 'raw' not in tg and not ({'fine', 'course'} & tg):
            sc -= 1 if (FORM & tg & core) else 3  # 덮밥처럼 모양이 맞으면 조금만
        if sc > score:
            best, score = k, sc
    return (best, score) if score >= 3 else (None, score)


# ---------------------------------------------------------------- 가상 팩
class GenericError(ValueError):
    pass


def _season(raw_list, month, cmap, place_keys, by_name, warn):
    out, links = [], {}
    for i, e in enumerate(raw_list if isinstance(raw_list, list) else []):
        if isinstance(e, str):
            e = {'name': e}
        if not isinstance(e, dict):
            continue
        name = _s(e.get('name') or e.get('short') or e.get('title'), 24)
        if not name:
            continue
        sid = 'sz-g%d' % (i + 1)
        local = _s(e.get('local'), 20)
        if local and not can_draw(local, cmap):
            warn('city.season[%d].local: 서체에 없는 글자 — 현지 표기를 뺌' % i)
            local = ''
        h3 = esc(name) + (' <span class="han">%s</span>' % esc(local) if local else '')
        text = esc(_s(e.get('text') or e.get('note'), 160))
        text = (text + ' ' if text else '') + '<span class="small">평년 기준 · ⏳ 확인</span>'
        out.append({'id': sid, 'short': cut(name, 12), 'h3': h3, 'from': '01-01', 'to': '12-31', 'always': True, 'text': text,
                    'src': '평년 기준 · 출발 전 현지 안내로 확인 ⏳'})
        for a in (e.get('at') or e.get('places') or []) if isinstance(e.get('at') or e.get('places'), list) else []:
            k = a if a in place_keys else by_name.get(fold(str(a)))
            if k:
                links.setdefault(k, []).append(sid)
    out.append({'id': 'sz-shortday', 'short': '해 시각', 'h3': '%d월의 해' % month, 'from': '01-01', 'to': '12-31',
                'always': True, 'computed': 'shortday', 'src': 'NOAA 태양 위치 계산(여행 날짜·장소 좌표 · 오프라인)'})
    return out[:9], links


def build(world, raw_city, raw_places, start, warn):
    """world(PackData) + 브리프 city · places → 이 여행만의 PackData. 못 쓰면 GenericError(경로 · 이유)."""
    errs = []
    c = raw_city if isinstance(raw_city, dict) else ({'name': raw_city} if isinstance(raw_city, str) else {})
    name = _s(c.get('name'), 24)
    if not name:
        errs.append('city.name: 도시 이름(한국어)이 없음 · 기대 {"name":"오사카","lat":34.69,"lng":135.50,"tz":"Asia/Tokyo"}')
    cmap = drawable(world.dir)
    # 장소
    places, keys = {}, set()
    plist = raw_places if isinstance(raw_places, list) else []
    if len(plist) > MAX_PLACES:
        warn('places: %d곳 가운데 앞 %d곳만' % (len(plist), MAX_PLACES))
        plist = plist[:MAX_PLACES]
    for i, rp in enumerate(plist):
        path = 'places[%d]' % i
        if isinstance(rp, str):
            rp = {'name': rp}
        if not isinstance(rp, dict):
            errs.append('%s: 장소 모양이 아님 · 기대 {name, local?, lat, lng, kind}' % path)
            continue
        nm = _s(rp.get('name'), 30)
        if not nm:
            errs.append('%s.name: 이름이 없음' % path)
            continue
        k = str(rp.get('key') or '').strip().lower()
        if not re.match(r'^[a-z0-9_]{2,30}$', k) or k in keys:
            k = 'p%02d' % (i + 1)
        keys.add(k)
        kind = str(rp.get('kind') or rp.get('cat') or 'landmark').strip().lower()
        kind = KIND_ALIAS.get(kind, kind)
        if kind not in KINDS:
            warn('%s.kind: 「%s」 모름 — landmark 로' % (path, kind[:12]))
            kind = 'landmark'
        cat = KINDS[kind][0]
        local = _s(rp.get('local') or rp.get('zh'), 30)
        if local and not can_draw(local, cmap):
            alt = _s(rp.get('latin') or rp.get('en'), 30)
            if alt and can_draw(alt, cmap):
                warn('%s.local: 서체에 없는 글자(%s) — 라틴 표기 %s 로' % (path, cut(local, 10), cut(alt, 20)))
                local = alt
            else:
                warn('%s.local: 서체에 없는 글자(%s) — 현지 표기를 뺌(라틴 표기 latin 을 주면 그것을 씀)' % (path, cut(local, 10)))
                local = ''
        p = {'key': k, 'name': nm, 'zh': local, 'kind': kind, 'cat': cat, 'll': _ll(rp), 'indoor': bool(rp.get('indoor')),
             'meal': meal_char(rp.get('meal')), 'season': [], 'area': _s(rp.get('area'), 20)}
        if p['ll'] is None:
            warn('%s: 좌표(lat · lng)가 없음 — 지도에서 빼고 이동 분은 ⏳' % path)
        hours = _s(rp.get('hours'), 40)
        if hours:
            p['hours'] = hours + ' ⏳'
        closed = _s(rp.get('closed'), 20)
        if closed:
            p['closed'] = closed + ' ⏳'
        bk = str(rp.get('booking') or '').strip().lower()
        if bk in ('book', 'booking', 'reserve', 'reservation', '예약', '예약 필요', 'to-book', 'yes', 'true'):
            p['booking'] = 'TO-BOOK · 예약 권장'
        elif bk in ('walk', 'walk-in', 'walkin', '예약 없이', 'no', 'false', '그냥'):
            p['booking'] = 'WALK-IN'
        price = _s(rp.get('price'), 30)
        if price:
            p['price'] = price + ' ⏳' if '⏳' not in price else price
        note = _s(rp.get('note'), 120)
        if note:
            p['note'] = note
        places[k] = p
    by_name = {}
    for k, p in places.items():
        for n in (p['name'], p['zh']):
            if n:
                by_name.setdefault(fold(n), k)
    # 가운데 · 시간대
    center = _ll(c)
    pts = [p['ll'] for p in places.values() if p['ll']]
    if center is None and pts:
        center = [round(sum(x[0] for x in pts) / len(pts), 5), round(sum(x[1] for x in pts) / len(pts), 5)]
        warn('city: lat · lng 가 없어 장소 좌표의 가운데를 도시 가운데로')
    if center is None:
        errs.append('city.lat · city.lng: 도시 좌표가 없고 장소 좌표도 없음 · 기대 대략의 위도·경도(소수 둘째 자리면 충분)')
    else:
        for k, p in places.items():
            if p['ll'] and _km(center, p['ll']) > FAR_KM:
                warn('places %s: 도시 가운데서 %dkm — 좌표를 의심해 지도에서 뺌' % (k, _km(center, p['ll'])))
                p['ll'] = None
    if errs:
        raise GenericError('; '.join(errs[:4]))
    tz = str(c.get('tz') or '').strip()
    if not _tz_ok(tz):
        off = int(round(center[1] / 15.0))
        tz2 = 'Etc/GMT%+d' % (-off) if off else 'Etc/GMT'
        warn('city.tz: 「%s」은 시간대 이름이 아님 — 경도로 어림한 %s 로 계산(서머타임 없음 · 해 시각 ⏳ 확인)' % (tz[:24], tz2))
        tz = tz2
    # 기후
    temp = c.get('temp') if isinstance(c.get('temp'), dict) else {}
    hi, lo = _f(temp.get('hi')), _f(temp.get('lo'))
    clim = _s(c.get('climate'), 60)
    if (hi is None or lo is None) and clim:
        nums = [float(x) for x in re.findall(r'(-?\d+(?:\.\d+)?)\s*°', clim)]
        if len(nums) >= 2:
            hi, lo = (hi if hi is not None else max(nums[:2])), (lo if lo is not None else min(nums[:2]))
    month = start.month
    en = re.sub(r'[^A-Za-z ]', '', _s(c.get('en'), 24)).strip()
    city_local = _s(c.get('local'), 16)
    if city_local and not can_draw(city_local, cmap):
        warn('city.local: 서체에 없는 글자 — 영문 이름으로')
        city_local = ''
    code = re.sub(r'[^A-Z]', '', str(c.get('code') or '').upper())[:3] or re.sub(r'[^A-Z]', '', en.upper())[:3] or 'TRP'
    if hi is not None and lo is not None:
        cl = {'climate': '낮 %d° · 밤 %d°' % (round(hi), round(lo)), 'climate_label': '%d월 평년 · ⏳ 확인' % month,
              'climate_src': '평년 기준 · 출발 전 예보로', 'climate_mob': '%d월 %s · 낮 %d° · 밤 %d° · 평년' % (month, name, round(hi), round(lo)),
              'climate_note': wear_line(hi)}
    else:
        cl = {'climate': cut(clim, 14) or '평년 기온 ⏳', 'climate_label': '%d월 평년 · ⏳ 확인' % month, 'climate_src': '출발 전 예보로',
              'climate_mob': '%d월 %s · %s' % (month, name, cut(clim, 20) or '평년 기온 ⏳'), 'climate_note': wear_line(None)}
        warn('city.temp: 평년 낮·밤 기온(°C)이 없어 옷 기온대를 못 정함 — 코디는 빛만 보고 고름')
    # 통화
    cur = c.get('currency')
    if isinstance(cur, str):
        cur = {'code': cur}
    cur = cur if isinstance(cur, dict) else {}
    ccode = re.sub(r'[^A-Z]', '', str(cur.get('code') or '').upper())[:3]
    sym = _s(cur.get('sym'), 4) or SYMS.get(ccode, (ccode + ' ') if ccode else '')
    if sym and not can_draw(sym.strip(), cmap):
        sym = (ccode + ' ') if ccode else ''
    fxv = _f(c.get('fx_krw') or c.get('fx'))
    fx = {'krw_per_unit': fxv, 'as_of': '어림값', 'src': '출발 전날 은행 고시로 다시 확인 ⏳'} if fxv and fxv > 0 else {}
    # 제철
    season, links = _season(c.get('season'), month, cmap, places, by_name, warn)
    for k, sids in links.items():
        places[k]['season'] = sids
    bearing = sunset_bearing(center[0], start)
    tone = tone_of(center[0], month, hi)
    cfg = dict(world.cfg)
    cfg.update({'pack': WORLD, 'tz': tz, 'center': center, 'city': name, 'city_code': code, 'city_en': (en or 'TRAVEL').upper(),
                'city_zh': city_local or en or '', 'currency': {'code': ccode, 'sym': sym}, 'fx': fx, 'climate': cl,
                'season': season, 'cover_suffix': '_' + tone, 'temp': {'hi': hi, 'lo': lo}})
    stays = [k for k, p in places.items() if p['cat'] == 'stay']
    cfg['default_stay'] = stays[0] if stays else None
    cur_line = ('%s(%s)' % (ccode, sym.strip()) if ccode else '통화 ⏳') + ' · 카드와 현금 비율은 출발 전에 정합니다.'
    fx_line = ('어림 %s1 ≈ %s원 ⏳ — 출발 전날 은행 고시로 다시 봅니다.' % (sym, ('%g' % fxv)) if fx else
               '환율 ⏳ — 출발 전날 은행 고시로 확인합니다.')
    boxes = [b.replace('{cur_line}', esc(cur_line)).replace('{fx_line}', esc(fx_line)) for b in world.cfg.get('money_boxes', [])]
    if fx:
        boxes.append('<b>%d · 환산표</b> (어림 · ⏳)<br/>{fx_table}' % (len(boxes) + 1))
    tip = _s(c.get('tip'), 80)
    if tip:
        boxes.append('<b>%d · 팁</b><br/>%s ⏳' % (len(boxes) + 1, esc(tip)))
    cfg['money_boxes'] = boxes
    con = [list(r) for r in world.cfg.get('contacts', [])]
    em = _s(c.get('emergency'), 40)
    con.insert(0, ['현지 긴급 번호', esc(em + ' ⏳') if em else '⏳', '출발 전 외교부 해외안전여행에서 확인'])
    emb = _s(c.get('embassy'), 60)
    con.insert(1, ['대한민국 공관', esc(emb + ' ⏳') if emb else '⏳', '출발 전 외교부 해외안전여행에서 확인'])
    cfg['contacts'] = con
    entry = _s(c.get('entry'), 90)
    cfg['entry_rows'] = [['⏳', '<b>입국</b> — %s' % esc(entry), '출발 전', '그 나라 공식 안내로 확인 ⏳']] if entry else \
        [['⏳', '<b>입국 서류</b> — 비자 · 전자 여행 허가가 필요한지', '출발 전', '외교부 해외안전여행 · 그 나라 공식 안내로 확인 ⏳']]
    plug = _s(c.get('plug'), 30)
    chk = list(world.cfg.get('leave_checklist', []))
    prep = [list(r) for r in world.cfg.get('prep_rows', [])]
    if plug:
        chk.append('%s 어댑터 ⏳' % plug)
        prep.insert(0, ['%s 어댑터 ⏳' % plug, '콘센트 모양 — 출발 전 확인'])
    b = band(hi)
    if b in ('hot', 'warm'):
        prep.append(['모자 · 자외선 차단제 · 물병', '%s 평년 낮 %d° ⏳' % (name, round(hi))])
    elif b in ('cool', 'cold'):
        prep.append(['장갑 · 목도리 · 얇은 내복', '%s 평년 밤 %d° ⏳' % (name, round(lo))])
    cfg['leave_checklist'] = chk
    seen_prep = set()
    cfg['prep_rows'] = [r for r in prep if not (r[0] in seen_prep or seen_prep.add(r[0]))]
    meta = dict(world.meta)
    meta.update({'id': WORLD, 'city': name, 'month': start.strftime('%Y-%m'), 'generic': True})
    geo = {'id': WORLD, 'sunset_bearing': bearing if bearing is not None else 270}
    if bearing is None:
        warn('city: 이 위도·날짜엔 해가 지지 않거나 뜨지 않음 — 해 시각 칸은 ⏳')
    pd = PackData(world.dir, WORLD, meta, places, [], world.cat, cfg, geo)
    return pd


# ---------------------------------------------------------------- 코디 · 음식 고르기
def _lights(sun, t):
    from .text import tmin
    ss, cd, gs = (tmin((sun.get(k) or '')[:5]) for k in ('sunset', 'civil_dusk', 'golden_start'))
    out = []
    if t is None or ss is None:
        return ['day']
    if ss - 10 <= t <= (cd or ss) + 15:
        out.append('blue_hour')
    if ss - 90 <= t <= ss + 10:
        out.append('sunset')
    if gs is not None and t < gs:
        out.append('day')
    if t > (cd or ss) + 15:
        out.append('night')
    return out or ['day']


def temp_at(pd, t, sunrise=None):
    """그 시각의 평년 기온 어림(°C) — 해 뜰 무렵 최저 · 15시 최고 사이를 코사인으로 잇는다. 평년 낮·밤 기온이 없으면 None."""
    tp = pd.cfg.get('temp') or {}
    hi, lo = tp.get('hi'), tp.get('lo')
    if hi is None or lo is None:
        return None
    if t is None:
        return hi
    t0 = sunrise if sunrise is not None else 6 * 60
    t1 = 15 * 60
    t = t % 1440
    if t0 <= t <= t1:
        x = (t - t0) / float(t1 - t0)
    else:
        x = 1 - ((t - t1) % 1440) / float(1440 - (t1 - t0))
    return lo + (hi - lo) * (1 - math.cos(math.pi * x)) / 2.0


def look_band(pd, t, sunrise=None):
    return band(temp_at(pd, t, sunrise))


LIGHT_KO = {'morning': '아침', 'day': '낮', 'sunset': '해 질 녘', 'blue_hour': '해 진 뒤', 'night': '밤'}
LIGHT_NOTE = {'morning': '아침의 맑은 빛 — 밝은 색이 산뜻하게 보입니다.',
              'day': '한낮의 고른 빛 — 옷 색이 그대로 보입니다.',
              'sunset': '해 지기 전 금빛 — 따뜻한 색이 살아납니다.',
              'blue_hour': '해 진 뒤 푸른 빛 — 밝은 색 한 점이 돋보입니다.',
              'night': '밤 조명 아래 — 밝은 색이나 광택 있는 천이 눈에 띕니다.',
              'indoor': '실내 조명 — 겉옷을 벗었을 때의 옷이 보입니다.'}


def scene_light(sun, t, indoor=False):
    """장면 시각의 실제 빛 → (낱말, 한 줄). 그림(인물만)에는 빛이 없으니 글은 그날 해 시각으로 쓴다."""
    from .text import tmin
    lt = _lights(sun, t)[0]
    sr = tmin((sun.get('sunrise') or '')[:5])
    if lt == 'day' and t is not None and t < 10 * 60 + 30 and (sr is None or t >= sr):
        lt = 'morning'
    return LIGHT_KO[lt], LIGHT_NOTE['indoor' if indoor else lt]


def _outfit(k):
    return k[:-1] if k.endswith('s') else k


WINDY_LOOK = r'망토|케이프|숄로|블랭킷 숄|끝은 바람에|바람에 열어|소매를 비워|어깨에 걸|[을를] 어깨에|바이어스|시폰|플레어|챙 넓은'
WINDY_NOTE = '바람 센 날 — 걸치거나 날리는 옷은 여미고 바람막이를 위에'
# 여행 중 반영 · 추위 · 더위 — 그날 코디가 띠(「한 겹 더 · 장갑 · 핫팩」 · 「모자 · 물 · 그늘」)와 반대로 입히지 않게
HOT_BAD = r'울|니트|캐시미어|코트|파카|패딩|숄|블랭킷|머플러|비니|장갑|터틀넥|레깅스|부츠|플리스|타이츠|케이프|망토'
COLD_BAD = (r'손에 든 비니|비니는 손에|장갑은 가방|비니는 가방|끝은 바람에|바람에 열어|\(열어\)|소매를 비워|소매 비워|반팔|민소매|'
            r'샌들|슬라이드|리넨|뮬|벗어|벗음|레이어 없음|[을를] 어깨에|어깨에 걸|어깨에 묶')
WX_BAD = {'더위': HOT_BAD, '추위': COLD_BAD}
WX_NOTE = {'더위': '더운 날 — 두꺼운 겉옷 · 니트 · 패딩은 벗고 얇게 · 모자와 물',
           '추위': '추운 날 — 바깥에서는 겉옷을 여미고 비니 · 장갑까지 · 한 겹 더'}
WX_BAND = {'더위': 'warm', '추위': 'cold'}
RAIN_SHOES = r'샌들|슬라이드|뮬|스웨이드|미들힐'      # 비 · 눈 날 신발로 맞지 않는 말


def look_text(lk):
    return json.dumps([lk.get('woman'), lk.get('man'), lk.get('man_line')], ensure_ascii=False)


def wx_strip(mom):
    """카드 한 줄에서 추위 · 더위 차림 말을 걷는다 — 같은 날 날씨가 바뀌면 앞 신호의 말이 남지 않게."""
    s = str(mom or '')
    for v in WX_NOTE.values():
        s = s.replace(v + ' · ', '').replace(' · ' + v, '').replace(v, '')
    return s.strip(' ·')


def wx_note(lk, wx, mom):
    """추위 · 더위 반영 날 — 그림에 반대 옷 말이 남으면 카드에 한 줄(이미 있으면 그대로)."""
    if wx in WX_BAD and re.search(WX_BAD[wx], look_text(lk)) and WX_NOTE[wx] not in (mom or ''):
        return cut(' · '.join(x for x in (WX_NOTE[wx], mom or '') if x), 70)
    return mom or ''


def pick_look(pd, couple, kinds, lights, bnd, used, dark=False, windy=False, wx=None):
    """→ 코디 키 · 고른 까닭. 기온대 > 안 쓴 카드 > 동행(부부면 두 사람 그림 먼저) > 빛 > 장면 낱말.
    기온대가 두 칸 넘게 벗어난 그림 · 부부가 아닌데 두 사람인 그림은 쓰지 않는다. 부부인데 맞는 두 사람 그림이 없으면 한 사람 그림."""
    best = None
    worn = {_outfit(u) for u in used}          # 같은 옷의 한 사람 · 두 사람 그림은 한 벌로 센다
    for k in pd.usable_looks:
        lk = pd.looks[k]
        two = bool(lk.get('couple'))
        if two and not couple:
            continue
        ts = [x for x in (lk.get('temps') or []) if x in BANDS]
        off = 0 if (bnd is None or bnd in ts) else min([abs(BANDS.index(x) - BANDS.index(bnd)) for x in ts] or [9])
        if off > 1:
            continue
        lt = lk.get('light')
        li = lights.index(lt) if lt in lights else len(lights) + 1
        ov = len(set(kinds) & set(lk.get('kinds') or []))
        sc = off * 12 + (10 if _outfit(k) in worn else 0) + (0 if two == bool(couple) else 4) + li * 2 + (3 if ov == 0 else -0.5 * ov)
        if dark and lights and lights[0] in ('night', 'blue_hour') and \
                '선글라스' in json.dumps([lk.get('woman'), lk.get('man')], ensure_ascii=False):
            sc += 20                             # 해 진 뒤 장면에 선글라스를 든 그림은 맨 뒤로(여행 중 반영으로 다시 고를 때만)
        if windy and re.search(WINDY_LOOK, json.dumps([lk.get('woman'), lk.get('man'), lk.get('man_line')], ensure_ascii=False)):
            sc += 20                             # 바람 센 날 다시 고를 때 — 걸치거나 날리는 옷은 맨 뒤로
        if wx in WX_BAD and re.search(WX_BAD[wx], look_text(lk)):
            sc += 20                             # 추위 · 더위 반영 — 띠와 반대로 입히는 그림은 맨 뒤로

        if best is None or (sc, k) < best[0]:
            best = ((sc, k), off, two)
    if best is None:
        return None, ['맞는 코디 없음']
    (_, k), off, two = best
    why = []
    if off:
        why.append('기온대 이웃')
    if couple and not two:
        why.append('한 사람 그림')
    if _outfit(k) in worn:
        why.append('다시 씀')
    return k, why


def auto_look(cx, i, d, used, given=None):
    """기본판: 그날 해 질 무렵 닿는 바깥 장소(없으면 해 · 자연 · 명소 순)에 그 시각 기온대 · 동행 · 빛에 맞는 인물만 코디."""
    from ..caps import sun as capsun
    from .text import tmin
    pd = cx.pd
    rank = {'sun': 0, 'nature': 1, 'landmark': 2, 'food': 3}
    r0 = capsun.compute(pd.cfg['center'][0], pd.cfg['center'][1], cx.dates[i].isoformat(), pd.cfg.get('tz', 'UTC'))
    ss0, cd0, sr0 = (tmin((r0.get(k) or '')[:5]) for k in ('sunset', 'civil_dusk', 'sunrise'))
    if given and given.get('p') in pd.places:
        stops = [{'p': given['p'], 't': (given.get('t') or '').split('–')[0] or None}]
        if not stops[0]['t']:
            st = [s for s in d['stops'] if s.get('p') == given['p']] + [m for m in d['meals'] if m.get('p') == given['p']]
            stops[0]['t'] = st[0]['t'] if st else '12:00'
    else:
        def key(js):
            j, s_ = js
            p_ = pd.places[s_['p']]
            t_ = tmin(s_['t'])
            dusk = (ss0 is not None and t_ is not None and ss0 - 120 <= t_ <= (cd0 or ss0) + 45
                    and not p_.get('indoor') and p_['cat'] != 'food')
            return (0 if dusk else 1, rank[p_['cat']], j)
        stops = [s_ for _, s_ in sorted(((j, s_) for j, s_ in enumerate(d['stops'])
                                         if s_.get('p') and (pd.places.get(s_['p']) or {}).get('cat') in rank), key=key)]
    couple = cx.brief['trip']['couple']
    edge = i == 0 or i == len(cx.brief['days']) - 1
    hub = edge and any((pd.places.get(s_.get('p')) or {}).get('cat') == 'hub' for s_ in d['stops'])
    for s in stops:
        p = pd.places[s['p']]
        ll = p.get('ll') or pd.cfg.get('center')
        r = capsun.compute(ll[0], ll[1], cx.dates[i].isoformat(), pd.cfg.get('tz', 'UTC'))
        t = tmin(s['t'])
        lights = _lights({k: (r.get(k) or '') for k in ('sunset', 'civil_dusk', 'golden_start')}, t)
        kinds = KINDS.get(p.get('kind'), KINDS['landmark'])[3] + (['indoor'] if p.get('indoor') else []) + (['travel'] if hub else [])
        b = look_band(pd, t, sr0)
        wx = (given or {}).get('wx')
        if wx in WX_BAND:
            b = WX_BAND[wx]                      # 손님이 「덥다 · 춥다」고 한 날 — 평년 기온 대신 그 말에 맞는 기온대로
        dark = bool((given or {}).get('night'))
        k, why = pick_look(pd, couple, kinds, lights, b, used, dark, bool((given or {}).get('wind')), wx)
        if not k:
            continue
        cx.warn('%d일: 코디 %s — %s · %s 빛%s%s' % (i + 1, k, cut(p['name'], 12), '/'.join(lights[:2]),
                                                 (' · ' + BAND_KO[b]) if b else '', (' (%s)' % ' · '.join(why)) if why else ''))
        out = {'card': k, 'p': s['p'], 't': (given or {}).get('t') or s['t'], 'title': (given or {}).get('title') or '',
               'level': (given or {}).get('level') or '', 'scene': (given or {}).get('scene') or '',
               'mom': (given or {}).get('mom') or '', 'auto': 'card' if (given and given.get('p') in pd.places) else 'all'}
        if (given or {}).get('each'):
            out['each'] = given['each']
        if dark:
            out['night'] = True          # 여행 중 반영이 다시 고른 코디 — 다음 판도 같은 그림을 고르게 칸을 남긴다
        if (given or {}).get('wind'):
            out['wind'] = True
            ent = pd.looks.get(k) or {}
            if re.search(WINDY_LOOK, json.dumps([ent.get('woman'), ent.get('man'), ent.get('man_line')], ensure_ascii=False))                     and WINDY_NOTE not in out['mom']:      # 바람에 맞는 그림이 없어 걸치는 옷이 남으면 카드에 한 줄
                out['mom'] = cut(' · '.join(x for x in (WINDY_NOTE, out['mom']) if x), 70)
        if wx in WX_BAD:
            out['wx'] = wx
            out['mom'] = wx_note(pd.looks.get(k) or {}, wx, wx_strip(out['mom']))
        return out
    return None


def assign_foods(cx):
    """기본판: 끼니마다 요리 이름 · 식사 성격으로 비슷한 요리 그림을 고르고, 앞 끼니와 결이 같은지 본다.
    글로 보이는 결은 브리프가 준 것(장소 meal · 끼니 meal)만 — 요리 이름에서 짐작한 낱말은 그림 고르기에만 쓴다."""
    from .text import tmin
    pd = cx.pd
    tags = set(cx.brief['trip']['tags'])
    block = [f for t, f in (('no_oily', 'oily_or_rich'), ('no_sweet', 'sweet'), ('no_alcohol', 'alcohol')) if t in tags]
    used, prev, prev_words = set(), None, ''
    for i, d in enumerate(cx.brief['days']):
        for ml in d['meals']:
            p = pd.places.get(ml['p']) if ml.get('p') else None
            ch = dict((p or {}).get('meal') or {})
            ch.update(ml.get('char') or {})
            name = ml.get('dish_name') or ' '.join(ml.get('must') or [])
            pick = dict(ch)
            for t_ in dish_tags(name):
                if t_ in ('noodle', 'rice', 'bread', 'meat', 'fish', 'seafood', 'soup') and 'base' not in pick:
                    pick['base'] = t_
                if t_ in ('grill', 'fried', 'steamed', 'braised', 'raw') and 'cook' not in pick:
                    pick['cook'] = t_
            if ml.get('dish') in pd.foods:
                k = ml['dish']
            else:
                k, _ = pick_food(pd.foods, name, pick, tmin(ml['t']), used, block)
                ml['dish_auto'] = True
            ml['dish'] = k
            if k:
                used.add(k)
            elif name:
                cx.warn('%d일 끼니 %s: 「%s」와 비슷한 요리 그림이 없어 글 카드로' % (i + 1, ml['t'], cut(name, 16)))
            sig = meal_sig(ch)
            ml['gyeol'] = meal_words(ch)
            ml['gyeol_same'] = bool(prev and ml['gyeol'] and any(sig) and sig == prev)
            ml['gyeol_prev'] = prev_words if (ml['gyeol'] and prev_words and not ml['gyeol_same']) else ''
            if ml['gyeol_same']:
                cx.warn('%d일 끼니 %s: 앞 끼니와 결(%s)이 같음 — 다른 결로 바꾸면 덜 물립니다' % (i + 1, ml['t'], ml['gyeol']))
            if any(sig):
                prev, prev_words = sig, ml['gyeol']


def match_complete(city, start, packs, loader):
    """브리프 city 와 출발 달이 맞는 완성 자료가 있으면 그 팩 id."""
    nm = city.get('name') if isinstance(city, dict) else city
    if not isinstance(nm, str) or not nm.strip() or start is None:
        return None
    want = {fold(nm)}
    if isinstance(city, dict):
        for k in ('en', 'local'):
            if isinstance(city.get(k), str) and city[k].strip():
                want.add(fold(city[k]))
    for pid in packs:
        if pid == WORLD:
            continue
        try:
            pd = loader(pid)
        except Exception:
            continue
        if pd.meta.get('generic'):
            continue
        names = {fold(x) for x in (pd.meta.get('city'), pd.cfg.get('city'), pd.cfg.get('city_en'), pd.cfg.get('city_zh')) if isinstance(x, str) and x}
        if want & names and str(pd.meta.get('month') or '') == start.strftime('%Y-%m'):
            return pid
    return None


def brief_view(world):
    """get_pack('world', view='brief') — 기본판 브리프 쓰기용(도시 · 장소는 모델이 주고, 그림은 서버가 고름)."""
    looks = []
    for k in world.usable_looks:
        lk = world.looks[k]
        looks.append([k, lk.get('light') or '', '/'.join(lk.get('temps') or []), '두 사람' if lk.get('couple') else '한 사람',
                      cut(lk.get('outfit_family') or '', 40)])
    foods = [[k, cut(f.get('label') or (f.get('dish') or {}).get('ko') or '', 20), ' '.join((f.get('tags') or [])[:6])]
             for k, f in sorted(world.foods.items())]
    return {'id': WORLD, 'kind': '기본판', 'city': '(브리프 city 칸)', 'month': '(아무 달)',
            'note': '완성 자료가 없는 도시·달은 이 기본판으로 짭니다. 장소 · 도시 사실은 브리프 city · places 칸에 주고, '
                    '코디 · 음식 그림은 서버가 고릅니다(look.card · meal.dish 는 비워도 됨). 그림은 여러 여행에 함께 쓰는 그림입니다.',
            'looks_cols': ['key', '빛', '기온대', '사람', '옷'], 'looks': looks,
            'foods_cols': ['key', '그림', '태그'], 'foods': foods,
            'kinds': sorted(KINDS), 'tags': ['knee', 'no_oily', 'no_sweet', 'no_spicy', 'no_alcohol', 'no_crowd', 'photo', 'kids'],
            'brief_help': BRIEF_HELP}


BRIEF_HELP = (
    '기본판 브리프 = 완성 자료 브리프 + city · places 두 칸(pack 은 비우거나 "world"). '
    'city{name(한국어), local?(현지 표기), en?(영문), lat, lng(대략), tz(IANA 예 Asia/Tokyo), currency?(JPY 또는 {code,sym}), '
    'fx_krw?(1단위 ≈ 원 · 어림), temp?{hi,lo}(그 달 평년 낮·밤 °C), climate?(한 줄), '
    'season?[{name, local?, text, at?[장소 key]}](그 달 제철 · 모르면 비움), emergency?, embassy?, entry?, plug?, tip?} · '
    'places[{key?(영문 소문자), name, local?, latin?(현지 글자를 못 그릴 때), lat, lng, kind(sun|view|nature|park|mountain|beach|sea|river|'
    'landmark|museum|temple|market|street|food|cafe|bar|stay|airport), indoor?, hours?, closed?(월요일), booking?(예약|walk-in), '
    'price?, note?, meal?{raw|cooked, temp(hot|cold), weight(light|heavy), cook(grill|fried|steamed|boiled|braised|baked|stew|raw), '
    'base(noodle|rice|bread|meat|fish|seafood|veg|soup|sweet|coffee)}}] · '
    'days[].stops · meals 의 장소는 places 의 key 나 name · meals[].dish = 실제 요리 이름(「기쓰네 우동」) · local?(요리 현지 표기). '
    'look 은 {p,t,title?} 만 줘도 됨(그림은 기온 · 빛 · 동행으로 서버가 고름). 해 시각 · 방위 · 날짜 · 요일 · 이동 분 · 지도는 서버가 계산. '
    '모르는 값은 비워 두면 ⏳ 로 찍힘 — 지어내지 않음. 기후 · 제철은 「평년 기준 · ⏳ 확인」으로 표시됨. '
    '현지 글자는 한글 · 라틴 · 한자 · 일본어 가나 · 베트남어만 그려짐 — 그 밖의 글자(태국어 · 아랍어 · 키릴 등)는 local 대신 latin 에 로마자 표기를 준다. '
    '같은 가게라도 끼니마다 결이 다르면 meals[].meal 칸으로 따로 준다(앞 끼니와 결이 같으면 경고). '
    '예: {"city":{"name":"오사카","local":"大阪","en":"Osaka","lat":34.69,"lng":135.50,"tz":"Asia/Tokyo","currency":"JPY","fx_krw":9.3,'
    '"temp":{"hi":19,"lo":10},"season":[{"name":"벚꽃 끝물","text":"4월 둘째 주엔 지는 꽃잎이 많습니다.","at":["castle"]}]},'
    '"places":[{"key":"stay","name":"나카노시마 숙소","lat":34.693,"lng":135.495,"kind":"stay"},'
    '{"key":"castle","name":"오사카성 공원","local":"大阪城公園","lat":34.6873,"lng":135.5262,"kind":"park"},'
    '{"key":"udon","name":"우동집","lat":34.6815,"lng":135.5034,"kind":"food","meal":{"temp":"hot","weight":"light","base":"noodle"}}],'
    '"trip":{"start":"2027-04-08","who":"30대 부부","stay":["stay"]},"rules":[…],"risks":[…],'
    '"days":[{"title":"성과 벚꽃","mood":"천천히","screen":["성 아래 벚꽃","09:00 꽃 상태","없음","가벼운 니트","비 오면 천수각 안"],"move":"mrt",'
    '"stops":[["09:30","castle","벚꽃길",150,60]],"meals":[{"t":"12:30","p":"udon","dish":"기쓰네 우동","local":"きつねうどん","why":"속 편한 국물"}],'
    '"look":{"p":"castle","t":"16:30"},"alt":[["비","천수각 안"]],"cost":[9000,14000]}]}')
