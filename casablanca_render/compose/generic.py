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
from .text import esc, cut, closed_ko, closed_none, closed_label, MANY_SHOPS_RX, OPEN_KINDS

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
        'MAD': 'MAD ', 'TRY': '₺', 'MXN': 'MX$', 'INR': '₹', 'CZK': 'Kč ', 'HUF': 'Ft ', 'SEK': 'kr ', 'NOK': 'kr ', 'DKK': 'kr '}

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


SIG_GROUP = {'boiled': 'stew', 'soup': 'stew', 'braised': 'stew', 'fish': 'seafood'}


def sig_diff(a, b):
    """두 끼니 결(meal_sig)이 몇 칸 다른가 — 비슷한 말(삶음 · 끓임 · 국물 · 조림 / 생선 · 해산물)은 같은 칸으로 · 한쪽만 빈 칸은 셈하지 않음."""
    g = lambda x: SIG_GROUP.get(x, x)
    return sum(1 for x, y in zip(a, b) if x and y and g(x) != g(y))


# 요리 이름 낱말 → 그림 태그(비슷한 요리 고르기)
DISH_WORDS = [
    # 한국어 음차 · 현지 표기(261212 독립 검증 v1: 칠리 크랩 · 치킨라이스 · 오리 구이 · 쪽(죽) · 미꽝 · 화이트 로즈가 걸리지 않아
    # 오리 구이 → 커피와 빵 · 쪽 → 생선 숯불구이 · 치킨라이스 → 구운 고기와 레드 와인)
    (r'오리|(?<![가-힣])덕(?![가-힣])|duck|canard|kachna|ente|鴨', ['duck', 'meat', 'roast', 'grill']),
    (r'(?<![가-힣])쪽(?![가-힣])|\bjok\b|cháo|粥|congee', ['porridge', 'rice', 'breakfast']),
    (r'(?<!bánh )\bmì\b|미꽝|mì quảng|까오러우|cao lầu|팟타이|pad ?thai|퍼(?=\s|$)|phở|bún|분보|쌀국수', ['noodle']),
    (r'사테|satay|\bsate\b|꼬치', ['grill', 'meat', 'small', 'bites']),
    (r'화이트 ?로즈|white ?rose|bánh bao|bánh vạc|반바오', ['dumpling', 'steamed']),
    (r'크랩|kepiting', ['seafood', 'crab']),
    (r'라이스|껌가|cơm|\bcom ga\b|나시|\bnasi\b', ['rice', 'bowl']),
    (r'껌가|cơm gà|(?<![a-zà-ỹ])gà\b', ['chicken', 'meat']),
    (r'똠얌|tom ?yum|tom ?kha', ['soup', 'hot', 'seafood']),
    (r'꿍 ?파우|kung ?pao|goong ?pao|새우 구이', ['seafood', 'grill']),
    (r'징기스칸|ジンギスカン|jingisukan|genghis', ['grill', 'meat']),
    (r'카이센동|海鮮丼|kaisendon|chirashi|지라시', ['rice', 'bowl', 'fish', 'raw']),
    (r'크로크|croque|토스트|toast', ['sandwich', 'bread']),
    (r'라멘|라면|ramen|tonkotsu|돈코츠', ['ramen', 'noodle', 'soup', 'rich']),
    (r'우동|udon|소바|soba|쌀국수|pho|퍼\b|분짜|국수|noodle|미엔|면\b|칼국수|laksa|락사', ['noodle', 'soup']),
    (r'파스타|pasta|스파게티|spaghetti|링귀니|리소토|risotto|라자냐', ['pasta', 'western']),
    (r'스테이크|steak|비프|소고기|beef|와규|wagyu', ['steak', 'meat', 'grill']),
    (r'치킨|닭|chicken|로스트|roast|poulet|코코뱅', ['chicken', 'roast', 'meat']),
    (r'바비큐|bbq|야키니쿠|yakiniku|숯불|그릴|grill|케밥|kebab|양고기|lamb', ['grill', 'meat']),
    (r'연어|salmon|대구(?![탕국찜전])|\bcod\b|생선|fish|도미|농어|광어|송어|trout|참치|tuna|고등어|도루묵|방어|가자미|갈치|조기|굴비', ['fish', 'grill']),
    (r'과메기|물회', ['fish', 'raw']),
    (r'구이', ['grill']),   # 「더덕구이」 · 「삼겹살 구이」는 생선이 아님(261212)
    (r'초밥|스시|sushi|사시미|sashimi|(?<![가-힣])회(?![가-힣]{2})|세비체|ceviche|포케|poke|카이센|해산물 덮밥', ['fish', 'raw', 'fine', 'bowl']),
    (r'생굴|석굴|벚굴|석화|재첩|(?<![가-힣])굴(?![가-힣])|oyster|홍합|mussel|moules|조개|clam|vongole|봉골레|가리비|scallop|전복|abalone', ['shellfish', 'seafood', 'steamed']),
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
    # 한식 국 · 탕 · 찌개(261212 독립 검증: 「대구탕」이 「대구」로 생선 구이와 화이트 와인 · 「재첩국」이 삶은 고기 한 접시)
    (r'탕(?![가-힣])|국밥|(?<=[가-힣])국(?![가-힣])|찌개|해장국|지리(?![가-힣])|국물', ['soup', 'hot']),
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


# 국내 판에 쓰지 않는 그림 — 양식 · 와인 · 코스 접시(261212 독립 검증: 과메기에 코스 요리와 와인 · 대구탕 · 도루묵에 생선 구이와 화이트 와인 ·
# 닭갈비에 구운 고기와 레드 와인 · 산채정식에 수프와 샐러드). 맞는 그림이 없으면 글 카드(그림 상한 안이라 손해 없음).
DOMESTIC_BAD = {'western', 'wine', 'fine', 'course', 'champagne', 'salad', 'cheese', 'pasta', 'taco'}
SOUPY = {'soup', 'stew', 'hotpot'}
SEA = {'fish', 'seafood', 'shellfish', 'crab'}
PROT = {'meat', 'chicken', 'beef', 'steak'}
COOKS = {'grill', 'roast', 'fried', 'boiled', 'steamed', 'braised', 'raw'}


# 낮 끼니(아침 · 점심) · 아이 동반 · 술 빼기 — 와인 · 코스 · 샴페인 그림은 고르지 않음(해외도 · 261212 독립 검증 v1 싱가포르 3대 호커센터 점심에 레드 와인)
WINE_ART = {'wine', 'course', 'champagne', 'beer'}
FORM_STRONG = {'noodle', 'ramen', 'porridge', 'dumpling', 'pasta', 'taco', 'sandwich', 'crab'}
DINNER_FROM = 17 * 60


def pick_food(foods, name, ch, t_min, used, tags_block=(), domestic=False, no_wine=False):
    """요리 이름 · 식사 성격 · 시각 → 비슷한 요리 그림 키(없으면 None) · 점수.
    국 · 탕(국물)에 국물 없는 그림 · 해산물에 고기만 그린 그림은 고르지 않음 · 국내 판은 양식 · 와인 · 코스 그림을 고르지 않음.
    한 판에서 이미 쓴 그림은 다시 고르지 않음(맞는 게 없으면 글 카드 · 261212 독립 검증 v1 사테 · 칠리 크랩이 같은 「조림 정찬」)."""
    want = dish_tags(name)
    core = set(want)
    for k in ('base', 'cook'):
        v = ch.get(k)
        tg_ = (BASE_TAGS if k == 'base' else COOK_TAGS).get(v, [])
        if k == 'cook' and v == 'baked' and (ch.get('base') in ('meat', 'fish', 'seafood') or core & (PROT | SEA | {'duck'})):
            tg_ = ['roast', 'grill']                 # 고기 · 생선을 오븐에 구움 = 구이(빵 · 페이스트리가 아님 · 오리 구이가 「커피와 빵」이던 것)
        core |= set(tg_)
    if t_min is not None and t_min < DINNER_FROM:
        no_wine = True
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
        if domestic and tg & DOMESTIC_BAD:
            continue
        if k in used:
            continue                                                 # 한 판 안에서 같은 그림 두 번은 안 씀
        if no_wine and tg & WINE_ART:
            continue
        if core & PROT and tg & SEA and not tg & PROT:
            continue                                                 # 닭 · 고기 요리에 생선 그림(껌가 → 생선 덮밥)
        if (not domestic and core & COOKS and tg & COOKS and not core & tg & COOKS and core & (PROT | SEA | {'duck'})
                and not tg & set(want) & FORM_STRONG):   # 게 그림처럼 모양이 맞으면 익힌 방식은 넘어감(칠리 크랩 → 게 찜)
            continue                                                 # 해외도: 구이(오리 · 사테 · 징기스칸)에 조림 정찬 · 튀김에 삶은 고기처럼 익힌 방식이 다른 그림
        if set(want) & FORM_STRONG and not tg & set(want) & FORM_STRONG:
            continue                                                 # 면 · 죽 · 만두 요리에 그 모양이 없는 그림(미꽝 → 삶은 고기)
        if set(want) & SOUPY and not tg & SOUPY:
            continue                                                 # 요리 이름이 국 · 탕인데 국물 없는 접시 그림
        if core & SEA and 'meat' in tg and not tg & SEA:
            continue                                                 # 조개 · 생선에 고기 그림
        hit = len(core & tg)
        if not hit:
            continue
        sc = hit * 3 + len(set(want[:2]) & tg) * 2 + len(soft & tg) - (3 if k in used else 0)
        if domestic and tg & (SEA | PROT) and not core & tg & (SEA | PROT):
            continue                                                 # 국내: 산채정식 · 마 정식에 고기 · 조개 그림처럼 주재료가 다른 그림은 글 카드로
        if domestic and core & COOKS and tg & COOKS and not core & tg & COOKS:
            continue                                                 # 국내: 철판 닭갈비에 삶은 고기처럼 익힌 방식이 다른 그림
        if domestic and (FORM & tg) - core:
            continue                                                 # 국내: 대구탕에 면 그림 · 국밥에 전골 냄비처럼 모양이 다른 그림은 글 카드로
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
            if not isinstance(a, str):   # 261211 2차 독립 검증: 객체 · 목록이면 TypeError 로 판이 안 나옴
                continue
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
        raw_kind = {'마을': 'village'}.get(kind, kind)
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
        if local and re.sub(r'[\W_]+', '', local).lower() == re.sub(r'[\W_]+', '', nm).lower():
            local = ''   # 현지 표기가 한글 이름과 같으면 한 번만(261211 영상 시험 제주 「오설록 티뮤지엄 오설록 티뮤지엄」)
        p = {'key': k, 'name': nm, 'zh': local, 'kind': kind, 'cat': cat, 'll': _ll(rp), 'indoor': bool(rp.get('indoor')),
             'meal': meal_char(rp.get('meal')), 'season': [], 'area': _s(rp.get('area'), 20)}
        if raw_kind != kind:   # 모르는 종류(village 등)를 landmark 로 바꿨으면 원래 말을 남긴다 — 국내 예약 · 입장 문구 판단용(day.open_place)
            p['kind_in'] = raw_kind
        if p['ll'] is None:
            warn('%s: 좌표(lat · lng)가 없음 — 지도에서 빼고 이동 분은 ⏳' % path)
        hours = _s(rp.get('hours'), 40)
        if hours:
            p['hours'] = hours + ' ⏳'
        # 「일」 → 「일요일」(「휴무 일」 조각 방지) · 60자까지 읽음 — 20자에서 자르면 「월요일 · 화요일 · 수요일…」로 목 · 금 휴무를 놓침(261212 독립 검증 v1)
        closed = closed_ko(_s(rp.get('closed'), 60))
        if closed and closed_none(closed):
            closed = '없음'
        elif closed:
            closed = closed_label(closed)
        if closed == '없음':
            p['closed'] = '없음'   # 「휴무 없음」은 ⏳ 없이 — 모든 곳에 ⏳ 를 달면 확인하지 않은 판처럼 보임(지시문 0-3 · 261212 독립 검증 v2)
        elif closed and ('⏳' in closed or '확인' in closed) and not re.search(r'[월화수목금토일]요일', closed) and (
                MANY_SHOPS_RX.search(str(p.get('name') or '')) or kind in OPEN_KINDS):
            pass   # 식당가 · 시장 골목 · 늘 열린 바깥에 「⏳ 휴무일 확인」은 뜻이 없음 — 비워 둠
        elif closed and ('⏳' in closed or '확인' in closed):   # 「⏳ 휴무일 확인」(지시문: 모르면 이렇게) → 「휴무 ⏳ 확인」
            core = re.sub(r'\s+', ' ', re.sub(r'⏳|확인|휴무일?|휴관일?', ' ', closed)).strip(' ·')
            # 요일이 든 ⏳(「⏳ 금요일 오전 확인」)은 요일 · 때를 살림(261212 독립 검증: 「휴무 ⏳ 확인」만 남아 그 금요일에 신호 없음)
            p['closed'] = (core + ' ⏳ 확인') if re.search(r'[월화수목금토일]요일', core) else '⏳ 확인'
        elif closed:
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
        m = NOTE_CLOSED.search(note)
        if m:   # 장소 메모의 「휴무 월」 조각 → 휴무 칸으로 옮김(261211 독립 검증: 판에 「휴무 월」이 그대로 · 메모에 두면 다른 요일엔 문장째 빠짐)
            note = (note[:m.start()] + note[m.end():]).strip(' ·')
            if not p.get('closed'):
                p['closed'] = closed_ko(m.group(1)) + ' ⏳'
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
                if p.get('kind') == 'airport' or re.search(r'공항|airport', p.get('name') or '', re.I):
                    p['far_ll'] = p['ll']   # 출발 공항(김포 → 제주) — 지도에선 빼되 비행 거리 셈에는 씀(261212 독립 검증 v1)
                else:
                    warn('places %s: 도시 가운데서 %dkm — 좌표를 의심해 지도에서 뺌' % (k, _km(center, p['ll'])))
                p['ll'] = None
    if errs:
        raise GenericError('; '.join(errs[:4]))
    tz = str(c.get('tz') or '').strip()
    tz = {'KST': 'Asia/Seoul', 'JST': 'Asia/Tokyo'}.get(tz.upper(), tz)   # 흔한 약칭(261211 4차 독립 검증)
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
    raw_cur = str(c.get('currency') if isinstance(c.get('currency'), str) else (cur.get('code') or cur.get('sym') or ''))
    if ccode == 'WON':
        ccode = 'KRW'
    tz0 = str(c.get('tz') or '').strip()
    other_tz = '/' in tz0 and tz0 != 'Asia/Seoul'   # 손님 brief 가 준 올바른 시간대가 서울이 아니면(후쿠오카 · 오사카) 해외 — 없거나 「KST」면 좌표로
    in_korea = bool(center) and 33.0 <= center[0] <= 38.7 and 124.5 <= center[1] <= 131.0 and not other_tz
    foreign_name = bool(re.search(r'엔|위안|달러|바트|유로|파운드|페소|루피|링깃|루블|프랑|¥|\$|€|£', raw_cur))   # 「엔(100엔≈930원)」의 「원」은 환산
    domestic = ccode == 'KRW' or (not ccode and not other_tz and not foreign_name and bool(re.search(r'원|₩|\bwon\b', raw_cur, re.I))) \
        or (not ccode and not foreign_name and (tz == 'Asia/Seoul' or in_korea))
    if domestic:   # 261210 독립 검증: 통화를 빼거나 「원」으로 준 제주 brief 도 국내로 · 금액은 「6만~9만원」
        ccode, sym = 'KRW', '원'
        if tz != 'Asia/Seoul':   # 「UTC+9」 등을 경도로 어림하면 한 시간 어긋남
            tz = 'Asia/Seoul'
    elif foreign_name and not ccode:   # 「엔(100엔≈930원)」 · 「바트」 — 금액 단위가 비지 않게
        mx = tz0.startswith('America/')
        for nm, cd in (('루피아', 'IDR'), ('인도 루피', 'INR'), ('루피', 'INR' if tz0 == 'Asia/Kolkata' else ''), ('필리핀 페소', 'PHP'),
                       ('멕시코 페소', 'MXN'), ('페소', 'PHP' if tz0 == 'Asia/Manila' else ('MXN' if tz0 == 'America/Mexico_City' or tz0 == 'America/Cancun' else '')),
                       ('엔', 'JPY'), ('위안', 'CNY'), ('바트', 'THB'), ('유로', 'EUR'), ('파운드', 'GBP'), ('링깃', 'MYR'), ('¥', 'JPY'), ('€', 'EUR'), ('£', 'GBP')):
            if nm in raw_cur:
                ccode = cd
                break   # 나라를 못 정한 「루피 · 페소」는 코드 없이(손님 표기)
        nm0 = re.sub(r'\(.*', '', raw_cur).strip().split()
        sym = SYMS.get(ccode) or ((ccode + ' ') if ccode else ((nm0[-1][:6] + ' ') if nm0 else ''))   # 코드를 못 정하면 통화 이름 마지막 낱말(「인도 루피」→「루피」)
        if sym and not can_draw(sym.strip(), cmap):
            sym = (ccode + ' ') if ccode else ''
    if domestic:      # 국내 여행(261210 대표 「국내 여행도 되지?」): 환율 · 환산표 · 「≈ 원」 겹침을 내지 않는다
        fx = {}
        if hi is not None and lo is not None:   # 261211: 「서울 ○○ 옷차림」 비교 대신 그 지역 평년 기온으로만(기온 숫자는 앞 칸에 이미 있음)
            cl['climate_note'] = '%s 옷차림이면 됩니다%s' % (BAND_KO[band(hi)], ' · 밤엔 영하' if lo < 0 else '')
        if city_local and re.search(r'[\u3400-\u9fff\uf900-\ufaff]', city_local):   # 261211: 한자 이름(濟州)은 국내 손님 표지에 쓰지 않음
            city_local = ''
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
    if domestic:
        cur_line = '원화 · 카드 결제가 기본이고, 시장 · 작은 가게용 현금만 조금 챙깁니다.'
        fx_line = '국내 여행이라 환전은 필요 없습니다.'
    boxes = [b.replace('{cur_line}', esc(cur_line)).replace('{fx_line}', esc(fx_line)) for b in world.cfg.get('money_boxes', [])]
    if fx:
        boxes.append('<b>%d · 환산표</b> (어림 · ⏳)<br/>{fx_table}' % (len(boxes) + 1))
    tip = _s(c.get('tip'), 80)
    if tip:
        boxes.append('<b>%d · 팁</b><br/>%s ⏳' % (len(boxes) + 1, esc(tip)))
    if domestic:   # 국내: 환율 · 원화 결제(DCC) 거절 · 해외 결제 수수료 칸 · 팁 칸은 뜻이 없다(261211 city.tip 이 「2 · 팁」에 찍힘)
        boxes = ['<b>1 · 결제</b><br/>%s<br/>%s' % (esc(cur_line), esc(fx_line))]
    cfg['money_boxes'] = boxes
    cfg['domestic'] = domestic
    con = [list(r) for r in world.cfg.get('contacts', [])]
    em = _s(c.get('emergency'), 40)
    con.insert(0, ['현지 긴급 번호', esc(em + ' ⏳') if em else '⏳', '출발 전 외교부 해외안전여행에서 확인'])
    emb = _s(c.get('embassy'), 60)
    con.insert(1, ['대한민국 공관', esc(emb + ' ⏳') if emb else '⏳', '출발 전 외교부 해외안전여행에서 확인'])
    if domestic:   # 국내: 현지 긴급 번호 · 공관 · 영사콜센터 대신 국내 번호(관광통역안내 1330 은 내국인 판에 뜻이 없어 뺌 · 261211)
        con = [['긴급 신고', '112(경찰) · 119(화재 · 구급)', '국내 어디서나']]
    cfg['contacts'] = con
    entry = _s(c.get('entry'), 90)
    cfg['entry_rows'] = [['⏳', '<b>입국</b> — %s' % esc(entry), '출발 전', '그 나라 공식 안내로 확인 ⏳']] if entry else \
        [['⏳', '<b>입국 서류</b> — 비자 · 전자 여행 허가가 필요한지', '출발 전', '외교부 해외안전여행 · 그 나라 공식 안내로 확인 ⏳']]
    plug = _s(c.get('plug'), 30)
    chk = list(world.cfg.get('leave_checklist', []))
    if domestic:   # 국내: 입국 · 여권 · 어댑터 없음 — 신분증만(국내선 탑승 · 숙소 체크인)
        cfg['entry_rows'] = []
        plug = ''
        chk = ['신분증(숙소 체크인)' if '여권' in x else x for x in chk]   # 비행기로 오가면 sheets.notes 가 「비행기 탑승」을 붙인다
        # 호텔식 체크인 점검의 보증금 · 카드 홀드 · 부대비용 줄은 한옥 · 펜션에 맞지 않는다(261211)
        cfg['checkin_check'] = re.sub(r'<li>[^<]*(?:보증금|카드 홀드|부대비용)[^<]*</li>', '', cfg.get('checkin_check') or '')
        # 비 판정 기상 특보는 계절에 맞는 것만(12월에 「폭염」 · 8월에 「한파」를 쓰지 않음 · 261211)
        mo = start.month
        wx = '강풍 · 폭염 예보 가운데 하나면' if 6 <= mo <= 9 else ('강풍 · 한파 예보 가운데 하나면' if mo >= 11 or mo <= 3 else '강풍 예보가 있으면')
        for k in ('rain_rule', 'rain_rule_lead'):
            if isinstance(cfg.get(k), str):
                cfg[k] = cfg[k].replace('강풍 · 폭염 · 한파 예보 가운데 하나면', wx)
    prep = [list(r) for r in world.cfg.get('prep_rows', [])]
    if plug:
        chk.append('%s 어댑터 ⏳' % plug)
        prep.insert(0, ['%s 어댑터 ⏳' % plug, '콘센트 모양 — 출발 전 확인'])
    b = band(hi)
    if b in ('hot', 'warm'):
        prep.append(['모자 · 자외선 차단제 · 물병', '%s 평년 낮 %d° ⏳' % (name, round(hi))])
    elif b in ('cool', 'cold'):
        prep.append(['장갑 · 목도리 · 얇은 내복', '%s 평년 밤 %d° ⏳' % (name, round(lo))])
    if domestic:   # 국내: 번역 앱 · 술 면세 출처 줄도 뺀다(261210 독립 검증)
        prep = [[r[0], r[1].replace('지도 · 번역 앱', '지도 앱')] if len(r) > 1 else r for r in prep]
        cr = dict(cfg.get('credits') or {})
        cr['sources_general'] = [r for r in cr.get('sources_general') or [] if '면세' not in str(r[0])]
        cfg['credits'] = cr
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
DAWN_BEFORE = 40     # 일출 몇 분 전부터 새벽 빛(그 앞은 어둠)
DAWN_AFTER = 30      # 일출 뒤 몇 분까지 해 뜰 녘 낮은 빛


def _lights(sun, t):
    """그 시각의 빛 → 코디 카드 빛 낱말 목록(맞는 순). 해 뜨기 전 · 직후는 낮이 아님(261211 독립 검증: 제주 일출 07:32 전 07:00 이 「낮」)."""
    from .text import tmin
    ss, cd, gs = (tmin((sun.get(k) or '')[:5]) for k in ('sunset', 'civil_dusk', 'golden_start'))
    sr = tmin((sun.get('sunrise') or '')[:5])
    out = []
    if t is None or ss is None:
        return ['day']
    if sr is not None and t < sr + DAWN_AFTER:
        if t < sr - DAWN_BEFORE:
            return ['night', 'blue_hour']
        return ['blue_hour', 'day'] if t < sr else ['sunset', 'day']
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


LIGHT_KO = {'morning': '아침', 'day': '낮', 'sunset': '해 질 녘', 'blue_hour': '해 진 뒤', 'night': '밤',
            'predawn': '새벽', 'dawn': '새벽', 'sunrise': '해 뜰 녘'}
LIGHT_NOTE = {'morning': '아침의 맑은 빛 — 밝은 색이 산뜻하게 보입니다.',
              'predawn': '해 뜨기 전 어둠 — 밝은 색 한 점이나 반사되는 천이 눈에 띕니다.',
              'dawn': '해 뜨기 전 푸른 빛 — 밝은 색 한 점이 돋보입니다.',
              'sunrise': '해 뜰 무렵 낮은 금빛 — 따뜻한 색이 살아납니다.',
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
    if sr is not None and t is not None and t < sr + DAWN_AFTER:   # 일출 장면 — 낮 · 한낮으로 적지 않음
        lt = 'predawn' if t < sr - DAWN_BEFORE else 'dawn' if t < sr else 'sunrise'
    elif lt == 'day' and t is not None and t < 10 * 60 + 30 and (sr is None or t >= sr):
        lt = 'morning'
    return LIGHT_KO[lt], LIGHT_NOTE['indoor' if indoor else lt]


def _outfit(k):
    """같은 옷의 한 사람(…s) · 두 사람(…p) 그림을 한 벌로 — look_w22s → look_w22 · look_s12p → look_s12."""
    return re.sub(r'(?<=\d)[sp]$', '', k)


def _garb(lk):
    """그림의 옷 목록(색 · 천 · 모양 그대로) — 「롱 코트를 소매를 비워 망토처럼」은 「롱 코트」로."""
    return [re.split(r'[를을]\s|\(|—', str(x))[0].strip() for x in ((lk.get('woman') or {}).get('items') or [])]


def same_outfit(pd, a, b):
    """키가 달라도 같은 옷(겉옷 · 원피스 · 하의가 둘 넘게 겹침)인가 — look_w07 · look_w09 가 같은 「네이비 롱 코트 + 앰버 새틴 원피스」
    (261212 독립 검증 v2 프라하 · 빈 4 · 5일)."""
    if _outfit(a) == _outfit(b):
        return True
    ga, gb = _garb(pd.looks.get(a) or {}), _garb(pd.looks.get(b) or {})
    hit = sum(1 for x in ga if x and any(y and (x.startswith(y) or y.startswith(x)) for y in gb))
    return hit >= 2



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
# 영하(평년 어림 0° 아래) — 「추운 날」 기온대는 9° 아래 전부라 4°에 맞춘 새틴 스커트 · 실크 스카프 그림이 -11°에도 뽑히던 것
# (261211 독립 검증 3차 평창 대관령 양떼목장). 그런 그림은 뒤로 · 남으면 띠에 「그림보다 훨씬 두껍게」.
FRIGID = 0
FRIGID_BAD = r'새틴|실크|시폰|플리츠|스커트|원피스|드레스|리넨|크롭|' + COLD_BAD
FRIGID_LINE = '영하 — 그림보다 훨씬 두껍게 · 긴 패딩 · 방한화 · 장갑'


def frigid(tc):
    return tc is not None and tc < FRIGID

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


NOTE_CLOSED = re.compile(r'(?:^|\s*·\s*)(?:정기\s*)?휴무(?:\s*[:：]\s*|\s+)((?:[월화수목금토일](?:요일)?)(?:\s*[·,/]\s*[월화수목금토일](?:요일)?)*)(?![가-힣\w])')
TRAIL_KINDS = {'hike', 'snow'}                 # 산길 · 눈길 차림 그림(등산 파카 · 트레일 운동화)
TRAIL_PLACES = {'mountain', 'hike', 'nature', 'forest', 'snow', 'waterfall', 'walk_trail', 'beach', 'sea', 'lake'}
# 산 · 자연 · 바닷가가 아닌 곳(도심 공원 · 전망 광장)에는 산길 · 눈길 그림을 쓰지 않음 — 파리 트로카데로 · 삿포로 오도리 공원에
# 연어색 등산 파카 · 트레일 운동화(261212 독립 검증 v2 · park · garden 을 TRAIL_PLACES 에서 뺌)
# 일행 톤이 어두운 색(네이비 · 차콜 · 블랙 …)인데 겉옷 · 신발이 밝은 따뜻한 색(연어 · 코랄 …)인 그림은 고르지 않음
TONE_DARK = r'네이비|차콜|블랙|검정|검은|그레이|회색|버건디|와인|초콜릿|브라운'
TONE_BRIGHT = r'연어|코랄|주황|라즈베리|형광|네온|오렌지'
# 춥거나(평년 어림 5° 아래) 바람 센 곳 · 해 진 뒤 10° 아래 · 일행 글에 패딩 — 새틴 · 스커트 · 원피스 그림은 고르지 않음
# (261212 독립 검증 v2: 통영 4° 「통영 사람들은 낮에도 패딩」인데 새틴 플리츠 스커트 · 제주 3° 새틴 원피스)
NIPPY_T, NIPPY_EXPOSED = 5, 10
NIPPY_BAD = r'새틴|시폰|플리츠|스커트|원피스|드레스|슬립'
PADDED_RX = r'패딩|롱패딩|다운\s?(?:재킷|점퍼|코트)|방한'
FORMAL_BAD = r'트레일|스니커즈|운동화|점프슈트|(?<![가-힣])티(?![가-힣])|티셔츠|후드|파카|바람막이|등산'
BOOT_RX = r'부츠|방한화|방수화'
WARM_OUTER = r'코트|파카|패딩'
SNEAKER_RX = r'운동화|스니커즈'

TONE_WORDS = ('네이비', '크림', '베이지', '카멜', '차콜', '브라운', '갈색', '블랙', '검정', '검은', '흰', '화이트', '회색', '그레이', '아이보리',
              '버건디', '와인', '올리브', '카키', '하늘', '청록', '머스터드', '코랄', '연어', '주황', '빨강', '레드', '데님', '초콜릿',
              '모래', '그린', '녹색', '숲색', '파랑', '블루', '핑크', '분홍', '노랑', '옐로', '보라', '퍼플', '라벤더', '민트', '오트밀', '탄')


def tone_hits(lk, tone):
    """일행 한 세트 글(each)의 색 낱말 중 그림(팔레트 · 옷 목록)에도 있는 것의 수."""
    if not tone:
        return 0
    w = lk.get('woman') or {}
    txt = ' '.join([' '.join(str(p.get('name') or '') for p in (w.get('palette') or [])), ' '.join(w.get('items') or []), str(w.get('shoes') or '')])
    return sum(1 for c in TONE_WORDS if c in tone and c in txt)


# 기온대가 한 칸 벗어난 그림의 벌 — 이미 쓴 같은 기온대 그림(+10) · 빛 · 장면 낱말보다 크게(261211 독립 검증: 이스탄불 6일째 4°에
# 줄무늬 티 · 크롭 진 — 안 쓴 이웃 기온대 그림이 쓴 그림을 이김). 같은 기온대 그림이 하나도 없을 때만 이웃 기온대.
OFF_BAND = 60
# 이미 쓴 그림의 벌 — 기온대 이웃 벌(60)보다 크게: 쓴 그림보다 이웃 기온대의 안 쓴 그림이 먼저 · 그래도 겹치면 그날은 글 코디
# (261211 독립 검증 4차: 이스탄불 블랭킷 숄 3 · 4일 · 롱코트 1 · 5일 연속)
REUSE = 70
# 이웃 기온대 그림의 벌 — 그날보다 추운 칸 그림이면 코트 · 울, 더운 칸 그림이면 새틴 · 실크(트빌리시 8° 새틴 스커트 · 하노이 21° 롱코트)
HEAVY_LOOK = r'울|코트|캐시미어|파카|패딩|니트|플리스'
OUTER_LOOK = r'코트|파카|패딩|플리스|점퍼|재킷|바람막이'   # 겉옷 — 바람 센 곳 · 해 진 뒤 3–8°에 이웃 기온대 그림을 쓸 수 있는 조건
LIGHT_LOOK = r'새틴|실크|리넨|반팔|슬라이드|샌들|뮬|시폰|슬립'
NEIGHBOR_BAD = 30
# 몹시 추운 장면(평년 어림 3° 아래 · 새벽 바닷가 · 영하 산) — 그 기온에 현지 사람이 입지 않는 그림은 고르지 않음(맞는 게 없으면 글 코디)
# (261211 독립 검증 4차: -4~-11°에 블랭킷 숄 · 1° 해돋이 절에 새틴 플리츠 스커트)
CHILL = 3
CHILL_BAD = r'블랭킷|숄|케이프|망토'
# 가림이 필요한 곳(절 · 성당 · 모스크) — 드러나는 옷 · 광택 천 그림은 고르지 않음(두바이 주메이라 모스크에 크롭 진 · 티)
COVER_KINDS = {'temple', 'church', 'mosque', 'shrine'}
# 「사성암 · 향일암 · 보리암」 같은 암자 이름 · 「절 마당」(띄어쓰기) · 법당 · 대웅전도(261212 독립 검증 구례 사성암에 크롭 진)
# 암자는 이름 머리에서 2–3자로 끝나는 「○○암」만 — 아이콘시암 · 시암 파라곤(방콕 쇼핑몰)을 암자로 보던 것(261212 독립 검증 v1)
COVER_RX = (r'모스크|사원|머릿수건|히잡|아바야|가림|성당|사찰|(?<![가-힣])절(?:이|에|은|$|\s)|템플|암자|(?<![가-힣])[가-힣]{1,2}(?<!시)암(?![가-힣])|'
            r'법당|대웅전|각황전|수도원|mosque|temple|church|monastery')
COVER_BAD = r'크롭|미니|반팔|반소매|슬립|새틴|반바지|민소매|어깨에|오프숄더|탱크|플러터 소매|퍼프|점프슈트'
# 머릿수건 · 치마 규정이 있는 곳(모스크 · 수도원) — 카탈로그에 머릿수건 쓴 그림이 없어 그림을 고르지 않고 일행 한 세트 글 코디로
# (261212 독립 검증: 셰이크 자이드 모스크에 퍼프 블라우스 · 보드베 수도원에 바지 등산 차림)
COVER_STRICT_RX = r'모스크|머릿수건|히잡|아바야|스카프로 머리|수도원|치마\s*(?:규정|필수|만)|mosque|monastery|hijab|abaya'
# 수영 장면 — 수영복 그림이 없어 그림 대신 글 코디(해변 「수영복 · 래시가드」에 실크 셔츠 · 데님 그림이던 것)
SWIM_RX = r'수영|래시가드|물놀이|스노클|swim'
# 바람 — 평년 어림 8° 아래 바닷가 · 언덕 · 강가 · 다리는 몹시 추운 장면으로(안동 월영교 3° 새틴 원피스 · 거제 바람의 언덕 8°)
CHILL_EXPOSED = 8
EXPOSED_KINDS = r'sea|beach|coast|view|peak|mountain|lighthouse|grass|river|lake|bridge|cliff|island|harbor|port|sun'


# 장면 격식 · 현지 기준(261212 독립 검증 v1: 빈 무지크페라인 공연 밤에 연어색 등산 후드 파카 · 트레일 운동화 ·
# 호이안 20°에 울 피셔맨 니트 · 비니 · 방수 부츠 · 싱가포르 19:45 밤 쇼에 챙 넓은 밀짚모자 · 선글라스)
FORMAL_RX = (r'공연|콘서트|오페라|극장|음악당|발레|연주회|무지크페라인|필하모닉|심포니|concert|opera|theat(?:er|re)|philharmon|symphon|musikverein|ballet|'
             r'루프탑|rooftop|재즈\s?바|칵테일\s?바|(?<![가-힣])바(?=$|\s|\))|(?<![a-z])bar(?![a-z])|라운지|lounge|드레스\s?코드|dress\s?code')
MUSEUM_RX = r'미술관|박물관|갤러리|museum|gallery|louvre|orsay|musée|musee'
OUTDOOR_LOOK = r'파카|후드|트레일|등산|아웃도어|하이킹|플리스|바람막이|방수'
TROPIC_LAT = 24.0          # 이 위도 안(열대 · 아열대) 도시의 18° 넘는 장면 — 한 단계 따뜻한 기온대로(그곳 사람에게 19–22°는 「선선」이 아님)
TROPIC_BAD = r'울|피셔맨|케이블|비니|방수|파카|패딩|코트|부츠|머플러|목도리'
NIGHT_BAD = r'선글라스|밀짚|챙 넓은'


def pick_look(pd, couple, kinds, lights, bnd, used, dark=False, windy=False, wx=None, tone='', cold=False, uses=None,
              chill=False, cover=False, formal=False, museum=False, tropic=False, nippy=False):
    """→ 코디 키 · 고른 까닭. 기온대 > 안 쓴 카드 > 동행(부부면 두 사람 그림 먼저) > 빛 > 장면 낱말.
    기온대가 두 칸 넘게 벗어난 그림 · 부부가 아닌데 두 사람인 그림은 쓰지 않는다. 부부인데 맞는 두 사람 그림이 없으면 한 사람 그림.
    산길 · 눈길 그림은 산 · 자연이 아닌 곳(사원 · 박물관 · 시내)에선 맨 뒤로 · 일행 한 세트 글(tone)의 색이 든 그림을 먼저(261211 독립 검증 모스크 저녁에 등산 파카)."""
    best = None
    worn = {_outfit(u) for u in used}          # 같은 옷의 한 사람 · 두 사람 그림은 한 벌로 센다
    used_l = list(used or []) + [u for u, n in (uses or {}).items() if n]

    def _worn(k):                              # 키가 달라도 같은 옷이면 쓴 그림(프라하 · 빈 4 · 5일 같은 코트 + 원피스)
        return _outfit(k) in worn or (uses or {}).get(_outfit(k), 0) or any(same_outfit(pd, k, u) for u in used_l if u in pd.looks)
    tone_dark = bool(re.search(TONE_DARK, tone or '')) and not re.search(TONE_BRIGHT, tone or '')
    for k in pd.usable_looks:
        lk = pd.looks[k]
        two = bool(lk.get('couple'))
        if two and not couple:
            continue
        ts = [x for x in (lk.get('temps') or []) if x in BANDS]
        off = 0 if (bnd is None or bnd in ts) else min([abs(BANDS.index(x) - BANDS.index(bnd)) for x in ts] or [9])
        if off > 1:
            continue
        txt = look_text(lk)
        if chill and re.search(FRIGID_BAD + '|' + CHILL_BAD, txt):
            continue                             # 몹시 추운 장면 — 스커트 · 새틴 · 숄 그림은 고르지 않음
        if (chill or nippy) and off and bnd in BANDS and ts and \
                BANDS.index(min(ts, key=lambda x: abs(BANDS.index(x) - BANDS.index(bnd)))) > BANDS.index(bnd) and \
                (chill not in ('soft', False) or not re.search(OUTER_LOOK, txt)):
            continue                             # 몹시 추운 장면 — 더 따뜻한 이웃 기온대 그림(카디건 · 흰 스니커즈)은 고르지 않음(261212 속초 -3° 해돋이)
            # 3–8° 바람 센 곳 · 해 진 뒤(soft)는 겉옷(파카 · 코트) 있는 이웃 그림까지는 씀
        if wx == '추위' and re.search(COLD_BAD + '|' + CHILL_BAD, txt):
            continue                             # 손님이 춥다고 한 날 — 「비니는 손에 · 끝은 바람에」 · 숄 그림은 고르지 않음(없으면 글 코디)
        if cover and re.search(COVER_BAD, txt):
            continue                             # 절 · 성당 · 모스크 — 드러나는 옷 그림은 고르지 않음
        if formal and (re.search(OUTDOOR_LOOK + '|' + FORMAL_BAD, txt) or set(lk.get('kinds') or []) & TRAIL_KINDS):
            continue                             # 공연장 · 극장 — 등산 · 아웃도어 그림은 고르지 않음(없으면 일행 글 코디)
        if tropic and re.search(TROPIC_BAD, txt):
            continue
        wm = lk.get('woman') or {}
        if (nippy or re.search(PADDED_RX, tone or '')) and re.search(NIPPY_BAD, txt):
            continue                             # 춥고 바람 센 장면 · 일행 글이 패딩 — 새틴 · 스커트 · 원피스 그림은 고르지 않음(없으면 글 코디)
        if set(lk.get('kinds') or []) & TRAIL_KINDS and not set(kinds) & TRAIL_PLACES:
            continue                             # 산길 · 눈길 그림은 산 · 자연 · 바닷가 장면에만
        if tone_dark and re.search(TONE_BRIGHT, ' '.join([str(x) for x in (wm.get('items') or [])] + [str(wm.get('shoes') or '')])):
            continue                             # 일행 톤(네이비 · 블랙 …)과 반대 계열(연어 · 코랄) 겉옷 · 신발 그림
        if bnd == 'cold' and off and ts and min(BANDS.index(x) for x in ts) > 0 and not re.search(WARM_OUTER, txt):
            continue                             # 추운 날(9° 아래)에 더 따뜻한 칸 그림은 코트 · 파카 · 패딩이 있을 때만(티 + 바람막이 · 카디건 그림 금지)
        if re.search(BOOT_RX, tone or '') and re.search(SNEAKER_RX, str(wm.get('shoes') or '')):
            continue                             # 일행 글은 부츠인데 그림 신발은 운동화                             # 열대 · 아열대의 18° 넘는 장면 — 울 · 비니 · 방수 부츠 그림은 고르지 않음
        if lights and lights[0] in ('night', 'blue_hour') and re.search(NIGHT_BAD, json.dumps([lk.get('woman'), lk.get('man')], ensure_ascii=False)):
            continue                             # 해 진 뒤 — 선글라스 · 밀짚모자 그림은 고르지 않음
        lt = lk.get('light')
        li = lights.index(lt) if lt in lights else len(lights) + 1
        ov = len(set(kinds) & set(lk.get('kinds') or []))
        n_use = max(1 if _worn(k) else 0, (uses or {}).get(_outfit(k), 0))
        sc = off * OFF_BAND + REUSE * n_use + (0 if two == bool(couple) else 4) + li * 2 + (3 if ov == 0 else -0.5 * ov)
        if off and bnd in BANDS and ts:
            near = min(ts, key=lambda x: abs(BANDS.index(x) - BANDS.index(bnd)))
            if BANDS.index(near) < BANDS.index(bnd) and re.search(HEAVY_LOOK, txt):
                sc += NEIGHBOR_BAD               # 그날보다 추운 칸 그림 — 코트 · 울은 뒤로
            elif BANDS.index(near) > BANDS.index(bnd) and (re.search(LIGHT_LOOK, txt) or not re.search(HEAVY_LOOK, txt)):
                sc += NEIGHBOR_BAD               # 그날보다 더운 칸 그림 — 새틴 · 실크 · 울 · 니트 없는 그림(줄무늬 티 · 크롭 진)은 뒤로
        if lt in ('blue_hour', 'night') and lights and lights[0] in ('day', 'morning', 'dawn', 'sunrise', 'predawn'):
            sc += 6                              # 해 진 뒤 그림을 아침 · 한낮 카드에(이스탄불 09:30 · 261211 독립 검증 3차) — 일행 톤 색(최대 -9)보다는 작게

        if dark and lights and lights[0] in ('night', 'blue_hour') and \
                '선글라스' in json.dumps([lk.get('woman'), lk.get('man')], ensure_ascii=False):
            sc += 20                             # 해 진 뒤 장면에 선글라스를 든 그림은 맨 뒤로(여행 중 반영으로 다시 고를 때만)
        if windy and re.search(WINDY_LOOK, json.dumps([lk.get('woman'), lk.get('man'), lk.get('man_line')], ensure_ascii=False)):
            sc += 20                             # 바람 센 날 다시 고를 때 — 걸치거나 날리는 옷은 맨 뒤로
        if wx in WX_BAD and re.search(WX_BAD[wx], look_text(lk)):
            sc += 20                             # 추위 · 더위 반영 — 띠와 반대로 입히는 그림은 맨 뒤로
        if cold and re.search(FRIGID_BAD, look_text(lk)):
            sc += 25                             # 영하 — 새틴 · 실크 · 스커트 그림은 뒤로(추운 날 그림이 적어 빼지는 않음)
        if set(lk.get('kinds') or []) & TRAIL_KINDS and not set(kinds) & TRAIL_PLACES:
            sc += 30                             # 산길 · 눈길 차림을 사원 · 시내 장면에 쓰지 않음
        if museum and re.search(OUTDOOR_LOOK, txt):
            sc += 30                             # 미술관 · 박물관 — 아웃도어 그림은 뒤로
        sc -= 12 * min(3, tone_hits(lk, tone))   # 일행 톤 색이 든 그림을 먼저(6 → 12 · 261212 네이비 · 그레이 일행에 연어색 파카)

        if best is None or (sc, k) < best[0]:
            best = ((sc, k), off, two)
    if best is None:
        return None, ['맞는 코디 없음']
    (_, k), off, two = best
    if _worn(k):
        return None, ['다시 씀 — 안 쓴 맞는 그림 없음']   # 한 판에 같은 그림을 또 쓰지 않음 — 그날은 글 코디
    why = []
    if off:
        why.append('기온대 이웃')
    if couple and not two:
        why.append('한 사람 그림')
    if _outfit(k) in worn:
        why.append('다시 씀')
    return k, why


MALE = re.compile(r'아빠|아버지|부친|아들|(?:(?<![가-힣])|(?<=[친큰은촌내째]))형(?!수|태|식|편)|형제|남동생|오빠|남자|남성|할아버지|삼촌|아저씨|부자(?:\s*(?:여행|둘|지간|간))|사나이|father|\bdad|grandpa|granddad|grandfather|grandson|\bsons?\b|brother|\bguys\b|\bmen\b', re.I)
FEMALE = re.compile(r'엄마|어머니|모친|딸(?!기)|아내|와이프|언니|누나|여동생|여자|여성|이모|고모|할머니|신부|자매|모녀|며느리|올케|시누|여친|여자\s*친구'
                    r'|어머님|할머님|장모|손녀|형수|처제|처형|숙모|조카딸|아주머니|mother|mom|daughter|wife|sister|girl|women|lady|aunt|grandma|grandmother|niece|\bher\b|\bshe\b', re.I)
OTHER_HALF = re.compile(r'남편|남자\s*친구(?!들)|남친|신랑|시아버지|시어머니|시댁|내외|부부|커플|와\s*나|과\s*나|하고\s*나|랑\s*나|(?<![가-힣])나(?:\s*[,·(]|\s*$|\s*포함)|(?<![가-힣])저(?:\s*[,·(]|\s*$)|\bme\b|\bI\b')


def male_only(trip):
    """동행 글(who)이 남성만 가리키나 — 낱말로만, 모르면 False(261210 독립 검증: 「남편과 둘이」는 의뢰인이 여성일 수 있어 아님).
    의뢰인 본인(나 · 저)이 일행에 있거나 남편 · 남자친구 · 부부 같은 짝 말이 있으면 성별을 모르므로 False."""
    t = str(trip.get('who') or '') or ' '.join(str(trip.get(k) or '') for k in ('rel', 'headline'))
    return bool(MALE.search(t)) and not FEMALE.search(t) and not OTHER_HALF.search(t)


def auto_look(cx, i, d, used, given=None):
    """기본판: 그날 해 질 무렵 닿는 바깥 장소(없으면 해 · 자연 · 명소 순)에 그 시각 기온대 · 동행 · 빛에 맞는 인물만 코디."""
    from ..caps import sun as capsun
    from .text import tmin
    pd = cx.pd
    if male_only(cx.brief['trip']) and not any((pd.looks.get(k) or {}).get('man') for k in pd.usable_looks):
        return None        # 남성만 일행인데 그림은 여성 예시뿐 — 그림 대신 구성원별 글(look_text)로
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
        # 끼니 곳도 후보(맨 뒤) — 숙소 · 공항뿐인 떠나는 날도 아침 찻집 카드(261211 독립 검증 3차 오사카 4일 코디 없음)
        stops = [s_ for _, s_ in sorted(((j, s_) for j, s_ in enumerate(list(d['stops']) + [m for m in d['meals'] if m.get('p')])
                                         if s_.get('p') and (pd.places.get(s_['p']) or {}).get('cat') in rank), key=key)]

    couple = cx.brief['trip']['couple']
    edge = i == 0 or i == len(cx.brief['days']) - 1
    hub = edge and any((pd.places.get(s_.get('p')) or {}).get('cat') == 'hub' for s_ in d['stops'])
    for s in stops:
        p = pd.places[s['p']]
        ll = p.get('ll') or pd.cfg.get('center')
        r = capsun.compute(ll[0], ll[1], cx.dates[i].isoformat(), pd.cfg.get('tz', 'UTC'))
        t = tmin(s['t'])
        lights = _lights({k: (r.get(k) or '') for k in ('sunset', 'civil_dusk', 'golden_start', 'sunrise')}, t)
        kinds = KINDS.get(p.get('kind'), KINDS['landmark'])[3] + (['indoor'] if p.get('indoor') else []) + (['travel'] if hub else [])
        b = look_band(pd, t, sr0)
        wx = (given or {}).get('wx')
        if wx in WX_BAND:
            b = WX_BAND[wx]                      # 손님이 「덥다 · 춥다」고 한 날 — 평년 기온 대신 그 말에 맞는 기온대로
        dark = bool((given or {}).get('night'))
        cold = b == 'cold' and wx not in WX_BAD      # 평년 기온만으로도 추운 날 — 「비니는 손에 · 끝은 바람에」 그림은 뒤로(261211 독립 검증 통영 · 제주)
        tc_ = temp_at(pd, t, sr0)
        ctx = ' '.join([str(p.get('name') or ''), str(s.get('note') or '')] + [str((given or {}).get(f) or '') for f in ('title', 'scene')]
                       + [str(x) for x in (given or {}).get('each') or []])
        cover = p.get('kind') in COVER_KINDS or bool(re.search(COVER_RX, ctx, re.I))
        formal = bool(re.search(FORMAL_RX, ctx, re.I)) or p.get('kind') in ('theater', 'concert', 'opera', 'bar')
        museum = p.get('kind') == 'museum' or bool(re.search(MUSEUM_RX, ctx, re.I))
        lat0 = (pd.cfg.get('center') or [None])[0]
        tropic = (lat0 is not None and abs(lat0) < TROPIC_LAT and tc_ is not None and tc_ >= 18 and wx not in ('추위',))
        if tropic and b in ('cool', 'mild'):
            b = BANDS[BANDS.index(b) + 1]        # 그곳 사람 기준 한 단계 따뜻하게
        if p.get('kind') == 'mosque' or re.search(COVER_STRICT_RX + '|' + SWIM_RX, ctx, re.I):
            cx.warn('%d일: 코디 그림 없음 — %s(머릿수건 · 치마 규정 · 수영 장면은 맞는 그림이 없어 일행 글 코디로)' % (i + 1, cut(p['name'], 12)))
            continue
        # 바람 센 곳(바다 · 언덕 · 강 · 다리)이거나 해 진 뒤(블루아워 · 밤)면 8° 아래도 몹시 추운 장면으로(261212 독립 검증:
        # 안동 부용대 해 진 뒤 새틴 플리츠 스커트 · 「3–8° 바람 센 곳 · 해 진 뒤 새틴 · 원피스 · 스커트」)
        exposed = bool(re.search(EXPOSED_KINDS, str(p.get('kind') or ''))) or bool(lights and lights[0] in ('blue_hour', 'night'))
        nippy = wx != '더위' and not tropic and tc_ is not None and (tc_ < NIPPY_T or (exposed and tc_ < NIPPY_EXPOSED))
        k, why = pick_look(pd, couple, kinds, lights, b, used, dark, bool((given or {}).get('wind')), '추위' if cold else wx,
                           tone=' '.join((given or {}).get('each') or []),
                           cold=wx != '더위' and frigid(tc_), uses=getattr(cx, 'look_uses', None),
                           chill=('hard' if ((wx != '더위' and tc_ is not None and tc_ < CHILL) or wx == '추위') else
                                  'soft' if (wx != '더위' and tc_ is not None and exposed and tc_ < CHILL_EXPOSED) else False),
                           cover=cover, formal=formal, museum=museum, tropic=tropic, nippy=nippy or wx == '추위')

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
        elif cold:          # 고를 그림이 없어 추위와 반대 옷 말이 남으면 카드에 한 줄
            out['mom'] = wx_note(pd.looks.get(k) or {}, '추위', out['mom'])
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
            # 그림 고르기: 그 끼니의 요리 이름(+ 현지 표기)이 식당 장소의 결보다 먼저 — 노점 거리의 저녁 결(해산물 · 구이)이 아침 죽에 붙던 것
            # (261212 독립 검증 v1 방콕 「쪽」 → 생선 숯불구이) · 끼니에 직접 준 결(meal.char)은 그대로 가장 먼저
            nm_all = ' '.join(x for x in (name, ml.get('dish_local') or '') if x)
            pick = dict((p or {}).get('meal') or {})
            dt_ = dish_tags(nm_all)
            bases = [t_ for t_ in dt_ if t_ in ('noodle', 'rice', 'bread', 'meat', 'fish', 'seafood', 'soup')]
            cooks = [t_ for t_ in dt_ if t_ in ('grill', 'fried', 'steamed', 'braised', 'raw')]
            if bases:
                pick['base'] = bases[0]
            if cooks:
                pick['cook'] = cooks[0]
            elif bases and pick.get('cook') == 'baked' and bases[0] not in ('meat', 'fish', 'seafood', 'bread'):
                pick.pop('cook')
            pick.update(ml.get('char') or {})
            if ml.get('dish') in pd.foods:
                k = ml['dish']
            else:
                k, _ = pick_food(pd.foods, nm_all, pick, tmin(ml['t']), used, block, domestic=bool(pd.cfg.get('domestic')),
                                 no_wine='kids' in tags or 'no_alcohol' in tags)
                ml['dish_auto'] = True
            ml['dish'] = k
            if k:
                used.add(k)
            elif name:
                cx.warn('%d일 끼니 %s: 「%s」와 비슷한 요리 그림이 없어 글 카드로' % (i + 1, ml['t'], cut(name, 16)))
            sig = meal_sig(ch)
            ml['gyeol'] = meal_words(ch)
            nd = sig_diff(sig, prev) if prev else None
            ml['gyeol_same'] = bool(prev and ml['gyeol'] and any(sig) and nd == 0)
            # 「다른 결」은 네 칸 가운데 둘 넘게 다를 때만(삶음 ≈ 끓임 · 생선 ≈ 해산물은 같은 무리) — 한 칸만 다르면 문구를 달지 않음
            # (261211 독립 검증 4차: 게장 → 회 모두 날 해산물인데 「다른 결」)
            ml['gyeol_prev'] = prev_words if (ml['gyeol'] and prev_words and not ml['gyeol_same'] and (nd or 0) >= 2) else ''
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
    from .theme import title_fonts
    return {'id': WORLD, 'kind': '공용 자료', 'city': '(브리프 city 칸)', 'month': '(아무 달)',
            'theme_fonts': title_fonts(world.dir),   # trip.theme.font 허용 목록(261212 독립 검증 v1: 지시문은 이 칸에서 고르라는데 없던 것)
            'note': '완성 자료가 없는 도시·달은 이 공용 자료로 짭니다. 장소 · 도시 사실은 브리프 city · places 칸에 주고, '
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
    'look 은 {p,t,title?,each} — 날마다(그림은 기온 · 빛 · 동행으로 서버가 고름 · each 는 혼자도 1–3줄: 그 지역 사람들이 그 기온에 입는 수준 · 일행이면 전원 한 세트(같은 톤)) · move 에 자전거는 bike · 비행기는 flight. 해 시각 · 방위 · 날짜 · 요일 · 이동 분 · 지도는 서버가 계산. '
    '모르는 값은 비워 두면 ⏳ 로 찍힘 — 지어내지 않음. 기후 · 제철은 「평년 기준 · ⏳ 확인」으로 표시됨. '
    '현지 글자는 한글 · 라틴 · 한자 · 일본어 가나 · 베트남어만 그려짐 — 그 밖의 글자(태국어 · 아랍어 · 키릴 등)는 local 대신 latin 에 로마자 표기를 준다. '
    '같은 가게라도 끼니마다 결이 다르면 meals[].meal 칸으로 따로 준다(앞 끼니와 결이 같으면 경고). '
    '예: {"city":{"name":"오사카","local":"大阪","en":"Osaka","lat":34.69,"lng":135.50,"tz":"Asia/Tokyo","currency":"JPY","fx_krw":9.3,'
    '"temp":{"hi":19,"lo":10},"season":[{"name":"벚꽃 끝물","text":"4월 둘째 주엔 지는 꽃잎이 많습니다.","at":["castle"]}]},'
    '"places":[{"key":"stay","name":"나카노시마 숙소","lat":34.693,"lng":135.495,"kind":"stay"},'
    '{"key":"castle","name":"오사카성 공원","local":"大阪城公園","lat":34.6873,"lng":135.5262,"kind":"park"},'
    '{"key":"udon","name":"우동집","lat":34.6815,"lng":135.5034,"kind":"food","meal":{"temp":"hot","weight":"light","base":"noodle"}}],'
    '"trip":{"start":"2027-04-08","days":3,"who":"30대 부부","party":2,"stay":["stay"]},"rules":[…],"risks":[…],'
    '"days":[{"title":"성과 벚꽃","mood":"천천히","screen":["성 아래 벚꽃","09:00 꽃 상태","없음","가벼운 니트","비 오면 천수각 안"],"move":"mrt",'
    '"stops":[["09:30","castle","벚꽃길",150,60]],"meals":[{"t":"12:30","p":"udon","dish":"기쓰네 우동","local":"きつねうどん","why":"속 편한 국물"}],'
    '"look":{"p":"castle","t":"16:30","each":["모두 크림 · 네이비 톤 니트에 가벼운 트렌치"]},"alt":[["비","천수각 안"]],"cost":[9000,14000]}]}')
