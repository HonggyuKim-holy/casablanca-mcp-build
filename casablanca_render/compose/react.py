# -*- coding: utf-8 -*-
"""react — 여행 중 손님의 상태 · 마음 변화(지침 · 입에 안 맞음 · 안 보임 · 늦음 · 날씨 · 걸음 상한)를 브리프에 반영한다.

    sigs = normalize(raw_signals, brief, pd, now)            # 모델이 준 분류를 정리 · 날 추론 · 이해한 내용(understood)
    new_brief, changes, notes = apply(brief, sigs, pd, today)  # 규칙대로 브리프를 고침(결정적)
    plan, report = compose(new_brief, packs_dir, today=부모 판 today)

brief 는 찍힌 판의 plan['compose']['brief'](정규화된 꼴) · pd 는 load(brief, packs_dir) 로 얻는다.
new_brief 는 compose() 에 그대로 넣을 수 있는 꼴(reusable)로 돌려준다. 고칠 것이 없으면 changes=[] 이고 notes 에 이유.
손님 말(quote)은 changes[].quote 에만 담는다(태그 · {{ 를 지운 글 — 찍을 때 esc()). 본문 칸 · notes 에는 넣지 않는다.
random · 현재 시각을 직접 부르지 않는다(now · today 는 인자)."""
import copy
import datetime as _dt
import json
import os
import re

from ..caps import geo as capgeo, sun as capsun
from . import itinerary
from .packdata import fold
from .text import tmin, hm, cut, dur, eun

MAX_SIGNALS = 3
MAX_CHANGES = 5
QUOTE_MAX = 80
KINDS = ('tired', 'dislike', 'view_blocked', 'delay', 'weather', 'steps')
LATER = ('crave', 'closed', 'unwell')          # 동결 범위 밖 — 알아듣기만 하고 규칙은 없음
# 늦어짐(delay) 반영은 12/9 내부 시험판에서 꺼 둔다(docs/react_plan.md 「지연 끔」) — 신호는 그대로 읽고(day · at · 분)
# 판은 찍지 않는다. 다시 켤 때 True(_r_delay 규칙 · 시험은 그대로 남아 있음)
DELAY_ON = False
DELAY_OFF_WHY = '늦어짐은 다시 짜는 판으로 반영'

# 종류 별칭(정확히 일치) — 팩 compose.json signals.alias 로 더할 수 있다
ALIAS = {
    'tired': 'tired', 'fatigue': 'tired', 'exhausted': 'tired', '피곤': 'tired', '피로': 'tired', '지침': 'tired', '힘듦': 'tired',
    'dislike': 'dislike', 'hate': 'dislike', 'avoid': 'dislike', '싫음': 'dislike', '싫어': 'dislike', '별로': 'dislike',
    '빼기': 'dislike', '입에 안 맞음': 'dislike',
    'view_blocked': 'view_blocked', 'view': 'view_blocked', 'blocked': 'view_blocked', 'smoke': 'view_blocked', 'fog': 'view_blocked',
    'haze': 'view_blocked', '안 보임': 'view_blocked', '안보임': 'view_blocked', '연기': 'view_blocked', '안개': 'view_blocked',
    '시야': 'view_blocked',
    'delay': 'delay', 'delayed': 'delay', 'late': 'delay', '지연': 'delay', '연착': 'delay', '늦음': 'delay',
    'weather': 'weather', 'rain': 'weather', 'wind': 'weather', 'cold': 'weather', 'snow': 'weather', 'heat': 'weather',
    '날씨': 'weather', '비': 'weather', '바람': 'weather', '추위': 'weather', '눈': 'weather', '더위': 'weather',
    'steps': 'steps', 'step': 'steps', 'step_cap': 'steps', 'walk_cap': 'steps', '걸음': 'steps', '걸음 상한': 'steps', '걸음수': 'steps',
    'crave': 'crave', '먹고 싶음': 'crave', 'closed': 'closed', '휴무': 'closed', 'unwell': 'unwell', '아픔': 'unwell',
}
# 종류를 안 줬거나 모르는 말일 때 — 낱말로 짐작(앞에서부터)
HINTS = (
    ('steps', r'걸음|만\s*보|천\s*보|\d\s*보(?![가-힣])|steps?'),
    ('delay', r'지연|연착|늦어|늦게|늦었|밀렸|delay|late'),
    ('view_blocked', r'안\s*보|연기|안개|스모그|미세\s*먼지|황사|뿌옇|가려|smoke|fog|haze'),
    ('weather', r'비가|비 와|비와|소나기|폭우|강풍|바람|추워|추위|한파|눈이|눈 와|폭설|더워|폭염|태풍|rain|wind|snow|cold'),
    ('dislike', r'싫|별로|비렸|비려|못 먹|안 맞|물렸|질렸|느끼|빼 줘|빼줘|dislike'),
    ('tired', r'피곤|힘들|지쳤|지침|녹초|다리 아|무릎 아|쉬고|못 걷|tired'),
)
# 재료 동의어(기본) — 팩 compose.json signals.synonyms 로 더한다
SYNONYMS = {
    '굴': ['생굴', '석굴', '굴전', 'oyster'],
    '회': ['생선회', '사시미', '날생선', 'sashimi'],
    '고수': ['cilantro', 'coriander'],
    '양고기': ['양갈비', 'lamb', 'mutton'],
    '게': ['꽃게', '대게', 'crab'],
    '새우': ['shrimp', 'prawn'],
    '조개': ['홍합', '가리비', 'clam', 'mussel'],
    '내장': ['곱창', '대창', '막창', '모래주머니'],
    '매운 것': ['매운', '마라', 'spicy'],
    '튀김': ['튀긴', 'fried'],
}
# 날씨 종류 — what(모델이 준 낱말)이 정확히 맞으면 그것, 아니면 글에서 찾는다(바람 · 추위 · 더위 · 눈을 비보다 먼저. 「비」는 낱말 경계를 본다)
WEATHER_WORD = {'비': '비', 'rain': '비', 'rainy': '비', '소나기': '비', '폭우': '비', '장마': '비', '태풍': '비', '우천': '비',
                '눈': '눈', 'snow': '눈', '폭설': '눈', '바람': '바람', '강풍': '바람', 'wind': '바람', 'windy': '바람',
                '추위': '추위', 'cold': '추위', '한파': '추위', '더위': '더위', 'heat': '더위', 'hot': '더위', '폭염': '더위'}
WEATHER = (('바람', r'바람|강풍|\bwind'), ('추위', r'추워|추위|춥|한파|\bcold\b'), ('더위', r'더위|더워|덥|폭염|\bheat\b'),
           ('눈', r'(?<![가-힣])눈(?:이|도|만)?\s*(?:와|오|내|많|펑|쌓)|폭설|\bsnow'),
           ('비', r'(?<![가-힣])비(?![가-힣])|(?<![가-힣])비(?:가|도|만|는)\s*(?:와|오|내|많|쏟|그치|안)|소나기|폭우|장마|태풍|\brain'))
WEATHER_WHY = {'비': '비가 와서', '눈': '눈이 와서', '바람': '바람이 세서', '추위': '추위가 심해서', '더위': '더위가 심해서'}
WEATHER_GEAR = {'비': '우산과 방수 신발', '눈': '방수 신발과 장갑', '바람': '바람막이와 모자 끈'}
KIND_KO = {'tired': '쉬어 가기', 'dislike': '입에 안 맞은 것 빼기', 'view_blocked': '안 보이는 곳 바꾸기', 'delay': '늦어진 만큼 밀기',
           'weather': '날씨에 맞추기', 'steps': '걸음 줄이기', 'crave': '먹고 싶은 것 넣기', 'closed': '쉬는 곳 바꾸기', 'unwell': '몸이 안 좋을 때'}
PAST_CUE = r'었어|았어|였어|었다|았다|였다|었음|았음|었는데|았는데|었네|았네|었어요|았어요|였어요|했어|했는데|비렸|물렸|질렸|먹고 나|먹었|별로였'
# 한 글자 재료 낱말 — 뒤에 조사 · 조리 말이 붙어도 찾는다(굴이 · 굴튀김 · 굴국밥). 다른 낱말(게이트 · 회전목마)은 거른다
ONE_TAIL = (r'이|가|은|는|을|를|도|만|랑|과|와|에|로|튀김|전|찜|국|밥|탕|구이|무침|죽|볶음|조림|장|덮밥|회|살|요리|맛|철|젓|비빔|파스타|그라탕')
ONE_NOT = {'게': r'이트|이지|이머|이밍|이샤|로\b', '회': r'전목마|전문|전율|장|로|과\b', '굴': r'로\s*들|전\s*[가-힣]*\s*차'}
ZW = '\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff'       # 폭 없는 문자 · 방향 제어 문자
SMOKE = r'연기|산불|스모그|미세\s*먼지|황사|smoke|haze'
INDOOR_KIND = r'museum|gallery|hotel|restaurant|cafe|bar|market|arcade|mall|onsen|spa|aquarium|theater|library'
VIEW_KIND = r'view|grass|peak|mountain|lighthouse|sunset|^sun$|observ|tower'
INDOOR_HALL_KIND = r'^(?:mosque|church|cathedral|basilica|palace)$'
INDOOR_HALL_NAME = r'모스크|자미|성당|교회|대성당|궁전|소피아|사원|mosque|cami|church|cathedral|basilica|palace|hagia'
SUN_WORDS = r'노을|일몰|석양|해\s*지는|해\s*질|골든|금빛|sunset'
SKY_WORDS = SUN_WORDS + r'|하늘|구름|시야|전망|맑으면|흐리면|걷히'
LINE_MAX = 140
SEP = r'(\s*(?:→|·)\s*|\s+/\s+)'          # 조각 경계(「12/11」 같은 날짜의 / 는 경계가 아님)


# ---------------------------------------------------------------- 글 다듬기
def clean_quote(v, n=QUOTE_MAX, ell=True):
    """손님 말 — 태그 · {{ · 제어 문자를 지운 한 줄(≤n자). 찍는 쪽이 esc() 한다."""
    s = '' if v is None else str(v)
    s = re.sub('[%s]' % ZW, '', s)
    s = re.sub(r'<(script|style)\b.*?(</\1\s*>|$)', ' ', s, flags=re.S | re.I)
    s = re.sub(r'</?[A-Za-z!][^>]{0,200}>', ' ', s)          # 태그 꼴만 통째로 — 「< 5도 … >」 같은 글은 부등호만 지운다
    s = re.sub(r'[<>{}`\\\x00-\x1f\x7f]', ' ', s)
    s = re.sub(r'javascript\s*:', ' ', s, flags=re.I)
    s = re.sub(r'\s+', ' ', s).strip()
    if len(s) > n:
        s = (s[:n - 1].rstrip() + '…') if ell and n > 1 else s[:n].rstrip()
    return s or None


def _word(v, n=20):
    return (clean_quote(v, n, ell=False) or '').strip(' ·,.')


def clip(text, n=LINE_MAX):
    """한 줄을 n자 안으로 — ' · ' 조각 경계에서만 자르고 남은 조각 수를 「그 밖에 N건」으로 적는다(말줄임 없음).
    첫 조각부터 n자를 넘으면 낱말 경계에서 자른다."""
    return clip_more(text, n)[0]


SAME_RX = r'\d\d:\d\d 그대로$'


def split_more(more):
    """접은 조각 → (바뀐 것, 그대로인 것) — 띠의 「함께 바뀐 것」 아래에 바뀌지 않은 「X 18:00 그대로」를 넣지 않게."""
    more = [str(x) for x in more or []]
    same = [x for x in more if re.search(SAME_RX, x.strip())]
    return [x for x in more if x not in same], same


def _top_parts(text):
    """「 · 」로 이은 띠 글 → 조각들 — 괄호 안의 「 · 」(「(도착 16:45 → 17:30 · 해 지는 시각 17:08)」)에서는 자르지 않고
    「📞 …」 덧말은 앞 조각에 붙인다(접을 때 한 사실이 두 조각으로 갈라지지 않게)."""
    raw, depth, cur = [], 0, ''
    for k, ch in enumerate(text):
        depth += 1 if ch == '(' else -1 if ch == ')' and depth else 0
        if depth == 0 and text.startswith(' · ', k):
            raw.append(cur)
            cur = ''
            continue
        if cur == '' and raw and text.startswith(' · ', k - 1) and ch in ' ·':
            continue
        cur += ch
    raw.append(cur)
    out = []
    for p in (x.strip() for x in raw):
        if out and p.startswith('📞'):
            out[-1] += ' · ' + p
        elif p:
            out.append(p)
    return out


def clip_more(text, n=LINE_MAX):
    """clip 과 같다 — 다만 「그 밖에 N건」으로 접은 조각들도 함께 돌려준다 → (줄, [접은 조각]).
    접은 조각은 띠의 「함께 바뀐 것」에 싣는다(접힌 변경도 판에서 찾을 수 있게)."""
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    if len(text) <= n:
        return text, []
    parts = _top_parts(text)
    for k in range(len(parts) - 1, 0, -1):
        ch_, same_ = split_more(parts[k:])
        # 접힌 조각 가운데 「X 18:00 그대로」는 바뀐 것이 아니다 — 건수에 넣지 않고 「N곳 그대로」로 따로 센다
        tail = ' · 그 밖에 ' + ' · '.join(([('%d건' % len(ch_))] if ch_ else []) + ([('%d곳 그대로' % len(same_))] if same_ else []))
        out = ' · '.join(parts[:k])
        if len(out) + len(tail) <= n:
            return out + tail, parts[k:]
    s = parts[0][:n]
    return (s[:s.rfind(' ')].rstrip(' ·,') if ' ' in s else s), [text]


def _walk_frags(rows):
    """[(이름, 전 분, 후 분[, (전 머묾, 후 머묾)])] → 「이름 걷기 30분 → 10분(머묾 40분 → 20분)」 조각들.
    같은 이름 · 같은 줄임(머묾을 안 바꾼 것)은 한 조각으로 묶는다(「걷기 2번 25분·30분 → 10분」)."""
    groups = []
    for r in rows:
        nm, a, b = r[:3]
        st = r[3] if len(r) > 3 else None
        g = None if st else next((x for x in groups if x[0] == nm and x[2] == b and not x[3]), None)
        if g:
            g[1].append(a)
        else:
            groups.append([nm, [a], b, st])
    out = []
    for nm, olds, b, st in groups:
        uniq = sorted(set(olds))
        tail = ''
        if st and st[0] is None:          # 배 타는 곳 · 숙소 — 머묾은 그대로 두고 덧말만
            pass
        elif st and len(st) > 5 and st[5]:  # 머묾을 바꾸지 않은 노을 · 코디 들름 — 「그대로」 대신 왜 그만큼 머무는지
            tail = st[5]
        elif st and st[1] < st[0]:          # 괄호 안에는 「 · 」를 쓰지 않는다(clip 이 조각 경계로 읽음)
            tail = '(머묾 %s → %s%s)' % (dur(st[0]), ('%s부터 ' % st[3]) if len(st) > 3 and st[2] != st[3] else '', dur(st[1]))
        elif st:
            tail = '(머묾 %s 그대로)' % dur(st[0])
        if st and len(st) > 4 and st[4]:
            tail += ' — ' + st[4]          # 「 · 」로 이으면 접을 때 덧말만 떨어져 나간다
        if len(olds) == 1:
            out.append('%s 걷기 %d분 → %d분%s' % (nm, olds[0], b, tail))
        else:
            out.append('%s 걷기 %d번 %s → %d분' % (nm, len(olds), '·'.join('%d분' % x for x in uniq), b))
    return out


def _toks(names):
    return {w for nm in names for w in re.findall(r'[가-힣A-Za-z0-9]{2,}', re.sub(r'\(.*?\)', '', nm or ''))}


def _swap_text(text, toks, repl=None):
    """「A → B · C」 꼴 줄에서 toks 낱말이 든 조각을 repl 로(첫 조각만 · 나머지는 뺀다). repl 이 없으면 뺀다. 다 빠지면 ''."""
    parts = re.split(SEP, str(text or ''))
    hit = toks if callable(toks) else (lambda p: any(t in p for t in toks))
    out, done = [], False
    for k in range(0, len(parts), 2):
        p = parts[k]
        if p.strip() and hit(p):
            if repl and not done:
                p, done = repl, True
            else:
                continue
        if not p.strip():
            continue
        out.append(((parts[k - 1] if out and k else ''), p))
    return ''.join(a + b for a, b in out).strip()


def _unsun(text):
    """해 장면 낱말(노을 · 일몰 · 해 지는) → 야경 쪽 말로. 없으면 그대로."""
    s = re.sub(r'해\s*지는\s*', '밤 ', str(text or ''))
    s = re.sub(r'노을|일몰|석양|sunset', '야경', s)
    return re.sub(r'\s+', ' ', s).strip()


def _josa_ro(word):
    ch = (word or ' ')[-1]
    if '가' <= ch <= '힣':
        return '으로' if (ord(ch) - 0xAC00) % 28 not in (0, 8) else '로'
    return '로'


def unpack(raw):
    """모델이 준 신호(dict · list · {signals:[…]} · JSON 글) → list. 읽지 못하면 []."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {'quote': raw}
    if isinstance(raw, dict):
        raw = raw.get('signals') if isinstance(raw.get('signals'), list) else [raw]
    return raw if isinstance(raw, list) else []


def pick_now(*raws):
    """신호 묶음 어디에 있든(맨 위 · signals 안 · 항목마다) now 글 하나를 찾는다 — 없으면 None."""
    for raw in raws:
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                continue
        tops = [raw] if isinstance(raw, dict) else []
        for x in tops + [r for r in unpack(raw) if isinstance(r, dict)]:
            v = x.get('now')
            if isinstance(v, (str, _dt.datetime)) and str(v).strip():
                return str(v).strip()[:40]
    return None


def _n(x):
    return format(int(x), ',')


def _int(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    m = re.search(r'-?\d+', str(v).replace(',', ''))
    return int(m.group(0)) if m else None


def _minutes(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v)
    s = str(v or '')
    h = re.search(r'(\d+(?:\.\d+)?)\s*(?:시간|h(?:ou)?r?s?\b)', s)
    m = re.search(r'(\d+)\s*(?:분|min)', s)
    half = bool(re.search(r'시간\s*반', s))
    if h or m:
        return int(round(float(h.group(1)) * 60 if h else 0)) + (int(m.group(1)) if m else 0) + (30 if half and not m else 0)
    return _int(s) if re.match(r'^\s*\d+\s*$', s) else None


def _cap(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v)
    s = str(v or '').replace(',', '')
    m = re.search(r'(\d+(?:\.\d+)?)\s*만', s)
    if m:
        return int(round(float(m.group(1)) * 10000))
    if re.search(r'(?<!\d)만\s*보', s):
        return 10000
    m = re.search(r'(\d+(?:\.\d+)?)\s*천', s)
    if m:
        return int(round(float(m.group(1)) * 1000))
    m = re.search(r'\d{3,6}', s)
    return int(m.group(0)) if m else None


def _hhmm(v):
    m = re.match(r'^\s*(\d{1,2})\s*[:시]\s*(\d{2})?', str(v or ''))
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        return None
    return '%02d:%02d' % (int(m.group(1)), int(m.group(2) or 0))


def _local_now(now, pd):
    """now(datetime · ISO 글 · None) → 그 도시 시각의 naive datetime."""
    if now in (None, ''):
        return None
    if isinstance(now, str):
        try:
            now = _dt.datetime.fromisoformat(now.strip().replace('Z', '+00:00'))
        except ValueError:
            return None
    if isinstance(now, _dt.date) and not isinstance(now, _dt.datetime):
        now = _dt.datetime(now.year, now.month, now.day)
    if now.tzinfo is not None:
        try:
            from zoneinfo import ZoneInfo
            now = now.astimezone(ZoneInfo(pd.cfg.get('tz') or 'UTC'))
        except Exception:
            pass
        now = now.replace(tzinfo=None)
    return now


# ---------------------------------------------------------------- 브리프 · 팩 읽기
def reusable(brief):
    """찍힌 판의 브리프(정규화된 꼴)를 compose() 가 같은 판으로 다시 읽는 꼴로 — 원본은 안 건드린다."""
    b = copy.deepcopy(brief)
    trip = b.get('trip') if isinstance(b.get('trip'), dict) else {}
    if 'stay_assumed' in trip:
        if trip.pop('stay_assumed'):
            trip['stay'] = []
    if 'total_days' in trip:
        trip['days'] = trip.pop('total_days')
    # dropped(앞 7일 뒤 날 제목)는 남긴다 — normalize 가 total_days 와 함께 되살림
    gen = 'places' in b or 'city' in b
    for d in b.get('days') or []:
        if not isinstance(d, dict):
            continue
        for x in list(d.get('stops') or []) + list(d.get('meals') or []):
            if isinstance(x, dict) and 'name' in x:
                nm = x.pop('name')
                if x.get('p') is None:
                    x['p'] = nm
        lk = d.get('look')
        if isinstance(lk, dict) and not gen:
            lk.pop('auto', None)
    return b


def load(brief, packs_dir):
    """찍힌 판의 브리프 → (brief, pd). 기본판은 가상 팩(도시 · 장소 칸)을 여기서 만든다."""
    from . import brief as _brief
    from .packdata import load as _load_pack
    packs = sorted(d for d in os.listdir(packs_dir) if os.path.isfile(os.path.join(packs_dir, d, 'compose.json')))
    _, pd, _ = _brief.normalize(reusable(brief), lambda pid: _load_pack(os.path.join(packs_dir, pid)), packs)
    return brief, pd


def _sigcfg(pd):
    c = pd.cfg.get('signals')
    return c if isinstance(c, dict) else {}


def _gen(pd):
    return bool((pd.meta or {}).get('generic'))


def _place(pd, key):
    return pd.places.get(key) if key else None


def _attr(pd, key):
    p = dict(_place(pd, key) or {})
    extra = (_sigcfg(pd).get('places') or {}).get(key)
    if isinstance(extra, dict):
        p.update(extra)
    return p


def _nm(pd, x):
    p = _place(pd, x.get('p')) or {}
    s = re.sub(r'\(.*?\)', '', p.get('name') or x.get('name') or '').strip() or (p.get('name') or x.get('name') or '')
    return cut(s, 18)


def _cat(pd, key):
    return (_place(pd, key) or {}).get('cat')


def _indoor(pd, key):
    p = _attr(pd, key)
    if not p:
        return False
    if isinstance(p.get('indoor'), bool) and (p['indoor'] or not _gen(pd)):
        return p['indoor']
    if re.search(INDOOR_KIND, str(p.get('kind') or '')):
        return True
    if re.search(INDOOR_HALL_KIND, str(p.get('kind') or '')) or \
            (str(p.get('kind') or '') == 'temple' and re.search(INDOOR_HALL_NAME, str(p.get('name') or ''), re.I)):
        return True      # 모스크 · 성당 · 궁전 — 안에서 보는 곳(261212 독립 검증: 이스탄불 「비 와요」에 아야소피아 · 술탄아흐메트 모스크를 뺌)
    return p.get('cat') in ('food', 'stay', 'hub')


def _needs(pd, key, what):
    p = _attr(pd, key)
    if not p:
        return False
    if isinstance(p.get('needs'), list):
        return what in p['needs']
    if _indoor(pd, key):
        return False
    if what == 'clear':
        return p.get('cat') == 'sun' or bool(re.search(VIEW_KIND, str(p.get('kind') or '')))
    if p.get('cat') in ('sun', 'nature'):
        return True
    return _gen(pd) and p.get('cat') not in ('food', 'stay', 'hub')


def _booked(pd, key):
    return 'TO-BOOK' in str((_place(pd, key) or {}).get('booking') or '')


def _w(pd, s):
    if s.get('w') is not None:
        return s['w']
    p = _place(pd, s.get('p'))
    return (pd.cfg.get('walk_default') or {}).get(p.get('cat'), 0) if p else 0


def _dates(brief):
    start = _dt.date.fromisoformat(brief['trip']['start'])
    return [start + _dt.timedelta(days=i) for i in range(len(brief['days']))]


def _star_day(brief, i):
    d = brief['days'][i]
    return brief['trip'].get('star') == i + 1 or ((d.get('look') or {}).get('level') == '★★')


def is_anchor(brief, i, s, pd):
    """안 지우는 곳 — 숙소 · 공항, 코디 장소, ★★ 날의 해 장면, 메모에 「꼭」, 끼니와 같은 곳, 예약한 곳."""
    d = brief['days'][i]
    p = _place(pd, s.get('p')) or {}
    if p.get('cat') in ('stay', 'hub'):
        return True
    if s.get('p') and (d.get('look') or {}).get('p') == s['p']:
        return True
    if '꼭' in (s.get('n') or ''):
        return True
    if p.get('cat') == 'sun' and _star_day(brief, i):
        return True
    if s.get('p') and any(m.get('p') == s['p'] for m in d['meals']):
        return True
    if is_ferry(d, s, pd, i + 1):
        return True
    return _booked(pd, s.get('p'))


def is_ferry(day, s, pd, n=1):
    """배를 타고 내리는 곳(페리 구간의 양 끝)인가 — 이 들름을 빼거나 그 구간을 택시로 바꾸면 물을 건너는 길이 끊긴다."""
    if s.get('m') == 'ferry':
        return True
    try:
        its, lg, _, _ = measure(day, pd, n)
    except Exception:
        return False
    for j, l in enumerate(lg):
        if l and l.get('mode') == 'ferry':
            for it in (its[j], its[j + 1]):
                if it['ts'] == s['t'] and ((s.get('p') and it['key'] == s['p']) or (not s.get('p') and it['name'] == s.get('name'))):
                    return True
    return False


def measure(day, pd, n=1):
    """→ (items, legs, 걸음 추정, 경고[]) — 조립과 같은 셈."""
    warns = []
    its = itinerary.merge_day(day, pd)
    lg = itinerary.legs(its, day, pd, warns.append, n)
    st, _ = itinerary.steps(its, lg, pd)
    return its, lg, st, warns


def _sun_times(pd, key, date):
    ll = (_place(pd, key) or {}).get('ll') or pd.cfg.get('center')
    if not ll:
        return None, None
    r = capsun.compute(ll[0], ll[1], date.isoformat(), pd.cfg.get('tz', 'UTC'))
    return tmin((r.get('sunset') or '')[:5]), tmin((r.get('civil_dusk') or '')[:5])


def _hours(pd, key):
    s = str((_place(pd, key) or {}).get('hours') or '')
    out = []
    for a, b in re.findall(r'(\d{1,2}:\d{2})\s*[–\-~]\s*(\d{1,2}:\d{2})', s):
        ta, tb = tmin(a), tmin(b)
        if ta is not None and tb is not None and tb > ta:
            out.append((ta, tb))
    return out


def _alt_add(day, k, v, front=False):
    rows = day.setdefault('alt', [])
    k, v = cut(k, 16), cut(v, 120)
    for r in rows:
        if r[0] == k:
            if v not in r[1]:
                r[1] = cut(r[1] + ' / ' + v, 120)
            return
    row = [k, v]
    if len(rows) >= 6:
        idx = [j for j, r in enumerate(rows) if not str(r[0]).startswith('비')]
        rows[idx[-1] if idx else -1] = row
    elif front:
        rows.insert(0, row)
    else:
        rows.append(row)


def _drop(day, s, pd, label, tail=''):
    """들르는 곳 하나를 빼서 그날 차선책 줄로."""
    day['stops'] = [x for x in day['stops'] if x is not s]
    _alt_add(day, label, '%s %s%s' % (_nm(pd, s), s['t'], (' — ' + tail) if tail else (' · ' + s['n']) if s.get('n') else ''))
    lk = day.get('look')
    if lk and lk.get('p') and lk['p'] == s.get('p') and not any(x.get('p') == s['p'] for x in day['stops'] + day['meals']):
        day['look'] = None


def _screen_add(day, idx, text, front=False):
    sc = day.get('screen') or ['—'] * 5
    old = sc[idx] if sc[idx] not in ('', '—') else ''
    if text in old:
        return
    sc[idx] = cut((text + ' · ' + old) if (front and old) else (old + ' · ' + text) if old else text, 120)
    day['screen'] = sc


BAD_WARN = ('모자람', '늦음', '빔')


def _new_bad(day, pd, n, before):
    """measure 경고 가운데 before 에 없던 시간 문제(모자람 · 늦음 · 빔)."""
    return [x for x in measure(day, pd, n)[3] if any(k in x for k in BAD_WARN) and x not in before]


def _rewrite_minutes(day, names, old, new):
    """날 제목 · 분위기 · 큰 장면 · 장면 줄 · 차선책에서 그 곳 이름 낱말이 든 조각의 「old분」 → 「new분」(시각 · 다른 숫자는 그대로)."""
    toks = _toks(names)
    rx = re.compile(r'(?<![\d:.])%d분' % old)

    def fix(text):
        if not isinstance(text, str) or not rx.search(text):
            return text
        parts = re.split(r'(,\s*|\s*(?:→|·)\s*|\s+/\s+)', text)
        for k in range(0, len(parts), 2):
            if any(w in parts[k] for w in toks):
                parts[k] = rx.sub('%d분' % new, parts[k])
        return ''.join(parts)
    for k in ('title', 'mood', 'big'):
        day[k] = fix(day.get(k))
    sc = day.get('screen')
    if isinstance(sc, list):
        day['screen'] = [fix(x) for x in sc]
    for r in day.get('alt') or []:
        if isinstance(r, list) and len(r) > 1:
            r[1] = fix(r[1])


GAP_MAX = 90                     # 앞 일정이 끝나고 다음 곳으로 떠나기까지 이보다 길게 비면 「빈 시간」
NEW_GAP = 60                     # 반영으로 새로 생긴 빈 시간은 이보다 길면 띠에 적는다(머묾을 줄여 생긴 69분이 숨지 않게)


def _gaps(day, pd, n, lim=GAP_MAX):
    """→ [(끝 분, 떠나는 분)] — 앞 곳(끼니 포함)이 끝나고 다음 곳으로 떠나기까지 lim 분 넘게 비는 자리."""
    try:
        its, lg, _, _ = measure(day, pd, n)
    except Exception:
        return []
    st = itinerary.stay_minutes(its, lg)
    out = []
    for j in range(len(its) - 1):
        l = lg[j]
        if not l or l.get('same') or st[j] is None:
            continue
        dep = l.get('dep') if l.get('dep') is not None else its[j + 1]['t']
        end = its[j]['t'] + st[j]
        if dep - end > lim:
            out.append((end, dep))
    return out


def _gap_worse(before, after):
    """빈 시간이 새로 생기거나 더 길어졌나."""
    long_ = lambda g: max([b - a for a, b in g] or [0])
    return len(after) > len(before) or long_(after) > long_(before)


FAR_WORDS = r'등대|정상|폭포'       # 걸어서 닿는 끝이 정해진 곳 — 걷기를 많이 줄이면 「○○까지」라고 적지 않는다
FAR_MIN = 30


def _note_walk(s, new_w, rest):
    """들름 글에 줄인 걷기를 적는다 — 「마을 거리 걷기」 → 「마을 거리 걷기 10분」(이미 걷는 말이 있으면 그 말에 분을 붙임)
    · 없으면 「걷기 10분」을 덧붙임 · 머묾이 걷기보다 30분 넘게 길면 「나머지는 쉬기」."""
    parts = [p for p in re.split(r'\s*·\s*', s.get('n') or '') if p.strip()]
    parts = [p for p in parts if not re.match(r'^(걷기 \d+분|나머지는 (쉬기|노을 보기))$', p)]
    parts = [re.sub(r'\s*\d+분$', '', p) if re.search(r'(걷기|산책)\s*\d+분$', p) else p for p in parts]
    k = next((j for j, p in enumerate(parts) if re.search(r'(걷기|산책)$', p)), None)
    if k is not None:
        parts[k] = '%s %d분' % (parts[k], new_w)
    else:
        parts.append('걷기 %d분' % new_w)
    if rest:
        parts.append(rest if isinstance(rest, str) else '나머지는 쉬기')
    s['n'] = cut(' · '.join(parts), 60)


SEA_SCENE = r'바닷가|바다|해변'


def _sun_scene(B, i, s, pd):
    """노을 장면 들름인가 — 해 장면 장소 · 메모에 노을 말 · 그날 코디(장면)가 이 곳이고 장면 이름에 노을 말."""
    day = B['days'][i]
    lk = day.get('look') or {}
    sc = day.get('screen') or ['']
    here = bool(s.get('p')) and lk.get('p') == s.get('p')
    return (_cat(pd, s.get('p')) == 'sun' or bool(re.search(SUN_WORDS, str(s.get('n') or '')))
            or (here and bool(re.search(SUN_WORDS, '%s %s' % (lk.get('title') or '', sc[0] or '')))))


def _scene_stop(B, i, s, pd):
    """그날 장면(코디) 자리이거나 노을 장면 들름인가."""
    return _sun_scene(B, i, s, pd) or (bool(s.get('p')) and (B['days'][i].get('look') or {}).get('p') == s.get('p'))


def _scene_end(B, i, s, pd):
    """노을 장면 들름의 머묾이 이보다 먼저 끝나면 안 되는 시각(분) — 일몰(판 머리의 ☾ 시각과 같은 셈).
    원래 일몰 전에 끝나던 들름이면 원래 끝. 노을 장면이 아니거나 일몰 뒤에 닿는 들름이면 None."""
    if not _sun_scene(B, i, s, pd) or not s.get('stay'):
        return None
    t = tmin(s['t'])
    ss, _ = _dusk(B, i, pd)
    if t is None or ss is None or t > ss:
        return None
    return min(t + s['stay'], ss)


def _trim_visit(B, i, s, pd, old_w):
    """걷기를 줄인 들름 s — 판이 같은 말을 하게 한다. (1) 글 속 「old_w분」을 새 걷기로 (2) 타임라인 줄에 걷기 분
    (3) 줄인 걷기만큼 머묾도 줄인다 — 도착 시각을 지키고 끝을 당기는 것이 먼저 · 코디 창(노을 사진 시각) 때문에 안 되면 도착을
    늦춘다(띠에 도착 시각을 적음) · 시간이 모자라거나 빈 시간이 새로 생기면 그만큼 덜 줄임
    (4) 끝이 정해진 길(등대 …)은 걷기가 짧아지면 「○○까지」를 「입구 쪽까지만」으로.
    배 타는 곳 · 숙소 · 공항은 시각 · 머묾 그대로. → (전 머묾, 후 머묾, 전 도착, 후 도착, 덧말) 또는 None(판에 안 보이는 곳)."""
    day = B['days'][i]
    new_w = s.get('w') or 0
    if new_w >= old_w:
        return None
    _rewrite_minutes(day, [_nm(pd, s)], old_w, new_w)
    if _cat(pd, s.get('p')) in ('stay', 'hub') or is_ferry(day, s, pd, i + 1):
        # 배 타는 곳 · 숙소 · 공항 — 시각 · 머묾은 그대로. 글은 띠와 같은 말을 하게: 「숙소까지 걷기」처럼 어디까지 걸어가는 말은
        # 짧아진 걷기로는 못 가므로 「숙소까지 택시」로(띠에도 적음) · 그 밖은 줄인 걷기 분을 붙인다
        n0 = str(s.get('n') or '')
        m = re.search(r'(\S+)까지\s*걷기(?:\s*\d+분)?', n0)
        if m and new_w < FAR_MIN:
            taxi = itinerary.mode_ko(pd, 'taxi')
            s['n'] = cut(n0.replace(m.group(0), '%s까지 %s' % (m.group(1), taxi)), 60)
            return (None, None, s['t'], s['t'], '%s까지는 %s' % (m.group(1), taxi))
        _note_walk(s, new_w, None)
        return None
    sunny = _sun_scene(B, i, s, pd)
    need = _scene_end(B, i, s, pd)           # 노을 장면 — 머묾이 일몰 전에 끝나지 않게
    here = bool(s.get('p')) and (day.get('look') or {}).get('p') == s.get('p')
    extra = _far_fix(B, i, s, pd, new_w)
    old = s.get('stay')
    t, t_was = tmin(s['t']), s['t']
    res = None
    if old:
        target = max(old - (old_w - new_w), min(old, max(new_w + 10, 20)))
        if old - target < 10:
            target = old             # 10분 안쪽 줄임은 하지 않는다(추위 · 더위와 같은 규칙 — 5분 줄임은 판만 어수선하게 함)
        lt = _look_win(day, s)
        before, g0 = measure(day, pd, i + 1)[3], _gaps(day, pd, i + 1)
        for stay in range(target, old - 9, 5):       # 줄여도 10분 넘게 — 5분만 줄이는 결과는 없다
            # 도착 그대로(끝을 당김) 먼저 · 안 되면 끝을 지키고 도착을 늦춤 — 노을 장면은 도착을 옮기지 않는다(골든아워를 놓치지 않게)
            for t1 in ((t,) if need is not None else (t, t + old - stay)):
                if lt and not (t1 <= lt[0] and t1 + stay >= min(lt[-1], t + old)):
                    continue                 # 코디 창이 들름 밖으로 나가면 그만큼은 못 줄임
                if need is not None and t1 + stay < need:
                    continue                 # 일몰 전에 끝나면 그만큼은 못 줄임
                s['t'], s['stay'] = hm(t1), stay
                if not _new_bad(day, pd, i + 1, before) and not _gap_worse(g0, _gaps(day, pd, i + 1)):
                    res = (old, stay, t_was, s['t'], extra)
                    break
            if res:
                break
        if not res:
            s['t'], s['stay'] = t_was, old
            res = (old, old, t_was, t_was, extra)
    long_rest = bool(res and res[1] - new_w >= 30 and not _indoor(pd, s.get('p')))
    # 남는 시간 — 노을 장면이면 노을 보기 · 코디(장면) 자리면 덧말 없음 · 그 밖은 쉬기
    _note_walk(s, new_w, ('나머지는 노을 보기' if sunny else None if here else '나머지는 쉬기') if long_rest else None)
    return res


def _look_win(day, s):
    """그날 코디가 이 들름 자리면 코디 시각 창 [시작 분(, 끝 분)] · 아니면 []."""
    lk = day.get('look') or {}
    if not s.get('p') or lk.get('p') != s.get('p'):
        return []
    return [tmin(x) for x in str(lk.get('t') or '').split('–') if tmin(x) is not None]


def _look_fit(day, pd, n):
    """코디 카드 시각을 그 들름에 실제로 있는 동안(도착 ~ 다음 곳으로 떠나는 시각) 안으로 — 뺀 곳의 옛 시각 · 다음 끼니와 겹치는 구간을 남기지 않는다.
    들름 안이면 그대로 둔다. → 바꿨으면 True."""
    lk = day.get('look')
    if not isinstance(lk, dict) or not lk.get('p') or not lk.get('t'):
        return False
    tt = [tmin(x) for x in str(lk['t']).split('–') if tmin(x) is not None]
    if not tt:
        return False
    try:
        its, lg, _, _ = measure(dict(day, look=None), pd, n)      # 코디 자리를 들름으로 끼워 넣지 않고 판의 들름만
    except Exception:
        return False
    wins, st = [], itinerary.stay_minutes(its, lg)
    for j, it in enumerate(its):
        if it['key'] != lk['p']:
            continue
        l_ = lg[j] if j < len(lg) else None
        dep = l_.get('dep') if l_ and not l_.get('same') and l_.get('dep') is not None else \
            (it['t'] + it['stay'] if it['stay'] else None)
        if dep is None and st[j]:
            dep = it['t'] + st[j]
        wins.append((it['t'], dep))
    if not wins:
        return False
    if any(a <= tt[0] and (b is None or (tt[0] < b and tt[-1] <= b)) for a, b in wins):
        return False
    a, b = min(wins, key=lambda w: (0 if (w[1] is None or tt[0] < w[1]) and w[0] <= tt[0] else 1, abs(w[0] - tt[0])))
    s0 = tt[0] if a <= tt[0] and (b is None or tt[0] < b) else a
    e0 = min(tt[-1], b) if (len(tt) > 1 and b is not None) else (tt[-1] if len(tt) > 1 else None)
    lk['t'] = hm(s0) + (('–' + hm(e0)) if e0 is not None and e0 - s0 >= 15 else '')
    return True


def _far_fix(B, i, s, pd, new_w):
    """끝이 정해진 길(등대 …)을 걷기가 짧아져 못 가는 들름 — 장면 이름 · 판단 줄 · 코디 제목 · 들름 글을 「입구 쪽」으로.
    걷기를 줄이는 모든 길(지침 · 걸음 상한 · 추위 · 더위)이 같이 쓴다. → 띠 덧말(「등대까지는 안 감」) 또는 ''."""
    day = B['days'][i]
    sunny = _sun_scene(B, i, s, pd)
    here = bool(s.get('p')) and (day.get('look') or {}).get('p') == s.get('p')
    far = re.findall(FAR_WORDS, ' '.join(str(x or '') for x in (s.get('n'), _nm(pd, s))))
    extra = ''
    if far and new_w < FAR_MIN:
        # 끝이 정해진 길(등대 …)까지 안 간다 — 장면 이름은 「장소 + 노을」로 · 판단 줄은 무엇을 할지 · 바닷가 같은 끝 말은 걷는다
        rx = re.compile(r'(%s)\s*(?:까지|길)' % '|'.join(sorted(set(far))))
        scene_nm = cut('%s %s' % (_short(pd, s.get('p')), '노을' if sunny else '입구 쪽 산책'), 30)
        sp = lambda v: re.sub(r'\s+', ' ', v).strip()
        fix = lambda v: sp(rx.sub('입구 쪽', v)) if isinstance(v, str) else v
        for k in ('title', 'mood'):
            day[k] = fix(day.get(k))
        if rx.search(str(day.get('big') or '')):
            day['big'] = scene_nm
        sc = day.get('screen')
        if isinstance(sc, list) and sc:
            sc = list(sc)
            for k in range(len(sc)):
                if not isinstance(sc[k], str):
                    continue
                if k == 0 and here and (rx.search(sc[k]) or re.search(SEA_SCENE, sc[k])):
                    sc[k] = scene_nm
                elif k == 1:
                    sc[k] = sp(rx.sub('입구 근처에서 노을 보기' if sunny else '입구 근처만 걷기', sc[k]))
                else:
                    sc[k] = fix(sc[k])
            day['screen'] = sc
        lk = day.get('look')
        if here and lk and lk.get('title') and (rx.search(lk['title']) or re.search(SEA_SCENE, lk['title'])):
            lk['title'] = scene_nm
        parts = []
        for p in re.split(r'\s*·\s*', s.get('n') or ''):
            p = sp(re.sub(r'(%s)\s*' % SEA_SCENE, '', p))
            if p and p not in far:
                parts.append(p)
        s['n'] = ' · '.join(parts)
        extra = '%s까지는 안 감' % far[0]
    return extra


def _forget_dropped(day, pd, names, n=1):
    """뺀 곳(지침 · 걸음 상한)을 말하는 날 제목 · 분위기 · 큰 장면 · 장면 줄 · 차선책 조각을 걷는다.
    그날 남은 곳 이름에도 있는 낱말(「프리몬트 동네」를 빼도 남는 「프리몬트 브루어리」)은 보지 않는다.
    제목이 다 걷히면 분위기 줄 → 큰 장면 순으로 채운다. 「비」 줄이 다 걷히면 걷는 곳을 이미 뺐다고 적는다(줄은 남김)."""
    left = [_nm(pd, x) for x in day['stops'] + day['meals'] if x.get('p')]
    toks = _toks(names) - _toks(left)
    if not toks:
        return
    pred = lambda p: any(w in p for w in toks)
    sc = day.get('screen') or ['—'] * 5
    for k in range(len(sc)):
        if isinstance(sc[k], str) and any(pred(p) for p in re.split(SEP, sc[k])):
            sc[k] = _swap_text(sc[k], pred) or '—'
    day['screen'] = sc
    nostar = lambda x: re.sub(r'\s*[★☆]+\s*$', '', str(x or ''))
    title0, mood0, big0 = str(day.get('title') or ''), str(day.get('mood') or ''), str(day.get('big') or '')
    m2 = _retext(mood0, pred)
    b2 = _swap_text(big0, pred) if pred(big0) else big0
    t2 = _retext(title0, pred)
    if t2 != title0 and not t2:
        star = (re.search(r'\s*[★☆]+\s*$', title0) or [''])[0]
        up = nostar(m2 or b2) or cut(' · '.join(left[:2]), 30)
        t2 = (up + star) if up else title0
        if nostar(m2) == nostar(t2):
            m2 = ''
    if b2 != big0 and not b2:
        b2 = nostar(t2)
    day['title'], day['big'] = t2, b2
    if m2 != mood0:
        day['mood'] = m2 or ('걷기는 줄인 날' if nostar(b2) == nostar(t2) else b2)
    rows, rain_new = [], None
    # 「숲길 대신 마을 거리 카페」 — 뺀 곳은 「대신」 앞에만 있으면 그 앞말만 걷는다(남은 곳의 비 대안은 그대로 살림)
    unpre = lambda p: (lambda m: m.group(2) if m and pred(m.group(1)) and not pred(m.group(2)) else p)(
        re.match(r'^(.*?)\s+(?:대신|빼고)\s+(.+)$', p))
    for r in day.get('alt') or []:
        if r[0] in ('기운 나면', '시간 되면', '해 진 뒤', '예약', '빈 시간') or not pred(str(r[1])):
            rows.append(r)
            continue
        v = _swap_text(' · '.join(unpre(p) for p in re.split(r'\s*·\s*', str(r[1]))), pred)
        if str(r[0]).startswith('비'):
            if not v and not _outside_left(day, pd, n):
                v = '걷는 곳은 이미 뺀 날 — 일정 그대로'
            rain_new = v
        if v:
            rows.append([r[0], v])
    day['alt'] = rows
    if rain_new is not None:         # 머리 칸 「비」 · 비 판정 · 차선책 「비」 줄이 한 글을 말하게
        sc = day.get('screen') or ['—'] * 5
        sc[4] = cut(('비 와도 그대로' if '이미 뺀 날' in rain_new else '비 오면 ' + rain_new) if rain_new else '—', 120)
        day['screen'] = sc


def _outside_left(day, pd, n=1):
    """그날 바깥을 걷는 들름이 남았나(숙소 · 공항 · 배 타는 곳 · 실내는 셈에서 뺌)."""
    return any(_cat(pd, s.get('p')) not in ('stay', 'hub', 'food') and not is_ferry(day, s, pd, n) and not _indoor(pd, s.get('p'))
               and _w(pd, s) > 0 for s in day['stops'])


WALK_WHY = r'\s*(걷고 난 뒤|걸은 뒤|많이 걸은 날|걷는 날)\s*'


def _after_cut(B, i, pd, day0, gone):
    """걷기를 줄이거나 곳을 뺀 날의 뒷정리 → 띠에 덧붙일 조각[].
    (1) 뺀 곳 때문에 끼니 머묾(다음 곳까지 · 90분까지)이 바뀌면 원래 머묾으로 고정 — 띠에 없는 변화를 만들지 않음
    (2) 끼니 이유가 뺀 걷기를 전제하면(「걷고 난 뒤」) 그 말을 걷는다 (3) 새로 생긴 60분 넘는 빈 시간은 「빈 시간」 줄과 띠에."""
    day = B['days'][i]
    try:
        its0, lg0, _, _ = measure(day0, pd, i + 1)
        st0 = itinerary.stay_minutes(its0, lg0)
        its1, lg1, _, _ = measure(day, pd, i + 1)
        st1 = itinerary.stay_minutes(its1, lg1)
    except Exception:
        return []
    was = {(it['key'], it['ts']): v for it, v in zip(its0, st0) if it['meal'] is not None and it['key']}
    for it, v in zip(its1, st1):
        k = (it['key'], it['ts'])
        if it['meal'] is not None and k in was and was[k] and v != was[k] and it['stay'] is None:
            pin = next((s for s in day['stops'] if s.get('p') == it['key'] and s['t'] == it['ts']), None)
            if pin is None:
                day['stops'].append({'t': it['ts'], 'p': it['key'], 'name': None, 'n': '', 'stay': was[k], 'w': None, 'm': None})
            else:
                pin['stay'] = was[k]
    for m in day['meals']:
        why = str(m.get('why') or '')
        if re.search(WALK_WHY, why):
            rest = re.sub(WALK_WHY, ' ', why).strip()
            m['why'] = cut('쉬어 가며 ' + rest if rest else '쉬어 가며 든든하게', 90)
    return _gap_note(B, i, pd, day0, gone)


def _gap_note(B, i, pd, day0, gone=False):
    """새로 생긴(NEW_GAP 분 넘는) 빈 시간 → 차선책 「빈 시간」 줄 + 띠 조각[](구간마다)."""
    day = B['days'][i]
    g0, g1 = _gaps(day0, pd, i + 1, NEW_GAP), _gaps(day, pd, i + 1, NEW_GAP)
    new = [g for g in g1 if g not in g0]
    if not new:
        return []
    # 앞 반영의 띠가 알린 빈 시간이 판에 그대로 남아 있으면 줄에서도 지우지 않는다(연달아 반영할 때) — 띠 조각은 이번에 새로 생긴 것만
    told = set(re.findall(r'(\d{1,2}:\d{2})–(\d{1,2}:\d{2})', ' '.join(str(r[1]) for r in day.get('alt') or [] if r and r[0] == '빈 시간')))
    kept = [g for g in g1 if g not in new and (hm(g[0]), hm(g[1])) in told]
    txt = ' / '.join('%s–%s' % (hm(a), hm(b)) for a, b in sorted(kept + new))
    rows = [r for r in day.get('alt') or [] if r[0] != '빈 시간']
    k = next((j for j, r in enumerate(rows) if r[0] == '기운 나면'), len(rows))
    rows.insert(k, ['빈 시간', cut('%s 자유 시간%s' % (txt, ' · 기운 나면 아래 곳으로' if gone and k < len(rows) else ''), 120)])
    while len(rows) > 6:      # 6줄이 넘으면 「빈 시간」 · 「비」 말고 맨 뒤 줄부터 뺀다(방금 넣은 빈 시간이 잘리지 않게)
        j = max(i for i, r in enumerate(rows) if r[0] not in ('빈 시간', '비'))
        rows.pop(j)
    day['alt'] = rows
    # 띠 조각은 구간마다 하나 — 「09:40–11:34 / 13:10–15:56」을 한 조각에 두면 접거나 펼칠 때 「 / 」에서 갈라져 시각만 떨어진다
    return ['%s–%s 자유 시간' % (hm(a), hm(b)) for a, b in new]


def _hide_new_tags(day, pd, keys0):
    """비가 아닌 반영(연기 · 안개로 안 보임)으로 바꿔 넣은 곳이 가진 제철 꼬리표(「계절풍 비」 같은)는 그날 머리에 새로 달지 않는다
    — 띠에 없는 곁변화를 만들지 않게 그날 머리 꼬리표는 바꾸기 전 장소들 것만."""
    had = {sid for k in keys0 if k for sid in (_place(pd, k) or {}).get('season') or []}
    hide = sorted({sid for x in day['stops'] for sid in (_place(pd, x.get('p')) or {}).get('season') or [] if sid not in had})
    if hide:
        day['notag'] = hide


CHECKIN = 15 * 60                # 이른 체크인이라도 이 시각 앞으로는 당기지 않는다(원래 더 이른 시각이면 그대로)


def _early_checkin(B, i, pd, s, floor=None):
    """숙소 들름 s 를 앞 일정이 끝나고 닿는 대로 당긴다(10분 단위 · 15:00 앞으로는 안 당김 · 시간 문제가 새로 생기면 그대로).
    floor = 이 시각 앞으로는 못 닿음(늦어진 동안). → (전 시각, 후 시각) 또는 None."""
    day = B['days'][i]
    its, lg, _, w0 = measure(day, pd, i + 1)
    k = next((j for j, it in enumerate(its) if it['key'] == s.get('p') and it['ts'] == s['t']), None)
    if not k:
        return None
    prev = its[k - 1]
    end = prev['t'] + (prev['stay'] if prev['stay'] is not None else (itinerary.MEAL_CAP if prev['meal'] is not None else 30))
    cur = tmin(s['t'])
    tgt = max(end + ((lg[k - 1] or {}).get('minutes') or 0), min(cur, CHECKIN), floor or 0)
    tgt = -(-tgt // 10) * 10
    if tgt > cur - 20:
        return None
    was = s['t']
    s['t'] = hm(tgt)
    if _new_bad(day, pd, i + 1, w0):
        s['t'] = was
        return None
    return was, s['t']


def _wdef(pd, key):
    """그 곳 종류의 기본 걷기 분(없으면 None) — 바꿔 넣은 곳을 「걷는 곳」으로 적어 무릎 안내가 알게."""
    w = (pd.cfg.get('walk_default') or {}).get(_cat(pd, key), 0) if key else 0
    return w or None


def _taxi_leg(day, its, j, pd):
    """구간 j(items[j] → items[j+1])를 걷지 않게 — 닿는 곳의 수단을 택시로. 못 바꾸면 False.
    300m 안 · 같은 건물 안은 늘 걸어서(판을 처음 짤 때 규칙과 같게 — 걸음 상한 · 지침 어느 길로 와도 160m 「택시 ≈4분」 없음)."""
    a, b = its[j], its[j + 1]
    la, lb = (a['place'] or {}).get('ll'), (b['place'] or {}).get('ll')
    if (capgeo.haversine_km(la, lb) <= itinerary.KEEP_WALK_KM) if (la and lb) else itinerary._inside(a, b):
        return False
    for s in day['stops']:
        if s['t'] == b['ts'] and ((s.get('p') and s['p'] == b['key']) or (not b['key'] and s.get('name') == b['name'])):
            if s.get('m') == 'taxi':
                return False
            s['m'] = 'taxi'
            return True
    if b['key'] and b['meal'] is not None:           # 끼니로 가는 구간 — 같은 곳 · 같은 시각의 들름 칸으로 수단을 준다
        day['stops'].append({'t': b['ts'], 'p': b['key'], 'name': None, 'n': '', 'stay': None, 'w': None, 'm': 'taxi'})
        return True
    return False


def _word_re(words):
    pats = []
    for w in words:
        w = str(w or '').strip()
        if not w:
            continue
        if len(w) == 1 and re.match(r'[가-힣]', w):
            no = ONE_NOT.get(w)
            pats.append(r'(?<![가-힣])%s%s(?=$|[^가-힣]|%s)' % (re.escape(w), ('(?!%s)' % no) if no else '', ONE_TAIL))
        else:
            pats.append(re.escape(w))
    return re.compile('|'.join(pats) or r'(?!)', re.I)


def synonyms(pd, what):
    """재료 낱말 → [낱말 + 동의어] (기본 사전 + 팩 사전)."""
    out = [what]
    for src in (SYNONYMS, _sigcfg(pd).get('synonyms') or {}):
        for k, vs in src.items():
            group = [k] + [v for v in vs if isinstance(v, str)]
            if what in group:
                out += [x for x in group if x not in out]
    return out


def _meal_text(pd, m):
    d = ((pd.foods.get(m.get('dish')) or {}).get('dish') or {}) if (m.get('dish') and not m.get('dish_auto')) else {}
    return ' '.join(str(x) for x in [m.get('dish_name'), m.get('title'), d.get('zh'), d.get('ko')] + list(m.get('must') or []) if x)


# ---------------------------------------------------------------- normalize
def _kind_of(raw, pd):
    k = str(raw.get('kind') or raw.get('type') or '').strip().lower()
    alias = dict(ALIAS)
    alias.update({str(a).lower(): b for a, b in (_sigcfg(pd).get('alias') or {}).items() if isinstance(b, str)})
    if k in alias:
        return alias[k]
    txt = ' '.join(str(raw.get(x) or '') for x in ('kind', 'what', 'quote')).lower()
    for kind, pat in HINTS:
        if re.search(pat, txt):
            return kind
    return 'other'


def _find_stop(brief, pd, what, days, pred=None):
    """what 낱말이 이름 · 현지 표기 · 동네 · 메모에 든 첫 들름 → (날 index, stop)."""
    w = fold(what)
    if not w:
        return None
    for i in days:
        for s in sorted(brief['days'][i]['stops'], key=lambda x: x['t']):
            p = _place(pd, s.get('p')) or {}
            hay = fold(' '.join(str(x or '') for x in (p.get('name'), s.get('name'), p.get('zh'), p.get('area'), s.get('n'))))
            if w in hay and (pred is None or pred(i, s)):
                return i, s
    return None


def _find_meal(brief, pd, words, days):
    rx = _word_re(words)
    for i in days:
        for j, m in sorted(enumerate(brief['days'][i]['meals']), key=lambda x: x[1]['t']):
            if rx.search(_meal_text(pd, m)):
                return i, j
    return None


def normalize(raw_signals, brief, pd, now=None):
    """모델이 준 신호(dict · list · JSON 글) → [sig] (≤3).
    sig = {kind, day(1부터|None), at('HH:MM'|None), what, target, minutes, level, cap, quote, understood}."""
    raw = [({'quote': r} if isinstance(r, str) else r) for r in unpack(raw_signals)]
    raw = [r for r in raw if isinstance(r, dict)]
    N = len(brief['days'])
    dates = _dates(brief)
    lnow = _local_now(now, pd)
    today_i = (lnow.date() - dates[0]).days if lnow and dates[0] <= lnow.date() <= dates[-1] else None
    pre_trip = today_i is None and (lnow is None or lnow.date() < dates[0])      # 출발 전(또는 지금을 모름)
    out = []
    for r in raw:
        if len(out) >= MAX_SIGNALS:
            out[-1]['more'] = len(raw) - MAX_SIGNALS          # 넘친 요청 수 — apply 가 notes 에 적는다
            break
        kind = _kind_of(r, pd)
        quote = clean_quote(r.get('quote'))
        tg = r.get('target') if isinstance(r.get('target'), dict) else {}
        what = _word(r.get('what') or tg.get('dish') or tg.get('place') or tg.get('meal') or '')
        sig = {'kind': kind, 'day': None, 'at': _hhmm(r.get('at')), 'what': what,
               'target': {k: _word(v, 30) for k, v in tg.items() if k in ('meal', 'place', 'dish') and v},
               'minutes': None, 'level': None, 'cap': None, 'quote': quote, 'understood': ''}
        if kind == 'other':
            sig['understood'] = '%s — 아직 자동으로 고치지 못하는 요청' % (_word(r.get('kind'), 16) or '알 수 없는 요청')
            out.append(sig)
            continue
        if kind in LATER:
            sig['understood'] = '%s — 아직 자동으로 고치지 못하는 요청' % KIND_KO.get(kind, kind)
            out.append(sig)
            continue
        # 날: 준 값 → 여행 중이면 오늘 · 지금 → what 이 맞는 칸 → 종류별 기본.
        # 준 값을 못 읽으면(여행 밖 숫자 · 지금을 모르는데 「오늘」) 다른 날로 짐작하지 않는다 — bad 로 두고 apply 가 고치지 않는다.
        dv = r.get('day')
        day, bad, out_n = None, None, None
        if isinstance(dv, str) and dv.strip().lower() in ('today', '오늘', 'now', '지금'):
            day = today_i + 1 if today_i is not None else None
            bad = None if day else '오늘이 며칠째인지 모름'
        elif isinstance(dv, str) and dv.strip().lower() in ('tomorrow', '내일'):
            day = today_i + 2 if today_i is not None and today_i + 1 < N else None
            bad = None if day else '내일이 며칠째인지 모름'
        elif dv not in (None, '') and not isinstance(dv, bool):
            n = _int(dv)
            day = n if n is not None and 1 <= n <= N else None
            if day is None:
                out_n = n if n is not None and -999 < n < 9999 else None
                bad = ('%d일은 이 여행(%d일) 밖' % (n, N)) if out_n is not None else '며칠째인지 못 읽음'
        if bad:
            sig['day'] = out_n                             # 여행 밖 숫자는 그대로 둔다 — apply 가 「여행 밖」으로 돌려준다
            sig['bad_day'] = bad
            if kind == 'tired':
                sig['level'] = max(1, min(3, _int(r.get('level')) or 1))
            sig['understood'] = '%s — %s' % (KIND_KO.get(kind, kind), bad)
            out.append(sig)
            continue
        given = day is not None
        if day is None and today_i is not None and kind != 'steps':
            day = today_i + 1
            if sig['at'] is None:
                sig['at'] = hm(lnow.hour * 60 + lnow.minute)
        span = [day - 1] if day else list(range(N))
        if kind == 'tired':
            lv = _int(r.get('level'))
            if lv is None:
                q = (quote or '') + ' ' + what
                # 부사 없는 「지치셨어」는 2 — 1이면 걷기 5분 줄이기뿐이라 바뀐 것이 안 보임(261211 독립 검증 4차) · 「조금 · 살짝」만 1
                lv = 3 if re.search(r'못 걷|녹초|더는|도저히|완전|많이|너무|엄청|진짜', q) else 1 if re.search(r'조금|살짝|약간|좀', q) else 2
            sig['level'] = max(1, min(3, lv))
            if day is None:
                hit = _find_stop(brief, pd, what, span) if what else None
                if hit:
                    day = hit[0] + 1
                else:                                  # 가장 많이 걷는 날(동점이면 앞 날)
                    st = [measure(d, pd, i + 1)[2] for i, d in enumerate(brief['days'])]
                    day = st.index(max(st)) + 1
                    sig['assumed'] = True
            # 서버가 날을 골랐으면 ⚠ 가정(261212 독립 검증: 「엄마가 지치셨어」에 2일을 바꿨는데 어느 날인지 · 가정 표시가 없음)
            sig['understood'] = '%d일%s · 지침(강도 %d)%s' % (day, (' %s 뒤' % sig['at']) if sig['at'] else '', sig['level'],
                                                         ' · ⚠ 가정: 날을 안 줘 가장 많이 걷는 날' if sig.get('assumed') else '')
        elif kind == 'steps':
            cap = _cap(r.get('cap')) or _cap(r.get('steps')) or _cap(r.get('value')) or _cap(r.get('what')) or _cap(r.get('minutes')) \
                or _cap(quote)
            sig['cap'] = cap if cap and 1000 <= cap <= 40000 else None
            sig['what'] = ''
            sig['understood'] = ('%s하루 걸음 상한 %s보' % (('%d일 · ' % day) if day else '', _n(sig['cap']))) if sig['cap'] \
                else '걸음 상한 — 몇 보인지 못 읽음'
        elif kind == 'dislike':
            if not what and quote:
                for k in sorted(set(SYNONYMS) | set(_sigcfg(pd).get('synonyms') or {})):
                    if _word_re([k]).search(quote):
                        what = sig['what'] = k
                        break
            if what and not re.fullmatch(r'[가-힣A-Za-z0-9\u3040-\u30ff\u4e00-\u9fff ·]{1,12}', what):
                what = sig['what'] = ''                    # 낱말 꼴이 아닌 글(문장 · 기호)은 재료로 받지 않는다
            if what:
                hit = _find_meal(brief, pd, synonyms(pd, what), span)
                # 그 요리가 나온 끼니를 「방금 먹은 끼니」로 보는 것은 여행 중이거나 · 날/시각을 직접 줬거나 · (지금을 모를 때) 먹고 난 말투일 때만
                ate = given or _hhmm(r.get('at')) is not None or (lnow is None and bool(re.search(PAST_CUE, quote or '')))
                if hit and today_i is not None and not given:
                    mt = brief['days'][hit[0]]['meals'][hit[1]]['t']
                    if sig['at'] is None or mt <= sig['at']:
                        sig['src'] = [hit[0], hit[1]]
                elif hit and ate:
                    sig['src'] = [hit[0], hit[1]]
                    day = hit[0] + 1
                    if _hhmm(r.get('at')) is None:
                        sig['at'] = brief['days'][hit[0]]['meals'][hit[1]]['t']
            if day is None:
                day = 1
            sig['understood'] = ('%s 빼기 — %s' % (what, ('%d일 %s 뒤 끼니부터' % (day, sig['at'])) if sig['at'] else
                                                  ('%d일 끼니부터' % day) if day > 1 else '모든 끼니에서')) if what \
                else '입에 안 맞음 — 무엇인지 못 읽음'
        elif kind == 'view_blocked':
            pred = lambda i, s: _needs(pd, s.get('p'), 'clear')
            if day is None:
                hit = (_find_stop(brief, pd, what, span, pred) if what else None) or _first(brief, span, pred)
                day = hit[0] + 1 if hit else None
            sig['smoke'] = bool(re.search(SMOKE, (quote or '') + ' ' + what + ' ' + str(r.get('kind') or ''), re.I))
            sig['understood'] = ('%d일%s · 시야가 막힘%s' % (day, (' %s 뒤' % sig['at']) if sig['at'] else '',
                                                        ' (연기)' if sig['smoke'] else '')) if day else '시야가 막힘 — 해당하는 곳 없음'
        elif kind == 'delay':
            mins = _minutes(r.get('minutes'))
            if mins is None:
                mins = _minutes(quote) if quote and re.search(r'시간|분|min|h', quote) else None
            sig['minutes'] = mins if mins and 5 <= mins <= 600 else None
            hit = _find_stop(brief, pd, what, span) if what else None
            if hit and (today_i is None or given):
                day = hit[0] + 1
                if _hhmm(r.get('at')) is None:
                    sig['at'] = hit[1]['t']
            if not sig['minutes']:
                sig['understood'] = '늦어짐 — 몇 분인지 못 읽음'
            elif day is None:                              # 어느 날인지 알 길이 없으면 1일로 짐작하지 않는다
                sig['bad_day'] = '어느 날인지 못 정함'
                sig['understood'] = '%s 늦어짐 — 어느 날인지 못 정함' % dur(sig['minutes'])
            else:
                sig['understood'] = '%d일%s 일정 %s 늦어짐' % (day, (' %s 뒤' % sig['at']) if sig['at'] else '', dur(sig['minutes']))
        elif kind == 'weather':
            sig['what'] = weather_kind(what, quote, r.get('kind'))
            if day is None and pre_trip:
                # 출발 전 · 날을 안 준 「비 와요」 — 바깥 일정이 가장 많은 날(동점이면 앞 날)로 가정하고 ⚠ 가정 한 줄(261211 독립 검증 4차:
                # 지시문은 「날을 비우면 서버가 추론」인데 날씨는 늘 applied:false)
                outs = [sum(1 for s_ in d_['stops'] if s_.get('p') and not _indoor(pd, s_['p'])) for d_ in brief['days']]
                if max(outs or [0]) > 0:
                    day = outs.index(max(outs)) + 1
                    sig['assumed'] = True
            if day is None:
                sig['bad_day'] = '어느 날인지 못 정함'
                sig['understood'] = '날씨(%s) — 어느 날인지 못 정함' % sig['what']
            else:
                sig['understood'] = '%d일%s · 날씨(%s)%s' % (day, (' %s 뒤' % sig['at']) if sig['at'] else '', sig['what'],
                                                           ' · ⚠ 가정: 날을 안 줘 바깥 일정이 가장 많은 날' if sig.get('assumed') else '')
        sig['day'] = day
        out.append(sig)
    return out


def weather_kind(what, quote=None, kind=None):
    """날씨 종류(비 · 눈 · 바람 · 추위 · 더위) — what 낱말이 먼저, 못 정하면 손님 말, 그다음 종류 칸. 못 정하면 비."""
    w = str(what or '').strip().lower()
    if w in WEATHER_WORD:
        return WEATHER_WORD[w]
    for txt in (w, str(quote or '').lower(), str(kind or '').strip().lower()):
        if txt in WEATHER_WORD:
            return WEATHER_WORD[txt]
        for k, pat in WEATHER:
            if txt and re.search(pat, txt):
                return k
    return '비'


def _first(brief, days, pred):
    for i in days:
        for s in sorted(brief['days'][i]['stops'], key=lambda x: x['t']):
            if pred(i, s):
                return i, s
    return None


# ---------------------------------------------------------------- 규칙
def _after(day, at):
    a = tmin(at) if at else None
    return [s for s in day['stops'] if a is None or (tmin(s['t']) or 0) >= a]


def _stay_key(brief, i):
    st = brief['trip'].get('stay') or []
    return st[min(i, len(st) - 1)] if st else None


def _scene_keep(B, i, s, pd, st):
    """장면 들름인데 머묾을 바꾸지 않았으면 띠 덧말을 「(노을까지 머묾)」으로 — 맨 앞에 「그대로」를 싣지 않게."""
    if st and st[0] is not None and st[1] == st[0] and _scene_stop(B, i, s, pd):
        return tuple(st[:5]) + ('(%s까지 머묾)' % ('노을' if _scene_end(B, i, s, pd) is not None else '사진 시각'),)
    return st


REST_KIND = r'(?<![a-z])(?:onsen|spa|sauna|baths|bathhouse|hot ?springs?)(?![a-z])|온천|스파(?!게)|대욕장|노천탕|찜질|사우나|족욕|목욕탕|温泉|スパ(?!ゲ)|銭湯|足湯'


def _restful(pd, s):
    """쉬러 가는 곳인가(온천 · 스파 · 찜질 · 숙소 쉼). kind는 모델이 잘못 붙이기도 해서 이름 · 현지명 · 메모까지 본다."""
    if (s.get('n') or '').strip() in ('쉼', '휴식', '숙소 쉼'):
        return True
    p = _place(pd, s.get('p')) or {}
    a = _attr(pd, s.get('p')) or {}
    hay = ' '.join(str(x or '') for x in (s.get('name'), s.get('n'), p.get('name'), p.get('local'), p.get('kind'),
                                          a.get('name'), a.get('local'), a.get('kind'), s.get('p')))
    return bool(re.search(REST_KIND, hay, re.I))


def _r_tired(B, sig, pd):
    i, lvl = sig['day'] - 1, sig['level'] or 1
    day = B['days'][i]
    day0 = copy.deepcopy(day)
    at = tmin(sig['at']) if sig['at'] else None
    walks, big = [], []              # 걷기 줄인 조각 · 뺀 곳 · 쉼 같은 큰 조각(띠에서 앞에 — 잘려도 큰 변화는 보이게)
    orig_w = {id(s): _w(pd, s) for s in day['stops']}
    cut_rows = []
    for s in sorted(_after(day, sig['at']), key=lambda x: x['t']):
        # 배 타는 곳 · 숙소 · 공항은 걸어야 타고 내린다 — 걷기를 줄였다고 적지 않는다(구간은 아래에서 택시로)
        if orig_w[id(s)] > 10 and _cat(pd, s.get('p')) not in ('stay', 'hub') and not is_ferry(day, s, pd, i + 1):
            cut_rows.append((_nm(pd, s), orig_w[id(s)], 10, s))
            s['w'] = 10
    its, lg, _, w0 = measure(day, pd, i + 1)
    n = 0
    for j, l in enumerate(lg):
        if l and l['mode'] == 'walk' and (l['minutes'] or 0) > 10 and (at is None or its[j + 1]['t'] >= at):
            n += 1 if _taxi_leg(day, its, j, pd) else 0
    if n:
        walks.insert(0, '걷는 구간 %d곳 → %s' % (n, itinerary.mode_ko(pd, 'taxi')))
    if day.get('opt'):
        day['opt'] = ''
        big.append('선택 일정 → 뺌')
    dropped = 0
    if lvl >= 2:
        # 온천 · 스파 · 숙소 쉼은 지친 몸을 푸는 곳 — 지쳤다고 빼지 않는다
        pool = [s for s in _after(day, sig['at']) if not is_anchor(B, i, s, pd) and not _restful(pd, s)]
        pool.sort(key=lambda s: (-orig_w[id(s)], -(tmin(s['t']) or 0), s.get('p') or s.get('name') or ''))
        for s in (pool[:1] if lvl == 2 else sorted(pool, key=lambda s: s['t'])):
            big.append('%s → 뺌(기운 나면 다시)' % _nm(pd, s))
            _drop(day, s, pd, '기운 나면')
            dropped += 1
        if not pool:
            big.append('더 뺄 곳은 없음(꼭 가는 곳만 남음)')
    # 저녁 앞이 90분 넘게 비면 숙소에서 쉼
    rested = False
    sk = _stay_key(B, i)
    its, lg, _, w0 = measure(day, pd, i + 1)
    din = next((x for x in reversed(its) if x['meal'] is not None and x['t'] >= 17 * 60), None)
    home = sk and (any(s.get('p') == sk for s in day['stops']) or (i > 0 and _stay_key(B, i - 1) == sk))
    if din and home and din['key'] != sk:
        k = its.index(din)
        prev = its[k - 1] if k else None
        if prev and prev['key'] != sk:
            end = prev['t'] + (prev['stay'] if prev['stay'] is not None else 60)
            t0 = max(end + 20, at or 0, din['t'] - 105)
            if din['t'] - end >= 90 and t0 + 60 + 20 <= din['t']:
                rest = {'t': hm(t0), 'p': sk, 'name': None, 'n': '쉼', 'stay': 60, 'w': None,
                        'm': 'taxi' if (day.get('move') or 'taxi') == 'walk' else None}
                day['stops'].append(rest)
                w1 = measure(day, pd, i + 1)[3]
                if any('모자람' in x for x in w1 if x not in w0):
                    day['stops'] = [x for x in day['stops'] if x is not rest]
                else:
                    big.append('저녁 앞 빈 시간 → 숙소 쉼 60분(%s)' % rest['t'])
                    rested = True
    later = False
    if lvl >= 3 and i + 1 < len(B['days']):
        nd = B['days'][i + 1]
        seq = sorted([('s', s) for s in nd['stops']] + [('m', m) for m in nd['meals']], key=lambda x: x[1]['t'])
        if len(seq) >= 2:
            k0, first = seq[0]
            t1 = tmin(first['t']) + 60
            room = tmin(seq[1][1]['t']) - ((first.get('stay') or 0) if k0 == 's' else 45)
            fixed = _cat(pd, first.get('p')) == 'hub' or (k0 == 'm' and _booked(pd, first.get('p')))
            if not fixed and t1 <= room:
                wa, was = measure(nd, pd, i + 2)[3], first['t']
                first['t'] = hm(t1)
                if any(('모자람' in x or '늦음' in x) for x in measure(nd, pd, i + 2)[3] if x not in wa):
                    first['t'] = was
                else:
                    big.append('%d일 첫 일정 %s → %s' % (i + 2, was, hm(t1)))
                    later = True
    if dropped:
        _forget_dropped(day, pd, [x.split(' → ')[0] for x in big if '→ 뺌' in x], i + 1)
    rows, scene = [], []
    for nm, a, b, s in cut_rows:                 # 뺀 곳의 걷기 줄임은 적지 않음 · 남은 곳은 머묾 · 글도 같이
        if any(x is s for x in day['stops']):
            hot = _scene_stop(B, i, s, pd)
            st = _scene_keep(B, i, s, pd, _trim_visit(B, i, s, pd, a))
            (scene if hot and st and st[0] is not None else rows).append((nm, a, b, st) if st else (nm, a, b))
    walks += _walk_frags(rows)
    sw = _walk_frags(scene)
    frags = sw + big + walks       # 장면 들름의 변경은 맨 앞 — 「그 밖에 N건」으로 접히지 않게
    if not (dropped or rested or later or walks or sw or any('선택 일정' in x for x in big)):
        rest = list(dict.fromkeys(_nm(pd, s) for s in _after(day, sig['at']) if _restful(pd, s)
                                  and _cat(pd, s.get('p')) not in ('stay', 'hub')))
        if rest:   # 다시 짜는 판에서도 쉬는 곳은 지키게 — 이유에 적어 모델에 넘긴다
            return [], ['%d일: 더 줄일 걷기 · 뺄 곳이 없음 · %s은(는) 쉬러 가는 곳이라 빼지 말고 그대로 두거나 더 길게 쉬게 할 것'
                        % (i + 1, ' · '.join(rest))]
        return [], ['%d일: 더 줄일 걷기 · 뺄 곳이 없음' % (i + 1)]
    frags += _after_cut(B, i, pd, day0, dropped)
    # 「걷기는 10분 안쪽」은 그날 들름 걷기 · 걸어서 가는 구간이 모두 10분 안쪽일 때만
    its, lg, _, _ = measure(day, pd, i + 1)
    short = all(_w(pd, s) <= 10 for s in day['stops']) and all((l['minutes'] or 0) <= 10 for l in lg if l and l['mode'] == 'walk')
    _screen_add(day, 1, '무리하지 않는 날 — %s' % ('걷기는 10분 안쪽' if short else '걷기를 줄임'), front=True)
    # 까닭은 실제로 바꾼 것에서 — 강도만 보고 「한 곳을 덜어 냄」이라 하지 않는다
    if dropped and (rested or later or dropped > 1):
        why = '오늘은 쉬는 것이 먼저라서'
    elif dropped:   # 「많이」는 손님이 그렇게 말했을 때(강도 3)만 — 과장 금지(261212) · 손님이 높임(「지치셨어」)이면 높임
        hon = '셨' in str(sig.get('quote') or '')
        why = '%s%s 한 곳을 덜어 내려고' % ('많이 ' if lvl >= 3 else '', '지치셔서' if hon else '지쳐서')
    elif rested or later:
        why = '쉬는 시간을 넣으려고'
    else:
        why = '걷는 양을 줄이려고'
    return [(i + 1, ' · '.join(frags), why)], []


def _r_steps(B, sig, pd):
    cap = sig.get('cap')
    if not cap:
        return [], ['걸음 상한: 몇 보인지 못 읽음']
    old = B['trip'].get('steps')
    B['trip']['steps'] = cap
    out, notes, stat = [], [], []
    for i in ([sig['day'] - 1] if sig.get('day') else range(min(sig.get('past') or 0, len(B['days']) - 1), len(B['days']))):
        day = B['days'][i]
        day0 = copy.deepcopy(day)
        its, lg, st, _ = measure(day, pd, i + 1)
        st0, frags, ntaxi, tried, cuts, gone = st, [], 0, set(), {}, []
        for _guard in range(60):
            if st <= cap:
                break
            done = False
            walk = sorted(((-(l['minutes'] or 0), j) for j, l in enumerate(lg) if l and l['mode'] == 'walk' and l['minutes']))
            for _, j in walk:
                key = (its[j + 1]['ts'], its[j + 1]['key'] or its[j + 1]['name'])
                if key in tried:
                    continue
                tried.add(key)
                if _taxi_leg(day, its, j, pd):
                    ntaxi += 1
                    done = True
                    break
            if not done:
                c = sorted((s for s in day['stops'] if _w(pd, s) > 10), key=lambda s: (-_w(pd, s), s['t'], s.get('p') or ''))
                if c:
                    cuts.setdefault(id(c[0]), [_nm(pd, c[0]), _w(pd, c[0]), 10, c[0]])[2] = 10
                    c[0]['w'] = 10
                    done = True
            if not done:
                c = sorted((s for s in day['stops'] if _w(pd, s) > 0 and not is_anchor(B, i, s, pd)),
                           key=lambda s: (-_w(pd, s), s['t'], s.get('p') or ''))
                if c:
                    cuts.pop(id(c[0]), None)
                    frags.append('%s → 뺌(기운 나면 다시)' % _nm(pd, c[0]))
                    gone.append(_nm(pd, c[0]))
                    _drop(day, c[0], pd, '기운 나면')
                    done = True
            if not done:
                c = sorted((s for s in day['stops'] if _w(pd, s) > 5), key=lambda s: (-_w(pd, s), s['t'], s.get('p') or ''))
                if c:
                    cuts.setdefault(id(c[0]), [_nm(pd, c[0]), _w(pd, c[0]), 5, c[0]])[2] = 5
                    c[0]['w'] = 5
                    done = True
            if not done:
                break
            its, lg, st, _ = measure(day, pd, i + 1)
        if st0 > cap:
            if gone:
                _forget_dropped(day, pd, gone, i + 1)
            rows, scene = [], []
            st_eff = dict(((it['key'], it['ts']), v) for it, v in zip(*(lambda m: (m[0], itinerary.stay_minutes(m[0], m[1])))(
                measure(day, pd, i + 1))))
            for c_ in cuts.values():         # 선착장(배 기다림)의 걷기는 실제 머묾보다 길게 적지 않는다(체류 8분 · 걷기 10분 없음)
                s = c_[3]
                eff = st_eff.get((s.get('p'), s['t']))
                if is_ferry(day, s, pd, i + 1) and eff is not None and eff < c_[2]:
                    c_[2] = s['w'] = max(5, eff // 5 * 5)
            for nm, a, b, s in cuts.values():
                hot = _scene_stop(B, i, s, pd)
                tv = _scene_keep(B, i, s, pd, _trim_visit(B, i, s, pd, a))
                (scene if hot and tv and tv[0] is not None else rows).append((nm, a, b, tv) if tv else (nm, a, b))
            rows.sort(key=lambda r: 0 if len(r) > 3 else 1)      # 판에 보이는 줄임(머묾까지 바꾼 곳) 먼저 — 잘려도 보이게
            frags = _walk_frags(scene) + frags + _walk_frags(rows)   # 머묾을 바꾼 장면 들름은 맨 앞 — 「그 밖에 N건」으로 접히지 않게
            if ntaxi:
                frags.insert(0, '걷는 구간 %d곳 %s로' % (ntaxi, itinerary.mode_ko(pd, 'taxi')))
            if st > cap:
                frags.insert(0, '상한 %s보까지는 못 줄임(꼭 가는 곳과 끼니만으로 이만큼)' % _n(cap))
            frags += _after_cut(B, i, pd, day0, gone)
            its, lg, st, _ = measure(day, pd, i + 1)
            head = '걸음 ≈%s보 → ≈%s보' % (_n(st0), _n(st)) if st != st0 else '걸음 ≈%s보 그대로' % _n(st0)
            out.append((i + 1, head + ''.join(' · ' + f for f in frags), '하루 %s보 안쪽으로 걸으려고' % _n(cap)))
            stat.append((i + 1, st0, st))
    if len(stat) > 1:            # 줄 수가 넘칠 때 apply 가 쓰는 한 줄 요약
        ds = [d for d, _, _ in stat]
        span = ('%d~%d일' % (ds[0], ds[-1])) if ds == list(range(ds[0], ds[-1] + 1)) else ' · '.join('%d' % d for d in ds) + '일'
        over = [d for d, _, b in stat if b > cap]
        sig['sum'] = ['%s 걸음 ≈%s보 → ≈%s보(가장 많이 걷는 날 기준) · 걷는 구간은 %s로 · 걷기는 짧게%s'
                      % (span, _n(max(a for _, a, _ in stat)), _n(max(b for _, _, b in stat)), itinerary.mode_ko(pd, 'taxi'),
                         (' · %s 상한 %s보까지는 못 줄임' % ('모든 날이' if len(over) == len(stat) else
                                                        ' · '.join('%d' % d for d in over) + '일은', _n(cap))) if over else '')]
    if not out:
        if old == cap:
            B['trip']['steps'] = old
            return [], ['걸음 상한 %s보: 모든 날이 이미 그 안쪽' % _n(cap)]
        out.append((None, '하루 걸음 상한 → %s보 · 모든 날이 이미 그 안쪽' % _n(cap), '날마다 걸음 추정을 상한과 함께 보려고'))
    return out, notes


def _char_of(pd, m):
    ch = dict(((_place(pd, m.get('p')) or {}).get('meal') or (_place(pd, m.get('p')) or {}).get('prof') or {}))
    ch.update(m.get('char') or {})
    txt = _meal_text(pd, m)
    if 'raw' not in ch and re.search(r'생굴|석굴|사시미|sashimi|생선회|(?<![가-힣])회(?![가-힣])|육회|raw|oyster|刺身|生魚', txt, re.I):
        ch['raw'] = True
    return ch


def _scrub(text, rx):
    """「A → B · C」 꼴 줄에서 rx 가 맞는 토막만 뺀다. 다 빠지면 ''."""
    parts = re.split(SEP, text)
    keep = []
    for k in range(0, len(parts), 2):
        if parts[k].strip() and not rx.search(parts[k]):
            keep.append(((parts[k - 1] if keep and k else ''), parts[k]))
    return ''.join(a + b for a, b in keep).strip()


def _r_dislike(B, sig, pd):
    what = sig.get('what')
    if not what:
        return [], ['입에 안 맞음: 무엇을 뺄지 못 읽음']
    words = synonyms(pd, what)
    days0 = copy.deepcopy(B['days'])                 # 가게를 바꿔 새로 생긴 빈 시간을 띠에 적으려고
    gap_days = set()
    rx = _word_re(words)
    i0 = (sig.get('day') or 1) - 1
    at = tmin(sig['at']) if sig.get('at') else None
    src = sig.get('src')
    rest = []
    for i in range(i0, len(B['days'])):
        for j, m in sorted(enumerate(B['days'][i]['meals']), key=lambda x: x[1]['t']):
            if i == i0 and at is not None and (tmin(m['t']) or 0) <= at:
                continue
            rest.append((i, j, m))
    if not rest:
        return [], ['%s 빼기: 남은 끼니가 없음' % what]
    gen = _gen(pd)
    swapped, left, shop, moved_shops = 0, 0, '', []
    hits = sum(1 for _, _, m in rest if rx.search(' '.join([_meal_text(pd, m)] + [str(m.get(k) or '') for k in ('why', 'want')])))
    for i, j, m in rest:
        m['must'] = [x for x in (m.get('must') or []) if not rx.search(x)]
        toks = [t for t in str(m.get('no') or '').split('·') if t.strip()]
        if not rx.search(m.get('no') or ''):
            new = '·'.join(toks + [what])
            if len(new) <= 60:
                m['no'] = new
        if gen:
            dish_hit = bool(rx.search(m.get('dish_name') or ''))
        else:
            d = (pd.foods.get(m.get('dish')) or {}).get('dish') or {} if m.get('dish') else {}
            dish_hit = bool(m.get('dish')) and bool(rx.search('%s %s' % (d.get('zh') or '', d.get('ko') or '')))
        name_hit = bool(rx.search(str((_place(pd, m.get('p')) or {}).get('name') or m.get('name') or '')))
        if name_hit or (dish_hit and not m['must']):
            # 가게 이름이나 그 가게에서 먹기로 한 요리(다른 주문 거리 없이)가 바로 그 재료인 곳 — 같은 날 안 가는 근처 가게로 바꾼다
            k = _shop_for(B, i, m, pd, rx)
            if k:
                old_key, old_nm = m.get('p'), _nm(pd, m)
                booked = _needs_booking(pd, old_key)
                for x in B['days'][i]['stops']:
                    if x.get('p') == old_key and x['t'] == m['t']:
                        x['p'] = k
                m.update({'p': k, 'name': None, 'dish': None, 'must': [], 'title': '', 'alt': None, 'price': None, 'want': '',
                          'why': cut('%s 빼고 드시기 좋은 근처 가게로 바꿈' % what, 90)})
                if gen:              # 바꾼 가게가 그 재료를 안 다루는 곳(브루어리에 「굴 빼고」)이면 가게 추천만
                    m.update({'dish_name': '가게에서 고르기', 'dish_local': '', 'char': {},
                              'must': [cut(('%s 빼고 가게 추천으로 고르기' % what) if _may_serve(pd, k, what, rx) else
                                           '가게 추천으로 고르기', 90)]})
                again = [n + 1 for n, d_ in enumerate(B['days']) if n != i and any(x.get('p') == k for x in d_['meals'] + d_['stops'])]
                moved_shops.append((i, m['t'], old_nm, _nm(pd, m), booked, 'name' if name_hit else 'dish', again))
                continue
            if name_hit:
                left += 1                                  # 바꿀 가게가 없으면 그대로 두고 사실대로 적는다
                shop = shop or (i + 1, '%s %s' % (m['t'], _nm(pd, m)))
        if dish_hit:                                       # 바꿀 가게가 없으면 요리를 비우고 가게에서 고르게(표지 · 카드 제목도 같은 말)
            if gen:
                m['dish_name'] = '가게에서 고르기'
                m['dish_local'] = ''
                m['must'] = [cut('%s 뺀 익힌 요리로 · 가게 추천을 받아 고르기' % what, 90)] + m['must'][:5]
                ch = dict(m.get('char') or {})
                ch['raw'] = False
                if ch.get('cook') == 'raw':
                    ch.pop('cook')
                m['char'] = ch
            else:
                m['dish'] = None
            swapped += 1
        for k in ('title', 'why', 'want'):
            if rx.search(m.get(k) or ''):
                m[k] = ''
    # 장면 줄 · 차선책 줄에서 그 낱말이 든 토막을 걷는다
    for i in range(i0, len(B['days'])):
        d = B['days'][i]
        sc = d.get('screen')
        for k in range(len(sc or [])):
            if isinstance(sc[k], str) and rx.search(sc[k]):
                sc[k] = _scrub(sc[k], rx) or '—'
        for r in d.get('alt') or []:
            if isinstance(r, list) and len(r) > 1 and isinstance(r[1], str) and rx.search(r[1]):
                r[1] = _scrub(r[1], rx) or r[1]
    # 날 제목 · 표지 글: 낱말이 든 문구는 손님이 쓴 글이라 고치지 않고, 남아 있다는 사실을 적는다
    kept = []
    for i in range(i0, len(B['days'])):
        d = B['days'][i]
        for k in ('big', 'mood'):            # 큰 장면 · 분위기 줄은 그 재료 조각을 걷는다(다 걷히면 그대로 두고 적음)
            v = str(d.get(k) or '')
            if rx.search(v):
                d[k] = _swap_text(v, lambda p: bool(rx.search(p))) or v
        if any(rx.search(str(d.get(k) or '')) for k in ('title', 'mood', 'big')):
            kept.append('%d일 제목' % (i + 1))
    wish0 = B['trip'].get('wish')
    if isinstance(wish0, str) and rx.search(wish0):
        B['trip']['wish'] = _drop_item(wish0, words, rx)       # 「바라는 것」 목록에서 그 재료만 걷는다(띠에도 적음)
    wish_cut = B['trip'].get('wish') != wish0
    if any(rx.search(re.sub(r'<[^>]*>', '', str(B['trip'].get(k) or ''))) for k in ('headline', 'title', 'wish')):
        kept.append('표지 소개 글')
    ni, nj, nm = rest[0]
    pch = _char_of(pd, B['days'][src[0]]['meals'][src[1]]) if src else {}
    if pch.get('raw'):
        lead, goal = '앞 끼니가 날것이라', '이번엔 익힌 것 · 가볍게'
    elif pch.get('temp') == 'cold':
        lead, goal = '앞 끼니가 차가워', '이번엔 따뜻하게 · 가볍게'
    elif pch.get('weight') == 'heavy':
        lead, goal = '앞 끼니가 진해', '이번엔 담백하게 · 가볍게'
    else:
        lead, goal = '%s 맛이 입에 안 맞아' % what, '이번엔 익힌 것 · 가볍게'
    ctx = bool(src) or at is not None or bool(sig.get('past'))      # 먹고 난 뒤의 말인가(출발 전 「빼 주세요」면 다음 끼니를 손대지 않는다)
    if ctx:
        nm['why'] = cut('%s %s' % (lead, goal), 90)
    if gen and ctx:
        ch = dict(nm.get('char') or {})
        ch.update({'raw': False, 'temp': 'hot', 'weight': 'light'})
        if ch.get('cook') == 'raw':
            ch.pop('cook')
        nm['char'] = ch
    av = [x for x in (B['trip'].get('avoid') or []) if isinstance(x, str)]
    if what not in av:
        av.append(what)
    B['trip']['avoid'] = av[-8:]
    rules = B.setdefault('rules', [])
    row = next((r for r in rules if r and r[0] == '빼는 재료'), None)
    if row:
        row[1] = cut(' · '.join(B['trip']['avoid']), 120)
    elif len(rules) < 6:
        rules.append(['빼는 재료', cut(' · '.join(B['trip']['avoid']), 120), '남은 끼니마다 빼고 주문'])
    span = '남은 끼니' if (i0 or at is not None) else '끼니'
    many = ('%d곳 모두' % len(rest)) if len(rest) > 1 else '1곳'
    if hits:
        head = '%s → %s %s 빼고 주문' % (what, span, many)
    else:
        head = '일정에 %s 요리는 없었음 · %s %s 빼고 주문' % (what, span, many)
    if swapped:
        head += ' · 그 요리였던 %d끼는 가게에서 고르기' % swapped
    if wish_cut:
        head += ' · 표지 「바라는 것」에서도 뺌'
    if kept:
        head += ' · %s은 처음 그대로(「%s」 말이 남아 있음)' % (' · '.join(kept[:3]), what)
    out = [(None, head, '입에 안 맞았다고 하셔서' if ctx else '빼 달라고 하셔서')]
    for i, t, a, b, booked, by, again in moved_shops:
        out.append((i + 1, '%s %s → %s%s%s' % (t, a, b, (' · %s일에도 가는 가게' % '·'.join(map(str, again[:2]))) if again else '',
                                             ' · 📞 예약했으면 취소' if booked else ''),
                    ('가게 이름에 「%s」가 들어 있어서' if by == 'name' else '「%s」 요리를 먹으러 가는 가게라서') % what))
        gf = _gap_note(B, i, pd, days0[i]) if i not in gap_days else []
        gap_days.add(i)
        if gf:
            out[-1] = (out[-1][0], ' · '.join([out[-1][1]] + gf), out[-1][2])
        d = B['days'][i]
        tk = _toks([a.split(' ')[0]])
        sc = d.get('screen') or []
        for k in range(len(sc)):           # 장면 · 판단 · 예약 줄에서 옛 가게 조각을 걷는다
            if isinstance(sc[k], str) and any(w in sc[k] for w in tk):
                sc[k] = _swap_text(sc[k], tk) or '—'
    if left:
        out.append((shop[0], '%s → 그대로 둠 · 이름에 「%s」 글자가 든 가게%s' % (shop[1], what, (' 등 %d곳' % left) if left > 1 else ''),
                    '가게를 바꿀지는 정해 주셔야 해서'))
    if ctx:
        out.append((ni + 1, '%s %s → %s' % (nm['t'], _nm(pd, nm), goal.replace('이번엔 ', '')), lead.replace('앞 끼니가', '바로 앞 끼니가')))
    return out, []


def _drop_item(text, words, rx):
    """「바다 노을과 굴, 커피, 섬 하루」 같은 목록 글에서 재료 낱말만 걷는다(「A과 굴」 → 「A」 · 「굴」 조각은 통째로).
    걷지 못하는 조각(문장 속 낱말)은 그대로 둔다. 다 걷히면 처음 글."""
    alt = '|'.join(re.escape(w) for w in sorted(words, key=len, reverse=True) if w)
    out = []
    for part in re.split(r'\s*,\s*', str(text or '')):
        p = part.strip()
        if p and rx.search(p):
            p = re.sub(r'^(?:%s)$' % alt, '', p)
            p = re.sub(r'\s*(?:과|와|및|하고)\s*(?:%s)$' % alt, '', p)
            p = re.sub(r'^(?:%s)\s*(?:과|와|및|하고)\s+' % alt, '', p).strip()
        if p:
            out.append(p)
    return ', '.join(out) or text


SEA_WORDS = ('굴', '회', '게', '새우', '조개')
SEA_BASE = ('seafood', 'fish', 'sushi', 'raw', 'oyster')


def _may_serve(pd, key, what, rx):
    """그 가게가 뺄 재료를 다룰 수도 있나 — 해산물 재료인데 가게가 해산물 · 생선 집이 아니면 False(모르면 True)."""
    p = _place(pd, key) or {}
    if what not in SEA_WORDS:
        return True
    base = str(((p.get('meal') or p.get('prof') or {}).get('base')) or '')
    return base in SEA_BASE or bool(rx.search('%s %s' % (p.get('name') or '', p.get('kind') or '')))


def _needs_booking(pd, key):
    b = str((_place(pd, key) or {}).get('booking') or '')
    return 'TO-BOOK' in b or b.strip().startswith('예약')


def _shop_for(B, i, m, pd, rx):
    """이름에 뺄 재료가 든 가게 대신 갈 곳 — 같은 날 안 가는 · 예약이 필요 없는 · 그 시각에 여는(모르면 뒤로) 5km 안 가게. 없으면 None."""
    old = _place(pd, m.get('p')) or {}
    if not old.get('ll'):
        return None
    t = tmin(m['t']) or 0
    today = {x.get('p') for x in B['days'][i]['stops'] + B['days'][i]['meals']}
    trip = {x.get('p') for d in B['days'] for x in d['stops'] + d['meals']}
    best = None
    for k in sorted(pd.places):
        p = pd.places[k]
        nm = str(p.get('name') or '')
        if k in today or p.get('cat') != 'food' or p.get('role') == 'excluded' or '폐업' in nm or not p.get('ll'):
            continue
        if rx.search(nm) or _needs_booking(pd, k) or '투숙객' in str(p.get('booking') or ''):
            continue
        if re.search(r'(?<![A-Za-z])bar(?![A-Za-z])', '%s %s' % (nm, p.get('kind') or ''), re.I):
            continue
        hrs = _hours(pd, k)
        if hrs and not any(a <= t and t + 45 <= b for a, b in hrs):
            continue
        km = capgeo.haversine_km(old['ll'], p['ll'])
        if km > 5:
            continue
        sc = (0 if hrs else 1, 1 if k in trip else 0, round(km, 2), k)
        if best is None or sc < best:
            best = sc
    return best[3] if best else None


def _sub_for(B, i, s, pd, mode):
    """막힌 곳 대신 갈 실내 — 팩이 적어 둔 곳(subs) → 기본판은 아직 안 쓴 실내 장소 가운데 가까운 곳."""
    key = s.get('p')
    today = {x.get('p') for x in B['days'][i]['stops'] + B['days'][i]['meals']}
    subs = (_attr(pd, key).get('subs') or {}).get(mode)
    for k in ([subs] if isinstance(subs, str) else subs if isinstance(subs, list) else []):
        p = _place(pd, k)
        if p and p.get('role') != 'excluded' and '폐업' not in (p.get('name') or '') and k not in today:
            return k
    if not _gen(pd):
        return None
    used = {x.get('p') for d in B['days'] for x in d['stops'] + d['meals']}
    ll = (_place(pd, key) or {}).get('ll')
    best = None
    for k in sorted(pd.places):
        p = pd.places[k]
        if k in used or p.get('cat') in ('food', 'stay', 'hub') or not _indoor(pd, k) or not p.get('ll'):
            continue
        km = capgeo.haversine_km(ll, p['ll']) if ll else 0.0
        if km <= 15 and (best is None or (km, k) < best):
            best = (km, k)
    return best[1] if best else None


def _resolve_to(B, i, pd, text):
    """차선책 글(「프리몬트 가게 안」 · 「이른 체크인 · 객실 탕」)이 가리키는 장소 → (key|None, 장소 이름을 뺀 나머지 글).
    장소 이름 전체 > 이름 첫 낱말 > 이름 낱말 두 개 이상 순. 못 찾으면 체크인 · 숙소 말은 그날 밤 숙소로."""
    best = None
    ok = [k for k in sorted(pd.places) if not (pd.places[k].get('role') == 'excluded' or '폐업' in (pd.places[k].get('name') or '')
                                               or pd.places[k].get('cat') == 'hub')]
    words = {k: re.findall(r'[가-힣A-Za-z0-9]{2,}', re.sub(r'\(.*?\)', '', pd.places[k].get('name') or '')) for k in ok}
    seen = {}
    for k in ok:
        for w in set(words[k]):
            seen[w] = seen.get(w, 0) + 1
    for k in ok:
        p = pd.places[k]
        nm = re.sub(r'\(.*?\)', '', p.get('name') or '').strip()
        ws = words[k]
        if not ws:
            continue
        hit = None
        if len(nm) >= 2 and nm in text:
            hit, lvl = nm, 0
        elif re.search(r'(?<![가-힣A-Za-z0-9])%s' % re.escape(ws[0]), text):
            hit, lvl = ws[0], 1
        elif len(ws) >= 2 and sum(1 for w in ws if w in text) >= 2:
            hit, lvl = ' '.join(w for w in ws if w in text), 2
        else:                    # 그 낱말을 이름에 가진 곳이 하나뿐(「시장 안 가게들」 → 파이크 플레이스 시장)
            u = [w for w in ws if seen.get(w) == 1 and w not in ('실내', '가게', '가게들', '근처', '대신', '안쪽')
                 and re.search(r'(?<![가-힣A-Za-z0-9])%s' % re.escape(w), text)]
            if u:
                hit, lvl = u[0], 3
        if hit is None:
            continue
        sc = (lvl, 1 if p.get('cat') == 'food' else 0, -len(hit), k)
        if best is None or sc < best[0]:
            best = (sc, k, hit)
    if best:
        rest = text
        for w in best[2].split(' '):
            rest = rest.replace(w, ' ', 1)
        return best[1], re.sub(r'\s+', ' ', rest).strip(' ·,')
    if re.search(r'체크인|숙소|객실|호텔', text):
        sk = _stay_key(B, i)
        if sk:
            return sk, text
    return None, text


MEAL_WORDS = r'저녁|점심|아침|식사|끼니|브런치'
SCENE_WORDS = r'강변|강가|바닷가|해변|바다|언덕|초원|방파제|부두|데크|다리 위|전망|숲길|등대|' + SKY_WORDS
WEATHER_FIX = ('개면', '그치면', '잦아들면')
WALK_WORDS = r'많이 걷|오래 걷|걷는 날|실컷 걷|걸어서 다니'


def _tokset(text):
    return set(re.findall(r'[가-힣A-Za-z0-9]{2,}', str(text or '')))


def _retext(text, pred, new=None):
    """제목 · 분위기 줄(쉼표 · → · 「·」로 이은 글)에서 pred 가 맞는 조각을 걷는다. 첫 조각 자리에는 new 를 넣는다
    (남은 글과 낱말이 겹치면 넣지 않음). 끝의 ★ 표는 남긴다. 맞는 조각이 없으면 그대로 · 다 걷히면 ''."""
    s = str(text or '')
    m = re.search(r'\s*[★☆]+\s*$', s)
    star, core = (m.group(0), s[:m.start()]) if m else ('', s)
    parts = re.split(r'(,\s*|\s*(?:→|·)\s*|\s+/\s+)', core)
    keep, slot = [], None
    for k in range(0, len(parts), 2):
        p = parts[k]
        if not p.strip():
            continue
        sep = parts[k - 1] if k else ''
        if pred(p):
            if slot is None:
                slot = len(keep)
                keep.append([sep, None])
            continue
        keep.append([sep, p])
    if slot is None:
        return s
    rest = ' '.join(p for _, p in keep if p)
    if new and not (_tokset(new) & _tokset(rest)):
        keep[slot][1] = new
    out, first = '', True
    for sep, p in keep:
        if not p:
            continue
        out += ('' if first else (sep or ', ')) + p.strip()
        first = False
    out = re.sub(r'^그리고\s+', '', out.strip())
    return (out + star) if out else ''


def _short(pd, key):
    return cut(re.sub(r'\(.*?\)', '', (_place(pd, key) or {}).get('name') or key).strip() or key, 18)


def _cover(pd, key):
    """바꾼 곳이 정말 실내인지에 맞춘 말 — 처마길 · 아케이드는 「지붕 아래」, 바깥이면 말을 붙이지 않는다."""
    p = _attr(pd, key)
    kind = str(p.get('kind') or '')
    if re.search(r'arcade', kind):
        return ' · 지붕 아래로'
    if p.get('cat') in ('food', 'stay') or re.search(INDOOR_KIND, kind) or (p.get('indoor') is True and _gen(pd)):
        return ' · 실내에서'
    return ''


def _open_at(pd, key, t, need=30):
    hrs = _hours(pd, key)
    return not hrs or any(a <= t and t + need <= b for a, b in hrs)


def _rain_to(day):
    """그날 「비」 줄 → (원문, 갈 곳 글). 「○○ 대신 △△」 · 「○○ 빼고 △△」 꼴이면 △△ 만 · 「야거 그대로」 같은 조각은 갈 곳이 아님."""
    rain = next((r[1] for r in day.get('alt') or [] if str(r[0]).startswith('비')), '')
    to = re.sub(r'^\s*\S{1,12}\s+(?:대신|빼고)\s+', '', rain.rstrip('.')).strip() if rain else ''
    to = re.sub(r'\s*(?:→|->)\s*', ' · ', to)
    to = ' · '.join(p.strip() for p in to.split(' · ') if p.strip() and '그대로' not in p)
    return rain, (cut(to, 40) if to else '')


def _look_move(B, i, pd, key, stop=None, title=None):
    """코디가 key 장소에 있으면 stop(바꾼 들름)으로 옮긴다 — 시각 · 제목도 그 들름에 맞춘다. stop 이 없으면 그날 남은 곳 가운데
    시각이 가장 가까운 곳으로(장면 수 = 코디 수 · 코디 번호가 그대로 가게). 남은 곳이 없으면 코디를 뺀다.
    팩 판의 그림은 다시 그릴 수 없으니 그림 배경이 옛 장소라는 것과 실제 빛을 글로 적는다."""
    day = B['days'][i]
    lk = day.get('look')
    if not lk or (key is not None and lk.get('p') != key):
        return
    tt = [tmin(x) for x in str(lk.get('t') or '').split('–') if tmin(x) is not None]
    t0 = tt[0] if tt else None
    if stop is None:
        pool = [x for x in day['stops'] if x.get('p') and _cat(pd, x.get('p')) != 'hub'] + [m for m in day['meals'] if m.get('p')]
        if not pool:
            day['look'] = None
            return
        stop = min(pool, key=lambda x: (abs((tmin(x['t']) or 0) - (t0 or 0)), x['t']))
    nk = stop.get('p')
    if not nk:
        day['look'] = None
        return
    st = tmin(stop['t']) or 0
    span = (tt[-1] - tt[0]) if len(tt) > 1 else 0
    if t0 is None or not (st <= t0 <= st + max(stop.get('stay') or 0, 30)):
        lk['t'] = hm(st) + (('–' + hm(min(st + span, 23 * 60 + 59))) if span else '')
    tt = [tmin(x) for x in str(lk.get('t') or '').split('–') if tmin(x) is not None]
    nxt = [tmin(x['t']) for x in day['stops'] + day['meals'] if x is not stop and x.get('p') != nk and tt and tmin(x['t']) > tt[0]]
    if len(tt) > 1 and nxt and tt[-1] > min(nxt):          # 코디 창은 다음 일정(끼니) 전에 끝낸다
        lk['t'] = hm(tt[0]) + (('–' + hm(min(nxt))) if min(nxt) - tt[0] >= 15 else '')
    lk.update({'p': nk, 'title': cut(title or _short(pd, nk), 30), 'scene': ''})
    _look_fit(day, pd, i + 1)
    if _gen(pd):                 # 기본판: 같은 자리에서 그림만 그 시각 · 장소에 맞게 다시 고른다(해 진 뒤면 선글라스 든 그림은 피함)
        lk['auto'], lk['night'] = 'card', True
        return
    lk['drawn'] = '그림 속 배경은 바꾸기 전 장소 — 옷차림만 참고'
    if _cover(pd, nk) == ' · 실내에서':
        ss, cd = _sun_times(pd, nk, _dates(B)[i])
        t1 = tmin(str(lk['t']).split('–')[0]) or st
        if cd is not None and t1 >= cd:
            lk['tod'], lk['light'] = 'EVENING', '실내 · 창밖은 밤'
        elif ss is not None and t1 >= ss - 60:
            lk['tod'], lk['light'] = 'EVENING', '실내 · 창밖은 해 질 녘에서 밤으로'
        else:
            lk['tod'] = 'MORNING' if t1 < 10 * 60 + 30 else 'LUNCH' if t1 < 14 * 60 else 'AFTERNOON'
            lk['light'] = '실내 · 창으로 드는 낮 빛'


def _swap_out(B, i, targets, pd, mode, word=None):
    """막힌 바깥 일정 → 실내로(없으면 그날 「비」 줄이 가리키는 곳으로). → (frags, 바꾼 [(이름, 시각, key)], 되돌릴 [(이름, 시각)])
    한 곳은 한 자리에: 비 줄이 가리키는 곳이 막힌 곳 자신이면 그 자리에서 실내로 · 그날 이미 가는 곳이면 그곳에 더 머물고
    · 아니면 첫 자리에 넣는다. 비 줄이 가리키는 곳을 못 찾거나 그 시각에 닫으면 그대로 두고 사실대로 적는다.
    바꾼 곳은 타임라인 · 코디 · 큰 장면 · 날 제목 · 분위기 · 장면 줄 · 판단 줄이 모두 같은 곳을 말하게 고친다."""
    day = B['days'][i]
    rain, to = _rain_to(day)
    tk, trest = _resolve_to(B, i, pd, to) if to else (None, '')
    frags, moved, back, subbed, gone = [], [], [], [], []
    sun_hit = False
    lk0 = dict(day.get('look') or {})
    gone_txt = []
    for s in sorted(targets, key=lambda x: x['t']):
        nm, t, key = _nm(pd, s), s['t'], s.get('p')
        if _cat(pd, key) == 'sun' or lk0.get('p') == key or re.search(SUN_WORDS, s.get('n') or ''):
            sun_hit = True
        r = _sub_for(B, i, s, pd, mode)
        if r:
            gone_txt.append('%s %s' % (nm, s.get('n') or ''))
            moved.append((nm, t, key))
            if '대신' not in (s.get('n') or ''):
                back.append((nm, t))
            s.update({'p': r, 'name': None, 'n': cut('%s 대신%s' % (nm, _cover(pd, r)), 60), 'w': _wdef(pd, r)})
            new = _short(pd, r)
            _look_move(B, i, pd, key, s, new)
            frags.append('%s → %s' % (nm, new))
            subbed.append((nm, new))
            continue
        gone.append(s)
    new_txt = ' · '.join(n for _, n in subbed)
    rep_from = subbed[0][0] if subbed else None       # 큰 장면에 「○○ 대신」으로 적을 곳(같은 곳의 실내 쪽이면 없음)
    if gone:
        names = [_nm(pd, s) for s in gone]

        def _out(s, label):
            gone_txt.append('%s %s' % (_nm(pd, s), s.get('n') or ''))
            moved.append((_nm(pd, s), s['t'], s.get('p')))
            if '대신' not in (s.get('n') or ''):
                back.append((_nm(pd, s), s['t']))
            day['stops'] = [x for x in day['stops'] if x is not s]
        t_first = tmin(gone[0]['t']) or 0
        if not to:               # 차선책 줄이 없음 — 뺀다
            for s in gone:
                _out(s, '')
                _look_move(B, i, pd, s.get('p'))
            frags.append(' · '.join('%s → 뺌' % x for x in names))       # 곳마다 「→ 뺌」 — 「A → B · C → 뺌」에서 C 가 대체 곳인지 뺀 곳인지 헷갈리지 않게
        elif tk is None or (_cat(pd, tk) != 'stay' and not _open_at(pd, tk, t_first)):
            # 비 줄이 가리키는 곳을 일정에 넣을 수 없음 — 거짓 장소를 만들지 않고 그대로 둔 채 확인할 것을 적는다
            why_k = ('그 시각(%s)에 닫아' % gone[0]['t']) if tk is not None else '갈 곳이 정해지지 않아'
            frags.append('%s → 그대로 · 차선책 「%s」%s %s ⏳ 현장 확인' % (' · '.join(names), cut(to, 24), eun(cut(to, 24)), why_k))
            gone = []
        else:
            same = [s for s in gone if s.get('p') == tk]
            here = next((x for x in sorted(day['stops'], key=lambda x: x['t']) if x.get('p') == tk and not any(x is g for g in gone)
                         and _cat(pd, tk) != 'stay'), None)
            later = next((x for x in sorted(day['stops'], key=lambda x: x['t']) if x.get('p') == tk and x['t'] > gone[0]['t']
                          and _cat(pd, tk) == 'stay'), None)
            rest = list(gone)
            if same:             # 막힌 곳 자신의 실내 쪽(「프리몬트 가게 안」) — 그 자리 그대로 · 같은 곳 두 번째 들름은 하나로
                keep = same[0]
                rest = [s for s in gone if s is not keep]
                why = ('%s 피해' % word) if word else ''
                keep['n'] = cut(' · '.join(x for x in (trest or '실내', why) if x), 60)
                keep['w'] = None
                frags.append('%s → %s' % (_nm(pd, keep), to))
                new_txt, rep_from = to, None
                for s in [x for x in rest if x.get('p') == tk]:
                    frags.append('%s %s → 뺌(%s에 이미 감)' % (_nm(pd, s), s['t'], keep['t']))
                    _out(s, '')
                    _look_move(B, i, pd, tk, keep, cut(to, 30))
                rest = [s for s in rest if s.get('p') != tk]
                _look_move(B, i, pd, tk, keep, cut(to, 30))
                carrier = keep
            elif here is not None:   # 그날 이미 가는 곳 — 따로 한 번 더 가지 않고 그곳에 더 머문다
                if ' · ' in to:      # 「치훌리 · 시장」처럼 여러 곳을 적은 차선책 — 실제로 넣는 것은 그곳 한 곳뿐이라 그 이름으로 적는다
                    to = '%s 더 오래' % _short(pd, tk)
                    trest = '더 오래'
                    rain = '%s 대신 %s' % (names[0], to)      # 장면 줄도 실제로 넣는 것만
                for s in rest:
                    _out(s, '')
                its, lg, _, _ = measure(day, pd, i + 1)
                j = next((k for k, it in enumerate(its) if it['key'] == tk and it['ts'] == here['t']), None)
                old = here.get('stay') or 60
                add = sum((s.get('stay') or 60) for s in rest)
                room = old
                if j is not None and j + 1 < len(its):
                    room = its[j + 1]['t'] - ((lg[j] or {}).get('minutes') or 0) - (tmin(here['t']) or 0)
                else:
                    room = old + add
                new_stay = max(old, min(old + add, room))
                if trest and trest not in (here.get('n') or ''):
                    here['n'] = cut(((here.get('n') or '') + ' · ' + trest).strip(' ·'), 60)
                if new_stay > old:
                    here['stay'] = new_stay
                    frags.append('%s → %s(%s 머묾 %s → %s)' % (' · '.join(names), to, here['t'], dur(old), dur(new_stay)))
                else:
                    frags.append('%s → 뺌 · %s은 %s에 이미 가는 곳이라 따로 넣지 않음' % (' · '.join(names), _short(pd, tk), here['t']))
                new_txt, rep_from = to, names[0]
                for s in rest:
                    _look_move(B, i, pd, s.get('p'), here, cut(to, 30))
                rest = []
                carrier = here
            elif later is not None:      # 「이른 체크인」 — 그날 숙소 들름을 앞당긴다
                s0 = rest.pop(0)
                _out(s0, '')
                # 차선책 글 가운데 이 판에 옮기지 않는 끼니 말(「이른 저녁」)은 띠 · 장면 줄 · 코디 제목에 적지 않는다
                meal_p = lambda p: bool(re.search(MEAL_WORDS, p))
                if any(meal_p(p) for p in re.split(SEP, to)):
                    to = _swap_text(to, meal_p) or '%s에서 쉼' % _short(pd, tk)
                    trest = _swap_text(trest, meal_p) if trest else trest
                    rain = _swap_text(rain, meal_p) or rain
                t_was, n_was = later['t'], str(later.get('n') or '')
                # 바로 앞이 같은 숙소 들름(「대절 차 출발」)이고 사이에 다른 일정이 없으면 한 칸으로 — 같은 곳을 연달아 적지 않는다
                prev = next((x for x in sorted(day['stops'], key=lambda x: x['t'], reverse=True)
                             if x is not later and x.get('p') == tk and x['t'] < s0['t']), None)
                if prev is not None and any(prev['t'] < x['t'] < s0['t'] for x in day['stops'] + day['meals'] if x is not prev):
                    prev = None
                if prev is not None:
                    later['t'] = prev['t']
                    day['stops'] = [x for x in day['stops'] if x is not prev]
                    its, lg, _, _ = measure(day, pd, i + 1)
                    j = next((k for k, it in enumerate(its) if it['key'] == tk and it['ts'] == later['t']), None)
                    if j is not None and j + 1 < len(its) and later.get('stay'):
                        room = its[j + 1]['t'] - ((lg[j] or {}).get('minutes') or 0) - tmin(later['t'])
                        room = room // 10 * 10
                        if room >= 30:
                            later['stay'] = min(later['stay'], room)
                else:
                    later['t'] = s0['t']
                    _early_checkin(B, i, pd, later)          # 앞 일정이 끝나는 대로(체크인 15:00 앞으로는 안 당김)
                if prev is not None:     # 한 칸으로 합친 들름 — 글은 차선책이 말하는 것 · 띠에 원래 들름 시각까지
                    later['n'] = cut('%s · %s 대신' % (trest or to, _nm(pd, s0)), 60)
                    w0 = re.split(r'\s*·\s*', n_was)[0] or '숙소 들름'
                    jo = '을' if '가' <= w0[-1] <= '힣' and (ord(w0[-1]) - 0xAC00) % 28 else '를'
                    span = ('%s–%s · %s %s%s 당김' % (later['t'], hm(tmin(later['t']) + later['stay']), t_was, w0, jo)
                            if later.get('stay') else later['t'])
                else:
                    span = later['t']
                frags.append('%s → %s(%s %s)' % (_nm(pd, s0), to, _short(pd, tk), span))
                new_txt, rep_from = to, _nm(pd, s0)
                _look_move(B, i, pd, s0.get('p'), later, cut(trest or to, 30))
                carrier = later
            else:                        # 비 줄이 가리키는 곳을 첫 자리에
                s0 = rest.pop(0)
                _out(s0, '')
                carrier = {'t': s0['t'], 'p': tk, 'name': None, 'stay': s0.get('stay'), 'w': _wdef(pd, tk), 'm': None,
                           'n': cut(('%s · ' % trest if trest else '') + '%s 대신' % _nm(pd, s0), 60)}
                day['stops'].append(carrier)
                frags.append('%s → %s' % (_nm(pd, s0), to))
                new_txt, rep_from = to, _nm(pd, s0)
                _look_move(B, i, pd, s0.get('p'), carrier, cut(to, 30))
            if rest:                     # 한 곳으로 다 메우지 못한 나머지 — 뺀다(되돌리는 줄에 남음)
                for s in rest:
                    _out(s, '')
                    _look_move(B, i, pd, s.get('p'), carrier, cut(to, 30))
                frags.append(' · '.join('%s → 뺌' % _nm(pd, s) for s in rest))
    if not moved:
        return frags, moved, back
    sc = day.get('screen') or ['—'] * 5
    if gone and rain and new_txt == to:
        sc[0] = cut(rain, 120)
    elif subbed:                 # 다른 곳으로 바꾼 날 — 장면 줄 · 판단 줄이 옛 장소를 말하지 않게
        sc[0] = cut(rain, 120) if (rain and mode == 'rain' and not gone) else cut(' · '.join('%s 대신 %s' % x for x in subbed), 120)
    gone_keys = {k for _, _, k in moved}
    toks = _toks(nm for nm, _, k in moved if not any(x.get('p') == k for x in day['stops']))
    if new_txt and (any(w in str(sc[1]) for w in toks) or ((mode == 'view' or sun_hit) and re.search(SKY_WORDS, str(sc[1])))):
        sc[1] = cut('이미 %s%s 바꿈' % (new_txt, _josa_ro(new_txt)), 120)
    elif any(w in str(sc[1]) for w in toks):
        sc[1] = '—'
    day['screen'] = sc
    hit = lambda p: any(w in p for w in toks) or (sun_hit and bool(re.search(SUN_WORDS, p)))
    # 큰 장면(날 머리 · 표지 목록 · 날짜별 표 · 코디 제목)이 옛 장소를 말하면 바꾼 곳으로 — 뒤 조각이 같은 말을 되풀이하면 뺀다
    big = str(day.get('big') or '')
    if big and hit(big):
        if subbed and not gone:
            rep_from = next((nm for nm, _ in subbed if any(w in big for w in _toks([nm]))), subbed[0][0])
        repl = (cut('%s 대신 %s' % (rep_from, new_txt), 40) if rep_from else cut(new_txt, 40)) if new_txt else None
        pl = _toks([_short(pd, tk)]) if tk else set()
        dup = lambda p: bool(repl) and bool(_tokset(p) - pl) and (_tokset(p) - pl) <= _tokset(repl)
        day['big'] = _swap_text(big, lambda p: hit(p) or dup(p), repl) or day.get('title') or ''
    # 날 제목 · 분위기 줄 — 옛 장소(해 장면을 바꿨으면 노을 · 강변 같은 말까지)를 말하는 조각을 바꾼 곳으로
    new_short = cut(new_txt.split(' · ')[0], 16) if new_txt else ''
    if tk and gone and _cat(pd, tk) != 'stay' and any(x.get('p') == tk for x in day['stops']):
        new_short = _short(pd, tk)            # 「치훌리 더 오래」 같은 차선책 글 대신 장소 이름으로
    mhit = lambda p: hit(p) or (sun_hit and bool(re.search(SCENE_WORDS, p)))
    seen = set(re.findall(SCENE_WORDS, ' '.join(gone_txt)))       # 뺀 곳의 이름 · 메모에 있던 경치 말(바닷가 · 숲길 …)
    thit = lambda p: hit(p) or any(w in p for w in seen)
    t2 = _retext(day.get('title'), thit, new_short)
    if t2 != day.get('title'):
        day['title'] = t2 or new_short or day.get('title')
    m2 = _retext(day.get('mood'), mhit, new_short)
    if m2 != day.get('mood'):
        if m2 == day.get('title'):
            m2 = ''
        day['mood'] = m2 or ('%s 피하는 일정' % (word or '비') if mode == 'rain' else '하늘 대신 %s' % (new_short or '실내'))
    lk = day.get('look')
    if lk and lk.get('p') not in gone_keys and any(w in str(lk.get('title') or '') for w in toks):
        lk['title'] = ''
    return frags, moved, back


def _free_at(B, k, t, need, pd):
    """k 날 t 부터 need 분이 비어 있나 — 들름 · 끼니(머묾 모르면 60분)와 겹치지 않고 날씨 판으로 바꾼 날이 아님."""
    d = B['days'][k]
    if any(str(r[0]) in WEATHER_FIX for r in d.get('alt') or []) or any('대신' in (s.get('n') or '') for s in d['stops']):
        return False
    for x in d['stops'] + d['meals']:
        a = tmin(x['t'])
        if a is None:
            continue
        b = a + (x.get('stay') if x.get('stay') is not None else 60)
        if a < t + need and t < b:
            return False
    return True


def _r_view(B, sig, pd):
    if not sig.get('day'):
        return [], ['시야가 막힘: 맑은 시야가 필요한 곳이 일정에 없음']
    i = sig['day'] - 1
    day = B['days'][i]
    pool = [s for s in _after(day, sig['at']) if _needs(pd, s.get('p'), 'clear')]
    w = fold(sig.get('what') or '')
    named = [s for s in pool if w and w in fold(' '.join(str(x or '') for x in ((_place(pd, s['p']) or {}).get('name'),
                                                                               (_place(pd, s['p']) or {}).get('area'), s.get('name'))))]
    targets = named or pool
    if not targets:
        return [], ['%d일: 맑은 시야가 필요한 곳이 남아 있지 않음' % (i + 1)]
    keys0 = {x.get('p') for x in day['stops'] + day['meals']}
    day0 = copy.deepcopy(day)
    frags, moved, _ = _swap_out(B, i, targets, pd, 'view')
    _hide_new_tags(B['days'][i], pd, keys0)
    if moved:
        frags += _after_cut(B, i, pd, day0, False)
    out = [(i + 1, ' · '.join(frags), '연기로 시야가 막혀서' if sig.get('smoke') else '시야가 막혀서')]
    if sig.get('smoke'):
        _screen_add(day, 3, '마스크')
        out.append((i + 1, '챙길 것 → 마스크', '연기가 있어서'))
    if not moved:
        return out, []
    dates = _dates(B)
    nm, t, key = moved[0]

    def _open_evening(x):
        st = sorted(B['days'][x]['stops'], key=lambda s: s['t'])
        ss_, _ = _sun_times(pd, None, dates[x])
        return not (st and _cat(pd, st[-1].get('p')) == 'hub' and (ss_ is None or tmin(st[-1]['t']) < ss_))
    # 남은 날 가운데 그 시각이 비어 있는 가장 가벼운 날(들르는 곳이 적은 날 · 동점이면 앞 날)에만 다시 가 볼 시각을 적는다
    later = []
    for k in range(i + 1, len(B['days'])):
        ss, _ = _sun_times(pd, key, dates[k])
        if ss is not None and _open_evening(k) and _free_at(B, k, ss - 30, 60, pd):
            later.append((k, ss))
    if later:
        k, ss = min(later, key=lambda x: (len([s for s in B['days'][x[0]]['stops'] if _cat(pd, s.get('p')) not in ('stay', 'hub')]), x[0]))
        when = '%s 도착 · 해 지기 30분 전' % hm(ss - 30)
        _alt_add(B['days'][k], '걷히면', '%s 다시 — %s' % (nm, when))
        out.append((k + 1, '다시 볼 기회 → %d일 %s %s' % (k + 1, nm, when), '하늘이 열리면 놓치지 않으려고'))
    elif not [k for k in range(i + 1, len(B['days'])) if _open_evening(k)]:     # 남은 날이 없음 — 해 지기 전이면 차선책에만 한 줄
        ss, _ = _sun_times(pd, key, dates[i])
        ref = max(tmin(sig['at']) if sig.get('at') else 0, tmin(t) or 0)
        if ss is not None and ref < ss - 30:
            _alt_add(day, '걷히면', '%s — 해 지기 전(%s)에 걷히면 원래대로' % (nm, hm(ss)))
    return out, []


def _wx_look(day, pd, kind):
    """추위 · 더위 날의 코디 — 기본판은 그 날씨에 맞는 그림으로 다시 고르고(반대 옷은 맨 뒤) · 팩 판은 그림을 못 바꾸므로
    반대 옷 말이 있으면 카드에 차림 한 줄. → 띠 「챙길 것」 줄에 붙일 덧말."""
    from .generic import wx_note, wx_strip, WX_NOTE
    lk = day.get('look')
    if not isinstance(lk, dict):
        return ''
    word = '더운 날' if kind == '더위' else '추운 날'
    if _gen(pd) and lk.get('p'):
        lk['auto'], lk['wx'] = 'card', kind
        return ' · 코디도 %s 차림으로' % word
    if lk.get('card') in pd.looks:
        # 앞 신호(같은 날 더위 → 추위 …)가 붙인 차림 말은 걷고 새 날씨 말만 — 한 카드에 반대 지침이 함께 실리지 않게
        mom = wx_note(pd.looks[lk['card']] or {}, kind, wx_strip(lk.get('mom')))
        if mom != (lk.get('mom') or ''):
            lk['mom'] = mom
            if WX_NOTE[kind] in mom:
                return ' · 코디 카드에 %s 차림 한 줄' % word
    return ''


WX_ADD = {'추위': '한 겹 더 · 장갑 · 핫팩', '더위': '모자 · 물 · 그늘에서 쉬기'}
WX_WORD = {'추위': '추운 날', '더위': '더운 날'}


def _screen_drop(day, idx, text):
    """머리 칸 idx 에서 앞 반영이 붙인 말(text)을 걷는다 — 다 걷히면 「—」."""
    sc = day.get('screen') or ['—'] * 5
    v = str(sc[idx] or '')
    if text not in v:
        return False
    v = v.replace(' · ' + text, '').replace(text + ' · ', '').replace(text, '')
    sc[idx] = v.strip(' ·') or '—'
    day['screen'] = sc
    return True


def _wx_flip(day, pd, kind):
    """같은 날 반대 날씨(더위 → 추위 · 추위 → 더위)가 앞서 반영됐으면 그 말을 판에서 걷는다(옷 칸 · 카드 한 줄 · 코디 날씨).
    → 띠 조각(「더운 날 차림 → 추운 날 차림으로」) 또는 ''."""
    from .generic import WX_NOTE
    opp = '더위' if kind == '추위' else '추위'
    lk = day.get('look') if isinstance(day.get('look'), dict) else {}
    had = WX_ADD[opp] in str((day.get('screen') or [''] * 5)[3] or '') or lk.get('wx') == opp \
        or WX_NOTE[opp] in str(lk.get('mom') or '')
    if not had:
        return ''
    _screen_drop(day, 3, WX_ADD[opp])
    if lk.get('wx') == opp:
        lk.pop('wx', None)
    return '%s 차림 → %s 차림으로' % (WX_WORD[opp], WX_WORD[kind])


def _rain_keep(B, day, pd, s):
    """비 · 눈이어도 빼지 않는 들름 — 손님 소원(wish) 낱말이 이름에 든 곳 · 그날 「비」 줄이 「그대로」라 적은 날의 사원 · 성당
    (261212 독립 검증: 소원 「모스크」인데 비 와요에 술탄아흐메트 모스크를 뺌 · 지시문 「꼭이라고 한 소원은 지우지 않음」)."""
    nm = _nm(pd, s)
    wish = [w.strip() for w in re.split(r'[·,/]|\s+', re.sub(r'<[^>]*>', '', str(B['trip'].get('wish') or ''))) if len(w.strip()) >= 2]
    if any(w in nm for w in wish):
        return True
    rain = next((str(r[1]) for r in day.get('alt') or [] if isinstance(r, (list, tuple)) and len(r) > 1 and str(r[0]).startswith('비')), '')
    return bool('그대로' in rain and re.search(r'temple|church|mosque|cathedral|palace|museum', str(_attr(pd, s.get('p')).get('kind') or '')))


def _r_weather(B, sig, pd):
    i = sig['day'] - 1
    day = B['days'][i]
    kind = sig.get('what') or '비'
    # 배 타고 내리는 곳은 빼지도 · 걷기 · 머묾을 줄이지도 않는다 — 빼면 물을 건너는 길이 끊긴 채 섬 일정만 남고
    # 선착장의 짧은 머묾(배 기다림)에 걷기를 붙이면 판이 어긋난다
    pool = [s for s in _after(day, sig['at']) if _needs(pd, s.get('p'), 'dry') and _cat(pd, s.get('p')) not in ('stay', 'hub')
            and not is_ferry(day, s, pd, i + 1) and not (kind in ('비', '눈') and _rain_keep(B, day, pd, s))]
    flip = _wx_flip(day, pd, kind) if kind in ('추위', '더위') else ''
    if not pool and not flip:
        return [], ['%d일: 바깥 일정이 남아 있지 않음' % (i + 1)]
    if kind in ('추위', '더위'):
        day0 = copy.deepcopy(day)
        stays, walks, keep = [], [], set()
        names = [_nm(pd, s) for s in pool]
        for s in sorted(pool, key=lambda x: 0 if _scene_stop(B, i, x, pd) else 1):     # 장면 들름 먼저 — 접히지 않게
            nm, t = _nm(pd, s), tmin(s['t'])
            lb = ('%s %s' % (nm, s['t'])) if names.count(nm) > 1 else nm     # 같은 이름이 두 번 — 띠에서 시각으로 구별
            old = s.get('stay') or 0
            if old > 30 and t is not None:
                # 바깥은 30분 — 노을 장면은 일몰까지 · 코디 자리는 코디 시각 창 끝까지(판에 적힌 사진 시각이 머묾 밖으로 나가지 않게)
                need, lt = _scene_end(B, i, s, pd), _look_win(day, s)
                end = max([t + 30] + ([need] if need is not None else []) + ([lt[-1]] if lt else []))
                new = min(old, end - t)
                why = '(%s %s까지)' % (hm(end), '노을' if need is not None and end <= need + 15 else '사진') if new > 30 else ''
                if old - new >= 10:
                    stays.append('%s 머묾 %s → %s%s' % (lb, dur(old), dur(new), why))
                    s['stay'] = new
                elif new > 30:
                    keep.add(id(s))      # 머묾은 바꾸지 않음 — 띠에 「그대로」를 변경처럼 싣지 않는다(걷기 조각에 덧말로만)
                # 10분 안쪽으로만 줄어드는 들름은 그대로 두고 적지 않는다(1분 · 5분 줄임은 판만 어수선하게 함)
            old_w = _w(pd, s)
            if old_w > 15:
                s['w'] = 15
                _rewrite_minutes(day, [nm], old_w, 15)
                extra = _far_fix(B, i, s, pd, 15)    # 등대 … 끝이 정해진 길은 입구 쪽만 — 판도 띠와 같게
                rest = bool(_sun_scene(B, i, s, pd) and (s.get('stay') or 0) - 15 >= 30)
                _note_walk(s, 15, '나머지는 노을 보기' if rest else None)
                tail = ('(%s까지 머묾)' % ('노을' if _scene_end(B, i, s, pd) is not None else '사진 시각')) if id(s) in keep else ''
                walks.append('%s 걷기 %d분 → 15분%s%s' % (lb, old_w, tail, (' — ' + extra) if extra else ''))
        frags = ([flip] if flip else []) + stays + walks     # 앞 날씨를 뒤집었으면 그 말 · 실제로 바뀐 머묾이 맨 앞
        frags += _after_cut(B, i, pd, day0, False)      # 새로 생긴 빈 시간은 띠와 차선책 「빈 시간」 줄에
        add = WX_ADD[kind]
        _screen_add(day, 3, add)
        gear = add + _wx_look(day, pd, kind)
        rows = [(i + 1, ' · '.join(frags), WEATHER_WHY[kind])] if frags else []
        return rows + [(i + 1, '챙길 것 → %s' % gear, WEATHER_WHY[kind])], []
    day0 = copy.deepcopy(day)
    frags, moved, back = _swap_out(B, i, pool, pd, 'rain', kind)
    if moved:
        # 뺀 산 · 초원과 같은 산 위 끼니는 이 판에 바꿀 곳이 없다 — 남긴 사실을 띠에 적는다(산길 상황을 보고 가게)
        left = {x.get('p') for x in day['stops']}
        hills = {_attr(pd, k).get('area') for _, _, k in moved if k and k not in left and _attr(pd, k).get('area')
                 and re.search(r'grass|peak|mountain|hill', str(_attr(pd, k).get('kind') or ''))}     # 「중산」 같은 동네 이름은 산이 아님
        for m in sorted(day['meals'], key=lambda x: x['t']):
            a = _attr(pd, m.get('p')).get('area')
            if a in hills and m['t'] >= min(t for _, t, _ in moved):
                frags.append('%s %s 끼니는 그대로 — %s 길 상황 보고 가기' % (_nm(pd, m), m['t'], a))
                _screen_add(day, 1, '%s 길 상황 보고 %s 가기' % (a, _nm(pd, m)))
        frags += _after_cut(B, i, pd, day0, False)
    lk = day.get('look')
    if kind == '바람' and _gen(pd) and isinstance(lk, dict) and lk.get('p'):
        lk['auto'], lk['wind'] = 'card', True      # 바람 센 날 — 기본판 코디는 걸치거나 날리는 옷을 피해 다시 고른다
    elif kind == '바람' and isinstance(lk, dict) and lk.get('card') in pd.looks:
        # 팩 판: 그림은 다시 고르지 못한다 — 걸치거나 날리는 옷(케이프 · 숄 …)이면 카드에 바람 차림 한 줄
        from .generic import WINDY_LOOK, WINDY_NOTE
        ent = pd.looks[lk['card']] or {}
        if re.search(WINDY_LOOK, json.dumps([ent.get('woman'), ent.get('man'), ent.get('man_line')], ensure_ascii=False)) \
                and WINDY_NOTE not in str(lk.get('mom') or ''):
            lk['mom'] = cut(' · '.join(x for x in (WINDY_NOTE, lk.get('mom') or '') if x), 70)
    add = WEATHER_GEAR[kind]
    _screen_add(day, 3, add)
    if kind in ('비', '눈') and isinstance(lk, dict) and lk.get('card') in pd.looks:
        # 그림을 다시 고르지 않는 비 · 눈 날 — 신발이 샌들 · 스웨이드 같은 것이면 카드에 한 줄(더위로 다시 고른 가벼운 차림 등)
        from .generic import RAIN_SHOES
        ent = pd.looks[lk['card']] or {}
        shoes = json.dumps([(ent.get('woman') or {}).get('shoes'), (ent.get('man') or {}).get('shoes')], ensure_ascii=False)
        note = '%s 오는 날 — 샌들 대신 방수 신발' % kind
        if re.search(RAIN_SHOES, shoes) and note not in str(lk.get('mom') or ''):
            lk['mom'] = cut(' · '.join(x for x in (note, lk.get('mom') or '') if x), 70)
            add = add + ' · 코디 카드에 %s 오는 날 신발 한 줄' % kind
    if moved:
        seen, bk = set(), []
        for nm, t in back:
            if nm not in seen:
                seen.add(nm)
                bk.append('%s %s' % (nm, t))
        day['alt'] = [r for r in day.get('alt') or [] if not str(r[0]).startswith('비')]
        calm = '잦아들면' if kind == '바람' else '그치면' if kind == '눈' else '개면'
        if bk:
            _alt_add(day, calm, '원래대로 %s' % ' · '.join(bk), front=True)
        sc = day['screen']
        sc[4] = cut('이미 %s 일정으로 바꿈%s' % (kind, (' · %s %s' % (calm, ' · '.join(bk))) if bk else ''), 120)
    return [(i + 1, ' · '.join(frags), WEATHER_WHY[kind]), (i + 1, '챙길 것 → %s' % add, WEATHER_WHY[kind])], []


TIME_RE = r'(?<![\d:/.])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])'
EVENING_LIMIT = 21 * 60          # 일정 첫머리가 이 시각 뒤로 밀리면 그날을 이 판에 다시 짜지 않는다
NIGHT = 22 * 60                  # 배 타는 시각이 이 뒤로 밀리면 그날을 이 판에 다시 짜지 않는다(물 건너는 길을 지어내지 않음)
HUB_DWELL = 60                   # 도착 공항 머묾(입국 · 짐 찾기)으로 지키는 최대 분 — 첫 판이 이보다 길게 비워 두면 그 넘는 만큼만 흡수
TRIM_MIN = 30                    # 늦어짐을 메우려고 들름 머묾을 줄일 때의 바닥(숙소 쉼 · 체크인도 이만큼은 남김)


def _sun_ll(brief, i, pd):
    """그 날 해 시각을 잰 자리 — 조립(_sun_for)과 같은 순서: 고정한 자리 → 해 장면 장소 → 그날 밤 숙소 → 도시 가운데."""
    d = brief['days'][i]
    if d.get('sun_ll'):
        return list(d['sun_ll'])
    from .day import _sun_item
    try:
        it = _sun_item(itinerary.merge_day(copy.deepcopy(d), pd), pd, _dates(brief)[i], d.get('sun_p'))
    except Exception:
        it = None
    ll = ((it or {}).get('place') or {}).get('ll')
    if not ll:
        k = _stay_key(brief, i)
        ll = (pd.places.get(k) or {}).get('ll') if k else None
    if not ll:
        ll = pd.cfg.get('center')
    return list(ll) if ll else None


def _dusk(brief, i, pd):
    ll = _sun_ll(brief, i, pd)
    if not ll:
        return None, None
    r = capsun.compute(ll[0], ll[1], _dates(brief)[i].isoformat(), pd.cfg.get('tz', 'UTC'))
    return tmin((r.get('sunset') or '')[:5]), tmin((r.get('civil_dusk') or '')[:5])


def _shift_times(text, at, mins, late=None):
    """글 속 HH:MM 가운데 at 뒤 시각만 mins 만큼 민다(날짜 12/11 · 금액은 그대로).
    late 를 주면 그 시각을 넘게 밀리는 조각은 걷는다(23:59 같은 꽉 찬 시각을 적지 않는다) — 다 걷히면 ''."""
    mf = mins if callable(mins) else (lambda t: mins)     # 시각마다 밀리는 분이 다를 수 있다(빈 시간이 흡수한 뒤)

    def f(m):
        t = int(m.group(1)) * 60 + int(m.group(2))
        return hm(min(t + mf(t), 23 * 60 + 59)) if t >= at else m.group(0)
    s = str(text or '')
    if late is not None:
        over = lambda p: any(int(a) * 60 + int(b) >= at and int(a) * 60 + int(b) + mf(int(a) * 60 + int(b)) > late
                             for a, b in re.findall(TIME_RE, p))
        if any(over(p) for p in re.split(SEP, s)):
            s = _swap_text(s, over)
    return re.sub(TIME_RE, f, s)


def _forget(day, names, sun=False, near=None):
    """뺀 곳을 말하는 장면 줄 · 큰 장면(날 머리 · 표지 목록 · 날짜별 표) · 분위기 · 날 제목 조각을 걷는다.
    판단 줄은 그 곳 이름 전체(해 장면이면 노을 낱말) · 그 곳 시각 둘레(near)가 든 조각만 — 같은 동네 다른 일정 판단은 남긴다.
    날 제목은 이름 전체 · 노을 낱말만 본다. 다 걷히면 분위기 줄 → 큰 장면 순으로 채운다(같은 말을 두 줄에 되풀이하지 않음)."""
    toks = _toks(names)
    full = [re.sub(r'\(.*?\)', '', n).strip() for n in names if n]
    sunp = lambda p: sun and bool(re.search(SUN_WORDS, p))
    pred = lambda p: any(w in p for w in toks) or sunp(p)
    tpred = lambda p: any(n and n in p for n in full) or sunp(p)
    # 「17:00까지 체크인 못 하면 부두 빼고 냄비집 직행」처럼 뺀 곳을 빼는 조건 판단 — 이미 뺐으니 남기지 않는다
    dropq = lambda p: any(w in p for w in toks) and bool(re.search(r'빼고|빼기|건너뛰|생략', p))
    pred1 = lambda p: tpred(p) or dropq(p) or bool(near and any(near(int(a) * 60 + int(b)) for a, b in re.findall(TIME_RE, p)))
    sc = day.get('screen') or ['—'] * 5
    for k, pr in ((0, pred), (1, pred1)):
        if isinstance(sc[k], str) and any(pr(p) for p in re.split(SEP, sc[k])):
            sc[k] = _swap_text(sc[k], pr) or '—'
    day['screen'] = sc
    nostar = lambda x: re.sub(r'\s*[★☆]+\s*$', '', str(x or ''))
    title0, mood0, big0 = str(day.get('title') or ''), str(day.get('mood') or ''), str(day.get('big') or '')
    t2 = _retext(title0, tpred)
    m2 = _retext(mood0, pred)
    b2 = (_swap_text(big0, pred) if pred(big0) else big0)
    if t2 != title0 and not t2:
        star = (re.search(r'\s*[★☆]+\s*$', title0) or [''])[0]
        up = nostar(m2 or b2)
        t2 = (up + star) if up else title0
        if up and up == nostar(m2):
            m2 = ''
    if b2 != big0 and not b2:
        b2 = nostar(t2)
    if m2 != mood0 and not m2 and mood0 and nostar(b2) != nostar(t2):
        m2 = b2
    if mood0 and not m2 and full:            # 분위기 줄이 비면 조립이 큰 장면을 되풀이한다 — 뺀 사실을 그대로 적는다
        ch = full[0][-1]
        m2 = cut('%s%s 뺀 날' % (full[0], '은' if '가' <= ch <= '힣' and (ord(ch) - 0xAC00) % 28 else '는'), 40)
    day['title'], day['big'] = t2, b2
    if m2 != mood0:
        day['mood'] = m2


def _delay_shifts(day, pd, n, at, mins, has_at, cut_to=None):
    """늦어짐을 빈 시간이 흡수하게 — 일정마다 실제로 밀리는 분. → (items, [분]) · items = 그날 merge_day(코디 자리 뺌).
    at 뒤 첫 일정: 앞 일정이 끝나고(진행 중이면 그 끝) at 부터 떠나야 할 때까지의 여유만큼 덜 밀린다(그날 첫 일정이면 그대로 밀림).
    그 뒤: 앞 일정 끝 + 이동 뒤 원래 시각까지 빈 만큼 덜 밀린다(원래 빠듯하던 구간이 새로 밀리게 하지는 않음).
    머묾을 모르는 끼니는 60분 · 숙소 들름 같은 머묾 없는 곳은 0분으로 센다. cut_to = {item 번호: 줄인 머묾}."""
    d2 = dict(day)
    d2['look'] = None
    its, lg, _, _ = measure(d2, pd, n)

    def leg(k):
        l_ = lg[k] if k < len(lg) else None
        return (l_.get('minutes') or 0) if l_ and not l_.get('same') else 0

    def du(k):
        if cut_to and k in cut_to:
            return cut_to[k]
        it = its[k]
        if it['stay'] is None and it['meal'] is None and k + 1 < len(its) and _cat(pd, it['key']) == 'hub':
            # 도착 공항(입국 · 짐 찾기) — 머묾 값이 없어도 첫 판의 머묾(떠나는 시각 − 도착)은 고정 절차라 줄이지 않는다
            return max(0, min(its[k + 1]['t'] - leg(k) - it['t'], HUB_DWELL))
        return it['stay'] if it['stay'] is not None else (60 if it['meal'] is not None else 0)
    sh, started = [0] * len(its), False
    for j, it in enumerate(its):
        if it['t'] < at:
            continue
        if not started:
            started = True
            if not has_at or j == 0:
                slack = 0                # 그날 첫 일정(도착 공항 …)은 늦어진 만큼 그대로 밀린다
            else:
                slack = it['t'] - leg(j - 1) - max(at, its[j - 1]['t'] + du(j - 1))
            sh[j] = max(0, mins - max(0, slack))
        else:
            gap = it['t'] - (its[j - 1]['t'] + du(j - 1) + leg(j - 1))
            sh[j] = max(0, sh[j - 1] - max(0, gap))
    return its, [min(mins, -(-v // 5) * 5) for v in sh]      # 5분 단위로 올림(16:34 같은 시각을 적지 않음)


def _r_delay(B, sig, pd):
    mins = sig.get('minutes')
    if not mins:
        return [], ['늦어짐: 몇 분인지 못 읽음']
    i = sig['day'] - 1
    day = B['days'][i]
    date = _dates(B)[i]
    at = tmin(sig['at']) if sig.get('at') else 0
    from .day import _sun_item
    its0 = itinerary.merge_day(day, pd)
    w0 = measure(day, pd, i + 1)[3]
    _, cd0 = _dusk(B, i, pd)         # 판이 적는 박명 끝과 같은 자리 · 같은 셈

    def _key(x):                 # 경고 글의 시각 · 분 숫자는 밀면 바뀐다 — 숫자를 지우고 같은 문제인지 본다
        return re.sub(r'\d+', '#', x)
    k0 = {_key(x) for x in w0}

    def _bad():
        return [x for x in measure(day, pd, i + 1)[3] if ('모자람' in x or '늦음' in x) and _key(x) not in k0]
    sun0 = _sun_item(its0, pd, date, day.get('sun_p'))
    sun_key = sun0['key'] if sun0 and sun0['key'] else None
    stops = sorted(day['stops'], key=lambda s: s['t'])
    end_hub = stops[-1] if len(stops) > 1 and _cat(pd, stops[-1].get('p')) == 'hub' and \
        all(tmin(m['t']) < tmin(stops[-1]['t']) for m in day['meals']) else None
    if end_hub is not None:
        # 출국 공항 — 공항에 닿은 뒤나 공항 가는 길에 늦어지면 이 판에서 옮길 일정이 없다(출국편 시각은 못 옮김)
        ht = tmin(end_hub['t'])
        lg_ = measure(day, pd, i + 1)[1]
        ride = ((lg_[-1] or {}).get('minutes') or 0) if lg_ else 0
        hn = '%s %s' % (_nm(pd, end_hub), end_hub['t'])
        if at >= ht:
            return [], ['%d일: %s 출국 시각 뒤라 이 판에서 옮길 일정이 없음 — 출국편이 늦어지면 항공사 안내를 따르세요' % (i + 1, hn)]
        if at >= ht - ride:
            return [], ['%d일: %s 가는 길에 %s 늦어지면 %s쯤 닿음 — 📞 항공사에 탑승 마감 확인' % (
                i + 1, hn, dur(mins), hm(min(ht + mins, 23 * 60 + 59)))]
    last_hub = end_hub
    orig = {id(x): tmin(x['t']) for x in day['stops'] + day['meals']}
    all0 = list(day['stops']) + list(day['meals'])
    moving = [s for s in day['stops'] if orig[id(s)] >= at and s is not last_hub]
    fixed = [('m', m) for m in day['meals'] if orig[id(m)] >= at and _booked(pd, m.get('p'))] + ([('h', last_hub)] if last_hub else [])
    free_meals = [m for m in day['meals'] if orig[id(m)] >= at and not _booked(pd, m.get('p'))]
    if not moving and not free_meals and not fixed:
        return [], ['%d일: %s 뒤에 밀 일정이 없음' % (i + 1, sig.get('at') or '그 시각')]
    LATE = 23 * 60 + 30
    day0 = copy.deepcopy(day)
    ss0 = _dusk(B, i, pd)[0]
    # 늦어진 만큼을 빈 시간이 흡수하면 그 뒤는 밀지 않는다 — 일정마다 실제로 밀리는 분
    its_d, shv = _delay_shifts(day, pd, i + 1, at, mins, bool(sig.get('at')))

    def _ix(x):
        return next((j for j, it in enumerate(its_d) if it['ts'] == x['t'] and (
            (x.get('p') and it['key'] == x.get('p')) or (not x.get('p') and it['name'] == (x.get('name') or '')))), None)
    trims = []
    has_at = bool(sig.get('at'))
    shf = lambda ct=None: _delay_shifts(day, pd, i + 1, at, mins, has_at, ct)[1]

    def _stop_of(j):
        return next((s for s in day['stops'] if s.get('p') == its_d[j]['key'] and s['t'] == its_d[j]['ts']), None)

    def _trim_for(tj, base):
        """tj 앞 들름 머묾을 뒤에서부터 줄여(늦어진 시각에 진행 중인 들름 포함 · 30분까지 · 10분 넘게 · 5분 단위)
        tj 가 밀리는 분을 0으로 — 덜 줄여도 되면 덜 줄인다. → cut_to(base 에 더함)."""
        cut_to = dict(base)
        for j in range(tj - 1, -1, -1):
            it = its_d[j]
            if it['meal'] is not None:
                continue
            if it['t'] < at and (it['stay'] is None or it['t'] + it['stay'] <= at):
                break                    # 늦어지기 전에 끝난 들름 — 그 앞은 볼 것 없음
            s_ = _stop_of(j)
            if it['stay'] is None or s_ is None or _cat(pd, it['key']) == 'hub' or is_ferry(day, s_, pd, i + 1):
                continue
            if shf(cut_to)[tj] <= 0:
                break
            floor = max(TRIM_MIN, at - it['t'])
            for c in range(10, it['stay'] - floor + 1, 5):
                cut_to[j] = it['stay'] - c
                if shf(cut_to)[tj] <= 0:
                    break
            if j in cut_to and it['stay'] - cut_to[j] < 10:
                cut_to.pop(j)
        return cut_to
    cut_all, why_cut = {}, {}
    sun_obj = next((s for s in day['stops'] if sun_key and s.get('p') == sun_key and orig[id(s)] == sun0['t'] and orig[id(s)] >= at), None)
    sj = _ix(sun_obj) if sun_obj is not None else None
    if sj is not None and shv[sj] > 0 and _cat(pd, sun_key) not in ('stay', 'hub') and ss0 is not None:
        # 노을 장면은 시각을 지킨다 — 그 앞 들름(진행 중인 들름 · 숙소 쉼 포함) 머묾을 줄여 늦어진 만큼을 메운다.
        # 해 지기 전(첫 판이 해 진 뒤면 첫 판 시각)에 닿거나 · 빼거나 야경으로 돌릴 것을 남은 빛 안으로 당길 때만
        t_s = its_d[sj]['t']

        def rank(v):
            a = t_s + v
            return 0 if (v <= 0 or a < ss0) else 1 if (cd0 is not None and a < cd0) else 2
        ct = _trim_for(sj, cut_all)
        if ct != cut_all:
            v2 = shf(ct)[sj]
            if rank(v2) < rank(shv[sj]) or (rank(v2) == 0 and v2 < shv[sj]):
                for j in ct:
                    if j not in cut_all:
                        why_cut[j] = ('%s 노을 시각 지키려고' if rank(v2) == 0 else '%s 남은 빛에 닿으려고') % _nm(pd, sun_obj)
                cut_all = ct
    hj = _ix(last_hub) if last_hub is not None else None
    if hj is not None and shf(cut_all)[hj] > 0:
        # 출국 공항 시각은 못 옮긴다 — 그 앞 들름 머묾을 줄여 지킬 수 있으면 줄인다(못 지키면 뒤에서 정직하게 알림)
        ct = _trim_for(hj, cut_all)
        if ct != cut_all and shf(ct)[hj] <= 0:
            for j in ct:
                if j not in cut_all:
                    why_cut[j] = '%s %s 출국 시각 지키려고' % (_nm(pd, last_hub), last_hub['t'])
            cut_all = ct
    if cut_all:
        shv = shf(cut_all)
        for j, v in sorted(cut_all.items()):
            st_ = _stop_of(j)
            trims.append('%s 머묾 %s → %s(%s)' % (_nm(pd, st_), dur(st_['stay']), dur(v), why_cut.get(j, '')))
            st_['stay'] = v

    def sh(x):
        j = _ix(x) if id(x) in orig else None
        return shv[j] if j is not None else mins
    shift = {id(x): sh(x) for x in day['stops'] + day['meals']}
    for s in moving:             # 도착 공항이 자정 가까이로 밀리면 그날을 이 판에 다시 짜 넣을 수 없다 — 거짓 시각을 적지 않는다
        if _cat(pd, s.get('p')) == 'hub' and orig[id(s)] + shift[id(s)] > LATE:
            return [], ['%d일: %s 도착이 %s 뒤로 밀려 그날 일정을 이 판에 다시 짜지 못함 — 도착한 뒤 다시 알려 주세요'
                        % (i + 1, _nm(pd, s), hm(LATE))]
    for s in moving:             # 숙소 도착이 자정 가까이로 · 배 시각이 밤늦게로 밀리면 그날을 이 판에 다시 짜지 않는다
        nt = orig[id(s)] + shift[id(s)]
        if (_cat(pd, s.get('p')) == 'stay' and nt > LATE) or (nt > NIGHT and is_ferry(day, s, pd, i + 1)):
            return [], ['%d일: %s %s이 %s 뒤로 밀려 그날 일정을 이 판에 다시 짜지 못함 — 새 시각이 정해지면 다시 알려 주세요'
                        % (i + 1, _nm(pd, s), '도착' if _cat(pd, s.get('p')) == 'stay' else '배 시각',
                           hm(LATE if _cat(pd, s.get('p')) == 'stay' else NIGHT))]
    first = min([orig[id(x)] + shift[id(x)] for x in moving + free_meals] or [None]) if (moving or free_meals) else None
    if first is not None and last_hub is None and first >= EVENING_LIMIT:
        return [], ['%d일: 일정 첫머리가 %s로 밀려 그날을 이 판에 다시 짜지 못함 — 새 시각이 정해지면 다시 알려 주세요'
                    % (i + 1, hm(min(first, 23 * 60 + 59)))]
    def _hub_late():
        """출국 공항에 늦게 닿는 분(0 이하면 맞춤)과 그 앞 들름 — 밀린 들름이면 그 끝에서 · 아니면 늦어진 일이 끝나는 대로 떠난다."""
        its, lg, _, _ = measure(day, pd, i + 1)
        h = next((k for k in range(len(its) - 1, 0, -1) if its[k]['key'] == last_hub.get('p') and its[k]['ts'] == last_hub['t']), None)
        if h is None:
            return 0, None
        prev, ride = its[h - 1], ((lg[h - 1] or {}).get('minutes') or 0)
        po = next((x for x in day['stops'] + day['meals'] if x['t'] == prev['ts'] and (
            (x.get('p') and x.get('p') == prev['key']) or (not x.get('p') and (x.get('name') or '') == prev['name']))), None)
        if po is not None and id(po) in orig and orig[id(po)] >= at:
            end = prev['t'] + (prev['stay'] if prev['stay'] is not None else (30 if prev['meal'] is not None else 0))
        else:
            end = at + mins
        return end + ride - its[h]['t'], po

    def _hub_msg(late):
        return '%s %s 출국 — 늦어진 뒤 바로 가도 %s쯤 닿음 · 📞 항공사에 탑승 마감 확인' % (
            _nm(pd, last_hub), last_hub['t'], hm(min(tmin(last_hub['t']) + late, 23 * 60 + 59)))
    if last_hub is not None and not moving and not free_meals and not [f for k, f in fixed if k == 'm']:
        # 늦어진 뒤 남은 것이 출국 공항뿐 — 판에서 옮길 것이 없다. 공항에 맞출 수 있는지만 정직하게
        late = _hub_late()[0]
        if late > 0 and not trims:
            return [], ['%d일: %s부터 %s 늦어지면 %s' % (i + 1, sig.get('at') or '그 시각', dur(mins), _hub_msg(late))]
    if not trims and not any(shift[id(x)] for x in moving + free_meals + [f for k, f in fixed if k == 'm']):
        nx = min(moving + free_meals + [f for _, f in fixed], key=lambda x: orig[id(x)])
        return [], ['%d일: %s 늦어져도 다음 일정(%s %s) 전 빈 시간 안이라 일정은 그대로'
                    % (i + 1, dur(mins), _nm(pd, nx), nx['t'])]
    had = [x for x in moving if _cat(pd, x.get('p')) not in ('stay', 'hub')] + free_meals + [f for k, f in fixed if k == 'm']
    # 모두 같은 만큼 밀리면 「…부터 일정 → N 뒤로」 · 빈 시간이 일부를 메우면 밀린 곳마다 시각을 적는다(뒤에서)
    full = bool(moving + free_meals) and all(shift[id(x)] == mins for x in moving + free_meals) and not trims
    HEAD_FULL = '%s 일정 → %s 뒤로' % (('%s부터' % sig['at']) if sig.get('at') else '하루', dur(mins))
    HEAD_PART = '%s %s 늦어짐' % (('%s부터' % sig['at']) if sig.get('at') else '하루', dur(mins))
    frags = [HEAD_FULL] if full else [HEAD_PART] + trims
    gone_names, sun_gone, night_row = [], False, None

    def _dropm(m, why, close=None):
        """끼니 하나를 뺀다 — 예약하는 가게면 취소 전화까지 적는다(띠 · 차선책 · 예약표가 같은 말)."""
        bk = ' · 📞 예약했으면 취소' if _needs_booking(pd, m.get('p')) else ''
        frags.append('%s %s 끼니 → 뺌(%s)%s' % (_nm(pd, m), hm(orig[id(m)]), why, bk))
        day['meals'] = [x for x in day['meals'] if x is not m]
        _alt_add(day, '시간 되면', '%s — 늦어져 뺀 끼니 · 가볍게 간식으로' % _nm(pd, m))
        if bk:
            _screen_add(day, 2, '📞 %s 예약했으면 취소' % _nm(pd, m), front=True)
    for x in moving + free_meals:
        x['t'] = hm(min(orig[id(x)] + shift[id(x)], 23 * 60 + 59))
    for s in list(moving):       # 자정 가까이로 밀린 곳은 뺀다(꼭 가는 곳이어도 — 그 시각에는 못 감). 숙소만 남긴다
        if orig[id(s)] + shift[id(s)] > LATE and _cat(pd, s.get('p')) != 'stay':
            frags.append('%s → 뺌(밤이 늦어)' % _nm(pd, s))
            s['t'] = hm(orig[id(s)])          # 차선책 줄에는 원래 시각(23:59 같은 꽉 찬 시각을 적지 않는다)
            _drop(day, s, pd, '시간 되면')
            gone_names.append(_nm(pd, s))
            sun_gone = sun_gone or s.get('p') == sun_key
            moving.remove(s)
    for m in list(free_meals):
        if orig[id(m)] + shift[id(m)] > 23 * 60:
            _dropm(m, '밤이 늦어')
            free_meals.remove(m)
    # 해 장면: 밀린 도착이 박명 끝을 넘으면 해 장면에서 내린다(노을만 보는 곳은 빼고 · 다른 일로 가는 곳은 야경으로)
    sun_stop = next((s for s in moving if sun_key and s.get('p') == sun_key and orig[id(s)] == sun0['t']), None)
    if sun_stop is not None and _cat(pd, sun_key) not in ('stay', 'hub'):
        cd = cd0
        if cd is not None and orig[id(sun_stop)] <= cd < tmin(sun_stop['t']):
            snm = _nm(pd, sun_stop)
            lk = day.get('look')
            sc = day.get('screen') or ['—'] * 5
            p_ = _place(pd, sun_key) or {}
            transit = bool(re.search(r'pier|station|port|terminal', str(p_.get('kind') or ''))) or \
                any(w in ('%s %s' % (p_.get('name') or '', sun_stop.get('n') or '')).lower() for w in itinerary.FERRY_WORDS)
            if _needs(pd, sun_key, 'clear') or not transit:      # 노을 보러 가는 곳 — 뺀다
                frags.append('%s 노을은 못 봄(도착 %s · 어두워지는 시각 %s) → 뺌' % (snm, sun_stop['t'], hm(cd)))
                day['stops'] = [x for x in day['stops'] if x is not sun_stop]
                if (day.get('look') or {}).get('p') == sun_key:
                    day['look'] = None             # 코디는 다 고친 뒤 그날 남은 곳으로 옮긴다(_settle) — 옛 자리 · 옛 시각에 남지 않게
                night_row = (snm, dict(sun_stop))   # 차선책 줄은 다 고친 뒤 — 그 시각에 갈 수 있을 때만 「야경만 보려면」
                moving.remove(sun_stop)
                gone_names.append(snm)
                sun_gone = True
                # 뺀 노을 자리 뒤 일정은 그 자리 없이 다시 센다 — 뺀 곳 때문에 밀린 만큼(숙소 18:00 → 19:00)이 남지 않게
                d_ = copy.deepcopy(day0)
                d_['stops'] = [x for x in d_['stops'] if not (x.get('p') == sun_key and tmin(x['t']) == orig[id(sun_stop)])]
                its_r, sh_r = _delay_shifts(d_, pd, i + 1, at, mins, bool(sig.get('at')))
                for x in moving + free_meals:
                    if orig[id(x)] <= orig[id(sun_stop)]:
                        continue
                    j = next((k for k, it in enumerate(its_r) if it['t'] == orig[id(x)] and it['key'] == x.get('p')), None)
                    if j is not None:
                        shift[id(x)] = sh_r[j]
                        x['t'] = hm(min(orig[id(x)] + sh_r[j], 23 * 60 + 59))
            else:                # 페리 도착처럼 다른 일로 가는 곳 — 그대로 가되 노을 장면이 아니라 야경
                frags.append('%s 노을은 못 봄(도착 %s · 어두워지는 시각 %s) → 야경으로' % (snm, sun_stop['t'], hm(cd)))
                if re.search(SUN_WORDS, str(sun_stop.get('n') or '')):
                    sun_stop['n'] = _unsun(sun_stop['n'])     # 들름 줄 · 코디 카드 부제도 노을을 약속하지 않게
                if lk and lk.get('p') == sun_key:
                    for k in ('title', 'scene'):
                        if lk.get(k):
                            lk[k] = _unsun(lk[k])
                for k in (0, 1):
                    if isinstance(sc[k], str) and re.search(SUN_WORDS, sc[k]):
                        sc[k] = _unsun(sc[k])
                if re.search(SUN_WORDS, str(day.get('big') or '')):
                    day['big'] = _unsun(day['big'])
                if re.search(SUN_WORDS, str(day.get('mood') or '')):
                    day['mood'] = _unsun(day['mood'])
                day['screen'] = sc
        elif ss0 is not None and orig[id(sun_stop)] < ss0 <= tmin(sun_stop['t']):
            # 해 진 뒤 · 박명 안에 닿음 — 그대로 가되 장면 · 판단 줄 · 코디 제목이 노을을 약속하지 않게(남은 빛과 야경)
            snm = _nm(pd, sun_stop)
            frags.append('%s 노을은 못 봄(도착 %s → %s · 해 지는 시각 %s) → 남은 빛과 야경으로'
                         % (snm, hm(orig[id(sun_stop)]), sun_stop['t'], hm(ss0)))
            if re.search(SUN_WORDS, str(sun_stop.get('n') or '')):
                sun_stop['n'] = _unsun(sun_stop['n'])         # 들름 줄 · 코디 카드 부제도 노을을 약속하지 않게
            lk = day.get('look')
            sc = day.get('screen') or ['—'] * 5
            if lk and lk.get('p') == sun_key:
                for k in ('title', 'scene'):
                    if lk.get(k):
                        lk[k] = _unsun(lk[k])
            for k in (0, 1):
                if isinstance(sc[k], str) and re.search(SUN_WORDS, sc[k]):
                    sc[k] = _unsun(sc[k])
            for k in ('title', 'big', 'mood'):
                if re.search(SUN_WORDS, str(day.get(k) or '')):
                    day[k] = _unsun(day[k])
            day['screen'] = sc

    def keep_ko(kind, f):
        return ('%s 예약을' % _nm(pd, f)) if kind == 'm' else ('%s %s 출발을' % (_nm(pd, f), f['t']))
    for kind, f in sorted(fixed, key=lambda x: orig[id(x[1])]):
        tf = orig[id(f)]
        conf = [s for s in moving if orig[id(s)] < tf and tmin(s['t']) + (s.get('stay') or 20) > tf and _cat(pd, s.get('p')) != 'stay']
        can = sorted((s for s in conf if not is_anchor(B, i, s, pd)), key=lambda s: -orig[id(s)])
        if can:
            s = can[0]
            frags.append('%s → 뺌(%s 지키려고)' % (_nm(pd, s), keep_ko(kind, f)))
            _drop(day, s, pd, '시간 되면')
            gone_names.append(_nm(pd, s))
            moving.remove(s)
            conf.remove(s)
        stuck = []
        for s in moving:        # 숙소 들름(체크인 · 쉼)은 예약 · 출국 시각을 넘기지 않게 당겨 둔다 — 앞 일정에서 닿을 수 있을 때만
            if _cat(pd, s.get('p')) == 'stay' and orig[id(s)] < tf <= tmin(s['t']) + 20:
                was, b0 = s['t'], _bad()
                # 원래 앞이던 일정(밀린 공항 도착 등)보다 앞으로 당기지 않는다 — 시각순으로는 맞아 보여도 실제로는 못 감
                ahead = max([tmin(x['t']) for x in day['stops'] if x is not s and orig.get(id(x), -1) < orig[id(s)]] or [-999])
                s['t'] = hm(max(orig[id(s)], tf - 30))
                if tmin(s['t']) < ahead + 20 or any(x not in b0 for x in _bad()):
                    s['t'] = was
                    stuck.append(s)
        if (conf or stuck) and kind == 'm':
            new = min(tf + (shift.get(id(f)) or mins), 22 * 60 + 30)
            before = max([tmin(s['t']) for s in moving if orig[id(s)] < tf] or [0])
            nxt = sorted((tmin(o['t']), o) for o in day['meals'] if o is not f and orig.get(id(o), -1) > tf)
            tight = nxt[0] if nxt and nxt[0][0] - new < 150 else None       # 밀면 다음 끼니와 붙는다(점심을 저녁 앞에 몰아 먹지 않게)
            closed = not _open_at(pd, f.get('p'), new)                       # 민 시각엔 가게가 닫음
            if new < before + 20 or tight or closed:      # 지킬 수 없다는 사실을 적는다(거짓 예약 시각을 적지 않음)
                frags.append('%s 예약 %s → %s 지키기 어려움 · 📞 취소나 날짜 변경 전화'
                             % (_nm(pd, f), f['t'], '도착이 더 늦어' if new < before + 20 else
                                ('%s %s 끼니와 붙어' % (_nm(pd, tight[1]), tight[1]['t'])) if tight else '%s엔 문을 닫아' % hm(new)))
                _screen_add(day, 2, '📞 %s 예약 %s 취소나 날짜 변경 전화' % (_nm(pd, f), f['t']), front=True)
                day['meals'] = [m for m in day['meals'] if m is not f]
                _alt_add(day, '예약', '%s %s — 도착이 늦어 못 감 · 📞 취소나 날짜 변경' % (_nm(pd, f), f['t']))
            else:
                new = hm(new)
                frags.append('%s 예약 %s → %s · 📞 변경 전화' % (_nm(pd, f), f['t'], new))
                _screen_add(day, 2, '📞 %s 예약 %s → %s 변경 전화' % (_nm(pd, f), f['t'], new), front=True)
                f['t'] = new
        elif conf or stuck:
            conf = conf + [s for s in stuck if s not in conf]
            # 출국 공항 시각은 못 옮긴다 — 그 앞을 넘기는 곳은 꼭 가는 곳이어도 뺀다(숙소 들름만 남김)
            for s in [x for x in conf if not is_anchor(B, i, x, pd) or (kind == 'h' and _cat(pd, x.get('p')) != 'stay')]:
                frags.append('%s → 뺌(%s 지키려고)' % (_nm(pd, s), keep_ko(kind, f)))
                _drop(day, s, pd, '시간 되면')
                gone_names.append(_nm(pd, s))
                moving.remove(s)
                conf.remove(s)
            if conf:
                frags.append('%s %s 앞이 빠듯함 — 출발 시각 확인' % (_nm(pd, f), f['t']))
    # 닫는 시각
    for s in list(moving):
        hrs = _hours(pd, s.get('p'))
        t0, t1 = orig[id(s)], tmin(s['t'])
        if hrs and any(a <= t0 < b for a, b in hrs) and not any(a <= t1 < b - 15 for a, b in hrs):
            close = hm(max(b for a, b in hrs if a <= t0 < b))
            if is_anchor(B, i, s, pd):
                frags.append('%s 닫는 시각 %s — 들어갈 수 있는지 확인' % (_nm(pd, s), close))
            else:
                frags.append('%s → 뺌(닫는 시각 %s)' % (_nm(pd, s), close))
                _drop(day, s, pd, '시간 되면', '닫는 시각 %s 뒤' % close)
                gone_names.append(_nm(pd, s))
                moving.remove(s)
    for m in list(free_meals):   # 밀린 끼니가 가게 문 닫은 뒤면 뺀다 · 닫기 직전이면 주문 마감 확인
        hrs = _hours(pd, m.get('p'))
        t0, t1 = orig[id(m)], tmin(m['t'])
        if hrs and any(a <= t0 < b for a, b in hrs):
            if any(a <= t1 and t1 + 30 <= b for a, b in hrs):
                continue
            if any(a <= t1 < b for a, b in hrs):
                _screen_add(day, 2, '%s 주문 마감 확인' % _nm(pd, m))
                frags.append('%s %s 도착 — 주문 마감 확인' % (_nm(pd, m), m['t']))
            else:
                _dropm(m, '%s엔 문을 닫음' % m['t'])
                free_meals.remove(m)
    # 밀린 자유 끼니: 마지막 공항 시각 · 예약 끼니와 부딪히면 뺀다(「시간 되면」 줄로)
    hub_t = orig[id(last_hub)] if last_hub else None
    for m in sorted(free_meals, key=lambda x: -orig[id(x)]):
        if not any(x is m for x in day['meals']):
            continue
        mt, why = tmin(m['t']), None
        its, lg, _, _ = measure(day, pd, i + 1)
        k = next((n for n, it in enumerate(its) if it['meal'] is not None and day['meals'][it['meal']] is m), None)
        nx = its[k + 1] if k is not None and k + 1 < len(its) else None
        ride = ((lg[k] or {}).get('minutes') or 0) if nx else 0
        if hub_t is not None and (mt >= hub_t or (nx and nx['key'] == last_hub.get('p') and nx['t'] == hub_t and mt + 30 + ride > hub_t)):
            why = '%s %s을 지키려고 · 공항에서 간단히' % (_nm(pd, last_hub), last_hub['t'])
        else:
            for o in day['meals']:
                ot = tmin(o['t'])
                if o is not m and 0 <= ot - mt < 90 and ot - orig[id(m)] >= 90:
                    why = '%s %s 끼니와 %d분 차이라' % (_nm(pd, o), o['t'], ot - mt)
                    break
                if o is not m and orig.get(id(o), -1) > orig[id(m)] and ot <= mt:      # 뒤 끼니(예약)보다 늦게 밀림
                    why = '%s %s 끼니보다 늦어져서' % (_nm(pd, o), o['t'])
                    break
        if why:
            frags.append('%s %s 끼니 → 뺌(%s)' % (_nm(pd, m), m['t'], why))
            day['meals'] = [x for x in day['meals'] if x is not m]
            _alt_add(day, '시간 되면', '%s — 늦어져 뺀 끼니 · 가볍게 간식으로' % _nm(pd, m))
    # 출국 공항: 밀린 앞 들름에서 떠나 늦으면 그 들름을 뺀다(숙소 들름은 남김) · 그래도 늦으면 정직하게 알린다
    hub_frag = None
    while last_hub is not None:
        late, po = _hub_late()
        if late <= 0:
            break
        if po is not None and id(po) in orig and orig[id(po)] >= at and _cat(pd, po.get('p')) not in ('stay', 'hub'):
            if any(po is m for m in day['meals']):
                frags.append('%s %s 끼니 → 뺌(%s %s 출발을 지키려고)' % (_nm(pd, po), po['t'], _nm(pd, last_hub), last_hub['t']))
                day['meals'] = [x for x in day['meals'] if x is not po]
                _alt_add(day, '시간 되면', '%s — 늦어져 뺀 끼니 · 가볍게 간식으로' % _nm(pd, po))
                if po in free_meals:
                    free_meals.remove(po)
            else:
                frags.append('%s → 뺌(%s %s 출발을 지키려고)' % (_nm(pd, po), _nm(pd, last_hub), last_hub['t']))
                _drop(day, po, pd, '시간 되면')
                gone_names.append(_nm(pd, po))
                if po in moving:
                    moving.remove(po)
            continue
        hub_frag = _hub_msg(late)
        frags.append(hub_frag)
        break
    # 그날 남은 일정이 숙소 · 공항뿐이면(출국 날 제외) 이 판에 다시 짜지 않는다 — 빈 하루를 판으로 내지 않음
    left = [x for x in day['stops'] if any(x is y for y in had)] + [m for m in day['meals'] if any(m is y for y in had)]
    if had and not left and last_hub is None:
        return [], ['%d일: %s 늦어지면 그날 남은 일정이 모두 빠져 이 판에 다시 짜지 못함 — 새 시각이 정해지면 다시 알려 주세요'
                    % (i + 1, dur(mins))]
    gone_objs = [x for x in all0 if not any(x is y for y in day['stops'] + day['meals'])]
    if gone_names:
        kept_w = [(orig[id(x)], x.get('stay') or 60) for x in day['stops'] + day['meals'] if id(x) in orig]
        gone_w = [(orig[id(x)], x.get('stay') or 60) for x in gone_objs]

        def near(T):             # 판단 줄의 시각이 뺀 곳의 앞뒤(앞 60분 · 머무는 동안)에 들고 남은 일정 쪽은 아님
            inw = lambda w: w[0] - 60 <= T <= w[0] + w[1]
            return any(inw(w) for w in gone_w) and not any(inw(w) for w in kept_w)
        _forget(day, gone_names, sun=sun_gone, near=near)
    # 장면 줄 · 판단 줄 · 큰 장면의 시각(「09:00 출항 시각 앱 확인」)도 같이 민다
    up = sorted((orig[id(x)], shift[id(x)]) for x in all0 if orig[id(x)] >= at)

    def tsh(T):                  # 글 속 시각 T 는 그 뒤 첫 일정만큼 민다(그 일정을 앞두고 하는 일) · 마지막 일정 뒤면 그 일정만큼
        return next((v for o, v in up if o >= T), up[-1][1] if up else mins)
    sc = day.get('screen') or ['—'] * 5
    for k in (0, 1):
        if isinstance(sc[k], str):
            sc[k] = _shift_times(sc[k], at, tsh, LATE - 60) or '—'
    # 배 타는 날: 판단 줄의 출항 확인 시각은 실제 출항 30분 전으로(밀린 시각을 그대로 두면 배가 떠난 뒤가 된다)
    lg2 = measure(day, pd, i + 1)[1]
    fdep = next((l['dep'] for l in lg2 if l and l.get('mode') == 'ferry' and l.get('dep') is not None and l['dep'] >= at), None)
    if fdep is not None and isinstance(sc[1], str):
        def _ferry_t(p):
            if not re.search(r'출항|페리|배 시각|선착장|ferry', p, re.I):
                return p
            return re.sub(TIME_RE, lambda m: hm(fdep - 30) if int(m.group(1)) * 60 + int(m.group(2)) > fdep - 30 else m.group(0), p)
        parts = re.split(SEP, sc[1])
        sc[1] = ''.join(_ferry_t(p) if k % 2 == 0 else p for k, p in enumerate(parts))
    # 밀린 배는 시간표에서 고른 시각이 아니다 — 「HH:MM 무렵」으로 적고 출항 시각 확인을 띠 · 판단 줄에 붙인다
    fd0 = [l['dep'] for l in measure(day0, pd, i + 1)[1] if l and l.get('mode') == 'ferry' and l.get('dep') is not None]
    fd1 = [l['dep'] for l in lg2 if l and l.get('mode') == 'ferry' and l.get('dep') is not None]
    moved_f = [b_ for a_, b_ in zip(fd0, fd1) if b_ != a_ and b_ >= at] if len(fd0) == len(fd1) else         [b_ for b_ in fd1 if b_ >= at and b_ not in fd0]
    if moved_f:
        fx = ' · '.join('%s 무렵' % hm(t_) for t_ in moved_f)
        frags.append('배 %s — 시간표가 없어 📱 출항 시각 앱 확인' % fx)
        chk = '%s 무렵 배 — 출항 시각 앱 확인' % hm(moved_f[0])
        if isinstance(sc[1], str) and chk not in sc[1] and hm(moved_f[0] - 30) not in sc[1]:   # 판단 줄이 이미 그 배를 앞둔 확인이면 두 번 적지 않음
            sc[1] = chk if sc[1].strip() in ('', '—') else '%s · %s' % (sc[1], chk)
    day['screen'] = sc
    day['big'] = _shift_times(day.get('big'), at, tsh, LATE - 60) or day.get('title') or ''
    lk = day.get('look')
    lt0 = tmin(str((lk or {}).get('t') or '').split('–')[0])
    # 같은 곳을 두 번 들르는 날(콜먼 선착장 08:30 · 18:30) — 코디 시각에 가장 가까운 들름을 따라 민다
    lk_s = min((s for s in day['stops'] if lk and s.get('p') == lk.get('p') and id(s) in orig),
               key=lambda s: abs(orig[id(s)] - (lt0 if lt0 is not None else orig[id(s)])), default=None)
    lk_s = lk_s if lk_s is not None and any(lk_s is m for m in moving) else None
    lsh = shift.get(id(lk_s), 0) if lk_s is not None else 0
    look_note = ''
    if lk_s is not None and lt0 is not None:
        # 코디(사진) 시각은 해에 묶인 시각 — 늦게 닿는 만큼만 민다(도착이 원래 사진 시각 앞이면 그대로)
        lsh = max(0, orig[id(lk_s)] + lsh - lt0)
    if lk and lk.get('t') and lsh:
        parts = [hm(min(tmin(x) + lsh, 23 * 60 + 59)) for x in str(lk['t']).split('–') if tmin(x) is not None]
        if parts:
            t_was, lk['t'] = lk['t'], '–'.join(parts)
            dark = ss0 is not None and tmin(parts[0]) >= ss0
            if _gen(pd):         # 기본판: 시각이 바뀐 코디는 그 시각 빛에 맞는 그림으로 다시 고른다(밤에 선글라스 같은 글이 남지 않게)
                lk['auto'], lk['night'] = 'card', True
                look_note = '코디 %s → %s(%s에 맞춰 다시 고름)' % (t_was.split('–')[0], parts[0], '해 진 뒤 빛' if dark else '그 시각 빛')
            elif (ss0 if ss0 is not None else cd0) is not None and \
                    tmin(parts[0]) >= (ss0 if ss0 is not None else cd0) > (tmin(parts[0]) - lsh):
                # 팩 판: 그림은 다시 그릴 수 없다 — 해 진 뒤로 밀린 코디는 실제 빛을 글로 적는다
                lk['tod'], lk['light'] = 'EVENING', ('해 진 뒤 · 밤 불빛' if cd0 is not None and tmin(parts[0]) >= cd0
                                                     else '해 진 뒤 · 남은 빛')
                lk['drawn'] = '그림 속 빛은 바꾸기 전 시각 — 옷차림만 참고'
                look_note = '코디 카드에 해 진 뒤 빛 한 줄'
    # 뺀 곳 뒤가 숙소 들름이면 앞 일정이 끝나는 대로 이른 체크인 — 한 곳에서 몇 시간씩 비워 두지 않는다
    if gone_objs:
        g_t = min(orig[id(x)] for x in gone_objs)
        home = next((s for s in sorted(day['stops'], key=lambda x: x['t'])
                     if _cat(pd, s.get('p')) == 'stay' and orig.get(id(s), -1) > g_t), None)
        r = _early_checkin(B, i, pd, home, at + mins) if home is not None else None
        if r:
            frags.append('%s → %s 이른 체크인' % (_nm(pd, home), r[1]))
    if night_row:                # 「야경만 보려면」은 그 시각에 갔다가 다음 일정에 닿을 수 있을 때만
        snm, s_ = night_row
        trial = copy.deepcopy(day)
        trial['stops'].append(dict(s_))
        ok = not _new_bad(trial, pd, i + 1, measure(day, pd, i + 1)[3])
        _alt_add(day, '해 진 뒤', '%s — 도착이 해 진 뒤라 뺌%s' % (snm, (' · 야경만 보려면 %s' % s_['t']) if ok else ''))
    # 해 장면 기준 줄(경계 조건)이 코디 들름을 말하게 — 밀린 뒤 다른 들름이 일몰에 더 가까워져도 장면 · 카드와 같은 곳
    lk = day.get('look')
    if lk and lk.get('p') and sun0 and sun0.get('key') == lk['p'] and any(s.get('p') == lk['p'] for s in day['stops']):
        si = _sun_item(itinerary.merge_day(copy.deepcopy(day), pd), pd, date, day.get('sun_p'))
        if not si or si.get('key') != lk['p']:
            day['sun_p'] = lk['p']
    if json.dumps(day, sort_keys=True, ensure_ascii=False) == json.dumps(day0, sort_keys=True, ensure_ascii=False):
        # 판에서 바뀐 것이 없다 — 새 판을 내지 않고 알릴 것만 알린다(띠와 판이 어긋나지 않게)
        return [], ['%d일: %s부터 %s 늦어지면 %s' % (i + 1, sig.get('at') or '그 시각', dur(mins), hub_frag) if hub_frag else
                    '%d일: %s 늦어져도 판에서 바꿀 것이 없음' % (i + 1, dur(mins))]
    # 머리 조각은 실제 판으로 다시 정한다 — 남은 곳이 모두 늦어진 만큼 밀렸을 때만 「일정 → N 뒤로」
    kept = [x for x in day['stops'] + day['meals'] if id(x) in orig and orig[id(x)] >= at and x is not last_hub
            and not any(x is f for k, f in fixed if k == 'm')]
    full = bool(kept) and not trims and all(tmin(x['t']) == min(orig[id(x)] + mins, 23 * 60 + 59) for x in kept)
    if frags and frags[0] in (HEAD_FULL, HEAD_PART):
        frags[0] = HEAD_FULL if full else HEAD_PART
        if not full and trims and not any(t_ in frags for t_ in trims):
            frags[1:1] = trims
    # 띠는 「…부터 일정 → N 뒤로」라 하는데 예약 끼니 · 출국 공항 · 숙소처럼 그 시각에 남거나 다르게 밀린 곳은 이름을 적는다
    # 빈 시간이 일부를 메운 날은 밀린 곳마다 「X 14:30 → 16:00」 · 그대로인 곳은 「X 18:30 그대로」(머묾만 줄인 곳도 시각을 적음)
    said = ' '.join(f for f in frags if f not in trims)
    same, odd = [], []
    for x in sorted(day['stops'] + day['meals'], key=lambda x: x['t']):
        if id(x) not in orig or orig[id(x)] < at:
            continue
        nm, t1 = _nm(pd, x), tmin(x['t'])
        if nm in said or any(nm == _nm(pd, y) and y is not x for y in same + odd):
            continue
        if t1 == orig[id(x)]:
            same.append(x)
        elif not full or t1 != min(orig[id(x)] + mins, 23 * 60 + 59):
            odd.append(x)
    for x in odd:
        late_sun = bool(sun_key and x.get('p') == sun_key and ss0 is not None and tmin(x['t']) >= ss0)
        frags.append('%s %s → %s%s' % (_nm(pd, x), hm(orig[id(x)]), x['t'], '(해 진 뒤)' if late_sun else ''))
    for x in same:               # 조각마다 「그대로」 — 「A 18:30 · B 19:00 그대로」로 묶으면 A 가 바뀐 것처럼 읽힌다
        frags.append('%s %s 그대로' % (_nm(pd, x), x['t']))
    if look_note:
        frags.append(look_note)
    # 밀고 뺀 뒤 새로 생긴(더 길어진) 빈 시간 — 차선책 「빈 시간」 줄과 띠에
    g0, g1 = _gaps(day0, pd, i + 1, NEW_GAP), _gaps(day, pd, i + 1, NEW_GAP)
    # 늦어진 동안(at 부터 늦어진 만큼)에 시작하는 빈 시간은 실제로는 늦어진 일로 찬다 — 그 뒤에 새로 생긴 것만
    new_g = [g for g in g1 if g[0] >= at + mins and not any(a < g[1] and g[0] < b and b - a >= g[1] - g[0] for a, b in g0)]
    if new_g:
        rows_ = [r for r in day.get('alt') or [] if r[0] != '빈 시간']
        k = next((j for j, r in enumerate(rows_) if r[0] == '기운 나면'), len(rows_))
        rows_.insert(k, ['빈 시간', cut('%s 자유 시간' % ' / '.join('%s–%s' % (hm(a), hm(b)) for a, b in new_g), 120)])
        day['alt'] = rows_[:6]
        frags += ['%s–%s 자유 시간' % (hm(a), hm(b)) for a, b in new_g]
    left = _bad()                # 그래도 남은 충돌은 숨기지 않는다
    if left and not any('빠듯' in f for f in frags):
        frags.append('시간이 빠듯한 구간 %d곳이 남음 — 현장에서 순서 확인' % len(left))
    return [(i + 1, ' · '.join(frags), '%s 늦어져서' % dur(mins))], []


def _fit_rows(groups):
    """요청마다 나온 줄을 MAX_CHANGES 줄 안으로 — 요청마다 첫 줄은 반드시 남긴다.
    넘치면 (1) 날마다 한 줄인 걸음 줄을 한 줄로 합치고 (2) 그래도 넘치면 마지막 줄을 「그 밖에 N건」으로."""
    total = sum(len(rs) for _, rs in groups)
    if total > MAX_CHANGES:
        for sig, rs in groups:
            sm = sig.get('sum')
            if sig.get('kind') == 'steps' and sm and len(rs) > 1:
                t, more = clip_more(sm[0])
                rs[:] = [{'day': None, 'text': t, 'why': rs[0]['why'], 'quote': rs[0]['quote'], 'anchor': None,
                          'more': more + [_dayed(r) for r in rs]}]       # 날마다 줄은 띠의 「함께 바뀐 것」에
    flat = [(gi, k, r) for gi, (_, rs) in enumerate(groups) for k, r in enumerate(rs)]
    if len(flat) <= MAX_CHANGES:
        return [r for _, _, r in flat]
    keep = {(gi, 0) for gi, _ in enumerate(groups)}
    for gi, k, _ in flat:
        if len(keep) >= MAX_CHANGES - 1:
            break
        keep.add((gi, k))
    rows = [r for gi, k, r in flat if (gi, k) in keep]
    rest = [r for gi, k, r in flat if (gi, k) not in keep]
    heads = [('%d일 ' % r['day'] if r['day'] and not r['text'].startswith('%d일' % r['day']) else '') + r['text'].split(' · ')[0]
             for r in rest]
    brief_ = ''
    for h in heads:              # 줄마다 첫 조각만 · 조각 경계에서만 줄인다
        nxt = (brief_ + ' / ' + h) if brief_ else h
        if len('그 밖에 %d건 → %s' % (len(rest), nxt)) > LINE_MAX:
            break
        brief_ = nxt
    rows.append({'day': None, 'text': ('그 밖에 %d건 → %s' % (len(rest), brief_)) if brief_ else '그 밖에 %d건은 판에서 확인' % len(rest),
                 'why': '줄 수를 줄여 한 줄로 적음', 'quote': None, 'anchor': None,
                 'more': [_dayed(r) for r in rest]})
    return rows


def _dayed(r):
    """접은 줄 하나 → 「N일 」을 붙인 온 글(clip 하기 전 글)."""
    t = r.get('full') or r['text']
    return ('%d일 ' % r['day'] if r.get('day') and not t.startswith('%d일' % r['day']) else '') + t


PUBLIC = ('ferry', 'train', 'mrt', 'bus', 'tram')


def _fix_move(day, pd, n):
    """규칙이 구간 수단을 바꾼 날 — 날 머리의 「장소 사이는 ○○」이 실제 수단과 맞게 그날 기본 수단을 고친다.
    (페리 · 기차 같은 탈것 구간은 원래도 따로 적혀 있어 세지 않는다.) 적은 쪽 수단은 구간마다 박아 둔다 — 타임라인은 그대로."""
    its, lg, _, _ = measure(day, pd, n)
    legs = [(j, l['mode']) for j, l in enumerate(lg) if l and not l.get('same') and (l['minutes'] or 0) > 0 and l['mode'] not in PUBLIC]
    modes = [m for _, m in legs]
    move = day.get('move') or 'taxi'
    if not modes or set(modes) == {move}:
        return
    top = max(sorted(set(modes)), key=lambda m: (modes.count(m), m == 'taxi'))
    if top == move:
        return
    for j, m in legs:            # 새 기본 수단과 다른 구간은 그 수단을 박아 둔다
        if m == top:
            continue
        b = its[j + 1]
        s = next((s for s in day['stops'] if s['t'] == b['ts'] and ((s.get('p') and s['p'] == b['key'])
                                                                     or (not b['key'] and s.get('name') == b['name']))), None)
        if s is not None:
            s['m'] = m
        elif b['key']:
            day['stops'].append({'t': b['ts'], 'p': b['key'], 'name': None, 'n': '', 'stay': None, 'w': None, 'm': m})
    day['move'] = top


def _guess_star(brief, pd):
    """compose 의 별 날 고르기(__init__._star)를 브리프만으로 따라 함 — 명시된 별 날 · ★★ 코디 · 끝에서 둘째 날부터 해 장면이 있는 날."""
    if brief['trip'].get('star'):
        return brief['trip']['star']
    for i, d in enumerate(brief['days']):
        if (d.get('look') or {}).get('level') == '★★':
            return i + 1
    for i in range(len(brief['days']) - 2, -1, -1):
        try:
            its = itinerary.merge_day(copy.deepcopy(brief['days'][i]), pd)
        except Exception:
            return None
        if any((it.get('place') or {}).get('cat') == 'sun' for it in its):
            return i + 1
    return 1


RAIN_DONE = '이미 그렇게 바꾼 날 — 비 와도 그대로'


def _rain_done(before, after, i, pd):
    """비 대안(「방파제 빼고 이른 체크인」 · 「디스커버리 대신 치훌리 더 오래」)을 다른 반영(연기 · 늦어짐 …)이 이미 해 버린 날 —
    머리 칸 「비」 · 비 판정 · 차선책 「비」 줄이 지금 일정과 같은 것을 대안으로 내놓지 않게 한 글로 다시 쓴다.
    대신 · 빼고 앞의 곳이 일정에서 빠졌고 · 뒤의 곳이 새로 들어왔거나 더 일찍 · 더 오래 가게 바뀐 때만."""
    a, b = before['days'][i], after['days'][i]
    row = next((r for r in b.get('alt') or [] if isinstance(r, list) and len(r) > 1 and str(r[0]).startswith('비')), None)
    if not row or '그대로' in str(row[1]):
        return
    m = re.match(r'^\s*(.+?)\s+(?:대신|빼고)\s+(.+)$', str(row[1]))
    if not m:
        return
    ftoks = _tokset(m.group(1))
    label = lambda x: '%s %s' % (_nm(pd, x), ' '.join(p for p in re.split(r'\s*·\s*', str(x.get('n') or '')) if '대신' not in p))
    if not ftoks or not any(ftoks & _tokset(label(x)) for x in a['stops']) or any(ftoks & _tokset(label(x)) for x in b['stops']):
        return
    _, to = _rain_to(b)
    tk, _ = _resolve_to(after, i, pd, to) if to else (None, '')
    old = [x for x in a['stops'] if x.get('p') == tk] if tk else []
    new = [x for x in b['stops'] if x.get('p') == tk] if tk else []
    did = bool(new)
    if new and old:
        t0 = min(tmin(x['t']) for x in old)
        t1 = min(tmin(x['t']) for x in new)
        longer = max((x.get('stay') or 0) for x in new) > max((x.get('stay') or 0) for x in old)
        did = t1 < t0 or longer
    # 대안이 말하는 곳으로 옮기진 못했어도(늦어져 이른 체크인을 못 함) 빼라는 바깥 곳은 이미 빠졌고 바깥 일정이 남지 않은 날
    if not did and _outside_left(b, pd, i + 1):
        return
    row[1] = RAIN_DONE
    sc = b.get('screen') or ['—'] * 5
    sc[4] = '비 와도 그대로'
    b['screen'] = sc


def _settle(before, after, pd):
    """규칙을 적용한 뒤 공통 정리 — (1) 바뀐 날의 기본 수단을 실제 구간에 맞춤 (2) 기본판: 코디를 고치지 않은 날의 그림은 고정
    (다른 날의 코디가 바뀌면서 그 날 그림이 밀려 바뀌지 않게)."""
    gen = _gen(pd)
    for i, (a, b) in enumerate(zip(before['days'], after['days'])):
        if json.dumps(a, sort_keys=True, ensure_ascii=False) != json.dumps(b, sort_keys=True, ensure_ascii=False):
            _fix_move(b, pd, i + 1)
            _rain_done(before, after, i, pd)
            # 「많이 걷는 날」 같은 분위기 말이 걸음을 크게 줄인 뒤에도 남지 않게
            walky = lambda p: bool(re.search(WALK_WORDS, p))
            if any(walky(str(b.get(k) or '')) for k in ('mood', 'title')):
                try:
                    st0, st1 = measure(a, pd, i + 1)[2], measure(b, pd, i + 1)[2]
                except Exception:
                    st0 = st1 = 0
                if st0 and st1 < st0 * 0.6:
                    for k in ('mood', 'title'):
                        v = _retext(b.get(k), walky, '걷기는 줄인 날')
                        if v != b.get(k):
                            b[k] = v or '걷기는 줄인 날'
        lk = b.get('look')
        if gen and isinstance(lk, dict) and lk == a.get('look') and lk.get('card') in pd.looks and lk.get('auto'):
            lk.pop('auto', None)
    for i, (a, b) in enumerate(zip(before['days'], after['days'])):
        if json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False):
            continue
        # 코디 장소를 뺀 날 — 코디를 그날 남은 곳으로 옮긴다(장면 수 = 코디 수 · 다른 날 코디 번호가 밀리지 않게)
        here = {x.get('p') for x in b['stops'] + b['meals']}
        if a.get('look') and (not b.get('look') or b['look'].get('p') not in here):
            if not b.get('look'):
                b['look'] = copy.deepcopy(a['look'])
            _look_move(after, i, pd, None)
        _look_fit(b, pd, i + 1)          # 코디 카드 시각은 그 들름에 있는 동안 안으로(뺀 곳의 옛 시각 · 끼니와 겹치는 구간 없이)
        # 해 시각을 잰 자리가 바뀌면 일몰 · 박명 시각이 1분씩 흔들린다 — 처음 자리로 고정
        l0, l1 = _sun_ll(before, i, pd), _sun_ll(after, i, pd)
        if l0 and l1 and [round(x, 4) for x in l0] != [round(x, 4) for x in l1]:
            b['sun_ll'] = l0
    # 해 장면을 뺀 날이 별 날이었으면 별 날(표지 제목 · 목차 ★★)이 다른 날로 옮겨 가지 않게 고정
    s0 = _guess_star(before, pd)
    if s0 and not after['trip'].get('star') and _guess_star(after, pd) != s0:
        after['trip']['star'] = s0


RULES = {'tired': _r_tired, 'steps': _r_steps, 'dislike': _r_dislike, 'view_blocked': _r_view, 'weather': _r_weather,
         'delay': _r_delay}


# ---------------------------------------------------------------- apply
def apply(brief, sigs, pd, today=None):
    """→ (new_brief, changes, notes). changes = [{id, day, text, why, quote, anchor}] ≤5 · 고칠 것이 없으면 [] + notes 에 이유.
    brief 는 건드리지 않는다. today(ISO 날짜)가 여행 중이면 지난 날은 고치지 않는다."""
    if isinstance(sigs, (dict, str)) or any(not isinstance(s, dict) or 'understood' not in s for s in (sigs or [])):
        sigs = normalize(sigs, brief, pd, None)
    B = copy.deepcopy(brief)
    tok = itinerary.TRIP.set(B.get('trip') or {})   # measure(구간 셈)가 조립과 같게 무릎 · 걸음 상한을 보게
    try:
        return _apply(brief, B, sigs, pd, today)
    finally:
        itinerary.TRIP.reset(tok)


def _apply(brief, B, sigs, pd, today):
    N = len(B['days'])
    dates = _dates(B)
    try:
        td = _dt.date.fromisoformat(str(today)[:10]) if today else None
    except ValueError:
        td = None
    past = (td - dates[0]).days if td and dates[0] <= td <= dates[-1] else 0
    groups, notes = [], []
    sigs = list(sigs or [])
    more = max([s.get('more') or 0 for s in sigs] + [len(sigs) - MAX_SIGNALS, 0])
    if more:
        notes.append('요청 %d개 가운데 앞 %d개만 반영' % (MAX_SIGNALS + more, MAX_SIGNALS))
    for sig in sigs[:MAX_SIGNALS]:
        kind = sig.get('kind')
        ko = KIND_KO.get(kind) or '요청'
        rule = RULES.get(kind)
        if not rule:
            notes.append('%s: 이 요청은 정해진 규칙에 없음' % (ko if kind in KIND_KO else '그 밖의 요청'))
            continue
        if kind == 'delay' and not DELAY_ON:
            if DELAY_OFF_WHY not in notes:
                notes.append(DELAY_OFF_WHY)
            continue
        d = sig.get('day')
        if d is not None and not (isinstance(d, int) and not isinstance(d, bool) and 1 <= d <= N):
            notes.append('%s: %s일은 이 여행(%d일) 밖' % (ko, _int(d) if _int(d) is not None else '그', N))
            continue
        if sig.get('bad_day') or (kind not in ('steps', 'dislike', 'view_blocked') and d is None):
            notes.append('%s: %s' % (ko, sig.get('bad_day') or '어느 날인지 못 정함'))
            continue
        sig = dict(sig, past=past)
        if d is not None and d - 1 < past:
            if kind != 'dislike':
                notes.append('%s: %d일은 이미 지난 날' % (ko, d))
                continue
            sig.update(day=past + 1, at=None)               # 지난 날에 먹은 것 — 남은 끼니부터 뺀다
        trial = copy.deepcopy(B)
        got, why_not = rule(trial, sig, pd)
        notes += why_not
        if got:
            _settle(B, trial, pd)
            B = trial
            rs = []
            for k, (day, text, why) in enumerate(got):
                t, more = clip_more(text)
                r = {'day': day, 'text': t, 'why': cut(why, 60), 'quote': sig.get('quote') if k == 0 else None,
                     'anchor': ('d%d' % day) if day else None}
                if more:             # 「그 밖에 N건」으로 접은 조각 — 띠의 「함께 바뀐 것」에(판에서 찾을 수 있게)
                    r['more'], r['full'] = more, re.sub(r'\s+', ' ', str(text)).strip()
                rs.append(r)
            groups.append((sig, rs))
    rows = _fit_rows(groups)
    if not rows:
        return reusable(brief), [], notes or ['고칠 것이 없음']
    changes = [dict({'id': 'c%d' % (k + 1)}, **{x: v for x, v in r.items() if x != 'full'}) for k, r in enumerate(rows)]
    return reusable(B), changes, notes
