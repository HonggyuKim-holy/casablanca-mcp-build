"""내용 계약(02_content_contract v3.4) 가운데 기계로 셀 수 있는 항목 점검.
글의 질(코디가 어울리는가 등)은 여기서 보지 않는다 — 그건 엔진의 QA 역할 몫.
렌더 가능 여부·링크·id 중복은 실제로 찍은 HTML에서 본다(검토 12/4: JSON 정규식은 거짓 통과가 있었음)."""
import re
from bs4 import BeautifulSoup
from .sanitize import S
from .render import L, D


def _days(plan):
    return [D(s) for s in L(D(plan).get('sections')) if D(s).get('type') == 'day']


def _blocks(d, kind):
    return [D(b) for b in L(d.get('body')) if D(b).get('kind') == kind]


def _pack_city(pack_dir):
    import json, os
    try:
        return json.load(open(os.path.join(pack_dir, 'pack.json'), encoding='utf-8')).get('city')
    except (OSError, ValueError):
        return None


def check(plan, pack_svgs=None, html=None, render_error=None, pack_dir=None):
    plan = D(plan)
    pack_svgs = set(pack_svgs or [])
    out = []
    def add(item, ok, detail=''):
        out.append({'item': item, 'ok': bool(ok), 'detail': detail})

    add('렌더 가능', render_error is None, S(render_error)[:300] if render_error else '')
    days = _days(plan)
    sheets = {S(D(s).get('id')) for s in L(plan.get('sections')) if D(s).get('type') == 'sheet'}
    add('구조: 날(트랙) 1개 이상', len(days) >= 1, '%d일' % len(days))
    cov = D(plan.get('cover'))
    add('A2 표지 그림', bool(cov.get('svg_desk')), S(cov.get('svg_desk')) or '없음')

    scenes = [b for d in days for b in _blocks(d, 'scene')]
    meals = [b for d in days for b in _blocks(d, 'meal')]
    no_look = [S(s.get('id')) for s in scenes if not (s.get('look') or s.get('look_card'))]
    # 남성만 일행은 그림 대신 글 코디 카드(「우리 일행 코디」 · 261210 B6)라 장면 지면이 없다 — 그 글 카드도 코디 카드로 센다(261211 안동 · 후쿠오카 부자 판 「장면 0」)
    text_looks = sum(1 for d in days for b in _blocks(d, 'html') if re.search(r'<b>(?:우리 일행|오늘) 코디</b>', S(b.get('html'))))
    add('A8 장면 수 = 코디 카드 수', not no_look and (len(scenes) > 0 or text_looks > 0),
        '장면 %d · 코디 그림 있는 장면 %d%s%s' % (len(scenes), len(scenes) - len(no_look), (' · 글 코디 %d' % text_looks) if text_looks else '',
                                         (' · 그림 없음: ' + ', '.join(no_look)) if no_look else ''))
    for d in days:
        did = S(d.get('id'))
        add('A12 %s 그림 지도' % did, any(t.get('map') or t.get('map_spec') for t in _blocks(d, 'daytop')))
        n = sum(len(L(t.get('rows'))) for t in _blocks(d, 'timeline'))
        add('A14 %s 타임라인' % did, n > 0, '%d줄' % n)
        add('A13 %s 해 시각(☀/☾)' % did, bool(re.search(r'[☀☾]', S(d.get('sun_html')))))
        add('A21 %s 차선책' % did, bool(_blocks(d, 'alts')))
        add('A23 %s 비용 칸' % did, bool(_blocks(d, 'cost')))
    bad_meals = [S(m.get('id')) for m in meals
                 if not any('1순위' in S(D(f).get('k')) for f in L(m.get('fields')))
                 or not any(('Must' in S(D(f).get('k')) or S(D(f).get('k')) == '메뉴') for f in L(m.get('fields')))]   # 국내 판은 「메뉴」 칸(261211 시험판 1: 끼니 카드 전부 「빠짐」)
    add('A16~A18 끼니 카드(1순위 · Must Order)', len(meals) > 0 and not bad_meals,
        '끼니 %d%s' % (len(meals), (' · 빠짐: ' + ', '.join(bad_meals)) if bad_meals else ''))
    if pack_dir:   # 팩 catalog 가 있어야 볼 수 있는 것(그림 = 글)
        from .cards import a41_problems
        pr = a41_problems(plan, pack_dir)
        add('A41 그림 = 글(코디·음식 카드)', not pr, ' / '.join('%s: %s' % x for x in pr[:8]) if pr else '')
        from . import residue
        skip, rs = residue.problems(plan, pack_dir, _pack_city(pack_dir), force=isinstance(plan.get('compose'), dict))
        kinds = {}
        for w, what in rs:
            kinds.setdefault(what.split(' 「')[0].split('(')[0], []).append((w, what))
        head = ' · '.join('%s %d' % (k, len(v)) for k, v in kinds.items())
        picks = [x for v in kinds.values() for x in v[:3]][:14]      # 종류마다 몇 개씩 먼저
        add('견본 잔재 없음(여행자·날짜·장소·그림 글자)', not rs,
            ('%d곳(%s) — ' % (len(rs), head) + ' / '.join('%s: %s' % x for x in picks)) if rs else (skip or '없음'))
    add('A39 제철 지면', 'season' in sheets)
    add('A28 크레딧(콜로폰)', 'credits' in sheets)

    if html:
        soup = BeautifulSoup(re.sub(r'<svg\b.*?</svg>', '', html, flags=re.S), 'html.parser')
        ids = [t.get('id') for t in soup.find_all(id=True)]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        add('id 중복 없음', not dup, ('중복: ' + ', '.join(dup[:20])) if dup else '%d개' % len(ids))
        idset = set(ids)
        hrefs = {a['href'][1:] for a in soup.find_all('a', href=True) if a['href'].startswith('#') and len(a['href']) > 1}
        broken = sorted(h for h in hrefs if h not in idset)
        add('문서 안 링크가 모두 이어짐', not broken, ('끊김: ' + ', '.join(broken[:20])) if broken else '%d곳' % len(hrefs))
        rv = plan.get('revision')
        if rv is not None:   # 고쳐 찍은 판에서만 보는 항목(revision 이 없는 판의 점검 목록은 그대로)
            from .render import revision_items
            band = '<aside class="rev"' in html
            miss = sorted({it['href'] for it in revision_items(rv) if it['href'] and it['href'] not in idset}) if isinstance(rv, dict) else []
            noref = [S(D(it).get('href'))[:30] for it in L(D(rv).get('items')) if D(it).get('href') and S(D(it).get('text')).strip()
                     and not re.fullmatch(r'#?[A-Za-z0-9_\-]+', S(D(it).get('href')).strip())][:5]
            why = [] if isinstance(rv, dict) else ['revision 형식이 틀림']
            why += [] if band or not isinstance(rv, dict) else ['띠가 없음']
            why += ['없는 자리를 가리킴: ' + ', '.join(miss[:10])] if miss else []
            why += ['href 형식이 틀림: ' + ', '.join(noref)] if noref else []
            add('변경 표시', not why, ' · '.join(why) if why else '%d줄' % len(revision_items(rv)))
        add('그림 이름이 팩에 있음', 'class="missing-art"' not in html, '없는 그림 자리 %d곳' % html.count('class="missing-art"') if 'missing-art"' in html else '')
        # 분량(12/5 대표 기준 — 모로코 기획서 수준): 보이는 본문 · 접힌 부록 · 그림 장수. 견본 v5 는 여기서 실패한다(v6 가 기준 견본)
        from . import volume
        for item, ok, detail in volume.problems(volume.measure(html), len(days), volume.text_cards(plan)):
            add(item, ok, detail)
    return out


def summary(plan):
    """채팅 답에 넣을 짧은 요약(링크가 안 열려도 기능 확인용)."""
    strip = lambda s: re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', S(s))).strip()
    lines = [strip(D(D(plan).get('meta')).get('title'))]
    from .compose.text import ko_date_line
    for d in _days(plan):
        lines.append('· %s — %s (%s) · 장면 %d · 끼니 %d' % (ko_date_line(strip(d.get('date_line'))), strip(d.get('title')), strip(d.get('mood')),
                                                       len(_blocks(d, 'scene')), len(_blocks(d, 'meal'))))
    return '\n'.join(lines)
