# -*- coding: utf-8 -*-
"""compose 공통 글 도구 — 이스케이프 · 날짜·시각 · 금액 범위 · 어절 자르기."""
import datetime as _dt
import re
from html import escape as _escape

DOW_KO = '월화수목금토일'
DOW_EN = ('MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN')
TIME_RE = re.compile(r'(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d])')


def esc(v):
    return _escape('' if v is None else str(v), quote=False)


def nw(s):
    return '<span class="nw">%s</span>' % s


def bold_times(html):
    """이미 이스케이프한 글 안의 HH:MM 을 <b class="nw"> 로 감싼다(태그 안은 건드리지 않음)."""
    parts = re.split(r'(<[^>]+>)', html)
    return ''.join(p if p.startswith('<') else TIME_RE.sub(lambda m: '<b class="nw">%s</b>' % m.group(0), p) for p in parts)


def tmin(s):
    m = re.match(r'^\s*(\d{1,2}):(\d{2})', s or '')
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def hm(n):
    n = int(n) % 1440
    return '%02d:%02d' % (n // 60, n % 60)


def dur(n):
    n = int(round(n))
    if n <= 0:
        return ''
    h, m = divmod(n, 60)
    return ('%d시간 %d분' % (h, m) if m else '%d시간' % h) if h else '%d분' % m


def md(d):
    return '%d/%d' % (d.month, d.day)


def ko_md(d):
    """12/18(금)"""
    return '%d/%d(%s)' % (d.month, d.day, DOW_KO[d.weekday()])


def dow(d):
    return DOW_KO[d.weekday()]


def iso(d):
    return d.isoformat()


def dotted(d):
    return '%04d.%02d.%02d' % (d.year, d.month, d.day)


def mmdd_dot(d):
    return '%02d.%02d' % (d.month, d.day)


def add_days(d, n):
    return d + _dt.timedelta(days=n)


def cut(s, n):
    """n 자 안에서 어절 경계로 자른다(넘치면 …)."""
    s = re.sub(r'\s+', ' ', s or '').strip()
    if len(s) <= n:
        return s
    head = s[:n]
    sp = head.rfind(' ')
    if sp >= n // 2:
        head = head[:sp]
    return head.rstrip(' ·,—-') + '…'


_NBSP = '\u00a0'
_WHO_RX = re.compile(r'((?:아내|남편|엄마|아빠|어머니|아버지|어머님|아버님|아이|딸|아들|할머니|할아버지|이모|고모|삼촌|친구|동생|언니|누나|형|오빠)[은는]) (\S+)')


def wrap_lines(s, width, max_lines):
    """어절 경계로 width 자씩 줄을 나눈다(손글씨 메모). 「민지 님은 방어구이」 · 「아내는 짜장면」은 한 덩어리로 묶고,
    넘칠 땐 「 · 」 경계에서 먼저 바꾼다 — 「민지 / 님은」 · 「님은 / 짜장면」으로 끊기던 것(261212 독립 검증 v2 · 줄바꿈 규칙)."""
    t = re.sub(r'\s+', ' ', s or '').strip()
    t = re.sub(r'(\S+) (님[은는이:]?) (\S+)', lambda m: _NBSP.join(m.groups()), t)
    t = _WHO_RX.sub(lambda m: _NBSP.join(m.groups()), t)
    words = t.split(' ')
    out, cur = [], ''
    for w in words:
        if not w:
            continue
        if cur and len(cur) + 1 + len(w) > width:
            p = cur.rfind(' · ')
            if p > 0 and len(cur) - p - 3 + 1 + len(w) <= width:   # 「 · 」 뒤 조각은 다음 줄로 함께
                out.append(cur[:p])
                cur = cur[p + 3:] + ' ' + w
            else:
                out.append(cur)
                cur = w
        else:
            cur = (cur + ' ' + w) if cur else w
        if len(out) >= max_lines:
            break
    if cur and len(out) < max_lines:
        out.append(cur)
    out = [x.strip(' ·').replace(_NBSP, ' ') for x in out[:max_lines]]
    return [x if len(x) <= width + 2 else cut(x, width) for x in out if x]


def num(n):
    return format(int(round(n)), ',')


def won(n):
    """원 금액 → 「21만 5,500원」 같은 한국식 표기(만 단위)."""
    n = int(round(n))
    if n < 10000:
        return '%s원' % format(n, ',')
    man, rest = divmod(n, 10000)
    return '%s만%s원' % (format(man, ','), (' %s' % format(rest, ',')) if rest else '')


def won_round(n, step=1000):
    return int(round(n / step) * step)


def won_range(a, b):
    step = 100 if max(a, b) < 10000 else 1000   # 1만원 아래는 100원 단위(261211 2차 독립 검증: 500원 → 「0원」)
    a, b = max(won_round(a, step), step if a > 0 else 0), max(won_round(b, step), step if b > 0 else 0)
    if a == b:
        return won(a)
    return '%s~%s' % (won(a)[:-1], won(b))


def money_range(sym, a, b):
    if sym == '원':          # 국내(원화): 「6만~9만원」 · 반올림하지 않는다(261211 3차 독립 검증: 14,500원 → 1만 4,000원)
        a, b = int(round(a)), int(round(b))
        return won(a) if a == b else '%s~%s' % (won(a)[:-1], won(b))
    if a == b:
        return '%s%s' % (sym, num(a))
    return '%s%s~%s' % (sym, num(a), num(b))


INLINE_TAG = re.compile(r'</?(?:em|b|i|strong|span|a|small|mark|u|sup|sub)\b[^>]*>', re.I)


def strip_tags(s):
    """태그 → 글. 글자 사이 태그(em · b · span …)는 붙여 지우고 블록 태그만 띄어 씀(「엄마와 <em>파리</em>의 겨울」 → 「파리의」 · 261211 독립 검증 3차)."""
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', INLINE_TAG.sub('', s or ''))).strip()



def safe_inline(s, n=200):
    """모델 글 → 이스케이프. <em>·<b> 만 살린다(표지 제목)."""
    s = esc((s or '')[:n])
    return re.sub(r'&lt;(/?)(em|b)&gt;', r'<\1\2>', s)


# 쉬는 요일 — 모델이 「일」 「월 · 화」 「Sun」처럼 줄여 주면 「휴무 일」 같은 깨진 조각이 남는다(261211 영상 시험 이스탄불 그랜드 바자르).
_DOW_KO = '월화수목금토일'
_DOW_EN = {'mon': '월', 'tue': '화', 'wed': '수', 'thu': '목', 'fri': '금', 'sat': '토', 'sun': '일'}


def closed_ko(v):
    """휴무 칸 값 → 「일요일」 · 「월요일 · 화요일」(한 글자 · 영문 요일을 풀어 씀 · 「휴무」 낱말은 뺌). 읽을 게 없으면 ''."""
    s = re.sub(r'\s+', ' ', str(v or '')).strip()
    # 끝 「휴일」은 낱말 하나일 때만 뗀다 — 「공휴일」 · 「임시휴일」은 낱말 그대로(261211 독립 검증: 「일요일 · 공」)
    s = re.sub(r'^(?:정기\s*)?(?:휴무|휴관|휴일|쉬는\s*날)\s*[:：]?\s*|\s*(?:정기\s*)?(?:휴무|휴관)$|(?:^|\s+)(?:정기\s*)?휴일$', '', s).strip()
    if not s:
        return ''
    toks = [t for t in re.split(r'\s*[,·/、・]\s*|\s+', s) if t]
    out = []
    for t in toks:
        k = t.lower().rstrip('.')
        if t in _DOW_KO or (len(t) in (2, 3) and t[0] in _DOW_KO and t[1:] in ('요', '요일')):
            out.append(t[0] + '요일')
        elif k[:3] in _DOW_EN and (len(k) == 3 or re.fullmatch(r'(?:mon|tues|wednes|thurs|fri|satur|sun)days?', k)):
            out.append(_DOW_EN[k[:3]] + '요일')
        else:
            # 요일 아닌 말이 섞임(「일 · 공휴일」 · 「1월 1일」 · 「명절」) — 따로 선 요일 낱말만 풀어 쓰고 나머지는 받은 글 그대로
            s = re.sub(r'(?<![가-힣A-Za-z0-9])([월화수목금토일])요?(?![가-힣A-Za-z0-9])', r'\1요일', s)
            return re.sub(r'(?i)\b(mon|tue|wed|thu|fri|sat|sun)(?:s|day|days|\.)?\b\.?', lambda m: _DOW_EN[m.group(1).lower()] + '요일', s)
    return ' · '.join(out)


# 쉬는 날이 없다는 말(「없음(매일)」 · 「연중무휴」 · 「휴무 없음」) — 「없음(매일) 휴무」처럼 쉰다로 읽히지 않게(261212 독립 검증 v1 타이베이)
_NONE_RX = re.compile(r'^(?:없음|무휴|연중무휴|연중|매일|영업|운영|개방|엶|365일|none|no|closing|open|daily|everyday|every|day)+$', re.I)
# 「주말에만 엶」 · 「평일에만 엶」(휴무 칸에 여는 날을 적은 것) · 요일 범위 「월–금요일」 · 「평일」(261212 독립 검증 v1: 짜뚜짝 금요일 경고 없음)
_ONLY_WEEKEND_RX = re.compile(r'주말\s*(?:에)?\s*만|주말\s*(?:에\s*)?(?:만\s*)?(?:영업|운영|엶|개장)|weekends?\s*only|only\s*(?:on\s*)?weekends?', re.I)
_ONLY_WEEKDAY_RX = re.compile(r'평일\s*(?:에)?\s*만|weekdays?\s*only|only\s*(?:on\s*)?weekdays?', re.I)
_RANGE_RX = re.compile(r'([월화수목금토일])(?:요일)?\s*[–\-~〜～]\s*([월화수목금토일])(?:요일)?')
_WEEKDAYS = ' · '.join(d + '요일' for d in '월화수목금')


# 한 집이 아닌 곳(식당가 · 거리 · 골목 · 시장 · 타운) — 「⏳ 휴무일 확인」은 뜻이 없음(요일을 적었을 때만 표시 · 261212 독립 검증 v2 부산 끼니 7줄 모두 ⏳)
MANY_SHOPS_RX = re.compile(r'식당가|먹자|거리|골목|시장|타운|단지|촌(?=$|\s|\()|street|market|alley|town', re.I)
# 늘 열린 바깥(섬 · 광장 · 공원 · 강 · 해변 · 자연) — 「휴무 ⏳ 확인」을 달지 않음
OPEN_KINDS = {'street', 'park', 'view', 'river', 'beach', 'sea', 'lake', 'nature', 'mountain', 'sun', 'sunset', 'garden', 'bridge'}


def closed_none(c):
    """휴무 칸이 「쉬는 날 없음」인가."""
    s = re.sub(r'[\s·()（）\[\],.:/⏳\-]+|정기|휴무일?|휴관일?|확인', '', str(c or '')).lower()
    return bool(s) and bool(_NONE_RX.match(s))


def _expand_days(s, raw=''):
    """요일 범위 · 평일 · 「주말에만 엶」을 쉬는 요일 목록으로 푼다(대조용)."""
    both = '%s %s' % (s, raw)
    if _ONLY_WEEKEND_RX.search(both):
        return _WEEKDAYS
    if _ONLY_WEEKDAY_RX.search(both):
        return '토요일 · 일요일'

    def rng(m):
        a, b = _DOW_KO.index(m.group(1)), _DOW_KO.index(m.group(2))
        b = b + 7 if b < a else b
        return ' · '.join(_DOW_KO[i % 7] + '요일' for i in range(a, b + 1))
    s = _RANGE_RX.sub(rng, s)
    return re.sub(r'평일', _WEEKDAYS, s)


def closed_label(c):
    """휴무 칸 → 판 · 채팅에 보일 글(「휴무 」 뒤에 붙임). 쉬는 날 없음 → 「없음」 · 이어진 요일 셋 넘으면 「월–금요일」(20자에서 잘려 목 · 금이 사라지던 것)."""
    c = re.sub(r'\s+', ' ', str(c or '')).strip()
    hold = ' ⏳' if '⏳' in c else ''
    if closed_none(c):
        return '없음' + hold
    if _ONLY_WEEKEND_RX.search(c) or _ONLY_WEEKDAY_RX.search(c):
        return c

    def run(m):
        ds = re.findall(r'([월화수목금토일])요일', m.group(0))
        ix = [_DOW_KO.index(d) for d in ds]
        if len(ix) >= 3 and all(ix[i + 1] == ix[i] + 1 for i in range(len(ix) - 1)):
            return '%s–%s요일' % (ds[0], ds[-1])
        return m.group(0)
    return re.sub(r'[월화수목금토일]요일(?:\s*·\s*[월화수목금토일]요일)+', run, c)


def closed_days(c):
    """휴무 글 → 쉬는 요일 글자 집합(「월요일 · 화요일 ⏳」 → {월, 화}). 「매주」 · 여러 요일 · 「월 · 화」 줄임도(261211 독립 검증: 첫 요일만 보던 것)."""
    s = closed_ko(c) if c else ''
    if closed_none(c):
        return set()
    return set(re.findall(r'([월화수목금토일])요일', _expand_days(s, str(c or ''))))


_ORD_KO = {'첫': 1, '둘': 2, '두': 2, '셋': 3, '세': 3, '넷': 4, '네': 4, '다섯': 5}
_ORD_RX = re.compile(r'(첫|둘|두|셋|세|넷|네|다섯)\s*(?:번\s*)?째|(?<![0-9])([1-5])(?![0-9])|(first|second|third|fourth|fifth)', re.I)
_ORD_EN = {'first': 1, 'second': 2, 'third': 3, 'fourth': 4, 'fifth': 5}
_LAST_RX = re.compile(r'마지막|last', re.I)
# 그 요일의 한때만 쉼(「금요일 오전」 · 「금요일 예배 시간」) — 그날 가도 열 수 있어 휴무로 단정하지 않음(None · ⚠ ⏳ 확인)
# (261212 독립 검증: 「⏳ 금요일 오전 확인」이 「휴무 ⏳ 확인」만 남고 바로 그 금요일에 신호가 없음)
PARTIAL_CLOSED_RX = re.compile(r'오전|오후|예배|기도|점심|저녁|\d{1,2}\s*시|morning|afternoon|prayer', re.I)
_NTH_MARK = re.compile(r'째|번째|마지막|격주|\bweek|\b(?:first|second|third|fourth|fifth|last)\b|[1-5]\s*(?:st|nd|rd|th)\b|[1-5]\s*주', re.I)


def closed_on(c, date):
    """그날이 휴무 글의 쉬는 날인가 → True · False · None(서수 휴무를 읽지 못함 — 「휴무 확인 ⏳」만).
    「둘째 · 넷째 월요일」 · 「매월 첫째 월」 · 「마지막 화요일」은 그 주차만 본다(261211 독립 검증: 셋째 월요일에 「휴무일」 거짓 경고).
    「격주」처럼 주차를 알 수 없으면 None."""
    s = closed_ko(c) if c else ''
    if not s or date is None or closed_none(c):
        return False
    s = _expand_days(s, str(c))
    raw = '%s %s' % (s, c)
    # 날짜로 적은 휴무(「1월 1일」) · 공휴일 · 「주말」(261212 독립 검증: 새해 첫날 춘천 박물관 「1월 1일 휴무」에 경고 없음)
    for mo, dd in re.findall(r'(\d{1,2})\s*월\s*(\d{1,2})\s*일', raw):
        if (int(mo), int(dd)) == (date.month, date.day):
            return True
    if '공휴일' in raw and (date.month, date.day) in KR_FIXED_HOLIDAYS:
        return True
    if '주말' in raw and date.weekday() >= 5 and not _ONLY_WEEKEND_RX.search(raw):
        return True
    wd = dow(date)
    ms = list(re.finditer(r'([월화수목금토일])요일', s))
    nth = (date.day - 1) // 7 + 1
    last = (date + _dt.timedelta(days=7)).month != date.month
    for j, m in enumerate(ms):
        if m.group(1) != wd:
            continue
        pre = s[(ms[j - 1].end() if j else 0):m.start()]
        post = s[m.end():(ms[j + 1].start() if j + 1 < len(ms) else len(s))]
        post = post if re.match(r'\s*[(（]', post) else ''
        seg = pre + ' ' + post
        if not _NTH_MARK.search(seg):
            return None if PARTIAL_CLOSED_RX.search(raw) else True   # 매주(한때만 쉬면 단정하지 않음)
        if '격주' in seg:
            return None
        ns = set()
        for a, b, e in _ORD_RX.findall(seg):
            ns.add(_ORD_KO.get(a) or (int(b) if b else 0) or _ORD_EN.get(e.lower(), 0))
        ns.discard(0)
        if not ns and not _LAST_RX.search(seg):
            return None
        return nth in ns or bool(_LAST_RX.search(seg) and last)
    md_ = (date.month, date.day)
    seol, chu = (1, 20) <= md_ <= (2, 21), (9, 7) <= md_ <= (10, 9)    # 설 · 추석이 올 수 있는 양력 범위
    if (re.search(r'설날|설\s*연휴|구정', raw) and seol) or (re.search(r'추석|한가위', raw) and chu) or (re.search(r'명절', raw) and (seol or chu)):
        return None      # 음력 명절 — 날짜를 서버가 단정하지 않음(⏳ 확인)
    return False


# 양력 고정 공휴일(신정 · 삼일절 · 어린이날 · 현충일 · 광복절 · 개천절 · 한글날 · 성탄절)
KR_FIXED_HOLIDAYS = {(1, 1), (3, 1), (5, 5), (6, 6), (8, 15), (10, 3), (10, 9), (12, 25)}


# 끼니 alt 가 장소 이름이 아니라 「한 사람 메뉴」 같은 글인가(261211 독립 검증: 「엄마는 해산물 대신 소고기 스튜」가 「백업 … ⏳」 식당으로)
# 조건 글(「붐비면 · 피곤하면 · 비 오면 · 줄 1시간 넘으면 …」)도 글 대안(261211 독립 검증 3차 다낭 · 타이베이) — 라면 · 냉면 같은 음식 이름은 아님
ALT_TEXT = re.compile(r'님|대신|못\s*먹|안\s*먹|드시|먹으면|부담|싫으면|이면|(?:[가-힣]+)(?:은|는)\s|(?<=[가-힣])(?<![라냉쫄장국])면\s')


def alt_is_text(s):
    return isinstance(s, str) and bool(ALT_TEXT.search(s))


def eun(word):
    """받침 보고 은 · 는(「그랜드 바자르는」 · 「오목대는」) — 한글로 안 끝나면 「은」."""
    ch = str(word or ' ').strip()[-1:] or ' '
    if '가' <= ch <= '힣':
        return '은' if (ord(ch) - 0xAC00) % 28 else '는'
    return '은'


def meal_alt(ml, places, dom):

    """끼니 alt → ('text', 글) · ('place', 키) · None. 장소 키가 아니고 국내이거나 글 꼴이면 글 대안 — 그날 차선책 · 끼니 카드 ·
    라이너 노트 신호표가 같은 판단을 쓰게(261211 독립 검증 3차: 신호표에만 「식당 자리 없음 → 혼자면 …」)."""
    a = ml.get('alt')
    if not a:
        return None
    if a not in places and (dom or alt_is_text(a)):
        return ('text', a)
    return ('place', a)



def closed_words(s):
    """메모 글 안의 「휴무 일」 · 「휴무 월 · 화」 조각 → 「일요일 휴무」(요일 한 글자 뒤에 「요일」이 없을 때만)."""
    return re.sub(r'휴무\s+([월화수목금토일](?:\s*[·,/]\s*[월화수목금토일])*)(?![요\w])',
                  lambda m: '%s 휴무' % ' · '.join(c + '요일' for c in re.findall(r'[월화수목금토일]', m.group(1))), str(s or ''))


# 한 사람만 못 먹는 음식 — 끼니 이유(why)의 「아내는 제육볶음」 같은 그 사람 메뉴(261211 독립 검증 4차 여수 신혼: 채팅 답에 해산물만)
PERSON_RX = (r'아내|남편|와이프|신랑|신부|엄마|어머니|어머님|아빠|아버지|아버님|아이들|아이|딸|아들|할머니|할아버지|부모님|친구|'
             r'동생|언니|누나|오빠|형|이모|고모|삼촌|조카|막내|여자\s*친구|남자\s*친구|여친|남친|장모님|장인어른|시어머니|시아버지')
# 지시문 예시 꼴 「민지 님은 돼지국밥」 · 「지은 씨는 수육」(이름 + 님 · 씨)도 사람(261212 독립 검증: 「님은」을 못 읽어 메뉴 칸이 없고 채팅 답에서 잘림)
_PERSON_MENU = re.compile(r'(?:^|[·,(/]\s*)(%s|[가-힣]{1,4}\s*(?:님|씨))(?:는|은)\s+([^·,()/]{1,24}?)\s*(?=$|[·,)/])' % PERSON_RX)
_NOT_MENU = re.compile(r'못|안\s*먹|피함|피해|싫|빼|X$|×|먹음$|먹는|가능|괜찮|좋아')


def person_menus(why):
    """→ [(사람, 메뉴)] — 「아내는 제육볶음」 꼴만(「아내는 해산물 못 먹음」 같은 못 먹는 말은 아님)."""
    out = []
    for m in _PERSON_MENU.finditer(str(why or '')):
        who, menu = re.sub(r'\s+', ' ', m.group(1)), m.group(2).strip()
        if menu and not _NOT_MENU.search(menu) and (who, menu) not in out:
            out.append((who, menu))
    return out


_EN_DATE = re.compile(r'(?:(\d{4})\.)?(\d{1,2})\.(\d{1,2})\s+(MON|TUE|WED|THU|FRI|SAT|SUN)\b')


def ko_date_line(s):
    """판 날짜 줄(「TRACK 1 · 2026.12.19 SAT」) → 채팅용 「12.19(토)」 — 레코드판 꾸밈(TRACK · 영어 요일)은 HTML 에만."""
    s = re.sub(r'^\s*TRACK\s*\d+\s*·\s*', '', str(s or ''))
    return _EN_DATE.sub(lambda m: '%s.%s(%s)' % (m.group(2), m.group(3), DOW_KO[DOW_EN.index(m.group(4))]), s)
