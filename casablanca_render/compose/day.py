# -*- coding: utf-8 -*-
"""날 지면(sections[d{n}]) — 브리프 판단 + 팩 사실 + 계산 값으로 블록을 만든다."""
import math
import re

from . import itinerary
from .text import (person_menus, esc, nw, bold_times, tmin, hm, dur, md, dow, dotted, mmdd_dot, cut, wrap_lines, money_range,
                   won_range, DOW_EN, closed_days, closed_on, closed_ko, alt_is_text, meal_alt, PARTIAL_CLOSED_RX,
                   closed_label, closed_none, MANY_SHOPS_RX)



def _pill(booking):
    b = booking or ''
    if 'TO-BOOK' in b or '예약' in b and 'WALK' not in b:
        return '<span class="pill p-book">📞 예약 필요</span>'
    if 'WALK-IN' in b:
        return '<span class="pill p-walk">🚶 그냥 가도 됨</span>'
    return '<span class="pill p-need">⏳ 예약 방식 확인</span>'


# 국내: 예약 · 입장료가 없는 곳 — 시장 · 거리 · 마을 · 강 · 호수 · 바다 · 해변 · 공원, 이름이 식당가 · 골목 · 거리인 먹자 거리(261211 ⑪)
OPEN_KINDS = {'market', 'street', 'village', 'river', 'lake', 'sea', 'beach', 'park'}
OPEN_NAME = re.compile(r'식당가|골목|거리|시장|타운|마을|포차')


def open_place(pd, p):
    """국내 판에서 예약 · 입장 문구를 낼 일이 없는 곳인가 — 브리프가 예약을 적었거나 숙소면 아님. 해외 판은 늘 아님."""
    if not p or not pd.cfg.get('domestic') or p.get('cat') == 'stay' or 'TO-BOOK' in (p.get('booking') or ''):
        return False
    return (p.get('kind_in') or p.get('kind')) in OPEN_KINDS or bool(OPEN_NAME.search(p.get('name') or ''))


# 입장료를 따로 받지 않는 바깥 전망 · 바다 · 강 · 거리(국내는 산 · 국립공원도) — 「입장 ⏳」을 달지 않음. 표를 사는 곳(케이블카 · 스카이워크 ·
# 전망대 · 정원 · 카약 …)은 그대로 ⏳(261212 독립 검증: 영금정 바닷가 정자 · 스페이스워크에 「입장 ⏳」 · 판마다 ⏳ 41–63개)
FREE_VIEW_KINDS = {'view', 'sea', 'beach', 'river', 'lake', 'street'}
PAID_RX = re.compile(r'케이블카|곤돌라|로프웨이|스카이워크|전망대|타워|정원|수목원|식물원|동굴|카약|크루즈|보트|유람선|투어|박물|미술|'
                     r'cable|gondola|skywalk|tower|garden|cave|kayak|cruise|boat|tour', re.I)


def free_view(pd, p):
    """입장 칸을 비울 바깥 장소인가."""
    if not p or p.get('price') or PAID_RX.search(str(p.get('name') or '')):
        return False
    k = p.get('kind_in') or p.get('kind')
    return k in FREE_VIEW_KINDS or (bool(pd.cfg.get('domestic')) and k == 'mountain')


def fare_once(cx, pd, mode):
    """이동 줄 요금 칸 — 모르는 요금(「요금 ⏳」)은 수단마다 판에 한 번만(261212 독립 검증: 택시 줄마다 「요금 ⏳」 10번)."""
    f = itinerary.fare(pd, mode)
    if '⏳' not in f:
        return f
    seen = cx.__dict__.setdefault('fare_seen', set())
    if mode in seen:
        return ''
    seen.add(mode)
    return f


def _fare_tail(cx, pd, mode):
    f = fare_once(cx, pd, mode)
    return (' · ' + f) if f else ''


def _closed_today(place, date):
    """그날이 그 곳의 쉬는 날인가 → True · False · None(서수 휴무를 못 읽음) — 휴무 글에 든 요일을 모두 보고(「월요일 · 화요일」의 화요일도),
    「둘째 · 넷째 월요일」은 그 주차만(261211 독립 검증)."""
    c = str((place or {}).get('closed') or '')
    return closed_on(c, date) if c else False


# 손님 판 말 — 모델에게 하는 「날을 바꾸세요」가 아니라 손님 기준(261211 독립 검증: 채팅 본문에 지시문이 그대로)
CLOSED_SAY = '⚠ %s(%s)은 쉬는 날 ⏳ 확인'
CLOSED_UNSURE = '휴무 주차 ⏳ 확인'


def closed_unsure(p):
    """휴무를 단정하지 못한 날의 줄 — 한때만 쉬는 곳(「금요일 오전」)이면 그 말을 살림 · 아니면 주차를 못 읽은 것."""
    c = scrub(str((p or {}).get('closed') or ''))
    if PARTIAL_CLOSED_RX.search(c):
        core = re.sub(r'\s+', ' ', re.sub(r'⏳|확인|휴무일?|휴관일?', ' ', c)).strip(' ·')
        return '⚠ %s 쉴 수 있음 ⏳ 확인' % esc(cut(core, 16))
    return CLOSED_UNSURE


def closed_short(p, meal=False):
    """채팅 답 줄 끝의 쉬는 요일 — 「화요일 휴무」 · 적힌 게 ⏳ 이면 「⏳ 휴무일 확인」 · 끼니 곳인데 휴무를 모르면 「⏳ 휴무일 확인」
    (261212 독립 검증: 심사가 보는 채팅 본문에 정기휴일이 한 번도 안 나옴 · 대표 취지 「정기휴일 항상 확인 · 모르면 ⏳」)."""
    if not p or p.get('cat') in ('hub', 'stay'):
        return ''
    c = scrub(str(p.get('closed') or '')).strip()
    if not c:   # 식당가 · 거리 · 골목 · 시장은 한 집이 아니라 휴무가 뜻이 없음
        return '⏳ 휴무일 확인' if (meal and not MANY_SHOPS_RX.search(str(p.get('name') or ''))) else ''
    if closed_none(c):   # 「없음(매일)」 · 「연중무휴」 → 「휴무 없음」(「없음(매일) 휴무」로 쉰다고 읽히던 것 · 261212 독립 검증 v1)
        return '휴무 없음' + (' ⏳' if '⏳' in c else '')
    hold = '⏳' in c
    core = re.sub(r'\s*⏳\s*', ' ', c).strip()
    if '확인' in c or PARTIAL_CLOSED_RX.search(c):
        if re.search(r'[월화수목금토일]요일', c):   # 「금요일 오전 ⏳ 확인」은 요일째
            return esc(cut(c, 20))
        return '⏳ 휴무일 확인'
    k = closed_ko(core)
    if not k:
        return '⏳ 휴무일 확인' if hold else esc(cut(c, 16))
    # 요일이 든 휴무(「화요일 ⏳」)는 요일을 살림 — 「⏳ 휴무일 확인」으로 바꾸면 확인한 정기휴일이 본문에서 사라짐(261212 독립 검증 v1 루브르 · 이효석문학관)
    k = closed_label(k)
    return esc(cut(k if re.search(r'휴무|휴관|쉼', k) else k + ' 휴무', 24)) + (' ⏳' if hold else '')


def closed_txt(v, n=20):
    """판의 「휴무 …」 칸 글 — 쉬는 날 없음은 「없음」 · 이어진 요일은 「월–금요일」."""
    return esc(cut(closed_label(scrub(str(v or ''))), n))


def closed_say(p, date):
    """쉬는 날 줄."""
    # 휴무 글은 모델이 적은 것(확인 안 된 정보) — 그날 일정이 걸린 줄은 ⏳ 확인을 그대로 둔다(모르면 ⏳)
    return CLOSED_SAY % (md(date), dow(date))


# 「⏳ 예약 방식 확인」을 달 끼니 — 예약을 모를 때도 국밥 · 빵집 · 찻집 · 시장엔 달지 않음(261211 독립 검증 4차: 판마다 ⏳ 41–58개)
NO_BOOK_KINDS = {'cafe', 'market', 'sweet', 'bakery', 'street', 'dessert', 'tea', 'coffee'}
NO_BOOK_RX = re.compile(r'국밥|빵|베이커리|분식|시장|카페|찻집|다방|포차|포장마차|국수|김밥|만두|떡|호떡|어묵|노점|푸드코트|야시장|bakery|cafe|market', re.I)
BOOK_RX = re.compile(r'코스|오마카세|파인\s*다이닝|한정식|미쉐린|course|omakase|tasting|fine\s*dining', re.I)


def meal_why(ml):
    """채팅 답 끼니 줄에 붙일 짧은 까닭(제철 · 지역 판단 · 30자 안) — 그 사람 메뉴 토막은 끼니 줄에 따로 있어 뺌(261211 독립 검증 4차:
    「12월이 제철인 서해 굴」이 채팅 답에 안 보임). HTML 에는 찍지 않음(끼니 카드 「이유」 칸에 이미 있음)."""
    parts = [x.strip() for x in re.split(r'\s*·\s*', str((ml or {}).get('why') or '')) if x.strip() and not person_menus(x)]
    return cut(' · '.join(parts), 30) if parts else ''


def book_pill(cx, p, ml=None):
    """끼니 곳 예약 칸 — 브리프가 예약 · 그냥을 적었으면 그대로, 모르면 일행 넷 이상 · 저녁 · 코스일 때만 「⏳ 예약 방식 확인」."""
    b = (p or {}).get('booking') or ''
    if 'TO-BOOK' in b or 'WALK-IN' in b or ('예약' in b and 'WALK' not in b):
        return ' ' + _pill(b)
    txt = ' '.join(str(x or '') for x in ((p or {}).get('name'), (ml or {}).get('dish_name'), (ml or {}).get('title'), ' '.join((ml or {}).get('must') or [])))
    if ((p or {}).get('kind_in') or (p or {}).get('kind')) in NO_BOOK_KINDS or NO_BOOK_RX.search(txt):
        return ''
    t = tmin((ml or {}).get('t') or '')
    if int(cx.brief['trip'].get('party') or 1) >= 4 or (t is not None and t >= 17 * 60) or BOOK_RX.search(txt):
        return ' ' + _pill(b)
    return ''
# 일행 한 세트(each) 줄이 「이름:」 으로 사람마다 나뉨 — 「모두 · 다 같이 · 일행 · 공통」으로 시작하는 줄은 아님
# 「둘 다: · 부부: · 우리: · 가족:」 같은 인원 말과 「신발: · 겉옷:」 같은 옷 칸 말은 사람 이름이 아님(261211 독립 검증 3차 통영)
EACH_GROUP = (r'(?:모두|다\s*같이|일행|공통|함께|같이|둘(?!째)|셋(?!째)|넷(?!째)|[두세네]\s*(?:분|사람|명)|부부|커플|우리|가족|다들|전원|'
              r'모녀|모자|부녀|부자|자매|형제|남매|친구들|공용|발|신발|겉옷|상의|하의|아우터|가방|소품|모자|톤|색|포인트|옷)')
PERSON_LINE = re.compile(r'^\s*(?!%s[^:：]{0,6}[:：])[^:：\s][^:：]{0,9}[:：]' % EACH_GROUP)


SHOE_RX = re.compile(r'신발|운동화|등산화|트레킹화|부츠|구두|로퍼|스니커즈|샌들|방한화|단화|플랫|아이젠')


def each_shoes(each):
    """일행 한 세트 글에서 신발 말 한 토막(「모두 아이젠 달 수 있는 등산화」) — 없으면 ''."""
    for line in each or []:
        for part in re.split(r'\s*[·,]\s*', str(line)):
            if SHOE_RX.search(part):
                return cut(part.strip(), 40)
    return ''


def each_by_person(each):
    """each 가 사람마다 다른 옷 줄인가 — 「이름:」 줄이 둘 넘게 있거나 3줄 넘음(261211 독립 검증 방콕 · 타이베이).
    「이름:」 줄 하나는 한 사람 덧붙임(「엄마: 무릎 담요」)일 수 있어 사람별로 보지 않는다."""
    ls = [str(x) for x in (each or []) if str(x).strip()]
    return len(ls) > 3 or sum(1 for x in ls if PERSON_LINE.match(x)) >= 2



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


_SEASON_STOP = {'철', '끝물', '제철', '성수기', '한창', '시작', '초입', '막바지', '무렵', '겨울', '봄', '여름', '가을', '이른', '늦은', '햇'}


def _in_dish(e, need):
    """제철 낱말이 끼니 글(요리 · 까닭 · 꼭 먹을 것)에 있나 — 「대방어」는 「방어」로도 · 「굴 철」의 굴은 「생굴」에도 ·
    「완리 게 끝물」의 게는 「꽃무늬 게」(한 글자 낱말은 따로 선 말이거나 생 · 활 · 꽃 · 털 · 대 뒤)."""
    ws = set(season_words(e)) | set(re.findall(r'[가-힣A-Za-z]+', ' '.join(str(e.get(k) or '') for k in ('short', 'name', 'h3'))))
    for w in ws - _SEASON_STOP:
        if len(w) == 1:
            if re.search(r'(?<![가-힣])%s(?![가-힣])|(?:생|활|꽃|털|대|참|홍)%s(?![가-힣])' % (w, w), need):
                return True
        elif w in need or (len(w) >= 3 and w[1:] in need):
            return True
    return False


def _season_tags(cx, places, limit=2, date=None, no='', need=None):
    """장소의 제철 꼬리표. need(끼니 글)를 주면 그 글에 제철 낱말이 든 것만 — 밴댕이 끼니에 「🌿 순무」(같은 시장 제철)가
    붙어 철 지난 음식에 제철 표시가 되던 것(261212 독립 검증 v2 강화 · 부산)."""
    seen = []
    for p in places:
        for sid in (p or {}).get('season') or []:
            if sid not in seen and season_fits(cx, sid, date, no) and (need is None or _in_dish(cx.season_by.get(sid) or {}, need)):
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


def dawn_scene(t, sun):
    """그 시각이 해 뜰 무렵 장면인가(정오 전 · 일출 + 90분 안) — 경계 조건 · 장면 머리 · 날짜별 한 줄이 같은 기준을 쓰게."""
    sr = tmin((sun or {}).get('sunrise') or '')
    return sr is not None and t is not None and t < 12 * 60 and t <= sr + 90


def sun_mark(cx, i):
    """그날 「해」 칸 → '일출 HH:MM'(큰 해 장면이 해 뜰 무렵) · 아니면 '일몰 HH:MM'(261211 독립 검증 3차 강릉 「정동진 일출 · 일몰 17:13」)."""
    sun = cx.sun[i]
    d = cx.brief['days'][i]
    si = _sun_item(cx.items[i], cx.pd, cx.dates[i], d.get('sun_p'))
    lk = d.get('look') or {}
    t = tmin((lk.get('t') or '').split('–')[0]) if (si is not None and si.get('look') and lk.get('t')) else (si or {}).get('t')
    if si is not None and dawn_scene(t, sun):
        return '일출 %s' % sun['sunrise']
    return '일몰 %s' % sun['sunset']


FAR_FROM_SUN = 180     # 일몰보다 3시간 넘게 앞인 장면은 해 장면으로 견주지 않음
EARLY_SUNSET = 60      # 「노을」 장면이 일몰보다 이만큼 넘게 이르면 첫 판 되돌림 까닭
DAWN_WORDS = r'해돋이|일출|새벽|sunrise|dawn'


def _early_sunset(cx, n, day, items, sun):
    """노을 · 일몰 장면(들름 메모 · 코디 제목 · 장면 글)이 일몰 − 60분보다 이르면 경고 「노을 시각: …」 — 서버가 첫 판을 한 번 되돌림.
    모델은 해 시각을 모르니 서버가 일몰 시각과 맞출 시각을 알려 줌(261211 독립 검증 4차: 마라케시 16:30 「광장 노을」 · 일몰 18:50)."""
    from .react import SUN_WORDS
    ss = tmin(sun.get('sunset') or '')
    if ss is None:
        return
    lk = day.get('look') or {}
    seen = set()
    for it in items:
        txt = str(it.get('note') or '')
        t = it['t']
        if it.get('look'):
            txt += ' ' + ' '.join(str(lk.get(f) or '') for f in ('title', 'scene'))
            t = tmin((lk.get('t') or '').split('–')[0]) or t
        if t is None or it['name'] in seen or not re.search(SUN_WORDS, txt, re.I) or re.search(DAWN_WORDS, txt, re.I):
            continue
        if t < ss - EARLY_SUNSET:
            seen.add(it['name'])
            cx.warn('노을 시각: %d일 %s %s 노을 장면 — 그날 일몰 %s · 장면을 %s 전후로 옮기거나 노을 말을 빼기'
                    % (n, hm(t), cut(it['name'], 14), sun['sunset'], hm(ss - 30)))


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
    sr = tmin((r.get('sunrise') or '')[:5])
    look = next((it for it in items if it.get('look') and it.get('place') and it['t'] is not None), None)
    if look is not None and sr is not None and abs(look['t'] - sr) <= 90 and not look['place'].get('indoor') \
            and look['place'].get('cat') not in ('food', 'stay', 'hub'):
        return look      # 코디 장면이 해 뜰 무렵(일출 ±90분) — 그날 해 장면은 일출(261211 독립 검증 4차 여수 향일암 06:20)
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
            parts.append(pre + (closed_txt(v, 40) if k == 'closed' else esc(scrub(v))))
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
    lead = cx.leads[i] if i < len(getattr(cx, 'leads', [])) else None
    moves, mv_total = itinerary.day_moves(lg, lead)      # 「숙소 출발」 구간까지(261211 독립 검증 3차 제주 3 · 4일)
    date_line = 'TRACK %d · %s %s · 이동 %d회' % (n, dotted(date), DOW_EN[date.weekday()], moves)
    prev_title = b['days'][i - 1]['title'] if i else first_from(cx)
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
           'transition_html': '%s%s → %s%s' % ('어제 → 오늘: ' if (i or not pd.cfg.get('domestic')) else '', esc(cut(prev_title, 24)),
                                               esc(cut(day['big'], 40)), (' · ' + tags_day) if tags_day else ''),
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
        sr = tmin(sun.get('sunrise') or '')
        if dawn_scene(a, sun):   # 일출 장면 — 일몰과 견주지 않음(261211 독립 검증: 「일몰보다 668분 앞」)
            if a <= sr:
                lad.append('<tr><td>%s</td><td>%s 도착 = 일출 %s보다 %d분 앞</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['sunrise'], sr - a))
            else:
                lad.append('<tr><td>%s</td><td>%s 도착 = 일출 %s 뒤 %d분</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['sunrise'], a - sr))
        elif a < ss - FAR_FROM_SUN:   # 한낮 · 아침 장면 — 「일몰보다 521분 앞」 같은 기계 셈 대신 해 지는 시각만(261211 독립 검증 4차)
            lad.append('<tr><td>%s</td><td>%s 도착 · 해 지는 시각 %s</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['sunset']))
        elif a <= ss:
            lad.append('<tr><td>%s</td><td>%s 도착 = 일몰 %s보다 %d분 앞</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['sunset'], ss - a))
        elif a <= cd:
            lad.append('<tr><td>%s</td><td>%s 도착 = 해 진 뒤 %d분 · 박명 끝 %s까지</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), a - ss, sun['civil_dusk']))
        else:
            lad.append('<tr><td>%s</td><td>%s 도착은 박명 끝 %s 뒤 — 야경 장면</td></tr>' % (si['ts'], esc(cut(si['name'], 16)), sun['civil_dusk']))
            if not re.search(r'야경|밤|불빛|조명|야시장|라이트|등불|등롱|연등|랜턴|반딧불|일루미네이션|별빛|별 보|불꽃|night|lights|lantern|firefl|illumin', '%s %s %s' % (si['name'], si.get('note') or '', day.get('big') or ''), re.I):
                # 야경 · 밤 장면이면 판의 「야경 장면」 한 줄로 충분(261212 독립 검증 v1 부산 광안대교 야경이 손님 경고로)
                cx.warn('%d일: %s 도착(%s)이 박명 끝 %s 뒤' % (n, cut(si['name'], 12), si['ts'], sun['civil_dusk']))
    _early_sunset(cx, n, day, items, sun)
    side_html.append('<h3>경계 조건</h3><table class="ladder"><tbody>%s</tbody></table>' % ''.join(lad))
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
        nwalk = sum(1 for l in lg if l and not l.get('same') and l['mode'] == 'walk' and day['move'] != 'walk')
        if nwalk and ('모두 %s' % mk_) in line:   # 평지 300m 안은 걸어서(261211 독립 검증) — 「모두 택시」라고 적지 않음
            line = line.replace('모두 %s' % mk_, '%s(평지 짧은 %d구간은 걸어서)' % (mk_, nwalk), 1)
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
    if lead:
   # 전날 숙소에서 첫 곳까지 오래 걸리는 날 — 언제 나서야 하는지(261211 독립 검증: 제주 06:20 성산일출봉 · 숙소 중문)
        mk0 = itinerary.mode_ko(pd, lead['mode'])
        rows.append({'kind': 'mv', 'time': hm(lead['dep']), 'time_note': '',
                     'what_html': '숙소 출발 ≈%s · %s → %s' % (hm(lead['dep']), esc(mk0), esc(items[0]['name'])), 'what_cls': '',
                     'cost_html': '%s <span class="dur">≈%d분</span>%s' % (esc(mk0), lead['minutes'], _fare_tail(cx, pd, lead['mode']))})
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
            if it['meal'] is None and cat in ('nature', 'sun', 'food', 'landmark'):   # 박물관 · 궁전 · 사원(landmark)의 휴무도(261211 독립 검증)
                for k2, pre in (('hours', '시간 '), ('closed', '휴무 ')):
                    if isinstance(p.get(k2), str) and scrub(p[k2]):
                        bits.append(pre + (closed_txt(p[k2], 40) if k2 == 'closed' else esc(cut(scrub(p[k2]), 40))))
            if bits:
                what += '<br/><span class="hist">%s</span>' % ' · '.join(bits)
        if it.get('late_t') is not None:   # 앞 구간 이동 분으로는 이 시각에 못 닿음 — 손님 판에 틀린 시각을 그대로 두지 않음(261211 독립 검증)
            what += ' <b>⚠ 이동 시간으로는 ≈%s 도착 — 시각 확인</b>' % hm(it['late_t'])
        shut = _closed_today(p, date) if p else False
        if shut and it['meal'] is not None:   # 끼니 곳이 쉬는 날도 일정 줄(채팅 본문)에 ⚠ — 경고는 끼니 카드에서 한 번(261212 독립 검증 v2 강화풍물시장)
            what += ' <b>%s</b>' % closed_say(p, date)
        elif it['meal'] is not None:
            shut = False
        elif shut:   # 들르는 곳도 쉬는 날이면 그 줄에 ⚠ + 경고(끼니는 끼니 카드에서) · 서버가 첫 판에 한 번 되돌림
            what += ' <b>%s</b>' % closed_say(p, date)
            cx.warn('%d일 %s: %s(%s)은 휴무일' % (n, it['name'], md(date), dow(date)))
        elif shut is None:
            what += ' <b>%s</b>' % closed_unsure(p)
            cx.warn('%d일 %s: 휴무 「%s」%s — %s(%s) 여는지 확인' % (n, it['name'], cut(str(p.get('closed')), 20),
                                                          '' if PARTIAL_CLOSED_RX.search(str(p.get('closed'))) else '의 주차를 못 읽음', md(date), dow(date)))
        if cat == 'stay' and '체크인' in it['note']:
            ck_ = pd.cfg.get('checkin_check', '')
            if len(set(cx.brief['trip'].get('stay') or [])) <= 1:   # 숙소 한 곳 — 「숙소를 옮기는 날」 줄은 뜻이 없음(261211 독립 검증 4차 여수 1박)
                ck_ = re.sub(r'<li>[^<]*숙소를 옮기는[^<]*</li>', '', ck_)
            what += '<div class="inbox">%s</div>' % ck_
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
            if p and not p.get('booking') and not open_place(pd, p) and book_pill(cx, p, ml):   # 국밥 · 빵집 · 찻집은 아님
                pend.append('%s 예약 방식' % cut(it['name'], 14))
        elif cat in ('nature', 'sun') and not (p or {}).get('price') and not open_place(pd, p) and not free_view(pd, p):
            cost.append('입장 ⏳')
        cl = '' if (shut or shut is None or not p) else closed_short(p, it['meal'] is not None and not open_place(pd, p) and p.get('cat') == 'food')
        rows.append({'kind': 'stay', 'time': it['ts'], 'time_note': tn, 'what_html': what, **({'closed': cl} if cl else {}),
                     'what_cls': 'a' if ((j, 'look') in codes or (j, 'meal') in codes) else '', 'cost_html': ' · '.join(cost) or '—',
                     **({'why': meal_why(day['meals'][it['meal']])} if it['meal'] is not None and meal_why(day['meals'][it['meal']]) else {})})
        if j < len(lg) and lg[j] and not lg[j].get('same'):
            l = lg[j]
            nxt = items[j + 1]
            mk = itinerary.mode_ko(pd, l['mode'])
            d = l['label'][len(mk):].strip() if l['label'].startswith(mk) else l['label']
            if l['minutes'] is None:
                pend.append('%s→%s 이동' % (cut(it['name'], 8), cut(nxt['name'], 8)))
            say = ''
            if l['mode'] in ('taxi', 'car') and nxt['zh'] and nxt['key'] != (items[0]['key'] if items else None) \
                    and not pd.cfg.get('domestic'):   # 국내: 기사님께 한자 · 현지 표기를 보여 줄 일이 없다(261211)
                zh0 = nxt['zh'].split(' · ')[0].split('(')[0].strip()
                if pd.cfg.get('say_taxi'):          # 기본판: 현지 말 문장은 짓지 않고 현지 표기만 보여 준다
                    say = ' <span class="say">%s</span>' % pd.cfg['say_taxi'].format(local=esc(zh0))
                else:
                    say = (' <span class="say">기사님께: <span class="kai">請到%s</span> — %s%s 가 주세요</span>'
                           % (esc(zh0), esc(cut(nxt['name'], 16)), josa_ro(cut(nxt['name'], 16))))
            rows.append({'kind': 'mv', 'time': hm(l['dep']) if l.get('dep') is not None else it['ts'], 'time_note': '',
                         'what_html': '%s → %s%s' % (esc(mk), esc(nxt['name']), say), 'what_cls': '',
                         'cost_html': '%s <span class="dur">%s</span>%s' % (esc(mk), esc(d), _fare_tail(cx, pd, l['mode']))})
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
            prev = items[j - 1]['name'] if j else ('출발' if (i == 0 and pd.cfg.get('domestic')) else '숙소')   # 국내 첫날 첫 끼는 아직 숙소 전
            it['_j'] = j
            body.append(_meal(cx, n, i, date, day, it, k, prev))
    if not day.get('look') and day.get('look_text'):   # 맞는 그림이 없는 날(남성만 일행 등) — 구성원별 옷은 글 카드로 살린다(261210 B6)
        solo = int(cx.brief['trip'].get('party') or 2) <= 1   # 혼자 여행은 「오늘 코디」(261212 독립 검증: 60대 혼자에 「우리 일행 코디」)
        lt = day.get('look_text_title') or ''
        body.append({'kind': 'html', 'html': '<div class="box lookt"><b>%s 코디</b>%s<ul class="each">%s</ul>'
                     '<span class="small">%s 그림이 없어 글로만 적었습니다 · 그날 기온과 걷는 양 기준</span></div>'
                     % ('오늘' if solo else '우리 일행', (' <span class="lt">%s</span>' % esc(cut(lt, 30))) if lt else '',
                        ''.join('<li>%s</li>' % esc(x) for x in day['look_text']), '이 기온 · 장면에 맞는')})   # 실제 까닭(추위로 거름 · 가림 장소 등)과 맞게
    # ⑦ 장소 출처
    # ⑥-2 오늘 가는 곳 — 주소(한자) · 영업 · 전화 · 예약(팩 값 그대로 · 없으면 ⏳)
    cards, seen_c = [], set()
    for it in items:
        p = it['place']
        if not p or it['key'] in seen_c or p.get('cat') in ('hub', 'stay') or (p.get('cat') == 'landmark' and not p.get('closed')):
            continue   # 명소는 쉬는 요일이 있을 때만 싣는다(261211 독립 검증: 박물관 · 궁전 휴무가 판에서 사라짐)
        seen_c.add(it['key'])
        bits = []
        if p.get('address'):
            bits.append(esc(scrub(p['address'])))
        elif p.get('cat') == 'food':
            bits.append('주소 ⏳')
        if scrub(p.get('hours') or ''):
            bits.append('영업 ' + nw(esc(scrub(p['hours']))))
        if p.get('closed'):
            bits.append('휴무 ' + closed_txt(p['closed'], 24))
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
        ma = meal_alt(ml, pd.places, pd.cfg.get('domestic'))
        if not ma:
            continue
        mp = pd.places.get(ml['p']) or {}
        if ma[0] == 'text' or mp.get('cat') == 'stay':
            # 국내: alt 가 장소 키가 아니면 글로 쓴 대안 — 「자리 없음 → 회가 부담되면 …」으로 읽지 않는다(261211 ⑧ 여수 · 속초) ·
            # 숙소 끼니는 「숙소 자리 없음」이 아님(261211 독립 검증 3차 다낭)
            an = ma[1] if ma[0] == 'text' else (pd.places.get(ma[1]) or {}).get('name') or ma[1]
            arows.append({'k': '끼니 대안', 'v': '%s — 대안: %s' % (esc(mp.get('name') or ml['name'] or ''), esc(an))})
        else:
            an = (pd.places.get(ma[1]) or {}).get('name') or ma[1]
            arows.append({'k': '식당 자리 없음', 'v': '%s 자리 없음 → %s' % (esc(mp.get('name') or ml['name'] or ''), esc(an))})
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
        html = ('<b>Track %d 예상 비용</b> — %s 약 <span class="money">%s</span>%s · 추정 · 근거: 일반 시세. %s·숙소 제외.'
                % (n, who, nw(money_range(cx.sym, a, c)), wr, ride_short(cx)))
    else:
        html = '<b>Track %d 예상 비용</b> — 금액 ⏳ 확인 필요. %s·숙소 제외.' % (n, ride_short(cx))
    body.append({'kind': 'cost', 'html': html})
    sec['body'] = body
    return sec


WX_LINE = {'더위': '이 날은 더위가 심함 — 얇게 입고 모자 · 물 · 그늘에서 쉬기',
           '추위': '이 날은 추위가 심함 — 한 겹 더 · 장갑 · 핫팩'}


def place_in_text(name, text):
    """장소 이름(전체 또는 첫 낱말 · 「대관령 양떼목장」의 「대관령」)이 글에 나오나 — 「온천」 같은 흔한 뒷말로는 맞추지 않음."""
    nm = re.sub(r'\(.*?\)', '', str(name or '')).strip()
    toks = [w for w in re.split(r'[\s·]+', nm) if w]
    text = str(text or '')
    ends = {toks[0], toks[-1]} if toks else set()     # 첫 · 끝 낱말(「다다오청 부두」 → 「부두 노을」) — 가운데 흔한 말은 아님
    return bool(nm) and (nm in text or any(len(w) >= 2 and w in text for w in ends))



def _scene_text(cx, i, day, lk, it, pl, t):

    """코디 카드 「장면」 칸 — 브리프 scene(곳 · 제목과 같은 글이면 쓰지 않음) → 그 곳이 그날 큰 장면의 곳이면 큰 장면 글 →
    아니면 「곳 시각 차림 · 그날 큰 장면은 …」(261211 독립 검증 3차: 양떼목장 09:00 카드에 「발왕산 정상」 · 다낭 미케 해변에 「리조트 수영장」)."""
    big = str(day.get('big') or '')
    sc = str(lk.get('scene') or '')
    if sc and sc != lk.get('title') and sc not in pl and sc != it.get('note'):
        return sc
    city = str(cx.pd.cfg.get('city') or '').strip()
    pl_ = re.sub(r'^%s\s+' % re.escape(city), '', pl) if city else pl   # 「교토 철도 박물관」의 교토(도시 이름)로 큰 장면 글을 그 곳 것으로 보지 않음
    if not big or place_in_text(pl_, big):
        return big or sc
    return '%s %s 차림 · 그날 큰 장면은 「%s」' % (short_name(pl), t, cut(big, 30))


def _auto_title(pl, t, scene_txt):
    """코디 제목을 안 준 날 — 장면 글이 짧고 그 곳 이야기면 그대로, 아니면 「곳 시각 차림」(30자 안 · 다른 곳 큰 장면 글을 제목으로 쓰지 않음 ·
    261211 독립 검증 4차: 「메나라 정원 10:30 차림 · 그날 큰 장면은…」 잘림 · 철도 박물관 카드에 「교토역 스카이웨이」)."""
    nm = short_name(pl)
    if scene_txt and len(scene_txt) <= 30 and '그날 큰 장면은' not in scene_txt and nm and nm in scene_txt:
        return scene_txt
    return cut('%s %s 차림' % (nm, (t or '').split('–')[0]), 30)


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
        bt, ct = (_g.band(tc) if tc is not None else None), [x for x in (ent.get('temps') or []) if x in _g.BANDS]
        if bt and ct and bt not in ct and not lk.get('wx'):   # 이웃 기온대 그림 — 띠 글과 그림이 어긋나지 않게(261211 독립 검증 이스탄불 6일째)
            weather += ' · 그림보다 한 겹 더' if _g.BANDS.index(bt) < min(_g.BANDS.index(x) for x in ct) else ' · 그림보다 가볍게'
        if _g.frigid(tc) and not lk.get('wx'):   # 영하 — 「추운 날」 그림은 4° 안팎 차림(261211 독립 검증 3차 평창 -11°)
            weather += ' · ' + _g.FRIGID_LINE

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
        line += (' <a class="tag" href="#sz-shortday">🌿 일출 %s</a>' % sun['sunrise'] if dawn_scene(tmin((t or '').split('–')[0]), sun)
                 else ' <a class="tag" href="#sz-shortday">🌿 일몰 %s</a>' % sun['sunset'])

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
    its, shoes = look_lines(ent, same=True)   # 같은 옷 줄(「주황 케이블 피셔맨 니트 / 주황 케이블 니트」)은 한 번씩(261211 독립 검증 4차)
    items = ''.join('<li>%s</li>' % esc(x) for x in its)
    pal = ''.join('<span class="sw" style="--c:%s">%s</span>' % (x.get('hex'), esc(x.get('name')))
                  for x in (w.get('palette') or [])[:5] if re.match(r'^#[0-9A-Fa-f]{3,8}$', str(x.get('hex', ''))))
    party = int(cx.brief['trip'].get('party') or 2)
    extras = w.get('extras') or ''
    each = list(lk.get('each') or [])
    if (each or party >= 2) and re.match(r'^\s*남자\s*[:：]', extras):
        extras = ''      # 일행 여행은 그림 카드의 「남자: …」 한 사람 줄을 싣지 않음(한 사람씩 나누지 않음 · 261211 독립 검증 4차 자동 코디 날)
    look_col = '<h4>The Look</h4><ol>%s</ol>' % items
    if each:
        # 일행 한 세트(each)가 있으면 The Look · 신발은 그 글에서 — 그림은 한 사람 예시라 옷 목록 · 팔레트가 일행 톤 · 기온과
        # 어긋남(261211 독립 검증 4차: -11°에 블랭킷 숄 · 눈 숲에 연어색 · 짐 「코랄 트레일 운동화」). 그림 옷은 「그림 속 옷 · 예시」로 내림
        by_person = each_by_person(each)
        head = '오늘 차림' if party <= 1 else '일행 차림' if by_person else '우리 일행 한 세트'
        look_col = '<h4>The Look — %s</h4><ul class="each">%s</ul>' % (head, ''.join('<li>%s</li>' % esc(x) for x in each))
        if party >= 2 and not by_person:
            look_col += '<p class="small">같은 옷이 아니라 같은 톤</p>'
        from . import generic as _gn
        nt_ = sum(1 for c in _gn.TONE_WORDS if c in each[0])
        th_ = _gn.tone_hits(ent, each[0])
        if nt_ and (not th_ or (th_ == 1 and nt_ >= 2)):   # 크림 스카프 하나만 겹쳐도 「맞음」으로 보던 것(261212 독립 검증 v1 통영 노을 · 청록 · 주황 그림)
            # 일행 톤 색이 그림에 하나도 없음(추운 날 그림이 연어색 파카 한 벌뿐 · 261212 독립 검증 속초 네이비 · 그레이) — 그림은 두께 · 모양 예시라고 밝힘
            look_col += '<p class="small">그림은 옷 두께 · 모양 예시 — 색은 위 일행 톤으로</p>'
        sh = each_shoes(each)
        c3 = '<h4>신발 먼저</h4><p class="shoe">%s</p>' % esc(sh or ('그림 예시 · ' + shoes if shoes else '일행 톤에 맞춘 편한 신발'))
        if extras:
            c3 += '<p>%s</p>' % esc(extras)
        if lk.get('mom'):
            c3 += '<p class="small">%s</p>' % esc(lk['mom'])
        if 'knee' in cx.brief['trip']['tags']:
            c3 += '<p class="small">굽 낮고 미끄럽지 않은 신발이 먼저</p>'
        c3 += ('<details class="appx"><summary>그림 속 옷 · 예시</summary><ol>%s</ol>%s</details>'
               % (items, ('<p class="small">그림 신발 · %s</p>' % esc(shoes)) if (shoes and sh) else ''))   # 위 신발 줄이 이미 그림 신발이면 한 번만
    else:
        c3 = '<h4>신발 먼저</h4><p class="shoe">%s</p><p>%s</p>' % (esc(shoes), esc(extras))
        if lk.get('mom'):
            c3 += '<p class="small">%s</p>' % esc(lk['mom'])
        if 'knee' in cx.brief['trip']['tags']:
            c3 += '<p class="small">굽 낮고 미끄럽지 않은 신발이 먼저 — 그림은 비슷한 코디</p>'
        if pal:
            c3 += '<details class="appx"><summary>팔레트</summary><div class="swatches">%s</div></details>' % pal
    scene_txt = _scene_text(cx, n - 1, day, lk, it, pl, t)
    return {'kind': 'scene', 'id': 's%d' % k, 'variant': ['r', 'star2'] if star else ['r'], 'code': 'S%d · C%d' % (k, k),

            'line_html': line,
            'look_card': {'id': lk['card'], 'code': 'C%d' % k, 'level': lvl, 'title': cut(lk.get('title') or _auto_title(pl, t, scene_txt), 30),
                          'time': '%s %s · %s' % (mmdd_dot(date).replace('.', '/'), DOW_EN[date.weekday()], t),
                          'place': cut(pl + (' · ' + it['note'] if it['note'] and it['note'] != lk.get('title') else ''), 40),
                          **({'same': True} if lk.get('night') else {})},
            'cols': ['<h4>장면</h4><p>%s</p><h4>빛</h4><p>%s</p><p class="small">%s</p>' % (
                         esc(scene_txt), esc(light_note), esc(weather)),
                     look_col, c3]}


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
        heart = '💞 ' if cx.brief['trip'].get('couple') else ''   # 하트는 커플 · 부부일 때만(261211 국내 · 해외 첫 판 시험)
        fields.append({'k': '%s%s 이유' % (heart, esc(rel)), 'v': esc(ml['why'])})
    first = place_line(p, it['name'])
    if p and not open_place(pd, p):
        first += book_pill(cx, p, ml)
    if p:
        shut = _closed_today(p, date)
        if shut:
            first += ' · ' + closed_say(p, date)
            cx.warn('%d일 %s: %s(%s)은 휴무일' % (n, it['name'], md(date), dow(date)))
        elif shut is None:
            first += ' · ' + closed_unsure(p)
    fields.append({'k': '1순위', 'v': first})
    for who_, menu_ in person_menus(ml.get('why')):   # 한 사람만 못 먹는 음식 — 그 사람 메뉴를 메뉴 칸 옆에 따로
        fields.append({'k': '%s 메뉴' % esc(who_), 'v': esc(cut(menu_, 24))})
    must = list(ml['must'])
    if not must and ml.get('dish_name'):        # 기본판: 요리 이름(+ 현지 표기)이 곧 ★필수
        must = ['%s%s' % (ml['dish_name'], (' ' + ml['dish_local']) if ml.get('dish_local') else '')]
    lis = []
    use_card = (i, it['meal']) in cx.food_alloc and dish is not None
    dish_star = False
    dom = bool(pd.cfg.get('domestic'))
    if dom:
        # 국내: 요리 이름을 「메뉴」 ★필수로 먼저, must 는 메뉴가 아닐 수 있어(「김 · 묵은지 싸 먹기」) 「꼭」 칸에 별 없이(261211 ⑧)
        if ml.get('dish_name'):
            fields.append({'k': '메뉴', 'v': '<ul class="must"><li class="star">%s ★필수</li></ul>' % esc(ml['dish_name'])})
        if ml['must']:
            fields.append({'k': '꼭', 'v': '<ul class="must">%s</ul>' % ''.join('<li>%s</li>' % esc(m) for m in ml['must'])})
        if not ml.get('dish_name') and not ml['must']:
            fields.append({'k': '메뉴', 'v': '<ul class="must"><li>⏳ 메뉴는 가게에서 확인</li></ul>'})
    elif dish is not None:
        toks = re.findall(r'[㐀-鿿]{2,}', dz.get('zh') or '')
        if toks and not any(tk in ' '.join(must) for tk in toks):
            dish_star = True
            like = re.sub(r'^=\s*', '', dz.get('like') or '')
            lis.append('<li class="star">%s %s — 「%s」 ★필수</li>' % (esc(dz.get('zh')), esc(dz.get('ko')), esc(cut(like, 30))))
    for j, m in enumerate([] if dom else must):
        star = not lis and j == 0
        lis.append('<li%s>%s%s</li>' % (' class="star"' if star else '', esc(m), ' ★필수' if star else ''))
    if not dom:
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
    elif open_place(pd, p):                    # 국내 시장 · 먹자 거리: 예약이 없으니 가격은 가게에서
        fields.append({'k': '금액', 'v': '⏳ 가게에서 확인'})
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
    ma = meal_alt(ml, pd.places, dom)
    if ma and ma[0] == 'text':
        fields.append({'k': '대안', 'v': esc(ml['alt'])})
    elif ma:
        ap = pd.places.get(ml['alt'])
        v = ('<b>%s %s</b>%s · %s' % (esc(ap.get('name')), esc(ap.get('zh') or ''), (' · ' + esc(scrub(ap['hours']))) if ap.get('hours') else '',
                                    '' if open_place(pd, ap) else book_pill(cx, ap, ml).strip())).rstrip(' ·') if ap else \
            ('<b>%s</b>%s' % (esc(ml['alt']), '' if '⏳' in ml['alt'] else ' ⏳ 확인 필요'))
        if ap:
            extra = [esc(scrub(ap['address'])) if ap.get('address') else '', ('휴무 ' + closed_txt(ap['closed'], 20)) if ap.get('closed') else '',
                     esc(clean_note(ap, 60, date=date, solstice=cx.is_solstice(date)))]
            extra = [x for x in extra if x]
            if extra:
                v += '<br><span class="small">%s</span>' % ' · '.join(extra)
        fields.append({'k': '백업', 'v': v})
    blk = {'kind': 'meal', 'id': 'm%d' % k, 'variant': [], 'code': 'M%d' % k, 'title': esc(cut(title, 40)),
           'tags_html': _season_tags(cx, [p], date=date, no=ml.get('no') or '', need=' '.join(
               [str(title)] + [str(ml.get(k_) or '') for k_ in ('dish', 'why', 'name')] + [str(x) for x in (ml.get('must') or [])])), 'relay': '' if short_name(prev_name) == short_name(it['name']) else esc('%s → %s' % (short_name(prev_name), short_name(it['name']))),
           'fields': fields, 'after_html': ''}
    if use_card:
        like = re.sub(r'^=\s*', '', dz.get('like') or '')
        note = wrap_lines(ml.get('why') or '', 18, 2) + ([cut(like, 18)] if like else [])
        foot = ('⛔ %s 빼고' % cut(ml['no'], 26)) if ml.get('no') else ''
        blk['food_card'] = {'id': ml['dish'], 'track': 'TRACK M%d · %s %s · %s' % (k, mmdd_dot(date).replace('.', '/'), DOW_EN[date.weekday()], it.get('meal_ts') or it['ts']),
                            'place': cut('%s %s' % (it['name'], it['zh']), 34), 'code': 'M%d' % k, 'note': note[:3], 'foot': foot}
        if ml.get('dish_name'):                 # 기본판: 그림은 비슷한 요리 — 이름 줄은 실제 요리로 채우고 그렇다고 적는다
            blk['food_card']['dish'] = {'title': ml.get('dish_local') or ml['dish_name'],
                                        'ko': ml['dish_name'] if ml.get('dish_local') else '', 'like': '그림은 비슷한 요리'}
            blk['food_card']['note'] = wrap_lines(ml.get('why') or ml.get('gyeol') or '', 18, 2)
    return blk


def by_air(cx):
    """비행기로 오가나 — 해외는 늘 · 국내는 일정이나 장소 목록에 공항이 있거나 섬(제주 · 울릉)일 때(261210 · 261211 독립 검증)."""
    cfg = cx.pd.cfg
    if not cfg.get('domestic'):
        return True
    rx = re.compile(r'공항|airport', re.I)
    for its in cx.items:
        for it in its:
            p = it.get('place') or {}
            if rx.search('%s %s %s' % (it.get('name') or '', p.get('kind') or '', p.get('cat') or '')):
                return True
    for k, p in (getattr(cx.pd, 'places', None) or {}).items():
        if isinstance(p, dict) and rx.search('%s %s %s %s' % (k, p.get('name') or '', p.get('kind') or '', p.get('cat') or '')):
            return True
    c = cfg.get('center') or []
    if len(c) == 2 and ((c[0] < 34.0 and 126.0 <= c[1] <= 127.1) or (37.3 <= c[0] <= 37.6 and 130.7 <= c[1] <= 131.0)):
        return True
    return False


def by_car(cx):
    """국내 · 비행기 아님 · 날 절반 이상이 자차 · 렌터카 이동이면 True(261211 4차 독립 검증: 자차 경주에 「기차 · 버스 시각 ⏳」)."""
    if by_air(cx):
        return False
    mv = [str((d or {}).get('move') or '') for d in cx.brief.get('days') or []]
    car = sum(1 for m in mv if re.search(r'drive|car|rent|자차|렌터카|운전|자가용', m, re.I))
    return bool(mv) and car * 2 >= len(mv)


def first_from(cx):
    """첫날 「어제 → 오늘」의 출발지 — 해외는 그대로 서울 · 국내는 손님이 출발 도시를 주지 않으므로 「출발」(261211 국내 첫 판 시험 #4: 지어낸 「서울 →」)."""
    return '출발' if cx.pd.cfg.get('domestic') else '서울'


HUB_KINDS = ('station', 'airport', 'terminal')
HUB_NAME = re.compile(r'공항|터미널|역(?=$|[\s(·,/])|airport|station|terminal', re.I)


def _is_hub(it):
    p = it.get('place') or {}
    return str(p.get('kind') or '').lower() in HUB_KINDS or bool(HUB_NAME.search(str(it.get('name') or '')))


def edge_hubs(cx):
    """(첫날 첫 장소, 끝날 마지막 장소) 중 역 · 공항 · 터미널인 것 — 아니면 None.
    끝날은 이 판이 여행 마지막 날까지 짰을 때만 본다(앞 며칠만 짠 판의 끝은 여행 끝이 아님)."""
    its = cx.items or []
    a = its[0][0] if its and its[0] and _is_hub(its[0][0]) else None
    z = None
    if its and its[-1] and cx.total <= len(cx.brief['days']) and _is_hub(its[-1][-1]):
        z = its[-1][-1]
    return a, z


# 도시 가운데서 이만큼 넘게 떨어진 역 · 공항 · 터미널은 여행지 관문이 아니라 집 쪽 역(청량리역→춘천 약 68km · 서울역→수원 약 33km).
HUB_AWAY_KM = 30
# 그보다 멀어도 이 안에서 메모에 반대말(첫날 「도착 · 김포발」 · 끝날 「출발 · 김포행」)만 있으면 지방 관문(강릉↔양양공항 약 34km · 통영↔사천공항).
# 261211 검증 지적 1에서 기준을 100km 로 올렸더니 서울 근교 여행의 집 쪽 역이 「도착」으로 적혀(261211 검증 2차 지적 1) 거리 기준은 30km 로 되돌리고 이 띠만 메모로 가림
HUB_GATE_KM = 100
_HUB_FROM = re.compile(r'[가-힣](?<!출)발(?![가-힣])')                                     # 「김포발」 — 다른 곳에서 와서 내림
_HUB_TO = re.compile(r'(?:[가-힣]{2}|역|공항)(?<![여동진일운시실직비급은수통보강이발])행(?![가-힣])')                       # 「김포행」 — 여기서 타고 나감(여행 · 동행 · 진행 · 일행 등 제외)


def _outside_hub(cx, it, word, other):
    """역 · 공항이 여행 도시 밖(집 쪽)인가.
    메모에 「출발」(끝날은 「도착」)만 있으면 밖 · 도시 좌표에서 30km 안이면 여행지 역 ·
    30~100km 는 첫날 메모에 「타고 (여행 도시)」가 있으면 밖 · 반대말만 있으면 여행지 관문 · 아무 말도 없으면 밖 · 100km 넘으면 밖."""
    note = str(it.get('note') or '')
    if word in note and other not in note:
        return True
    c = cx.pd.cfg.get('center') or []
    ll = (it.get('place') or {}).get('ll')
    if not (len(c) == 2 and ll and len(ll) == 2):
        return False
    from ..caps import geo as capgeo
    km = capgeo.haversine_km(tuple(c), tuple(ll))
    if km <= HUB_AWAY_KM:
        return False
    if km > HUB_GATE_KM:
        return True
    first = word == '출발'
    cty = (cx.brief or {}).get('city')
    city = str((cty.get('name') if isinstance(cty, dict) else cty) or '').strip()
    city = re.sub(r'(?<=[가-힣]{2})(?:특별시|광역시|시|군)$', '', city)
    if first and city and re.search(r'타고\s*' + re.escape(city), note) and not _HUB_FROM.search(note):
        return True                                           # 「ITX 타고 춘천으로」 — 여행지로 가는 편을 타는 역
    back = _HUB_FROM if first else _HUB_TO
    if (other in note or back.search(note)) and word not in note:
        return False                                          # 「김포발 비행기 도착」 · 「김포행 비행기」 — 지방 관문
    return True


def day_words(cx):
    """(첫날 머리말, 끝날 머리말) — 당일치기는 둘 다 없음(261212 독립 검증: 하루 여행에 「첫날 07:00 … · 끝날 21:50 …」)."""
    return ('', '') if cx.total == 1 else ('첫날 ', '끝날 ')


def hub_ride_text(cx):
    """국내 · 교통편 칸 없음: 일정의 첫 · 끝 역 · 공항 · 터미널 시각으로 오가는 편을 적는다(261211 국내 첫 판 시험 #1).
    둘 다 없으면 None. 끝날 시각은 그곳에 닿는 시각이라 「도착 뒤 출발」로 적는다(탈 편 시각은 모름 → ⏳)."""
    a, z = edge_hubs(cx)
    if not a and not z:
        return None
    d1, dz = day_words(cx)
    if a:   # 첫날 첫 역이 집 쪽 출발역(「용산역 · KTX 타고 전주로 출발」)이면 「도착」이 아니라 「출발」(261211 지적)
        one = '%s%s %s %s' % (d1, hm(a['t']), esc(a['name']), '출발' if _outside_hub(cx, a, '출발', '도착') else '도착')
    else:
        one = '%s도착 시각 ⏳' % d1
    if z:   # 끝날 마지막 역이 도시 밖(집 쪽 도착역)이면 「도착」 · 이동 분으로 못 닿는 시각이면 계산 시각(≈)으로
        zt = ('≈' + hm(z['late_t'])) if z.get('late_t') is not None else hm(z['t'])
        two = '%s%s %s %s' % (dz, zt, esc(z['name']), '도착' if _outside_hub(cx, z, '도착', '출발') else '도착 뒤 출발')
    else:
        two = '%s출발 시각 ⏳' % dz
    return '%s · %s(예정 · 표는 ⏳)' % (one, two)


def city_day(cx):
    """국내 당일 · 역 · 공항 · 터미널 없이 시내(지하철 · 버스 · 택시 · 걷기)만 다니는 날 — 도시 사이 교통 칸 · 표 예매가 없음
    (261211 독립 검증 4차: 서울 사는 손님의 서울 당일에 「교통(기차 · 버스) 미정 · 🔥 오늘 바로」)."""
    if not cx.pd.cfg.get('domestic') or cx.total != 1 or by_air(cx) or by_car(cx) or cx.brief['trip'].get('flights'):
        return False
    if hub_ride_text(cx):
        return False
    d = cx.brief['days'][0]
    modes = {d.get('move') or 'taxi'} | {s.get('m') for s in d.get('stops') or [] if s.get('m')}
    return modes <= {'walk', 'mrt', 'bus', 'taxi', 'tram'}


def ride_short(cx):
    return '항공' if by_air(cx) else '교통'
