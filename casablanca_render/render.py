"""카사블랑카 조판 렌더러 — 기획 JSON + 도시·달 팩 → standalone HTML 한 파일.
역할 나눔: 모델(판단)은 글과 칸만 쓴다. 그림·글꼴·스타일은 팩에서, 틀·안전·줄바꿈·인쇄 규칙은 여기서.
LLM이 쓴 JSON은 칸이 빠지거나 형식이 틀릴 수 있다 → 빠진 칸은 빈칸으로 찍고, 꼭 필요한 칸만 경로를 붙여 오류로 알린다.
사용: python -m casablanca_render.render <plan.json> <packs_dir> <out.html>
"""
import base64, hashlib, json, os, re, sys
from html import escape
from .sanitize import clean, SVG_SLOT, S
from . import mapgen, cards, volume

SCHEMA = 'casablanca.plan/1'
MAX_ART_INSERTS = 300          # 한 판에 끼우는 그림 최대 수(v5 = 67)
MAX_OUTPUT_BYTES = 25_000_000  # 결과 HTML 최대 크기(v5 = 4.3MB)
MAX_MAP_SPECS = 10             # 한 판에 일정에서 바로 그리는 지도(map_spec) 최대 수 — 장당 0.1~수 초 CPU
MAP_PLAN_BUDGET_S = 40.0       # 한 판 자동 지도 계산 시간 합 예산 — 넘으면 남은 map_spec 은 손값 지도(map)로 대신하거나 비움
NAME = re.compile(r'^[a-z0-9_\-]+$')
ID = re.compile(r'^[A-Za-z0-9_\-]+$')

FIXED_CSS = """
/* 렌더러 고정 규칙 — 줄바꿈(어절 단위·제목 균형·고아 줄 방지) */
html{word-break:keep-all;overflow-wrap:break-word}
h1,h2,h3{text-wrap:balance}p,li,td,dd{text-wrap:pretty}
.nw,.money,.dur,.num{white-space:nowrap}
/* 접는 부록(D-VOL 12/5) — 근거표·출처·대조표·탈락 후보·팔레트·끼니 상세. 화면·인쇄 모두 접힌 채(펼치면 보임) */
details.appx{border:1px dashed rgba(59,42,36,.32);border-radius:4px;padding:6px 12px;margin:10px 0;font-size:.93em;background:transparent}
details.appx>summary{cursor:pointer;font-weight:600;opacity:.78;list-style:none}
details.appx>summary::-webkit-details-marker{display:none}
details.appx>summary::before{content:'＋ ';opacity:.7}
details.appx[open]>summary::before{content:'－ '}
details.appx[open]>summary{margin-bottom:6px}
.meal.nofig{grid-template-columns:1fr}
.missing-art{min-height:120px;background:repeating-linear-gradient(45deg,#f3ece0,#f3ece0 8px,#ebe2d3 8px,#ebe2d3 16px)}
"""

# 고쳐 찍은 판(plan.revision)에만 붙는 규칙 — revision 이 없는 판에는 한 글자도 안 들어간다(출력 바이트 불변)
REV_CSS = """
/* 고쳐 찍은 판 — 「이번 판에서 바뀐 것」 띠 · 바뀐 자리 표시 */
.rev{background:var(--night-river,#1E2836);color:var(--tangyuan-white,#F5EFE4);padding:58px 20px 16px;font-size:14.5px;line-height:1.6;border-bottom:1px solid rgba(201,161,90,.4)}
.rev-in{max-width:860px;margin:0 auto;min-width:0}
.rev-h{margin:0 0 10px;font-family:var(--f-kr);font-size:17px;font-weight:700;color:var(--lantern-gold,#C9A15A);text-wrap:balance}
.rev-h small{font-weight:400;font-size:13px;opacity:.85;white-space:nowrap;margin-left:8px}
.rev ul{list-style:none;margin:0;padding:0}
.rev li{margin:0 0 8px;padding:1px 0 1px 12px;border-left:3px solid var(--mullet-roe,#C8682A);text-wrap:pretty}
.rev-t{font-weight:600}
.rev a{color:inherit;text-decoration-color:var(--lantern-gold,#C9A15A);text-underline-offset:3px}
.rev-why,.rev-q{display:block;font-size:13px;opacity:.84;text-wrap:pretty}
.rev-q{font-size:12.5px;opacity:.68}
.rev-more{display:block;font-size:13px;opacity:.84;margin:2px 0 0;text-wrap:pretty}
.rev-more b{display:block;font-weight:600;white-space:nowrap}
.rev-more i{display:block;font-style:normal;padding-left:10px;text-indent:-10px}
.rev-more i::before{content:'- '}
.rev-log{margin:10px 0 0;font-size:12.5px;opacity:.72;text-wrap:pretty}
.rev-log b{font-weight:600;margin-right:6px;white-space:nowrap}
.rev-log span{display:inline-block;max-width:100%}
.rev-prev{margin:8px 0 0;font-size:13px}
.rev-prev a{white-space:nowrap}
.chg-tag{display:inline-block;white-space:nowrap;font-family:var(--f-body);font-size:11.5px;font-weight:700;font-style:normal;letter-spacing:0;line-height:1.35;padding:2px 9px;margin:0 0 0 8px;border-radius:999px;background:var(--mullet-roe,#C8682A);color:#fff;vertical-align:middle}
.sheet>.wrap>.chg-tag{margin:0 0 10px}
.scene.chg,.meal.chg,.alt.chg{outline:2px dashed var(--mullet-roe,#C8682A);outline-offset:6px}
.trackbar .chg-dot{color:var(--mullet-roe,#C8682A);font-size:9px;margin-left:5px;vertical-align:middle}
@media print{
  .rev{background:#fff!important;color:var(--sepia-ink,#3B2A24)!important;padding:0 0 10px;border-bottom:1.5px solid var(--sepia-ink,#3B2A24);break-inside:avoid}
  .rev-h{color:var(--redbrick-fort,#A4472F)}
  .rev-prev{display:none}
  .chg-tag{background:#fff!important;color:var(--sepia-ink,#3B2A24)!important;border:1px solid var(--sepia-ink,#3B2A24)}
  .scene.chg,.meal.chg,.alt.chg{outline:0}
}
"""
REV_MAX_ITEMS = 5      # 띠에 적는 바뀐 것 최대 줄 수
REV_MAX_LOG = 8        # 판 이력 최대 줄 수(가장 최근 것부터 남김)
REV_TEXT, REV_WHY, REV_QUOTE, REV_LOG = 160, 120, 80, 80   # 칸마다 최대 길이(자)
REV_MORE, REV_MORE_N = 240, 12                              # 「그 밖에 N건」으로 접은 조각 — 한 조각 최대 길이 · 최대 조각 수
REV_PARENT = re.compile(r'[a-f0-9]{12}')   # fullmatch 로만 쓴다($ 는 끝 줄바꿈을 받아 준다)
CHG_TAG = '<span class="chg-tag">🔁 반영</span>'
CHG_DOT = '<span class="chg-dot">●</span>'

COVER_JS_BODY = """
(function(){var c=document.getElementById('cover');if(!c||!('IntersectionObserver' in window))return;
document.body.classList.add('on-cover');
new IntersectionObserver(function(e){document.body.classList.toggle('on-cover',e[0].intersectionRatio>0.35)},{threshold:[0,0.35,1]}).observe(c);})();
"""
PRINT_JS_BODY = """
(function(){
  var b=document.getElementById('printbtn'); if(b){ b.addEventListener('click',function(){ window.print(); }); }
  var opened=[];
  window.addEventListener('beforeprint',function(){
    document.querySelectorAll('details:not(.appx)').forEach(function(d){ if(!d.open){ d.open=true; opened.push(d);} });
  });
  window.addEventListener('afterprint',function(){ opened.forEach(function(d){ d.open=false; }); opened=[]; });
})();
"""


def _hash(js):
    return "'sha256-%s'" % base64.b64encode(hashlib.sha256(js.encode()).digest()).decode()


SCRIPT_HASHES = [_hash(COVER_JS_BODY), _hash(PRINT_JS_BODY)]
CSP = ("default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; script-src %s; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'" % ' '.join(SCRIPT_HASHES))


def L(v):
    """목록 칸: 문자열 하나가 오면 [그것], 아니면 빈 목록."""
    if isinstance(v, list):
        return v
    if isinstance(v, str) and v:
        return [v]
    return []


def D(v):
    return v if isinstance(v, dict) else {}


class Pack:
    def __init__(self, packs_dir, pack_id):
        pack_id = S(pack_id)
        if not NAME.match(pack_id):
            raise ValueError('pack 이름 형식이 틀림')
        self.dir = os.path.join(packs_dir, pack_id)
        if not os.path.isfile(os.path.join(self.dir, 'pack.json')):
            raise ValueError('없는 팩: %s' % pack_id)
        self.meta = json.load(open(os.path.join(self.dir, 'pack.json'), encoding='utf-8'))
        self.used = []
        self.inserts = 0
        self.warnings = []      # 찍기는 막지 않지만 알려야 할 것(자동 지도 겹침 · 빠진 글자 …)
        self.maps = []          # map_spec 으로 그린 지도 보고
        self.gen_ids = set()
        self.card_ids = {}      # 조립 카드 SVG 뿌리 id → 넣은 횟수(두 번째부터 id 머리를 바꿔 겹치지 않게)
        self.raw_looks = set()  # 기획이 팩 카드 그대로(look · {{svg:look_…}}) 쓰는 이름 — 같은 카드의 인물만 판과 id 가 겹치지 않게
        self.raw_foods = set()  # 같은 이유 — 팩 음식 그림 그대로(food · {{svg:food_…}}) 쓰는 이름
        self.art_bytes = 0      # 끼운 그림 바이트 합(조립 중에 상한을 넘으면 바로 멈춘다)
        self.chg = set()        # 이번 판에서 바뀐 자리 id(plan.revision.items[].href) — 비어 있으면 표시 없음

    def count_insert(self, content=''):
        """그림 한 장을 끼울 때마다(팩 그림 · 조립 카드 · 자동 지도). 장수·바이트 상한을 넘으면 그 자리에서 멈춘다."""
        self.inserts += 1
        if self.inserts > MAX_ART_INSERTS:
            raise ValueError('그림을 너무 많이 끼움(%d장 초과)' % MAX_ART_INSERTS)
        self.art_bytes += len(content)
        if self.art_bytes > MAX_OUTPUT_BYTES:
            raise ValueError('결과가 너무 큼(그림만 %d바이트 넘음)' % MAX_OUTPUT_BYTES)

    def css(self):
        return open(os.path.join(self.dir, 'base.css'), encoding='utf-8').read()

    def fonts(self):
        p = os.path.join(self.dir, 'fonts.css')
        return open(p, encoding='utf-8').read() if os.path.exists(p) else ''

    def svg(self, name):
        name = S(name)
        if not name:
            return ''
        p = os.path.join(self.dir, 'svg', name + '.svg')
        if not NAME.match(name) or not os.path.isfile(p):
            self.used.append((name[:60], False))
            return '<div class="missing-art"></div>'
        svg = open(p, encoding='utf-8').read()
        self.count_insert(svg)
        self.used.append((name, True))
        return svg


def map_from_spec(pack, b, day_id):
    """daytop.map_spec → 그 자리에서 그린 지도(maps.build). 실패·겹침이면 map(손값 팩 지도)로 대신, 없으면 경고와 함께."""
    did = re.sub(r'[^a-z0-9-]', '', S(day_id).lower())[:30] or 'x'
    mid, n = 'mg-' + did, 2
    while mid in pack.gen_ids:
        mid, n = 'mg-%s-%d' % (did, n), n + 1
    pack.gen_ids.add(mid)
    fb = S(b.get('map')) or None
    over = len(pack.gen_ids) > MAX_MAP_SPECS
    late = sum(mp.get('ms') or 0 for mp in pack.maps) > MAP_PLAN_BUDGET_S * 1000
    if over or late:
        why = 'map_spec 은 %d장까지' % MAX_MAP_SPECS if over else '자동 지도 계산 시간 합이 %g초를 넘음' % MAP_PLAN_BUDGET_S
        pack.warnings.append('지도 %s: 한 판에 %s — 그리지 않음%s' % (mid, why, ' · 팩 지도 %s 로 대신함' % fb if fb else ''))
        pack.maps.append({'day': S(day_id), 'id': mid, 'used': 'fallback' if fb else 'none', 'fallback': fb, 'hard': None, 'glyphs_missing': [], 'ms': 0})
        if fb:
            return pack.svg(fb)
        pack.used.append(('map_spec:' + did, False))
        return '<div class="missing-art"></div>'
    spec = b.get('map_spec')
    if isinstance(spec, dict):
        spec = dict(spec, id=mid)   # 문서 안 SVG id 머리 — 날마다 따로(팩 지도 map-d1 … 과도 겹치지 않게)
    r = mapgen.make_map(spec, pack.dir, mid, fallback=fb)
    pack.warnings += r['warnings']
    pack.maps.append({'day': S(day_id), 'id': mid, 'used': r['used'], 'fallback': r.get('fallback'),
                      'hard': len(r['hard'] or []) if r.get('hard') is not None else None,
                      'glyphs_missing': r['glyphs_missing'], 'ms': r['ms']})
    if r['svg']:
        pack.count_insert(r['svg'])
        pack.used.append(('map_spec:' + did, True))
        return r['svg']
    if r['used'] == 'fallback':
        return pack.svg(fb)
    pack.used.append(('map_spec:' + did, False))
    return '<div class="missing-art"></div>'


GLYPH_WARN = '팩 서체에 없는 글자'    # 이 말이 든 경고는 서체를 최종으로 자른 뒤 final_glyph_check 로 다시 낸다
_MAP_SVG = re.compile(r'<svg\b[^>]*\bid="(mg-[^"]*)"[^>]*>.*?</svg>', re.S)


def _visible_letters(html_text, have, skip=()):
    import unicodedata
    from html import unescape
    t = re.sub(r'<(style|script)\b.*?</\1>', ' ', html_text, flags=re.S)
    t = _MAP_SVG.sub(' ', t)                                                # 자동 지도(따로 알림)
    t = re.sub(r'<(title|desc)\b[^>]*>.*?</\1>', ' ', t, flags=re.S)        # 그림 제목·설명은 화면에 안 그림
    t = unescape(re.sub(r'<[^>]+>', ' ', t))
    out, seen = [], set(skip)
    for i, ch in enumerate(t):
        if ch in seen or ch.isspace() or ord(ch) < 128 or unicodedata.category(ch)[0] not in 'LN' or ord(ch) in have:
            continue
        seen.add(ch)
        out.append((ch, re.sub(r'\s+', ' ', t[max(0, i - 4):i + 5]).strip()))
    return out


def uncovered_glyphs(pack, html_text, skip=()):
    """문서에 보이는 글 가운데 팩 서체 어느 면에도 없는 글자(문자·숫자만) → [(글자, 앞뒤 글)]. 시스템 서체로 그려지는 글자.
    지도 SVG 는 지도마다 따로 알리므로(skip) 빼고, 표지 덧글 · 본문 · 카드 그림 글자를 본다.
    모든 서체 스택이 팩 서체 6벌을 다 거치므로(style.with_pack_fallback) 합집합 대조가 곧 스택 대조다."""
    from .glyphs import font_cmaps
    fp = os.path.join(pack.dir, 'fonts.css')
    if not os.path.isfile(fp):
        return []
    cm = font_cmaps(fp, os.path.getmtime(fp))
    have = set().union(*cm.values()) if cm else set()
    return _visible_letters(html_text, have, skip)


def glyph_warning(miss):
    return ('표지·본문: %s %d자(%s) — 시스템 서체로 그려짐 · 예: %s'
            % (GLYPH_WARN, len(miss), ''.join(c for c, _ in miss[:30]), ' / '.join('「%s」' % x for x in list(dict.fromkeys(x for _, x in miss))[:4])))


def final_glyph_check(html_text):
    """찍고 서체까지 자른 **최종 판**의 @font-face 와 대조(12/5 검수 3번 — 팩 fonts.css 가 아니라 실린 면 기준).
    반환 (warnings, {지도 id: [빠진 글자…]}). 지도는 글 줄의 서체 스택을 따라 본다."""
    from .glyphs import css_cmaps, _detail
    head = html_text.split('</head>', 1)[0]
    cm = css_cmaps(head)
    if not cm:
        return [], {}
    have = set().union(*cm.values())
    warns, per_map = [], {}
    for m in _MAP_SVG.finditer(html_text):
        miss = sorted({c for v in _detail(m.group(0), cm).values() for c in v})
        per_map[m.group(1)] = miss
        if miss:
            warns.append('지도 %s: %s %d자(%s) — 시스템 서체로 그려짐' % (m.group(1), GLYPH_WARN, len(miss), ''.join(miss[:20])))
    skip = {c for v in per_map.values() for c in v}
    miss = _visible_letters(html_text, have, skip)
    if miss:
        warns.append(glyph_warning(miss))
    return warns, per_map


def frag(pack, html):
    """허용 태그만 남기고 {{svg:이름}} 자리에 팩 그림을 끼운다(정화 뒤에 끼우므로 그림은 정화 대상 아님)."""
    return SVG_SLOT.sub(lambda m: pack.svg(m.group(1)), clean(html))


def esc(v, quote=False):
    return escape(S(v), quote=quote)


def safe_id(v, path):
    v = S(v)
    if not ID.match(v):
        raise ValueError('%s: id 가 비었거나 형식이 틀림(영문·숫자·-·_)' % path)
    return v


APPX_MAX = 40   # 부록 제목(summary) 최대 길이(자)


def appx(pack, title, inner_html, raw=False):
    """접는 부록 한 칸 — <details class="appx"><summary>제목</summary>내용</details>. 분량 계측에서 「부록」으로 센다."""
    t = re.sub(r'\s+', ' ', S(title)).strip()[:APPX_MAX] or '더 보기'
    body = inner_html if raw else frag(pack, inner_html)
    if not body.strip():
        return ''
    return '<details class="appx"><summary>%s</summary>%s</details>' % (esc(t), body)


FOLD_DEFAULT = {'meal': '끼니 카드', 'scene': '코디 카드', 'alts': '차선책', 'timeline': '타임라인', 'daytop': '지도',
                'cost': '비용', 'html': '더 보기'}


def variants(b):
    return ' '.join(v for v in L(b.get('variant')) if v in ('r', 'lite', 'star2'))


def _chg(pack, v):
    """바뀐 자리인가 → (클래스 덧말, 「🔁 반영」 표시). revision 이 없으면 늘 ('', '')."""
    return (' chg', CHG_TAG) if pack.chg and S(v) in pack.chg else ('', '')


def render_day(pack, d, path):
    o = []
    st = S(d.get('style'))
    st_attr = ' style="%s"' % esc(st, True) if re.match(r'^--track-accent:\s*(#[0-9A-Fa-f]{3,8}|var\(--[a-z\-]+\))$', st) else ''
    dc, dt = _chg(pack, d.get('id'))
    o.append('<section class="track%s" id="%s"%s>\n <div class="wrap">' % (dc, safe_id(d.get('id'), path + '.id'), st_attr))
    o.append('  <div class="track-head">\n   <div class="tno">%s<small>%s</small></div>\n   <div>' % (esc(d.get('no')), esc(d.get('side'))))
    o.append('    <div class="date">%s%s</div>\n    <h2>%s</h2>\n    <div class="mood">%s</div>\n    <div class="small">%s</div>\n   </div>'
             % (frag(pack, d.get('date_line')), dt, frag(pack, d.get('title')), frag(pack, d.get('mood')), frag(pack, d.get('transition_html'))))
    o.append('   <div class="sun">%s</div>\n  </div>' % frag(pack, d.get('sun_html')))
    for i, b in enumerate(L(d.get('body'))):
        b = D(b); k = b.get('kind'); bp = '%s.body[%d]' % (path, i)
        cc, ct = _chg(pack, b.get('id')) if k in ('scene', 'meal', 'alts') else ('', '')
        if k == 'daytop':
            o.append('  <div class="day-top%s">\n   <figure class="mapfig">%s<figcaption>%s</figcaption></figure>\n   <div class="side-notes">%s</div>\n  </div>'
                     % (' flip' if b.get('flip') else '', map_from_spec(pack, b, d.get('id')) if b.get('map_spec') is not None else pack.svg(b.get('map')),
                        frag(pack, b.get('map_caption')), frag(pack, b.get('side_html'))))
        elif k == 'timeline':
            rows = []
            for r in L(b.get('rows')):
                r = D(r)
                if r.get('kind') == 'band':
                    rows.append('<tr class="band"><td colspan="3">%s</td></tr>' % frag(pack, r.get('html'))); continue
                kind = r.get('kind') if r.get('kind') in ('stay', 'mv', 'opt') else 'stay'
                tn = '<small>%s</small>' % frag(pack, r.get('time_note')) if r.get('time_note') else ''
                wc = ' class="a"' if r.get('what_cls') == 'a' else ''
                rows.append('<tr class="%s"><td class="t">%s%s</td><td%s>%s</td><td class="m">%s</td></tr>'
                            % (kind, frag(pack, r.get('time')), tn, wc, frag(pack, r.get('what_html')), frag(pack, r.get('cost_html'))))
            head = ''.join('<th>%s</th>' % frag(pack, h) for h in (L(b.get('head')) or ['시각', '장면 · 할 일', '이동 · 비용']))
            o.append('  <div class="tblwrap"><table class="tl">\n   <thead><tr>%s</tr></thead>\n   <tbody>\n    %s\n   </tbody>\n  </table></div>'
                     % (head, '\n    '.join(rows)))
        elif k == 'scene':
            var = variants(b)
            cols = ''.join('\n    <div>%s</div>' % frag(pack, c) for c in L(b.get('cols')))
            o.append('  <article class="scene%s" id="%s">\n   <div class="scene-id"><span class="big">%s</span> %s%s</div>\n   <figure class="card-fig">%s</figure>\n   <div class="card-notes">%s\n   </div>\n  </article>'
                     % ((' ' + var if var else '') + cc, safe_id(b.get('id'), bp + '.id'), esc(b.get('code')), frag(pack, b.get('line_html')), ct,
                        cards.look_card(pack, b, pack.raw_looks) if b.get('look_card') is not None else pack.svg(b.get('look')), cols))
        elif k == 'meal':
            var = variants(b)
            fs = [D(f) for f in L(b.get('fields'))]
            dl = ''.join('\n     <dt>%s</dt><dd>%s</dd>' % (frag(pack, f.get('k')), frag(pack, f.get('v'))) for f in fs if not f.get('fold'))
            folded = [f for f in fs if f.get('fold')]
            more = ''
            if folded:   # 결정을 바꾸지 않는 칸(백업 · 탈락 후보 · 관계 이유 …) → 「끼니 상세」 부록
                inner = '<dl class="md">%s</dl>' % ''.join('<dt>%s</dt><dd>%s</dd>' % (frag(pack, f.get('k')), frag(pack, f.get('v'))) for f in folded)
                keys = ' · '.join(re.sub(r'<[^>]+>', '', S(f.get('k'))).strip() for f in folded[:3])
                more = '\n    ' + appx(pack, '끼니 상세 — ' + keys + (' …' if len(folded) > 3 else ''), inner, raw=True)
            art = cards.food_card(pack, b, pack.raw_foods) if b.get('food_card') is not None else pack.svg(b.get('food'))
            if not art:   # 그림 없는 글 카드(그림 장수 상한 · 12/5) — 빈 그림 칸을 만들지 않는다
                var = (var + ' nofig').strip()
            o.append('  <article class="meal%s" id="%s">%s\n   <div>\n    <div class="meal-head"><span class="mid">%s</span><h3>%s</h3>%s%s</div>\n    <div class="relay">%s</div>\n    <dl class="md">%s\n    </dl>%s%s\n   </div>\n  </article>'
                     % ((' ' + var if var else '') + cc, safe_id(b.get('id'), bp + '.id'),
                        '\n   <figure class="meal-fig">%s</figure>' % art if art else '', esc(b.get('code')), frag(pack, b.get('title')),
                        frag(pack, b.get('tags_html')), ct, frag(pack, b.get('relay')), dl, more, frag(pack, b.get('after_html'))))
        elif k == 'alts':
            rows = ''.join('\n    <tr><th>%s</th><td>%s</td></tr>' % (frag(pack, D(r).get('k')), frag(pack, D(r).get('v'))) for r in L(b.get('rows')))
            o.append('  <div class="alt%s" id="%s">\n   <h3>%s%s</h3>\n   <table><tbody>%s\n   </tbody></table>\n  </div>' % (cc, safe_id(b.get('id'), bp + '.id'), frag(pack, b.get('title')), ct, rows))
        elif k == 'cost':
            o.append('  <div class="cost">%s</div>' % frag(pack, b.get('html')))
        elif k == 'html':
            o.append(frag(pack, b.get('html')))
        elif k == 'appendix':
            o.append('  ' + appx(pack, b.get('title'), b.get('html')))
        else:
            raise ValueError('%s.kind: 모르는 블록 %r (daytop·timeline·scene·meal·alts·cost·html·appendix)' % (bp, S(k)[:30]))
        if b.get('fold') and k in FOLD_DEFAULT and o:   # 블록 통째로 접기 — fold 가 글이면 그것이 제목
            o[-1] = '  ' + appx(pack, b['fold'] if isinstance(b['fold'], str) else FOLD_DEFAULT[k], o[-1], raw=True)
    o.append(' </div>\n</section>')
    return '\n'.join(o)


# ---------------------------------------------------------------- 표지 글자(D-COVER)
# 표지 그림(cover_*_plain)에는 날짜·제목·판 글자가 없다. 기획 JSON cover 칸을 HTML 글자로 덧씌운다(여행마다 다름).
# 그림 안 자리표 ⟦rec_time⟧ ⟦rec_arc⟧ ⟦seal⟧ 는 레코드 라벨·도장 둘레처럼 곡선 위 글자 — 이스케이프해 그 자리에 넣는다.
COVER_TEXT = ('headline_html', 'title', 'dates', 'place_line', 'sun_line', 'scene_line', 'edition', 'badge')
COVER_SLOTS = {'rec_time': ('record_time', ''), 'rec_arc': ('record_arc', 'PRIVATE PRESSING · 33⅓ R.P.M. · '),
               'seal': ('seal', 'PRIVATE PRESSING · 33⅓ ·'),
               # 오비 띠 기온 — 기본값 = 달 팩 사실(중앙기상서 월평년). 본문 Obi Notes 와 기준이 다르면 기획이 같은 값으로 채운다
               'clim': ('climate', '낮 21° · 밤 16°'), 'clim_label': ('climate_label', '12월 평년 기온'),
               'clim_src': ('climate_src', '중앙기상서 1991–2020'),
               'clim_mob': ('climate_mob', '12월 타이베이 · 낮 21° · 밤 16°'),
               'clim_note': ('climate_note', '서울 늦가을 옷차림이면 됩니다 · 평년값')}
MAX_COVER_FIELD = 200


def _cv(c, k):
    v = S(c.get(k)).strip()
    if len(v) > MAX_COVER_FIELD:
        raise ValueError('cover.%s: 너무 김(%d자 > %d)' % (k, len(v), MAX_COVER_FIELD))
    return v


def cover_svg(pack, c, key):
    svg = pack.svg(c.get(key))
    for slot, (field, default) in COVER_SLOTS.items():
        mark = '⟦%s⟧' % slot
        if mark in svg:
            svg = svg.replace(mark, esc(_cv(c, field) or default))
    hs = _hue_style(c)
    return '<div class="cv-art"%s>%s</div>' % (hs, svg) if hs else svg


def _city_mark(c):
    """기본판 표지의 도시 표식(현지 글자 이름 · 좌표 · 들르는 곳 별자리). 없으면 빈 문자열."""
    cm = D(c.get('city_mark'))
    big = S(cm.get('big')).strip()[:18]
    if not big:
        return ''
    han = cm.get('script') == 'han'
    n = max(1, len(big))
    fs = min(170, 600 // n) if han else min(118, int(640 / (n * 0.74)))

    def pt(v):
        v = L(v)
        if len(v) != 2 or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in v):
            return None
        return max(0, min(1000, int(v[0]))), max(0, min(460, int(v[1])))
    g = []
    for row in L(cm.get('days'))[:14]:
        ps = [p for p in (pt(v) for v in L(row)[:16]) if p]
        if len(ps) >= 2:
            g.append('<polyline points="%s"/>' % ' '.join('%d,%d' % p for p in ps))
        g += ['<circle cx="%d" cy="%d" r="5"/>' % p for p in ps]
    st = pt(cm.get('star'))
    if st:
        x, y = st
        g.append('<path class="cc-star" d="M%d %dL%d %dL%d %dL%d %dL%d %dL%d %dL%d %dL%d %dZ"/>'
                 % (x, y - 22, x + 5, y - 5, x + 22, y, x + 5, y + 5, x, y + 22, x - 5, y + 5, x - 22, y, x - 5, y - 5))
    svg = '<svg class="cc-map" viewBox="0 0 1000 460" aria-hidden="true">%s</svg>' % ''.join(g) if g else ''
    return ('<div class="cv-city%s" style="--cfs:%d">%s<p class="cc-big">%s</p><p class="cc-sub">%s</p></div>'
            % (' cc-han' if han else '', fs, svg, esc(big), esc(S(cm.get('sub')).strip()[:40])))


def _hue_style(c):
    h = D(c.get('city_mark')).get('hue')
    return ' style="filter:hue-rotate(%ddeg)"' % h if isinstance(h, int) and not isinstance(h, bool) and h and -40 <= h <= 40 else ''


_DOT_GAP = re.compile(r' (·)(?= )')


def _keep_dot(h):
    """「 · 」 앞 공백을 붙는 공백으로 — 가운뎃점이 줄 맨 앞에 오지 않게(261211 Casa Pen 휴대폰 표지). 태그 안은 건드리지 않음."""
    return re.sub(r'(<[^>]*>)|' + _DOT_GAP.pattern, lambda m: m.group(1) or '&nbsp;' + m.group(2), h)


def cover_overlay(pack, c, lay, dot=False):
    """표지 위 HTML 글자 한 벌(desk · mob). cover 에 글 칸이 하나도 없으면 빈 문자열(옛 기획 그대로).
    dot=True(테마 제목 글꼴이 있는 판)면 큰 제목 · 부제의 「 · 」 앞을 붙는 공백으로."""
    if not any(c.get(k) for k in COVER_TEXT):
        return ''
    o = ['<div class="cv-txt cv-%s">' % lay]
    o.append(_city_mark(c))
    if _cv(c, 'edition'):
        o.append('<p class="cv-ed">%s</p>' % esc(_cv(c, 'edition')))
    bd = D(c.get('badge'))
    if bd.get('head') or bd.get('lines'):
        lines = [esc(S(x).strip()[:40]) for x in L(bd.get('lines'))[:3]]
        o.append('<div class="cv-badge"><b>%s</b>%s<small>%s</small></div>'
                 % (esc(_cv(bd, 'head')), ''.join('<span class="cv-bl">%s</span>' % x for x in lines), esc(_cv(bd, 'foot'))))
    head = SVG_SLOT.sub('', clean(c.get('headline_html'))) if c.get('headline_html') else ''  # 그림 자리표는 받지 않음
    if len(re.sub(r'<[^>]+>', '', head)) > MAX_COVER_FIELD:
        raise ValueError('cover.headline_html: 너무 김')
    if dot and head:
        head = _keep_dot(head)
    meta = []
    if _cv(c, 'title'):
        meta.append('<p class="cv-title">%s</p>' % (_keep_dot(esc(_cv(c, 'title'))) if dot else esc(_cv(c, 'title'))))
    if _cv(c, 'concept'):   # 여행별 테마 콘셉트 한 줄(261211) — 칸이 없으면 아무것도 안 넣음
        meta.append('<p class="cv-concept">%s</p>' % _keep_dot(esc(_cv(c, 'concept')[:80])))
    if _cv(c, 'dates') or _cv(c, 'place_line'):
        meta.append('<p class="cv-dates"><span class="cv-d">%s</span>%s</p>'
                    % (esc(_cv(c, 'dates')), '<span class="cv-pl">%s</span>' % esc(_cv(c, 'place_line')) if _cv(c, 'place_line') else ''))
    foot = []
    if _cv(c, 'sun_line'):
        foot.append('<p class="cv-sun">%s</p>' % esc(_cv(c, 'sun_line')))
    if _cv(c, 'scene_line'):
        foot.append('<p class="cv-scene">%s</p>' % esc(_cv(c, 'scene_line')))
    if lay == 'desk':   # 데스크톱: 왼쪽 아래 큰 제목 · 오른쪽 아래 부제·날짜·해·장면 한 덩어리
        if head:
            o.append('<p class="cv-head">%s</p>' % head)
        if meta or foot:
            o.append('<div class="cv-meta">%s</div>' % ''.join(meta + foot))
    else:               # 휴대폰: 레코드 위 왼쪽에 제목 덩어리 · 맨 아래 해·장면
        if head or meta:
            o.append('<div class="cv-top">%s%s</div>' % ('<p class="cv-head">%s</p>' % head if head else '', ''.join(meta)))
        if foot:
            o.append('<div class="cv-foot">%s</div>' % ''.join(foot))
    o.append('</div>')
    return ''.join(o)


# ---------------------------------------------------------------- 고쳐 찍은 판 표시(plan.revision)
# revision = {parent:'12자리 hex'|None, n:int, items:[{id, text, href, quote, why?}], log:[str]} — sections 밖(잔재·분량 점검 대상 아님).
# 손님 말(quote)은 여기에만 실린다. 모든 글은 esc() 로만 찍는다(조각 정화기·그림 자리표를 거치지 않음).
def _rv_txt(v, cap, strip_tags=False):
    s = S(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else ''
    if strip_tags:
        s = re.sub(r'<[^>]*>', ' ', s)
    s = s.replace('{{', ' ').replace('}}', ' ')
    s = re.sub('[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]', '', s)      # 폭 없는 문자 · 방향 제어 문자(글자 순서를 뒤집음)
    s = re.sub(r'\s+', ' ', ''.join(ch if ch >= ' ' and ch != '\x7f' else ' ' for ch in s)).strip()
    return s if len(s) <= cap else s[:cap - 1].rstrip() + '…'


def revision_items(rv):
    """revision.items → [{id, text, why, quote, href}] 최대 5줄(글이 빈 줄은 버림). href 는 '#' 뗀 id — 형식이 틀리면 ''."""
    out = []
    for it in L(D(rv).get('items')):
        it = D(it)
        text = _rv_txt(it.get('text'), REV_TEXT)
        if not text:
            continue
        h = S(it.get('href')).strip() if isinstance(it.get('href'), str) else ''
        h = h[1:] if h.startswith('#') else h
        more = [x for x in (_rv_txt(v, REV_MORE) for v in L(it.get('more'))) if x][:REV_MORE_N]
        out.append({'id': _rv_txt(it.get('id'), 20), 'text': text, 'why': _rv_txt(it.get('why'), REV_WHY),
                    'quote': _rv_txt(it.get('quote'), REV_QUOTE, strip_tags=True), 'href': h if ID.fullmatch(h) else '',
                    **({'more': more} if more else {})})
        if len(out) >= REV_MAX_ITEMS:
            break
    return out


def revision_parent(rv):
    p = D(rv).get('parent')
    return p if isinstance(p, str) and REV_PARENT.fullmatch(p) else None


def revision_band(rv, ids=()):
    """nav 뒤 · 표지 앞 띠. ids = 문서 안에 실제로 있는 id — 거기 있는 href 만 링크로 건다(없으면 글만)."""
    rv = D(rv)
    n = rv.get('n')
    nth = '<small>· %d번째 판</small>' % n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 9999 else ''
    o = ['<aside class="rev" aria-label="이번 판에서 바뀐 것">\n <div class="rev-in">',
         '  <p class="rev-h">🔁 이번 판에서 바뀐 것%s</p>' % nth]
    rows = []
    for it in revision_items(rv):
        t = esc(it['text'])
        t = '<a class="rev-t" href="#%s">%s</a>' % (it['href'], t) if it['href'] and it['href'] in ids else '<span class="rev-t">%s</span>' % t
        why = '<span class="rev-why">%s</span>' % esc(it['why']) if it['why'] else ''
        q = '<span class="rev-q">손님 말 「%s」</span>' % esc(it['quote']) if it['quote'] else ''
        # 「그 밖에 N건」으로 접은 것도 띠에서 찾을 수 있게 — 접은 조각을 그대로 펼쳐 적는다
        # 조각마다 한 줄(「 / 」로 잇지 않음 — 조각 안의 「 / 」와 겹침) · 바뀌지 않은 「X 18:00 그대로」는 「그대로인 것」으로 따로
        same_ = [x for x in it.get('more') or [] if re.search(r'\d\d:\d\d 그대로$', str(x).strip())]   # react.split_more 와 같은 셈
        ch_ = [x for x in it.get('more') or [] if x not in same_]
        mo = ''.join('<span class="rev-more"><b>%s</b>%s</span>' % (h, ''.join('<i>%s</i>' % esc(x) for x in xs))
                     for h, xs in (('함께 바뀐 것', ch_), ('그대로인 것', same_)) if xs)
        rows.append('   <li>%s%s%s%s</li>' % (t, mo, why, q))
    if rows:
        o.append('  <ul>\n%s\n  </ul>' % '\n'.join(rows))
    log = [x for x in (_rv_txt(v, REV_LOG) for v in L(rv.get('log'))) if x][-REV_MAX_LOG:]
    if log:
        # 항목 안은 「N번째 판: 내용」, 항목 사이는 화살표 — 한 판이 어디까지인지 읽히게(항목은 줄바꿈에서 한 덩어리)
        o.append('  <p class="rev-log"><b>판 이력</b>%s</p>'
                 % ' → '.join('<span>%s</span>' % esc(re.sub(r'^(\d{1,4}번째 판) · ', r'\1: ', x)) for x in log))
    par = revision_parent(rv)
    if par:
        o.append('  <p class="rev-prev"><a href="%s.html">← 이전 판</a></p>' % par)
    o.append(' </div>\n</aside>')
    return '\n'.join(o)


def _rev_targets(plan, items):
    """(바뀐 자리 id 집합, 그 자리가 든 날·지면 id 집합 — 목차 ● 용)."""
    chg = {it['href'] for it in items if it['href']}
    tops = set()
    for s in L(plan.get('sections')):
        s = D(s); sid = S(s.get('id'))
        if sid in chg or any(S(D(b).get('id')) in chg for b in L(s.get('body')) if D(b).get('id')):
            tops.add(sid)
    return chg, tops


# ---------------------------------------------------------------- 여행별 테마(plan.theme · 261211)
# {vars: {night-river|river-silt|tamsui-dusk|guanyin-violet: '#RRGGBB'}, font: 판에 실린 제목 글꼴} — 칸이 없으면 빈 문자열(판 불변).
# 렌더도 직접 다시 거른다(render_plan 으로 기획을 바로 줄 수 있음): 정한 변수 이름 · 6자리 색 · 판 fonts.css 에 실린 제목 글꼴만.
THEME_VARS = ('night-river', 'river-silt', 'tamsui-dusk', 'guanyin-violet')
THEME_CONCEPT_CSS = ('.cv-concept{font-family:var(--f-kr);opacity:.85;text-wrap:balance}'
                     '.cv-desk .cv-concept{font-size:calc(var(--u) * 16);line-height:1.3;margin-bottom:calc(var(--u) * 10)}'
                     '.cv-mob .cv-concept{font-size:calc(var(--u) * 19);line-height:1.35;margin-bottom:calc(var(--u) * 10)}')


def theme_css(pack, plan):
    from .compose import theme as _th
    t = D(plan.get('theme'))
    out = []
    v = D(t.get('vars'))
    decl = ['--%s:%s' % (k, S(v.get(k))) for k in THEME_VARS if re.match(r'^#[0-9A-Fa-f]{6}$', S(v.get(k)))]
    if decl:
        out.append(':root{%s}' % ';'.join(decl))
    f = S(t.get('font'))
    if f and f in _th.title_fonts(pack.dir):
        out.append(".cv-head{font-family:'%s',var(--f-kr);font-weight:%d}" % (f, _th.title_weight(pack.dir, f)))
    if S(D(plan.get('cover')).get('concept')).strip():
        out.append(THEME_CONCEPT_CSS)
    return '\n'.join(out)


def render(plan, packs_dir):
    if not isinstance(plan, dict):
        raise ValueError('plan 은 JSON 객체여야 함')
    if plan.get('schema') != SCHEMA:
        raise ValueError('schema 는 %s 이어야 함' % SCHEMA)
    pack = Pack(packs_dir, plan.get('pack'))
    rv = plan.get('revision') if isinstance(plan.get('revision'), dict) else None
    js = json.dumps(plan if rv is None else {k: v for k, v in plan.items() if k != 'revision'}, ensure_ascii=False)   # 띠 글은 그림 이름 찾기에서 뺀다
    rv_tops = set()
    if rv is not None:
        pack.chg, rv_tops = _rev_targets(plan, revision_items(rv))
    pack.raw_looks = set(re.findall(r'(?:"look":\s*"|\{\{svg:)(look_[a-z0-9_]+)', js))
    pack.raw_foods = set(re.findall(r'(?:"food":\s*"|\{\{svg:)(food_[a-z0-9_]+)', js))
    m = D(plan.get('meta'))
    o = ['<!DOCTYPE html>\n<html lang="%s">\n<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">'
         % ('ko' if S(m.get('lang')) not in ('ko', 'en', 'ja', 'zh') else S(m.get('lang')))]
    o.append('<meta http-equiv="Content-Security-Policy" content="%s">' % esc(CSP.replace("frame-ancestors 'none'; ", ''), True))
    o.append('<title>%s</title>\n<meta name="description" content="%s">' % (esc(m.get('title')), esc(m.get('description'), True)))
    if isinstance(plan.get('art_brief'), dict):
        js = json.dumps(plan['art_brief'], ensure_ascii=False, indent=2)
        js = js.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
        o.append('<script type="application/json" id="art-brief">\n%s\n</script>' % js)
    tcss = theme_css(pack, plan)
    o.append('<style>\n%s\n%s\n%s\n</style>\n</head>\n<body>' % (pack.fonts(), pack.css(), (FIXED_CSS if rv is None else FIXED_CSS + REV_CSS)
                                                                  + ('\n' + tcss if tcss else '')))
    nav = ['<nav class="trackbar" aria-label="날짜로 바로 가기">', '  <span class="lbl">%s</span>' % esc(plan.get('nav_label'))]
    for n in L(plan.get('nav')):
        n = D(n); h = S(n.get('href'))
        nav.append('  <a href="%s">%s%s</a>' % (h if re.match(r'^#[A-Za-z0-9_\-]+$', h) else '#', frag(pack, n.get('html')),
                                                  CHG_DOT if rv_tops and h[1:] in rv_tops else ''))
    nav.append('  <button class="printbtn" id="printbtn" type="button">🖨 인쇄용 PDF로 저장</button>\n</nav>')
    o.append('\n'.join(nav))
    band_at = len(o)   # 띠 자리 — nav 뒤 · 표지 앞(문서 안 id 를 다 안 뒤에 끼운다)
    c = D(plan.get('cover'))
    dot = bool(S(D(plan.get('theme')).get('font')))
    o.append('\n<header class="cover" id="cover">\n  <h1 class="sr">%s</h1>\n  <div class="c-desk">%s%s</div>\n  <div class="c-mob">%s%s</div>\n</header>\n<script>%s</script>'
             % (esc(c.get('sr_title') or m.get('title')), cover_svg(pack, c, 'svg_desk'), cover_overlay(pack, c, 'desk', dot),
                cover_svg(pack, c, 'svg_mob'), cover_overlay(pack, c, 'mob', dot), COVER_JS_BODY))
    for i, s in enumerate(L(plan.get('sections'))):
        s = D(s); t = s.get('type'); path = 'sections[%d]' % i
        if t == 'day':
            o.append(render_day(pack, s, path))
        elif t == 'sheet':
            cls = ' '.join(['sheet'] + [x for x in L(s.get('cls')) if isinstance(x, str) and re.match(r'^[a-z\-]+$', x)])
            st = S(s.get('style'))
            st_attr = ' style="%s"' % esc(st, True) if re.match(r'^padding-top:\s*\d+px$', st) else ''
            ap = ''.join('\n' + appx(pack, D(a).get('title'), D(a).get('html')) for a in L(s.get('appendix')))   # 접는 부록
            sc, stg = _chg(pack, s.get('id'))
            o.append('<section class="%s" id="%s"%s>\n <div class="wrap">\n%s%s%s\n </div>\n</section>' % (cls + sc, safe_id(s.get('id'), path + '.id'), st_attr, stg, frag(pack, s.get('html')), ap))
        elif t == 'html':
            o.append(frag(pack, s.get('html')))
        else:
            raise ValueError('%s.type: 모르는 지면 %r (day·sheet·html)' % (path, S(t)[:30]))
    if rv is not None:
        body = re.sub(r'<svg\b.*?</svg>', '', '\n'.join(o[band_at:]), flags=re.S)
        o.insert(band_at, revision_band(rv, set(re.findall(r'\sid="([^"]+)"', body))))
    o.append('<script>%s</script>\n</body>\n</html>\n' % PRINT_JS_BODY)
    html = '\n'.join(o)
    size = len(html.encode())
    if size > MAX_OUTPUT_BYTES:
        raise ValueError('결과가 너무 큼(%d바이트)' % size)
    miss = uncovered_glyphs(pack, html, skip={c for mp in pack.maps for c in (mp.get('glyphs_missing') or [])})
    if miss:
        pack.warnings.append(glyph_warning(miss))
    report = {'missing_art': sorted({n for n, ok in pack.used if not ok}), 'art_used': len({n for n, ok in pack.used if ok}), 'bytes': size,
              'warnings': pack.warnings, 'maps': pack.maps}
    vol = volume.measure(html)   # 분량(보이는 본문 · 접힌 부록 · 그림 장수 · 지면별)
    report.update(visible_chars=vol['visible_chars'], appendix_chars=vol['appendix_chars'], figures=vol['figures'],
                  volume_sections=vol['sections'])
    return html, report


if __name__ == '__main__':
    plan = json.load(open(sys.argv[1], encoding='utf-8'))
    html, rep = render(plan, sys.argv[2])
    open(sys.argv[3], 'w', encoding='utf-8').write(html)
    print(json.dumps(rep, ensure_ascii=False))
