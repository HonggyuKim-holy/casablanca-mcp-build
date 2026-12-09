"""기획 JSON 안 HTML 조각 정화기 — 허용 태그·클래스·속성만 남긴다.
모델이 쓴 조각이 페이지 틀·스크립트·외부 자원을 건드리지 못하게 하는 경계.
검토(12/4)에서 고친 것: CDATA·선언·처리 지시 노드 제거 · 속성값 안 그림 자리표 제거 · 문자열 아닌 값 강제 변환."""
import re
from bs4 import BeautifulSoup, Comment, CData, Declaration, Doctype, ProcessingInstruction

ALLOWED_TAGS = {
    'b', 'i', 'em', 'strong', 'a', 'span', 'br', 'small', 'ul', 'ol', 'li', 'p',
    'h2', 'h3', 'h4', 'div', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'dl', 'dt', 'dd',
    'details', 'summary', 'pre', 'figure', 'figcaption', 'blockquote', 'sup', 'sub', 'hr', 'nav',
}
DROP_WITH_CONTENT = {'script', 'style', 'iframe', 'object', 'embed', 'img', 'svg', 'math', 'link', 'meta', 'form',
                     'input', 'textarea', 'select', 'button', 'template', 'noscript', 'base', 'frame', 'frameset', 'video', 'audio'}
# v5에서 쓰인 클래스 + 렌더러가 아는 클래스만
ALLOWED_CLASSES = set('''
a alt alt-map as asof back back-grid band big bless box card-fig card-notes chk concl cost credits curve
date day-top dot dur flip flow glance go grid-t guide-grid han hidden-track hist inbox info kai kick ladder
lead legend lite lv m mapfig md meal meal-fig meal-head mid money mood moodline muted must mv nm num nw obi
ok opt p-book p-conf p-need p-walk pick pill r say scene scene-id shoe side-h side-notes singles-grid sheet
sheet-title skip small sem src src-list star star2 stay sun sw swatches sz t tag tblwrap thumb thumb-cap tl
tm tn tno track track-head tracks tt tv unused use warn caution why wl-empty wrap ask printbtn trackbar lbl
caution seasons sz-grid szs muted2 kv note badge k sz-list star2 hl money-grid mail mini src-t
appx nofig chg chg-tag
'''.split())
ALLOWED_ATTRS = {'class', 'href', 'id', 'colspan', 'rowspan', 'style', 'aria-label', 'open', 'title', 'lang'}
STYLE_OK = re.compile(r'^\s*(--c:\s*#[0-9A-Fa-f]{3,8}|--track-accent:\s*(#[0-9A-Fa-f]{3,8}|var\(--[a-z\-]+\))|background:\s*#[0-9A-Fa-f]{3,8}|margin-top:\s*\d+px|padding-top:\s*\d+px)\s*;?\s*$')
HREF_OK = re.compile(r'^(#[A-Za-z0-9_\-]+|https?://[^\s"<>\'`]+)$')
SVG_SLOT = re.compile(r'\{\{svg:([a-z0-9_\-]+)\}\}')
BAD_NODES = (Comment, CData, Declaration, Doctype, ProcessingInstruction)
MAX_FRAGMENT = 200_000  # 조각 하나 최대 글자 수


def S(v) -> str:
    """None·숫자·목록 등 무엇이 와도 문자열로."""
    if v is None:
        return ''
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple)):
        return ''.join(S(x) for x in v)
    return str(v)


def clean(html) -> str:
    html = S(html)
    if not html:
        return ''
    if len(html) > MAX_FRAGMENT:
        raise ValueError('글 조각이 너무 김(%d자 > %d)' % (len(html), MAX_FRAGMENT))
    soup = BeautifulSoup(html, 'html.parser')
    for n in soup.find_all(string=lambda s: isinstance(s, BAD_NODES)):
        n.extract()
    for el in list(soup.find_all(True)):
        if el.name not in ALLOWED_TAGS:
            if el.name in DROP_WITH_CONTENT:
                el.decompose()
            else:
                el.unwrap()
            continue
        for k in list(el.attrs):
            v = el.attrs[k]
            if k not in ALLOWED_ATTRS or k.startswith('on'):
                del el.attrs[k]; continue
            if k == 'class':
                cls = [c for c in (v if isinstance(v, list) else str(v).split()) if c in ALLOWED_CLASSES]
                if cls: el.attrs[k] = cls
                else: del el.attrs[k]
                continue
            v = str(v).replace('{{', '').replace('}}', '')  # 속성값 안 그림 자리표 금지
            if k == 'style':
                ok = [p.strip() for p in v.split(';') if p.strip() and STYLE_OK.match(p)]
                if ok: el.attrs[k] = ';'.join(ok)
                else: del el.attrs[k]
            elif k == 'href':
                if HREF_OK.match(v): el.attrs[k] = v
                else: del el.attrs[k]
            elif k == 'id':
                if re.match(r'^[A-Za-z0-9_\-]+$', v): el.attrs[k] = v
                else: del el.attrs[k]
            elif k in ('colspan', 'rowspan'):
                if re.match(r'^\d{1,2}$', v): el.attrs[k] = v
                else: del el.attrs[k]
            else:
                el.attrs[k] = v
    return str(soup)


def text(s) -> str:
    """평문 칸: 태그 없이 이스케이프."""
    from html import escape
    return escape(S(s), quote=False)
