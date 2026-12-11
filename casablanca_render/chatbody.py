"""채팅 답 본문용 기획서 글(링크가 안 열려도 답만 읽으면 여행이 보이게).

운영사 안내(12/9): 심사는 운영 엔드포인트 응답 본문으로 본다 · 인증이 필요한 결과 링크는 안 열린다.
그래서 판(plan)에서 날짜별 동선 · 끼니 · 코디(일행 한 세트 줄 포함)를 글로 뽑아 도구 결과에 싣고, 지시문은 이 글을 답에 그대로 붙인다.
글자 수 상한 안에서 줄이는 순서: 이동 줄 → 끼니 까닭(제철 토막) → 일행 코디 줄 → 날마다 뒤쪽 장소. 문장 중간에서 자르지 않는다.
쉬는 요일(휴무 · ⏳ 휴무일 확인)은 줄이지 않는다 — 정기휴일 확인이 심사 화면에 보이게.
"""
import re
import html as _html

from .render import L, D
from .sanitize import S
from .compose.text import ko_date_line
from .compose.day import PERSON_LINE

LIMIT = 3500


def _txt(s):
    s = re.sub(r'<span class="hist">.*?</span>', '', S(s), flags=re.S)   # 장소 옛이야기 · 영업 시간 줄은 본문에서 뺀다
    s = re.sub(r'<a [^>]*>.*?</a>', '', s, flags=re.S)                  # 「끼니 M2」 같은 쪽 안 이동 고리
    s = re.sub(r'<(details|ul|ol|table)\b.*?</\1>', '', s, flags=re.S)  # 접힌 점검 목록 · 표(체크인 점검 등)는 본문에서 뺀다
    s = re.sub(r'<div class="inbox">.*?</div>', '', s, flags=re.S)   # 숙소 칸의 체크인 점검 상자만(다른 div 는 안 지움)
    s = re.sub(r'<br\s*/?>', ' ', s)
    s = re.sub(r'<[^>]+>', '', s)
    return re.sub(r'\s+', ' ', _html.unescape(s)).strip(' ·—-')


def _dur(cost_html):
    m = re.search(r'class="dur">([^<]+)<', S(cost_html))
    return m.group(1).strip() if m else ''


def _day(d, moves=True, each=True, keep=None, why=True):
    dl = ko_date_line(re.sub(r'^TRACK\s*\d+\s*·\s*|\s*·\s*이동\s*\d+회\s*$', '', _txt(d.get('date_line'))))   # 요일 한국어(심사 화면)
    out = ['', '■ %s — %s' % (dl, _txt(d.get('title')))]
    stays = 0
    for b in L(d.get('body')):
        b = D(b)
        if b.get('kind') == 'timeline':
            for r in L(b.get('rows')):
                r = D(r)
                what = _txt(r.get('what_html'))
                if not what:
                    continue
                if r.get('kind') == 'mv':
                    if moves:
                        dur = _dur(r.get('cost_html'))
                        out.append('   ↳ %s%s' % (what, (' ' + dur) if dur else ''))
                    continue
                stays += 1
                if keep is not None and stays > keep:
                    continue
                if r.get('why') and why:   # 끼니의 제철 · 지역 판단 한 토막(이동 줄 다음에 덜어 냄 · 261212: 이동 줄과 함께 통째로 빠지던 것)
                    what += ' — ' + _txt(r.get('why'))
                if r.get('closed'):        # 쉬는 요일 · 「⏳ 휴무일 확인」(261212 독립 검증: 채팅 본문에 휴무가 한 번도 안 나옴)
                    what += ' · ' + _txt(r.get('closed'))
                out.append(('%s %s' % (_txt(r.get('time')), what)).strip())
    looks, wear = [], []
    for b in L(d.get('body')):
        b = D(b)
        if b.get('kind') == 'html' and each and '우리 일행 코디' in S(b.get('html')):   # 그림 없는 글 코디 카드(261210 B6)
            for li in re.findall(r'<ul class="each">(.*?)</ul>', S(b.get('html')), flags=re.S):
                wear += ['   👗 %s' % _txt(x) for x in re.findall(r'<li>(.*?)</li>', li, flags=re.S)]
            continue
        if b.get('kind') != 'scene':
            continue
        lc = D(b.get('look_card'))
        if lc.get('title'):
            looks.append(_txt(lc.get('title')))
        if each:
            for c in L(b.get('cols')):
                for li in re.findall(r'<ul class="each">(.*?)</ul>', S(c), flags=re.S):
                    for x in re.findall(r'<li>(.*?)</li>', li, flags=re.S):
                        if PERSON_LINE.match(_txt(x)):
                            continue    # 장면 카드의 사람마다 나뉜 옷 줄(「어머니: … / 딸: …」)은 싣지 않음 — 일행 한 세트가 원칙(261212: 되돌림 한 번 뒤 그대로 실리던 것)
                        wear.append('   👗 %s' % _txt(x))
    # 일행 코디 줄(👗)은 「코디:」 줄 바로 밑에 — 그날 마지막 장소(숙소 · 귀가) 밑에 붙어 그 곳 옷처럼 읽히지 않게(261211 독립 검증 4차)
    out[2:2] = (['코디: ' + ' · '.join(looks)] if looks else []) + wear
    return out


def body(plan, limit=LIMIT):
    """판 → 채팅 본문 글(limit 자 안). 날 순서 · 시각 순서 그대로."""
    plan = D(plan)
    days = [D(s) for s in L(plan.get('sections')) if D(s).get('type') == 'day']
    head = [_txt(D(plan.get('meta')).get('title'))]
    tries = [dict(), dict(moves=False), dict(moves=False, why=False), dict(moves=False, why=False, each=False)] + \
            [dict(moves=False, why=False, each=False, keep=k) for k in (6, 5, 4, 3, 2)]
    for opt in tries:
        text = '\n'.join(head + [ln for d in days for ln in _day(d, **opt)]).strip()
        if len(text) <= limit:
            return text
    # 그래도 넘치면 날 단위로 뒤에서 덜어 낸다(날 중간에서 끊지 않음)
    lines = head[:]
    for d in days:
        block = _day(d, moves=False, each=False, keep=2, why=False)
        if len('\n'.join(lines + block)) > limit - 30:
            lines.append('')
            lines.append('(남은 날은 기획서 파일에)')
            break
        lines += block
    return '\n'.join(lines).strip()
