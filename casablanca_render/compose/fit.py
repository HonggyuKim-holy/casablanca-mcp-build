# -*- coding: utf-8 -*-
"""맞춤 — 사실인 견본 구절만 residue_ok 로 · 보이는 글 자체 점검 · 분량이 넘칠 때 접는 순서."""
import json, re

from .. import residue
from ..render import L, D

INTERNAL_WORDS = ('브리프', 'brief', '엔진', 'compose', '견본', 'find_set')


def residue_ok(plan, brief, pd, gen_dates=()):
    """견본 고유 글 가운데 이 여행에서 사실인 구절만(§3.4) + 서버가 계산해 넣은 여행 밖 날짜(결정 기한 · 등록 창 —
    견본 날짜와 겹쳐도 이 여행의 사실) + 손님 자신의 동행 글(「연인 · 30대 둘」 — 견본 표식과 겹쳐도 손님 말)."""
    r = residue.load(pd.dir) or {}
    phrases = set(r.get('phrases', []))
    N = brief['trip']['total_days']
    built = len(brief['days'])
    out = []
    if built == 5 and N == 5:
        out += ['4박 5일', '닷새']
    elif built == 5:
        out += ['닷새'] if '닷새' in json.dumps(brief, ensure_ascii=False) else []
    cov = (plan.get('cover') or {}).get('edition', '')
    m = re.match(r'^([A-Z]{3}-\d{4})', cov)
    if m and m.group(1) in phrases:
        out.append(m.group(1))
    fl = re.sub(r'[\s_\-]', '', json.dumps(brief['trip'].get('flights') or {}, ensure_ascii=False)).upper()
    for code in ('BR155', 'BR156'):
        if code in fl:
            out.append(code)
    # 계절 사실(§3.4 · 설계 429행): 동지(12/22) · 그 전날(12/21)이 이 여행 안이면 그 구절은 견본 잔재가 아니라 사실
    try:
        import datetime as _dt
        st = _dt.date.fromisoformat(str(brief['trip'].get('start'))[:10])
        span = {(st + _dt.timedelta(days=i)).strftime('%m-%d') for i in range(max(N, built))}
    except Exception:
        span = set()
    if '12-21' in span:
        out += ['동지 전야', '冬至前夜']
    if '12-22' in span:
        out += ['동지 날', '동지엔 새알심', '한 살 더 먹고']
    out = [x for x in out if x in phrases]
    markers = list(r.get('people', [])) + list(phrases)
    for own in (brief['trip'].get('who'), brief['trip'].get('rel'), brief['trip'].get('headline'), brief['trip'].get('title')):
        if own and len(own) >= 2 and any(mk in own for mk in markers) and own not in out:
            out.append(own)
    out += [d for d in gen_dates if d not in out]
    # 브리프(여행자 판단 글)가 직접 이름을 든 견본 장소 — 「홍마오청 등산로 뺌」처럼 일부러 적은 것만 풀어 준다
    said = json.dumps({k: brief.get(k) for k in ('rules', 'risks', 'decide', 'ask', 'assume')}, ensure_ascii=False)
    said += json.dumps([[d.get(k) for k in ('title', 'mood', 'big', 'screen', 'alt', 'opt')] for d in brief['days']], ensure_ascii=False)
    used = {it_key for d in brief['days'] for it_key in [s['p'] for s in d['stops']] + [m['p'] for m in d['meals']]}
    for p in r.get('places', []):
        if p.get('key') in used:
            continue
        for n in p.get('names', []):
            if n and len(n) >= 2 and n in said and n not in out:
                out.append(n)
    return out


def visible_text(plan):
    return ' '.join(t for _, t, _ in residue._locations(plan))


def self_check(plan):
    """보이는 글에 내부 말이 있으면 경고(점검 실패는 check.py 가 따로 냄)."""
    txt = visible_text(plan)
    out = []
    for w in INTERNAL_WORDS:
        if re.search(r'(?<![A-Za-z])%s(?![A-Za-z])' % re.escape(w), txt):
            out.append('보이는 글에 내부 말 「%s」 — 브리프 글을 고객 말로 바꾸세요' % w)
    return out


def fold_step(plan, step):
    """분량이 넘칠 때(결정적 순서): 1 끼니 「이유」 칸 접기 · 2 경계 조건 표를 부록으로 · 3 날 차선책 블록 접기."""
    for s in L(plan.get('sections')):
        if D(s).get('type') != 'day':
            continue
        for b in L(s.get('body')):
            b = D(b)
            if step == 1 and b.get('kind') == 'meal':
                for f in L(b.get('fields')):
                    if '이유' in str(D(f).get('k')) or D(f).get('k') == '원하는 경험':
                        f['fold'] = True
            elif step == 2 and b.get('kind') == 'daytop':
                m = re.search(r'<h3>경계 조건</h3><table class="ladder">.*?</table>', b.get('side_html', ''), re.S)
                if m:
                    b['side_html'] = b['side_html'].replace(m.group(0), '<details class="appx"><summary>경계 조건</summary>%s</details>'
                                                            % m.group(0).replace('<h3>경계 조건</h3>', ''))
            elif step == 3 and b.get('kind') == 'alts':
                b['fold'] = '차선책'
    return plan
