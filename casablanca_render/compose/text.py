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


def wrap_lines(s, width, max_lines):
    """어절 경계로 width 자씩 줄을 나눈다(손글씨 메모)."""
    words = re.sub(r'\s+', ' ', s or '').strip().split(' ')
    out, cur = [], ''
    for w in words:
        if not w:
            continue
        if cur and len(cur) + 1 + len(w) > width:
            out.append(cur)
            cur = w
        else:
            cur = (cur + ' ' + w) if cur else w
        if len(out) >= max_lines:
            break
    if cur and len(out) < max_lines:
        out.append(cur)
    out = [x if len(x) <= width + 2 else cut(x, width) for x in out[:max_lines]]
    return out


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
    a, b = won_round(a), won_round(b)
    if a == b:
        return won(a)
    return '%s~%s' % (won(a)[:-1], won(b))


def money_range(sym, a, b):
    if a == b:
        return '%s%s' % (sym, num(a))
    return '%s%s~%s' % (sym, num(a), num(b))


def strip_tags(s):
    return re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', s or '')).strip()


def safe_inline(s, n=200):
    """모델 글 → 이스케이프. <em>·<b> 만 살린다(표지 제목)."""
    s = esc((s or '')[:n])
    return re.sub(r'&lt;(/?)(em|b)&gt;', r'<\1\2>', s)
