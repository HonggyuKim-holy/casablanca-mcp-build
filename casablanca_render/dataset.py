# -*- coding: utf-8 -*-
"""여행 데이터 기록 — 여행 판단에 쓰는 정보(요청 원문 · 브리프 · 반응 신호 · 바뀐 것 · 실패 · 걸린 시간)를 남긴다.

저장: <RENDER_DIR 의 부모>/dataset/events-YYYYMMDD.jsonl (UTC 날짜 · 한 줄 JSON). DATASET_DIR 로 바꾸고 DATASET=0 이면 끈다.
식별 정보(전화 · 이메일 · 여권 · 카드 · 주민번호 · 계좌 · 단서 말 뒤의 이름 · 동행 칸의 이름)는 저장 전에 자리표로 바꾼다(scrub).
정규식이라 놓침이 있다 — 한계는 docs/dataset.md. 판 번호 · 도구 이름 · 오류 이름 칸은 거르지 않는다(ID 가 깨지지 않게).
기록 실패는 도구 결과에 영향을 주지 않는다(로그 한 줄만). 설계 · 필드: docs/dataset.md
"""
import datetime as dt
import json
import os
import re
import threading

SCHEMA = 1
ASK_MAX = 2000
LINE_MAX = 400_000          # 한 줄이 이보다 크면 brief 를 빼고 남긴다
RENDER_DIR = None           # server 가 판 저장 폴더를 알려 준다(DATASET_DIR 이 없을 때 그 부모 아래 dataset/)
_LOCK = threading.Lock()

# ---------------------------------------------------------------- 식별 정보 거르기
# 숫자 묶음 앞뒤에 16진 글자(a-f)가 붙으면 판 번호 같은 낱말의 일부로 보고 건드리지 않는다(「d18722967371」 → 그대로)
EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+')
EMAIL_NOTLD = re.compile(r'[A-Za-z0-9._%+\-]+@(?:gmail|naver|daum|hanmail|kakao|nate|yahoo|hotmail|outlook|icloud)(?![\w.])', re.I)
EMAIL_SPOKEN = re.compile(r'[A-Za-z0-9._%+\-]+\s+(?:at|골뱅이)\s+[A-Za-z0-9\-]+\s+(?:dot|닷|점)\s+[A-Za-z]{2,}', re.I)
RRN = re.compile(r'(?<!\d)(\d{2})(\d{2})(\d{2})(\s*-?\s*)([1-8]\d{6})(?!\d)')
RRN_MASKED = re.compile(r'(?<!\d)\d{6}\s?-?\s?[1-8][*xX●○]{6}')
CARD = re.compile(r'(?<![\d\-])(?:\d{13,19}|\d{4}([ \-])\d{4}\1\d{4}(?:\1\d{1,7})?|\d{4}([ \-])\d{6}\2\d{4,5})(?![\d\-])')
CARD_CUE = re.compile(r'((?:카드|card)[^\d\n]{0,12})(\d{4}[ \-]\d{4}[ \-]\d{4}[ \-]\d{2,7})(?![\d\-])', re.I)
PHONE_INTL = re.compile(r'(?<![\w+])\+\d{1,3}[ \-.]?\(?\d{1,4}\)?(?:[ \-.]?\d{2,4}){2,4}(?!\d)')
_KR_PRE = r'0(?:1[016789]|2|[3-6]\d|70|80)'
PHONE_KR = re.compile(r'(?<![\dA-Fa-f\-])(?:\(' + _KR_PRE + r'\)\s*|' + _KR_PRE + r'(?:\)\s*|\s*[\-.]\s*|\s+)?)'
                      r'\d{3,4}(?:\s*[\-.]\s*|\s+)?\d{4}(?![\dA-Fa-f\-])')
PHONE_KR_WORD = re.compile(r'(?:공일[공영육칠팔구]|공이)\s*[\-.]?\s*\d{3,4}\s*[\-.]?\s*\d{4}(?!\d)')
PHONE_NA = re.compile(r'(?<![\d\-.])(?:\(\d{3}\)\s*\d{3}[\-.\s]\d{4}|\d{3}-\d{3}-\d{4}|\d{3}\.\d{3}\.\d{4})(?![\d\-])')
PASSPORT_CUE = re.compile(r'((?i:passport|여권)(?:\s*(?:no\.?|number|번호))?\s*(?:is|은|는|[:：#-])?\s*)[A-Za-z]{0,2}\s?\d[\d ]{6,9}\d')
MSG_ID = re.compile(r'((?<![A-Za-z0-9_])(?i:카톡|카카오톡|카카오|라인|line|텔레그램|telegram|인스타|instagram|insta|위챗|wechat|whatsapp|왓츠앱)(?![A-Za-z_])\s*(?i:아이디|id|계정|account)?\s*(?:은|는|[:：@])?\s*@?)[A-Za-z0-9._\-]{3,}')
EMAIL_PAREN = re.compile(r'[A-Za-z0-9._%+\-]+\s*[(\[]\s*(?:at|골뱅이)\s*[)\]]\s*[A-Za-z0-9\-]+(?:\.[A-Za-z]{2,})+', re.I)
RRN_SPLIT = re.compile(r'(주민(?:등록)?번호[^0-9]{0,12})\d{6}([^0-9]{1,12})[1-8]\d{6}')
PASSPORT = re.compile(r'(?<![A-Za-z0-9])(?:[A-Za-z]{1,2}\d{7,8}|[A-Za-z]\d{3}[A-Za-z]\d{4}|[A-Za-z]{1,2}\s\d{4}\s?\d{4})(?![A-Za-z0-9])')
ACCT_HY = re.compile(r'(?<![\d\-])\d{2,6}(?:-\d{2,8}){2,3}(?![\d\-])')
ACCT_LONG = re.compile(r'(?<![\dA-Fa-f\-,.])\d{10,}(?![\dA-Fa-f\-])')
EID = re.compile(r'[0-9a-f]{12}')
EID_CUE = re.compile(r'(?:판|edition|parent|base|/p/)\s*(?:번호)?\s*[:：=]?\s*$', re.I)
DATE_IN = re.compile(r'(?:19|20)\d\d-\d{2}-\d{2}')
MONEY_AFTER = re.compile(r'\s*(?:원|won|krw|usd|jpy|엔|달러|유로|바트|위안|\$|€|¥)', re.I)

# 이름 — 단서 말(이름은 · 예약자 · 저는 …입니다 · my wife …) 뒤의 이름 꼴만 바꾼다. 한글은 성씨로 시작하는 2~4자.
SUR = '김이박최정강조윤장임한오서신권황안송류유전홍고문양손배백허남심노하곽성차주우구민진나지엄채원천방공현함변염여도석선왕'   # 흔한 성(드문 성은 낱말과 겹쳐 뺌)
_KO_NAME = r'(?:(?:남궁|황보|제갈|선우|독고|사공|서문)[가-힣]{1,2}?|[' + SUR + r']\s?[가-힣]{1,2}?)'    # 짧은 쪽 먼저(「지은과」 → 지은 + 과)
_KO_END = r'(?=(?:입니다|이에요|예요|이라고|라고|이야|이고요|이구요|이고|이며|이다|이라|이요|으로|로|님|씨|요|인데요|인데|고요|구요|고)?(?![가-힣]))'
_KO_COPULA = r'(?=(?:입니다|이에요|예요|이라고|라고|이고요|이구요|이고|이야|인데요|인데|고요|구요)(?![가-힣]))'
_EN_NAME = r"[A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,2}"
STOP = set(
    '엄마 아빠 오빠 언니 누나 남편 아내 남동생 여동생 남매 동생 조카 고모 이모 고모부 이모부 삼촌 숙모 외삼촌 손자 손녀 손주 '
    '조부모 장모 장인 시모 시부 배우자 신랑 신부 연인 여친 남친 여자 남자 여성 남성 노인 노모 노부 노부부 부부 성인 유아 '
    '임산부 장애인 반려견 강아지 우리 모두 모녀 모자 부녀 전원 혼자 선배 후배 지인 동료 친구 가족 일행 '
    '한국인 한국사람 일본인 중국인 미국인 외국인 주부 공무원 고등학생 선생님 은퇴자 직장인 학생 처음 진짜 정말 '
    '이번 이거 그거 저거 여기 거기 나와 나랑 하나 김치 국밥 고기 이름 모르 모름 비밀 미정 예약자 여행 모시고 동반 '
    '선생 기사 원장 차장 권사 장로 대표 반장 형님 누님 이모님 고모님 고혈압 당뇨 채식 임신 '
    '방문 여름 겨울 가을 봄 정도 이상 이하 미만 전후 내외 주말 평일 연휴 신혼 신혼여행 은혼 금혼 기념 생일 환갑 칠순 팔순 '
    # 몸 상태 · 돌봄 말 — 동행 칸에서 이름으로 지우면 여행 판단 재료가 사라진다(데이터 원칙)
    '허리 무릎 발목 다리 어깨 손목 관절 골절 수술 회복 재활 통증 디스크 협착 류머티즘 관절염 혈압 저혈압 고지혈 심장 천식 '
    '알레르기 알러지 비염 아토피 시력 청력 난청 휠체어 지팡이 보행기 유모차 카시트 기저귀 수유 임산 입덧 멀미 고소 '
    '공포증 폐소 불면 치매 파킨슨 투석 항암 암환자 당뇨병 비건 할랄 코셔 글루텐 유당 견과 갑각류 해산물 매운 기름 '
    '한식 양식 중식 일식 조식 석식 간식 야식 분식 고령 고객 기사 가이드 손님 직원 사장 '
    '걷기 걸음 계단 체력 컨디션 몸살 감기 피곤 허약 비만 노약 거동 보청기 틀니 안경 산소 약물 복용 주사 인슐린'.split())
EN_STOP = set('not a an the my our your his her their this that it is in at from with and or but just very so here going '
              'traveling travelling fine ok okay excited tired hungry back also still really sorry korean japanese chinese '
              'american british canadian australian new mom dad mother father wife husband i we me'.split())
PEOPLE_KEYS = {'who', 'party', 'rel', 'companions', 'travelers', 'travellers', 'members', 'guests', 'request', 'quote', 'feedback'}  # 손님 원문 · 인용도 동행 이름 꼴을 거른다


_STOP_LONG = tuple(w for w in STOP if len(w) >= 3)


def _name_ok(tok):
    t = re.sub(r'\s', '', tok)
    if any(w.startswith(t) for w in _STOP_LONG):   # 「지팡(이)」처럼 낱말 앞부분만 걸린 경우
        return False
    return 2 <= len(t) <= 5 and t not in STOP and t[:2] not in STOP and t[:-1] not in STOP


def _ko_rule(pre, end=_KO_END):
    rx = re.compile('(' + pre + r')(' + _KO_NAME + r')' + end)
    return lambda s: rx.sub(lambda m: m.group(1) + '[이름]' if _name_ok(m.group(2)) else m.group(0), s)


_KO_RULES = [
    _ko_rule(r'(?:이름|성함|성명)\s*[:：]\s*'),                                       # 이름: 홍길동
    _ko_rule(r'(?:이름|성함|성명)\s*(?:은|는)\s*'),                                    # (제 · 엄마) 이름은 박순자예요
    _ko_rule(r'제\s*(?:이름|성함|성명)\s*이\s*'),                                      # 「이름이 예쁜 식당」은 건드리지 않음(제 … 만)
    _ko_rule(r'(?:예약자|투숙객|대표자|탑승자|숙박자)(?:명|\s*이름|\s*성함)?\s*(?:은|는|[:：])?\s*'),   # 예약자 김철수로
    _ko_rule(r'(?:^|(?<=[\s,.(]))저는\s*', _KO_COPULA),
    _ko_rule(r'(?:^|(?<=[\s,.(]))저\s+', r'(?=(?:인데요|인데|입니다|이에요|예요|이라고|라고)(?![가-힣]))'),
    _ko_rule(r'(?:이름|성함|성명)\s+(?=[가-힣])'),                                    # 성함 김철수      # 저 정민지인데요                                # 저는 홍길동이에요(이에요 · 입니다 가 붙을 때만)
]
_BY_NAME_KO = re.compile(r'(?<![가-힣])(' + _KO_NAME + r')(\s*(?:이름으로|명의(?:로|으로|입니다|예요|이에요)?))')
_BY_NAME_EN = re.compile(r'(?<![A-Za-z])(' + _EN_NAME + r')(\s*(?:이름으로|명의(?:로|으로|입니다|예요|이에요)?))')
_RESV_EN = re.compile(r'((?:예약자|투숙객|대표자|이름|성함|성명|영문명|영문\s*이름|여권상\s*이름|여권\s*이름)(?:명)?\s*(?:은|는|[:：])?\s*)(' + _EN_NAME + r')')
NAME_EN = re.compile(r"\b((?i:(?:my|his|her|dad's|mom's|wife's|husband's)\s+name\s+is|name\s*[:：\-–]|under\s+the\s+name(?:\s+of)?)\s*)([A-Za-z][A-Za-z'\-]+(?:\s+[A-Za-z][A-Za-z'\-]+){0,2})")
I_AM_EN = re.compile(r"\b((?i:i'?m|i\s+am|this\s+is)\s+)(" + _EN_NAME + r')')
KIN_EN = re.compile(r"\b((?i:my|our)\s+(?i:wife|husband|mom|mum|mother|dad|father|son|daughter|friend|partner|sister|brother|"
                    r"kid|child|boyfriend|girlfriend|grandma|grandpa|grandmother|grandfather)\s*,?\s+)(" + _EN_NAME + r')')
# 동행 칸(who · party · rel …): 단서 없이도 이름 꼴로 보는 자리 — 님/씨 앞 · 나이 앞 · 가족 말 뒤의 「성씨로 시작하는 2~3자」
# (괄호 안 낱말 전부를 이름으로 보면 「고혈압」 같은 몸 상태까지 지워져 쓰지 않는다)
_KIN = r'(?:엄마|아빠|어머니|아버지|어머님|아버님|남편|아내|와이프|딸|아들|오빠|언니|누나|형|동생|남동생|여동생|친구|할머니|할아버지|장모님?|시어머니|이모|고모|삼촌|조카|손자|손녀|배우자|여자친구|남자친구|애인|신랑|신부|예비신랑|예비신부)'
_PTC = r'(?:와|과|랑|이랑|하고|도|은|는|이|가|및)?(?![가-힣])'
_P_HONOR = re.compile(r'(?<![가-힣0-9])(' + _KO_NAME + r')(?=\s?(?:님|씨)' + _PTC + ')')
_P_REL = re.compile(r'(?<![가-힣0-9])(' + _KO_NAME + r')(?=\s*\(\s*(?:\d{1,3}\s*(?:세|살)?\s*,\s*)?' + _KIN + r')')
_P_AGE = re.compile(r'(?<![가-힣0-9])(' + _KO_NAME + r')(?=\s*[,·]?\s*\d{1,3}\s*(?:세|살)|\s*\(\s*\d{1,3}\s*(?:세|살)?\s*\))')
_P_KIN = re.compile(r'(' + _KIN + r'(?:님)?(?:\s*[(:：]\s*|\s+))(' + _KO_NAME + r')(?=(?:님|씨)?' + _PTC + ')')
_VERBISH = tuple('고서며게면니요다께')
_PEOPLE_EN = re.compile(r"\b([A-Z][a-z'\-]+\s+[A-Z][a-z'\-]+)\b")


def _en_name(m):
    """단서 뒤 영문 낱말을 이름으로 — 「not」 「and」 같은 말에서 멈추고, 숫자가 이어지면(Taipei 101) 곳으로 보고 둔다."""
    words = m.group(2).split()
    keep = []
    for w in words:
        if w.lower().strip("'") in EN_STOP:
            break
        keep.append(w)
    if not keep:
        return m.group(0)
    # 이름으로 본 낱말 뒤 글(남은 낱말 포함)
    pos, g = 0, m.group(2)
    for w in keep:
        pos = g.index(w, pos) + len(w)
    after = g[pos:] + m.string[m.end(2):]
    if re.match(r'\s*\d', after):
        return m.group(0)
    return m.group(1) + '[이름]' + g[pos:]


def _names(s):
    for f in _KO_RULES:
        s = f(s)
    s = _BY_NAME_KO.sub(lambda m: '[이름]' + m.group(2) if _name_ok(m.group(1)) else m.group(0), s)
    s = _BY_NAME_EN.sub(lambda m: '[이름]' + m.group(2) if m.group(1).split()[0].lower() not in EN_STOP else m.group(0), s)
    s = _RESV_EN.sub(lambda m: m.group(1) + '[이름]', s)
    s = NAME_EN.sub(_en_name, s)
    s = I_AM_EN.sub(_en_name, s)
    s = KIN_EN.sub(_en_name, s)
    return s


def _luhn(digits):
    s, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        s += d
        alt = not alt
    return s % 10 == 0


def _rrn(m):
    mm, dd = int(m.group(2)), int(m.group(3))
    if not (1 <= mm <= 12 and 1 <= dd <= 31):
        return m.group(0)
    if not m.group(4) and not re.fullmatch(r'\d{13}', m.group(0)):
        return m.group(0)
    return '[주민번호]'


def _card(m):
    digits = re.sub(r'\D', '', m.group(0))
    if 13 <= len(digits) <= 19 and _luhn(digits) and not DATE_IN.search(m.group(0)):
        return '[카드]'
    return m.group(0)


def _acct_hy(m):
    s = m.group(0)
    if DATE_IN.search(s) or len(re.sub(r'\D', '', s)) < 10:
        return s
    return '[계좌]'


def scrub_text(s):
    """자유 글 한 줄에서 식별 정보를 자리표로. 시각 · 날짜 · 금액 · 걸음 수 · 편명 · 판 번호는 그대로."""
    if not isinstance(s, str) or not s:
        return s
    s = EMAIL.sub('[이메일]', s)
    s = EMAIL_NOTLD.sub('[이메일]', s)
    s = EMAIL_SPOKEN.sub('[이메일]', s)
    s = EMAIL_PAREN.sub('[이메일]', s)
    s = RRN_SPLIT.sub(lambda m: m.group(1) + '[주민번호]', s)
    s = RRN_MASKED.sub('[주민번호]', s)
    s = RRN.sub(_rrn, s)
    s = CARD_CUE.sub(lambda m: m.group(1) + '[카드]', s)
    s = CARD.sub(_card, s)
    s = PHONE_INTL.sub(lambda m: '[전화]' if len(re.sub(r'\D', '', m.group(0))) >= 8 else m.group(0), s)
    s = PHONE_KR.sub('[전화]', s)
    s = PHONE_KR_WORD.sub('[전화]', s)
    s = PHONE_NA.sub('[전화]', s)
    s = MSG_ID.sub(lambda m: m.group(1) + '[연락처]', s)
    s = PASSPORT_CUE.sub(lambda m: m.group(1) + '[여권]', s)
    s = PASSPORT.sub('[여권]', s)
    s = ACCT_HY.sub(_acct_hy, s)

    def _long(m):
        if MONEY_AFTER.match(s, m.end()):
            return m.group(0)
        if len(m.group(0)) == 12 and EID_CUE.search(s[max(0, m.start() - 20):m.start()]):
            return m.group(0)            # 「판 123456789012」 — 숫자만으로 된 판 번호
        return '[계좌]'
    s = ACCT_LONG.sub(_long, s)
    return _names(s)


_KIN_BAD_END = tuple('한운은는인던할될증성심통병염식편증압혈멀해요다')


def _kin_name(tok, after=''):
    """가족 말 뒤(단서 없음)는 성+두 자 꼴만 이름으로 — 「차멀미 · 조용한 · 조식」 같은 말은 남긴다."""
    t = re.sub(r'\s', '', tok)
    if len(t) == 2:          # 「아내 지은과」 — 두 자 이름은 바로 뒤가 과·와·랑·님·씨일 때만
        return bool(re.match(r'(?:과|와|랑|이랑|님|씨)', after)) and _name_ok(t) and t not in STOP and t[1:] not in STOP
    return (len(t) == 3 and (bool(re.match(r'(?:과|와|랑|이랑|님|씨|\s*\(|\s*,|\s*\))', after)) or (after.strip() == '' and t[0] in '김이박최정강윤장임')) and _name_ok(t)
            and t[1:] not in STOP and not t.endswith(_VERBISH) and not t.endswith(_KIN_BAD_END))


def scrub_people(s):
    """동행 칸(who · party · rel …) — scrub_text + 님/씨 앞 · 나이 앞 · 가족 말 뒤의 이름 꼴 · 영문 이름 성."""
    s = scrub_text(s)
    if not isinstance(s, str) or not s:
        return s
    sub = lambda m: '[이름]' if _name_ok(m.group(1)) else m.group(0)
    s = _P_HONOR.sub(sub, s)
    s = _P_AGE.sub(sub, s)
    s = _P_REL.sub(sub, s)
    s = _P_KIN.sub(lambda m: m.group(1) + '[이름]' if _kin_name(m.group(2), m.string[m.end():m.end() + 2]) else m.group(0), s)
    s = _PEOPLE_EN.sub(lambda m: m.group(0) if m.group(1).split()[0].lower() in EN_STOP else '[이름]', s)
    return s


def scrub(v, depth=0, key=None):
    """dict · list 안의 모든 글에 scrub_text(동행 칸은 scrub_people). 모양은 그대로(숫자 · 불리언 · None 은 손대지 않음)."""
    if depth > 12:
        return None
    if isinstance(v, str):
        return scrub_people(v) if key in PEOPLE_KEYS else scrub_text(v)
    if isinstance(v, dict):
        return {(scrub_text(k) if isinstance(k, str) else k): scrub(x, depth + 1, k) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [scrub(x, depth + 1, key) for x in v]
    return v


def clip_ask(ask):
    """손님 원문 — 2,000자 넘으면 자름. 글이 아니면 None."""
    if ask is None:
        return None
    if not isinstance(ask, str):
        return None
    return ask[:ASK_MAX]


# ---------------------------------------------------------------- 기록
ID_KEYS = ('edition', 'parent')      # 판 번호 — 12자리 16진이면 그대로(거르면 판 사슬이 끊긴다)
NAME_KEYS = ('tool', 'error', 'ask_id')        # 도구 이름 · 예외 종류 이름 — 코드가 정한 말


def _fields(fields):
    out = {}
    for k, v in fields.items():
        if k in ID_KEYS and (v is None or (isinstance(v, str) and EID.fullmatch(v))):
            out[k] = v
        elif k in NAME_KEYS and (v is None or isinstance(v, str)):
            out[k] = v if v is None else v[:80]
        else:
            out[k] = scrub(v, 0, k)
    return out


def enabled():
    return os.environ.get('DATASET', '1') != '0'


def folder():
    d = os.environ.get('DATASET_DIR')
    if d:
        return d
    base = RENDER_DIR or os.environ.get('RENDER_DIR') or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'out', 'editions')
    return os.path.join(os.path.dirname(os.path.abspath(base)), 'dataset')


def record(kind, **fields):
    """사건 한 줄을 덧붙인다. 어떤 실패도 밖으로 내지 않는다(True=남김). 글 칸은 scrub 을 거친다(판 번호 · 이름 칸 제외)."""
    if not enabled():
        return False
    try:
        now = dt.datetime.now(dt.timezone.utc)
        ev = {'v': SCHEMA, 'type': kind, 'ts': now.isoformat(timespec='milliseconds')}
        ev.update(_fields(fields))
        line = json.dumps(ev, ensure_ascii=False, default=str)
        if len(line) > LINE_MAX and 'brief' in ev:
            ev['brief'] = None
            ev['brief_dropped'] = True
            line = json.dumps(ev, ensure_ascii=False, default=str)
        data = (line + '\n').encode('utf-8')
        d = folder()
        path = os.path.join(d, 'events-%s.jsonl' % now.strftime('%Y%m%d'))
        with _LOCK:
            os.makedirs(d, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                os.write(fd, data)           # 한 번에 한 줄
            finally:
                os.close(fd)
        return True
    except Exception as e:
        try:
            print('[dataset] 기록 실패(%s)' % type(e).__name__, flush=True)
        except Exception:
            pass
        return False
