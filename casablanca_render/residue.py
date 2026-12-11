# -*- coding: utf-8 -*-
"""견본 잔재 점검 — 견본(타이베이 v6) 위에 칸만 고친 새 기획에 견본 고유 글이 남았는가.
(content_problems: 고객 화면 금지어 · 날짜 일관성은 견본과 날짜가 같아도 본다.)

팩 sample_residue.json(tools/build_residue.py)이 목록이다. 새 기획의 여행 날짜(day date_line 의 YYYY.MM.DD)가
견본과 같으면 견본 그 자체로 보고 건너뛴다. 다르면 아래를 「위치: 무엇」으로 알린다.
  날짜   견본 날 가운데 이번 여행에 없는 날의 표기(12/19 · 12.19 · 12월 19일) — 모든 지면 · 표지 · 제목 · 목차
  사람   견본 여행자 표식(50대 남성 · 40대 여성 · 연인 · 동행 🍬/🫒 …)
  글     견본 제목 · 판 표기(해가 가장 짧은 닷새 · 판 v4 · 4박 5일 …)
  장소   견본 장소 이름이 이번 일정의 날(day) 지면에는 없는데 다른 지면(한눈에 · 제철 · 준비물 · 크레딧 …)에 남음
  그림   그림 글자에 견본 날짜·고유 글이 박힌 팩 그림을 이름 그대로 씀(코디 · 음식 · 지도 · 싱글 · 원본 표지)
  도시   기획 도시(trip.city)가 견본 도시와 다르면 견본 도시 이름
일부러 남기는 구절(예: 「동지 12/22」 같은 계절 사실)은 기획 trip.residue_ok 에 그 구절을 적는다.
"""
import functools, json, os, re

from .sanitize import S

_TAG = re.compile(r'<[^>]+>')


@functools.lru_cache(maxsize=4)
def _load(path, _mtime):
    return json.load(open(path, encoding='utf-8'))


def load(pack_dir):
    p = os.path.join(pack_dir, 'sample_residue.json') if pack_dir else ''
    return _load(p, os.path.getmtime(p)) if p and os.path.isfile(p) else None


def _date_re(iso):
    y, m, d = (int(x) for x in iso.split('-'))
    return re.compile(r'(?<![\d])(?:%d[/.]%02d|%d[/.]%d|%d월\s*%d일)(?![\d])' % (m, d, m, d, m, d))


def plan_dates(plan):
    out = []
    for s in plan.get('sections', []) if isinstance(plan.get('sections'), list) else []:
        if isinstance(s, dict) and s.get('type') == 'day':
            m = re.search(r'(\d{4})\.(\d{2})\.(\d{2})', _TAG.sub(' ', S(s.get('date_line'))))
            if m:
                out.append('%s-%s-%s' % m.groups())
    return out


def _txt(v):
    """칸 값(문자열·목록·객체) → 보이는 글(태그 뺌)."""
    if isinstance(v, dict):
        return ' '.join(_txt(x) for k, x in v.items() if k not in ('svg_desk', 'svg_mob', 'look', 'food', 'map', 'kind', 'type', 'id', 'cls', 'style', 'variant'))
    if isinstance(v, list):
        return ' '.join(_txt(x) for x in v)
    return _TAG.sub(' ', S(v)) if isinstance(v, str) else ''


def _locations(plan):
    """[(위치, 글, 날 지면인가)] — art_brief(문서 안 보이지 않는 메타)는 뺀다."""
    out = [('제목·설명', _txt(plan.get('meta')), False), ('표지', _txt(plan.get('cover')), False),
           ('목차', _txt(plan.get('nav')) + ' ' + _txt(plan.get('nav_label')), False)]
    for i, s in enumerate(plan.get('sections', []) if isinstance(plan.get('sections'), list) else []):
        if isinstance(s, dict):
            out.append((S(s.get('id')) or 'sections[%d]' % i, _txt(s), s.get('type') == 'day'))
    return out


def _art_names(plan):
    body = {k: v for k, v in plan.items() if k != 'revision'} if 'revision' in plan else plan   # 판 표시(띠)는 잔재 점검 밖
    names = set(re.findall(r'\{\{svg:([a-z0-9_\-]+)\}\}', json.dumps(body, ensure_ascii=False)))
    c = plan.get('cover') if isinstance(plan.get('cover'), dict) else {}
    names |= {c.get('svg_desk'), c.get('svg_mob')}
    for s in plan.get('sections', []) if isinstance(plan.get('sections'), list) else []:
        for b in (s.get('body') or []) if isinstance(s, dict) and isinstance(s.get('body'), list) else []:
            if isinstance(b, dict):
                names |= {b.get(k) for k in ('look', 'food') if isinstance(b.get(k), str)}
                if b.get('map_spec') is None and isinstance(b.get('map'), str):
                    names.add(b['map'])
    return {n for n in names if isinstance(n, str) and n}


_FLIGHT = re.compile(r'^([A-Z]{2})(\d{2,4})$')
MIN_OK_LEN = 2     # 이보다 짧은 구절(한 글자)은 받지 않는다 — 모든 지면에서 그 글자를 지워 점검이 꺼진다


def residue_ok(trip):
    """trip.residue_ok → 일부러 남기는 구절 목록. 문자열 하나로 와도 구절 하나로 본다(글자 단위로 쪼개지 않음)."""
    v = trip.get('residue_ok') if isinstance(trip, dict) else None
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    return [x.strip() for x in v if isinstance(x, str) and len(x.strip()) >= MIN_OK_LEN]


def problems(plan, pack_dir, pack_city=None, force=False):
    """→ (건너뜀 이유 또는 None, [(위치, 무엇)]).
    force=True: 견본과 날짜가 같아도 건너뛰지 않는다(짧은 브리프로 펼친 판 · compose — 날짜 잔재는 0건이고
    사람 · 고유 글 · 장소 · 그림 · 도시를 본다)."""
    extra = content_problems(plan)
    r = load(pack_dir)
    if not r:
        return '팩에 sample_residue.json 없음', extra
    pd = plan_dates(plan)
    trip = plan.get('trip') if isinstance(plan.get('trip'), dict) else {}
    if not pd:
        return '기획 날짜(day date_line 의 YYYY.MM.DD)를 못 읽음', extra
    if set(pd) == set(r.get('dates', [])) and not force:
        return '견본과 같은 날짜 — 견본 그 자체', extra
    ok = residue_ok(trip)
    locs = []
    for where, text, is_day in _locations(plan):
        for x in ok:
            text = text.replace(x, ' ')
        locs.append((where, text, is_day))
    out = []
    for iso in r.get('dates', []):
        if iso in pd:
            continue
        rx = _date_re(iso)
        for where, text, _ in locs:
            m = rx.search(text)
            if m:
                out.append((where, '견본 날짜 「%s」' % m.group(0)))
    for kind, lst in (('견본 여행자 표식', r.get('people', [])), ('견본 고유 글', r.get('phrases', []))):
        for ph in lst:
            fm = _FLIGHT.match(ph)
            # 편명(BR155)은 BR 155 · BR_155(출처 URL) · BR-155 꼴도 같은 편 — 일부러 남긴 편명(residue_ok)은 뺀다
            rx = re.compile(r'(?<![A-Za-z0-9])%s[ _\-]?%s(?!\d)' % (fm.group(1), fm.group(2))) if fm and ph not in ok else None
            for where, text, _ in locs:
                hit = rx.search(text).group(0) if rx and rx.search(text) else (ph if ph in text else None)
                if hit:
                    out.append((where, '%s 「%s」' % (kind, hit)))
    city = S(trip.get('city') or pack_city)
    if city and r.get('city') and city != r['city'].get('name'):
        for tok in r['city'].get('tokens', []):
            for where, text, _ in locs:
                if tok in text:
                    out.append((where, '견본 도시 「%s」' % tok))
    day_text = ' '.join(t for _, t, d in locs if d) + ' ' + json.dumps(
        [b.get('map_spec') for s in plan.get('sections', []) if isinstance(s, dict) and isinstance(s.get('body'), list)
         for b in s['body'] if isinstance(b, dict) and b.get('map_spec') is not None], ensure_ascii=False)
    for p in r.get('places', []):
        names = [n for n in p.get('names', []) if n]
        if not names or any(n in day_text for n in names):
            continue
        for where, text, is_day in locs:
            if is_day:
                continue
            hit = next((n for n in names if n in text), None)
            if hit:
                out.append((where, '이번 일정에 없는 견본 장소 「%s」' % hit))
    used = _art_names(plan)
    figure_roots = set()
    try:
        from .cards import catalog
        cat = catalog(pack_dir) or {}
        for s in plan.get('sections', []):
            for b in (s.get('body') or []) if isinstance(s, dict) and isinstance(s.get('body'), list) else []:
                if isinstance(b, dict) and isinstance(b.get('look_card'), dict):
                    e = cat.get('looks', {}).get(b['look_card'].get('id'))
                    if e and e.get('look') not in used:          # 원본 카드를 같이 안 쓰면 싱글은 인물만 판을 가리킨다
                        figure_roots.add(e.get('svg_root_id'))
    except Exception:
        pass
    for a in r.get('baked_art', []):
        if a.get('art') not in used:
            continue
        why = a.get('why') or []
        ref = next((re.search(r'look-\d+', w).group(0) for w in why if re.search(r'look-\d+', w)), None)
        if ref and ref in figure_roots:
            continue
        out.append(('그림 ' + a['art'], '그림 글자에 견본 글(%s)' % ' · '.join(why[:3])))
    out += extra
    seen, uniq = set(), []
    for x in out:
        if x not in seen:
            seen.add(x); uniq.append(x)
    return None, uniq


# ---------------------------------------------------------------- 고객 화면 금지어 · 날짜 일관성(12/5 검수 5 · 7번)
# 견본과 날짜가 같아도(견본 그 자체) 본다 — 견본에 남은 제작 메모가 모든 고객 판으로 번지지 않게.
FORBIDDEN_WORDS = ('견본', '스타일 팩', '팩 서체', '렌더러', 'MCP', '운영자', '무료 등급', '편집장', '화풍 잠금',
                   '가정 편', '분모 제외', '반대 결', '릴레이')
_OPS = re.compile(r'(?<![A-Za-z])ops(?![A-Za-z])')
# 헌법 제8조의2(만드는 과정은 보이지 않는다) — 자리표시(TBD 등 · 밑줄 빈칸은 손님이 적는 칸이라 제외) · 작업 경로 · 내부 번호(의뢰 카드 Q · 검수 K) · 역할 이름(261210 F0 빈칸)
_INTERNAL = re.compile(r'(?<![A-Za-z])(?:TBD|TODO|FIXME)(?![A-Za-z])|\b[A-Za-z]:[\\/](?:Users|work|tmp)|/(?:Users|home|tmp)/'
                       r'|(?:의뢰|검수|점검)\s*(?:카드\s*)?[KQ]\d{2,3}(?!\d)|조판(?:팀|가)|게이트키퍼')   # Q · K 번호는 「의뢰 Q12 · 검수 K07」 꼴만(역 · 버스 번호 K08 · Q70 은 실제 이름)
_MD = re.compile(r'(?<![\d/.])(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])(?![\d/])')
_RANGE = re.compile(r'(?<![\d/.])(1[0-2]|0?[1-9])/(3[01]|[12]\d|0?[1-9])\s*[~–\-]\s*(3[01]|[12]\d|0?[1-9])(?![\d/:.])')
_NTH = re.compile(r'(\d+)\s*일째')
_MIN = re.compile(r'(\d+)\s*분\s*\(\s*(\d{1,2}):(\d{2})\s*(?:→|->|~|–)\s*(\d{1,2}):(\d{2})\s*\)')
_TIME_AFTER = re.compile(r'^\s*(?:\([^)]{0,6}\)\s*)?\d{1,2}:\d{2}')


def _md_date(m, d, start):
    import datetime
    best = None
    for y in (start.year - 1, start.year, start.year + 1):
        try:
            c = datetime.date(y, m, d)
        except ValueError:
            continue
        if best is None or abs((c - start).days) < abs((best - start).days):
            best = c
    return best


def content_problems(plan):
    """[(위치, 무엇)] — 고객 화면 금지어 · 끝이 시작보다 작은 날짜 범위 · 날 수보다 큰 「N일째」 ·
    「N분(a → b)」 산술 · 날 지면(또는 시각이 붙은 줄)에 여행 끝날 뒤 날짜."""
    import datetime
    out = []
    trip = plan.get('trip') if isinstance(plan.get('trip'), dict) else {}
    ok = residue_ok(trip)
    pd = sorted(plan_dates(plan))
    ndays = len(pd)
    end = datetime.date.fromisoformat(pd[-1]) if pd else None
    start = datetime.date.fromisoformat(pd[0]) if pd else None
    # 짧은 브리프로 펼친 판(compose)은 앞 5일만 지면으로 찍고 나머지 날은 노트에 적는다 — 날 수 · 끝날은 여행 전체로 본다
    td = trip.get('days')
    if isinstance(plan.get('compose'), dict) and isinstance(td, int) and not isinstance(td, bool) and ndays and ndays < td <= 30:
        ndays = td
        end = start + datetime.timedelta(days=td - 1)
    for where, text, is_day in _locations(plan):
        for x in ok:
            text = text.replace(x, ' ')
        for w in FORBIDDEN_WORDS:
            if w in text:
                out.append((where, '고객 화면 금지어 「%s」' % w))
        if _OPS.search(text):
            out.append((where, '고객 화면 금지어 「ops」'))
        for m in _INTERNAL.finditer(re.sub(r'https?://\S+', ' ', text)):   # 출처 주소 안의 /home/ 은 경로가 아님
            out.append((where, '고객 화면에 만드는 과정 흔적 「%s」' % m.group(0)[:20]))
        for m in _RANGE.finditer(text):
            if int(m.group(3)) < int(m.group(2)):
                out.append((where, '거꾸로 된 날짜 범위 「%s」' % m.group(0)))
        if ndays:
            for m in _NTH.finditer(text):
                if int(m.group(1)) > ndays:
                    out.append((where, '날 수 넘음 「%s」(여행은 %d일)' % (m.group(0), ndays)))
        for m in _MIN.finditer(text):
            a = int(m.group(2)) * 60 + int(m.group(3))
            b = int(m.group(4)) * 60 + int(m.group(5))
            if (b - a) % 1440 != int(m.group(1)):
                out.append((where, '분 계산 어긋남 「%s」(시각 차는 %d분)' % (m.group(0), (b - a) % 1440)))
        if end and where not in ('season', 'credits'):
            for m in _MD.finditer(text):
                dte = _md_date(int(m.group(1)), int(m.group(2)), start)
                if dte and end < dte <= end + datetime.timedelta(days=45) and (is_day or _TIME_AFTER.match(text[m.end():m.end() + 14])):
                    out.append((where, '여행 끝날 뒤 날짜 「%s」(끝날 %d/%d)' % (m.group(0), end.month, end.day)))
    return out
