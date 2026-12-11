"""채팅 답 본문용 기획서 글(링크가 안 열려도 답만 읽으면 여행이 보이게).

운영사 안내(12/9): 심사는 운영 엔드포인트 응답 본문으로 본다 · 인증이 필요한 결과 링크는 안 열린다.
그래서 판(plan)에서 날짜별 동선 · 끼니 · 코디(일행 한 세트 줄 포함)를 글로 뽑아 도구 결과에 싣고, 지시문은 이 글을 답에 그대로 붙인다.
글자 수 상한 안에서 줄이는 순서: 이동 줄 → 끼니 까닭(제철 토막) → 일행 코디 줄 → 날마다 뒤쪽 장소. 문장 중간에서 자르지 않는다.
쉬는 요일(휴무 · ⏳ 휴무일 확인)은 줄이지 않는다 — 정기휴일 확인이 심사 화면에 보이게.
날마다 「그날의 한 장면(big) · 분위기(mood)」, 머리의 예산 · 가장 좋은 날(★), 끝의 제철 · 대비는 맨 마지막에 덜어 낸다 —
시간표만 남으면 판마다 같아 보이고 기획자의 인사이트가 답 화면에 안 남는다(261212 독립 검증 v2).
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
    return re.sub(r'\s+', ' ', _html.unescape(s)).strip(' ·—-').replace('~', '–')   # 물결표는 채팅 화면에서 취소선이 됨


def _dur(cost_html):
    m = re.search(r'class="dur">([^<]+)<', S(cost_html))
    return m.group(1).strip().replace('~', '–') if m else ''


def _day(d, moves=True, each=True, keep=None, why=True, scene=None, star=False):
    dl = ko_date_line(re.sub(r'^TRACK\s*\d+\s*·\s*|\s*·\s*이동\s*\d+회\s*$', '', _txt(d.get('date_line'))))   # 요일 한국어(심사 화면)
    out = ['', '■ %s — %s%s' % (dl, _txt(d.get('title')), ' ★' if star else '')]
    if scene:
        out.append(scene)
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
        if b.get('kind') == 'html' and re.search(r'<b>(?:우리 일행|오늘) 코디</b>', S(b.get('html'))):   # 그림 없는 글 코디 카드(261210 B6)
            # 글 코디도 「코디:」 머리줄(장면 제목 · 없으면 「그날 차림」) — 261212 독립 검증: 혼자 판에 머리줄 없이 👗 만
            m = re.search(r'<span class="lt">(.*?)</span>', S(b.get('html')), flags=re.S)
            looks.append(_txt(m.group(1)) if m else '그날 차림')
            if each:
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
    at = 3 if scene else 2
    out[at:at] = (['코디: ' + ' · '.join(looks)] if looks else []) + wear
    return out


def _scene(bd):
    """브리프 날 → 「✦ 그날의 한 장면 · 분위기」 한 줄(없으면 None)."""
    big, mood = _txt((bd or {}).get('big')), _txt((bd or {}).get('mood'))
    if not big and not mood:
        return None
    return '✦ ' + ' · '.join(x for x in (big, mood) if x)


def _extras(cb):
    """→ (머리 줄들, 끝 줄들) — 예산 · 제철 · 대비. 물결표는 쓰지 않음(채팅 화면에서 취소선으로 읽힘)."""
    from .compose.text import won_range
    trip, city = D(cb.get('trip')), D(cb.get('city'))
    head, tail = [], []
    bud = trip.get('budget')
    if isinstance(bud, (list, tuple)) and len(bud) == 2 and all(isinstance(x, (int, float)) for x in bud):
        head.append('예산 약 %s · 추정 ⏳' % won_range(*bud).replace('~', '–'))
    seas = [D(s) for s in L(city.get('season')) if D(s).get('name')][:2]
    if seas:
        tail.append('제철: ' + ' · '.join(('%s — %s' % (_txt(s.get('name')), _txt(s.get('text')))) if s.get('text') else _txt(s.get('name'))
                                          for s in seas))
    risks = [r for r in L(cb.get('risks')) if isinstance(r, (list, tuple)) and len(r) >= 3][:3]
    if risks:
        tail.append('대비: ' + ' · '.join('%s → %s' % (_txt(r[0]), _txt(r[2])) for r in risks))
    return head, ([''] + tail) if tail else []


def body(plan, limit=LIMIT):
    """판 → 채팅 본문 글(limit 자 안). 날 순서 · 시각 순서 그대로."""
    plan = D(plan)
    days = [D(s) for s in L(plan.get('sections')) if D(s).get('type') == 'day']
    head = [_txt(D(plan.get('meta')).get('title'))]
    cb = D(D(plan.get('compose')).get('brief'))
    bdays = [D(x) for x in L(cb.get('days'))]
    star = D(cb.get('trip')).get('star')
    star = star if isinstance(star, int) and not isinstance(star, bool) else None
    xh, xt = _extras(cb)
    base = [dict(), dict(moves=False), dict(moves=False, why=False), dict(moves=False, why=False, each=False)] + \
           [dict(moves=False, why=False, each=False, keep=k) for k in (6, 5, 4, 3, 2)]
    tries = [(o, True) for o in base] + [(o, False) for o in base]   # 장면 · 예산 · 제철 · 대비는 맨 마지막에 덜어 냄
    for opt, ext in tries:
        text = '\n'.join(head + (xh if ext else []) + [
            ln for i, d in enumerate(days)
            for ln in _day(d, scene=_scene(bdays[i]) if (ext and i < len(bdays)) else None, star=bool(ext and star == i + 1), **opt)]
            + (xt if ext else [])).strip()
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
