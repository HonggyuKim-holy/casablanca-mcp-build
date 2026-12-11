"""분량 계측 — 찍은 HTML 에서 「보이는 글자 수」 · 「접힌 부록 글자 수」 · 그림 수를 센다.
기준(tools/compare.py 와 같음): SVG · style · script 를 빼고 글을 공백 하나로 이어 붙인 길이.
- 부록(appendix): <details> 안 글(<summary> 제목 줄은 보이므로 본문에 셈). 접는 부록(details.appx)은 인쇄에서도 접힌 채다
  (render.PRINT_JS 가 details:not(.appx) 만 펼침 · SCHEMA.md 「접는 부록」과 같음).
- 그림(figures): 끼운 SVG 수. 표지는 데스크톱·휴대폰 두 벌이 같은 그림이라 한 장으로 센다.
분량 상한(대표 기준 12/5 — 모로코 기획서 실측 본문 약 34,500자 · 그림 11장 · 지면 11개)은 check.py 에서 쓴다."""
import re
from bs4 import BeautifulSoup

MAX_VISIBLE = 38_000     # 보이는 본문 상한
MAX_APPENDIX = 20_000    # 접힌 부록 상한
FIGURES = (10, 15)       # 그림 장수 범위(5일 기준)


def figures_range(ndays=None):
    """날 수에 맞춘 그림 장수 범위 — 하한은 표지 1 + 날마다 2장(지도 · 대표 그림 하나)을 넘기지 않는다(1박 2일 = 5장).
    5일 이상이면 (10, 15) 그대로."""
    if not ndays or ndays <= 0:
        return FIGURES
    return (min(FIGURES[0], 1 + 2 * ndays), FIGURES[1])

_WS = re.compile(r'\s+')


def _txt(node):
    return _WS.sub(' ', node.get_text(' ')).strip()


def _appendix(node):
    """node 안 (바깥쪽) <details> 글자 수 합 → (부록 글자, 본문에서 뺄 글자 = 부록 + 이어 붙인 공백)."""
    app = cut = 0
    for d in node.find_all('details'):
        if d.find_parent('details'):
            continue
        sm = d.find('summary', recursive=False)
        a = len(_txt(d)) - (len(_txt(sm)) + 1 if sm else 0)
        if a > 0:
            app += a
            cut += a + 1
    return app, cut


def measure(html):
    """→ {visible_chars, appendix_chars, figures, sections:[{id, visible, appendix, figures}]}"""
    html = html or ''
    if '<aside class="rev"' in html:   # 고쳐 찍은 판 표시(띠 · 「🔁 반영」 · 목차 ●)는 분량에 넣지 않는다 — 같은 기획이면 판 표시가 있든 없든 같은 숫자
        html = re.sub(r'<aside class="rev".*?</aside>', '', html, flags=re.S)
        html = re.sub(r'<span class="chg-(?:tag|dot)">[^<]*</span>', '', html)
    html = re.sub(r'<svg class="cc-map".*?</svg>', '', html, flags=re.S)   # 표지 별자리(도시 표식)는 그림 장수에 넣지 않는다
    mob = re.search(r'<div class="c-mob">.*?</header>', html, flags=re.S)
    mob_svgs = len(re.findall(r'<svg\b', mob.group(0))) if mob else 0
    figs_all = len(re.findall(r'<svg\b', html)) - mob_svgs
    s2 = re.sub(r'<svg\b.*?</svg>', '<i data-fig="1"></i>', html, flags=re.S)   # 지면별 그림 수를 세려고 표시만 남김
    s2 = re.sub(r'<(style|script)\b.*?</\1>', '', s2, flags=re.S)
    soup = BeautifulSoup(s2, 'html.parser')
    root = soup.body or soup
    app, cut = _appendix(root)
    rows = []
    for el in root.find_all(['header', 'section']):
        if el.find_parent(['section', 'header']):
            continue
        a, c = _appendix(el)
        f = len(el.find_all('i', attrs={'data-fig': '1'}))
        if el.name == 'header':
            f = max(0, f - mob_svgs)
        rows.append({'id': el.get('id') or el.name, 'visible': max(0, len(_txt(el)) - c), 'appendix': a, 'figures': f})
    return {'visible_chars': max(0, len(_txt(root)) - cut), 'appendix_chars': app, 'figures': figs_all, 'sections': rows}


def problems(m, ndays=None, text_cards=0):
    """분량 기준을 넘는 것 → [(항목, 통과, 설명)]. 그림 하한은 날 수에 비례(figures_range).
    text_cards = 서버가 맞는 그림이 없어 글 카드로 둔 칸 수(추운 날 코디 · 국내 요리) — 그만큼 하한을 낮춤(표지 1 + 지도 N 아래로는 아님).
    (261212 독립 검증 v1: 1월 평창 · 거제에서 서버가 스스로 그림을 거른 탓에 「분량: 그림」 점검이 실패로 채팅 답에 실림)"""
    v, a, f = m['visible_chars'], m['appendix_chars'], m['figures']
    lo, hi = figures_range(ndays)
    if text_cards and ndays:
        lo = max(min(lo, 1 + ndays), lo - int(text_cards))
    return [
        ('분량: 보이는 본문 %s자 이하' % format(MAX_VISIBLE, ','), v <= MAX_VISIBLE, '%s자' % format(v, ',')),
        ('분량: 접힌 부록 %s자 이하' % format(MAX_APPENDIX, ','), a <= MAX_APPENDIX, '%s자' % format(a, ',')),
        ('분량: 그림 %d~%d장' % (lo, hi), lo <= f <= hi, '%d장' % f),
    ]


def text_cards(plan):
    """서버가 그림 대신 글 카드로 둔 칸 수 — 코디(맞는 그림 없음 · look_given) · 요리 이름이 있는데 비슷한 그림이 없는 끼니."""
    b = ((plan or {}).get('compose') or {}).get('brief') or {}
    n = 0
    for d in b.get('days') or []:
        if not isinstance(d, dict):
            continue
        if not d.get('look') and (d.get('look_given') or d.get('look_text')):
            n += 1
        for ml in d.get('meals') or []:
            if isinstance(ml, dict) and ml.get('dish_name') and not ml.get('dish'):
                n += 1
    return n
