# -*- coding: utf-8 -*-
"""화풍 한 곳 — 팔레트 · 서체 스택 · SVG 필터(수채 번짐 · 세피아 펜 · 종이 결).

쇼케이스 원본과 같은 값이다(시험: tests/test_maps.py::test_style_matches_showcase).
  - 팔레트: gen_maps.py(지도)와 looks_a/lib.py(코디 카드)는 색값이 같다. → PALETTE 하나.
  - 필터: 지도와 코디 카드는 일부러 다르다(지도 = 넓은 번짐 · 종이 결 seed, 카드 = 좁은 번짐 · 입자 알파).
    → map_defs(P, ts) / look_defs(p, sky) 둘로 둔다. 이름이 같아도(wc-edge 등) 값이 다르니 섞지 말 것.
  - 서체 스택: 지도(MAP_FONT)와 카드(LOOK_FONT)가 대체 글꼴 순서가 조금 다르다. 원본(*_SRC)을 그대로 두고
    팩 서체끼리 받쳐 주는 순서(with_pack_fallback)를 얹는다.
"""

# ---------------------------------------------------------------- 팔레트 (지도 · 카드 공통)
INK = "#3B2A24"; GOLD = "#C9A15A"; GOLDDK = "#8E6A22"; BRICK = "#A4472F"; ROE = "#C8682A"
SILT = "#5F7C82"; NIGHT = "#1E2836"; VIOLET = "#8E7BA3"; DUSK = "#E9A07A"; PAPER = "#F3ECDF"
SULPH = "#B9C7A2"; MISC = "#D8D2C2"; RAIN = "#6E8594"; TANG = "#F5EFE4"; NATURE = "#5E7A4A"
SKIN = "#F4E3D3"

PALETTE = dict(INK=INK, GOLD=GOLD, GOLDDK=GOLDDK, BRICK=BRICK, ROE=ROE, SILT=SILT, NIGHT=NIGHT, VIOLET=VIOLET,
               DUSK=DUSK, PAPER=PAPER, SULPH=SULPH, MISC=MISC, RAIN=RAIN, TANG=TANG, NATURE=NATURE, SKIN=SKIN)

# 장소 성격 → 색 (지도 범례)
CAT = {"stay": BRICK, "food": BRICK, "nature": NATURE, "hub": NIGHT, "sun": ROE}

# ---------------------------------------------------------------- 서체 스택
MAP_FONT_SRC = {
    "han": "'Noto Serif TC','PMingLiU','MingLiU','Noto Serif KR',serif",
    "lat": "'Bodoni Moda','Didot','Bodoni 72','Times New Roman',serif",
    "kr": "'Gowun Batang','Nanum Myeongjo','Noto Serif KR','Batang',serif",
    "body": "'Casa Sans','Noto Sans KR','Malgun Gothic',sans-serif",
    "hand": "'Casa Pen','Gaegu','Segoe Print',cursive",
    "kai": "'LXGW WenKai TC','Kaiti TC','DFKai-SB','BiauKai','KaiTi','PMingLiU',serif",
}

LOOK_FONT_SRC = {
    "hand": "'Casa Pen','Gaegu',cursive",
    "han": "'Noto Serif TC','PMingLiU','Songti TC',serif",
    "lat": "'Bodoni Moda','Didot','Times New Roman',serif",
    "kr": "'Gowun Batang','Nanum Myeongjo','Noto Serif KR','Batang',serif",
    "kai": "'LXGW WenKai TC','Kaiti TC','DFKai-SB','BiauKai',serif",
    "body": "'Casa Sans','Noto Sans KR','Apple SD Gothic Neo','Malgun Gothic',sans-serif",
}

# 팩 서체끼리 서로 받쳐 주는 순서(12/5 검수 2번) — 첫 서체에 없는 글자(예: Casa Sans 의 한자, Bodoni 의 한글)가
# 기기 서체로 가지 않고 팩 안 다른 서체로 그려지게 한다. 스택마다 팩 서체 6벌이 모두 들어가므로
# 「팩 서체 어느 면에도 없음」(합집합) 점검이 곧 「그 글의 스택 어디에도 없음」 점검과 같아진다.
PACK_FAMILIES = ('Casa Sans', 'Gowun Batang', 'Casa Pen', 'Noto Serif TC', 'LXGW WenKai TC', 'Bodoni Moda')
PACK_XFB = {   # 첫 서체 → 이어 받칠 팩 서체 순서(문자 체계별로 결이 가까운 것부터)
    'Casa Sans':      ('Noto Serif TC', 'LXGW WenKai TC', 'Gowun Batang', 'Casa Pen', 'Bodoni Moda'),
    'Gowun Batang':   ('Noto Serif TC', 'LXGW WenKai TC', 'Casa Sans', 'Bodoni Moda', 'Casa Pen'),
    'Casa Pen':       ('LXGW WenKai TC', 'Casa Sans', 'Noto Serif TC', 'Gowun Batang', 'Bodoni Moda'),
    'Noto Serif TC':  ('Gowun Batang', 'LXGW WenKai TC', 'Casa Sans', 'Bodoni Moda', 'Casa Pen'),
    'LXGW WenKai TC': ('Noto Serif TC', 'Casa Pen', 'Gowun Batang', 'Casa Sans', 'Bodoni Moda'),
    'Bodoni Moda':    ('Gowun Batang', 'Noto Serif TC', 'Casa Sans', 'LXGW WenKai TC', 'Casa Pen'),
}


def _fams(stack):
    return [f.strip() for f in stack.split(',') if f.strip()]


def stack_families(stack):
    """CSS font-family 값 → 따옴표 뗀 서체 이름 목록(순서 그대로)."""
    return [f.strip("'\"") for f in _fams(stack)]


def with_pack_fallback(stack):
    """첫 서체가 팩 서체이면 그 뒤에 나머지 팩 서체(PACK_XFB 순서)를 넣고 시스템 대체는 그 뒤로. 두 번 해도 같음."""
    fams = _fams(stack)
    if not fams:
        return stack
    first = fams[0].strip("'\"")
    if first not in PACK_XFB:
        return stack
    rest = [f for f in fams[1:] if f.strip("'\"") not in PACK_FAMILIES]
    return ','.join([fams[0]] + ["'%s'" % f for f in PACK_XFB[first]] + rest)


MAP_FONT = {k: with_pack_fallback(v) for k, v in MAP_FONT_SRC.items()}
LOOK_FONT = {k: with_pack_fallback(v) for k, v in LOOK_FONT_SRC.items()}

# 손으로 맞춘 지도(쇼케이스 원본)의 질감 씨앗: 번짐 · 가장자리 · 망점 · 섬유 · 펜 · 창 가장자리
MAP_TEXTURE_SEEDS = (7, 3, 21, 5, 9, 13)


# ---------------------------------------------------------------- 지도 필터 (gen_maps.py COMMON_DEFS + day_defs)
def map_defs(P, ts=MAP_TEXTURE_SEEDS):
    """ts = 질감 씨앗 6개 (번짐 · 가장자리 · 망점 · 섬유 · 펜 · 창 가장자리)"""
    s1, s2, s3, s4, s5, s6 = ts
    return f"""
  <filter id="{P}-wc-bleed" x="-15%" y="-30%" width="130%" height="160%" color-interpolation-filters="sRGB">
    <feTurbulence type="fractalNoise" baseFrequency="0.011 0.03" numOctaves="4" seed="{s1}" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="46" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feGaussianBlur in="d" stdDeviation="2.2" result="db"/>
    <feMorphology in="db" operator="erode" radius="3" result="er"/>
    <feGaussianBlur in="er" stdDeviation="4" result="erb"/>
    <feComposite in="db" in2="erb" operator="out" result="ring"/>
    <feComponentTransfer in="ring" result="ringdk"><feFuncR type="linear" slope=".78"/><feFuncG type="linear" slope=".74"/><feFuncB type="linear" slope=".8"/><feFuncA type="linear" slope=".9"/></feComponentTransfer>
    <feMerge><feMergeNode in="db"/><feMergeNode in="ringdk"/></feMerge>
  </filter>
  <filter id="{P}-wc-edge" x="-12%" y="-12%" width="124%" height="124%" color-interpolation-filters="sRGB">
    <feTurbulence type="fractalNoise" baseFrequency="0.045" numOctaves="3" seed="{s2}" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="5" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feMorphology in="d" operator="erode" radius="1.6" result="er"/>
    <feGaussianBlur in="er" stdDeviation="1.8" result="erb"/>
    <feComposite in="d" in2="erb" operator="out" result="ring"/>
    <feComponentTransfer in="ring" result="ringdk"><feFuncR type="linear" slope=".7"/><feFuncG type="linear" slope=".66"/><feFuncB type="linear" slope=".72"/></feComponentTransfer>
    <feTurbulence type="fractalNoise" baseFrequency="0.85" numOctaves="2" seed="11" result="g"/>
    <feColorMatrix in="g" type="matrix" values="0 0 0 0 .23  0 0 0 0 .16  0 0 0 0 .14  -.6 0 0 0 .3" result="gr"/>
    <feComposite in="gr" in2="d" operator="in" result="gran"/>
    <feMerge><feMergeNode in="d"/><feMergeNode in="ringdk"/><feMergeNode in="gran"/></feMerge>
  </filter>
  <filter id="{P}-press-grain" x="0" y="0" width="100%" height="100%">
    <feTurbulence type="fractalNoise" baseFrequency="0.72" numOctaves="3" seed="{s3}" result="t"/>
    <feColorMatrix in="t" type="matrix" values="0 0 0 0 .23  0 0 0 0 .17  0 0 0 0 .14  0 0 -1.4 0 .78"/>
  </filter>
  <filter id="{P}-fiber" x="0" y="0" width="100%" height="100%">
    <feTurbulence type="fractalNoise" baseFrequency="0.018 0.05" numOctaves="3" seed="{s4}" result="t"/>
    <feColorMatrix in="t" type="matrix" values="0 0 0 0 .55  0 0 0 0 .45  0 0 0 0 .35  0 -1.2 0 0 .5"/>
  </filter>
  <filter id="{P}-pen" x="-5%" y="-5%" width="110%" height="110%">
    <feTurbulence type="fractalNoise" baseFrequency="0.06" numOctaves="2" seed="{s5}" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="2.4" xChannelSelector="R" yChannelSelector="G"/>
  </filter>
  <filter id="{P}-soft" x="-40%" y="-40%" width="180%" height="180%"><feGaussianBlur stdDeviation="6"/></filter>
  <filter id="{P}-edgefade" x="-10%" y="-10%" width="120%" height="120%">
    <feTurbulence type="fractalNoise" baseFrequency="0.02" numOctaves="4" seed="{s6}" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="60" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feGaussianBlur in="d" stdDeviation="10"/>
  </filter>
  <radialGradient id="{P}-vig" cx="50%" cy="52%" r="62%">
    <stop offset=".62" stop-color="#C9A57E" stop-opacity="0"/><stop offset="1" stop-color="#B08660" stop-opacity=".38"/>
  </radialGradient>
  <linearGradient id="{P}-sea" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#5F7C82" stop-opacity=".55"/><stop offset="1" stop-color="#8FA7A8" stop-opacity=".35"/>
  </linearGradient>
  <linearGradient id="{P}-mt" x1="0" y1="0" x2="0" y2="1">
    <stop offset="0" stop-color="#8E7BA3" stop-opacity=".85"/><stop offset=".6" stop-color="#9FA58C" stop-opacity=".55"/><stop offset="1" stop-color="#D8D2C2" stop-opacity=".2"/>
  </linearGradient>
  <radialGradient id="{P}-sunglow" cx="50%" cy="50%" r="50%">
    <stop offset="0" stop-color="#FFD69A" stop-opacity=".9"/><stop offset=".45" stop-color="#E9A07A" stop-opacity=".45"/><stop offset="1" stop-color="#E9A07A" stop-opacity="0"/>
  </radialGradient>
  <pattern id="{P}-hatch" width="9" height="9" patternUnits="userSpaceOnUse" patternTransform="rotate(32)">
    <line x1="0" y1="0" x2="0" y2="9" stroke="{INK}" stroke-width="1" opacity=".22"/>
  </pattern>
  <pattern id="{P}-dots" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(15)">
    <circle cx="2" cy="2" r="1.1" fill="{INK}" opacity=".16"/>
  </pattern>
"""


def map_style(P, F=None):
    F = F or MAP_FONT     # 쇼케이스 대조 시험은 MAP_FONT_SRC 를 넣어 본다
    return f"""<style>
  #{P} .f-han{{font-family:{F['han']};font-weight:900}}
  #{P} .f-lat{{font-family:{F['lat']}}}
  #{P} .f-kr{{font-family:{F['kr']}}}
  #{P} .f-body{{font-family:{F['body']}}}
  #{P} .f-hand{{font-family:{F['hand']}}}
  #{P} .f-kai{{font-family:{F['kai']}}}
  #{P} text{{white-space:nowrap}}
  #{P} .halo{{paint-order:stroke fill;stroke:{PAPER};stroke-width:7px;stroke-linejoin:round}}
  #{P} .halo-s{{paint-order:stroke fill;stroke:{PAPER};stroke-width:5px;stroke-linejoin:round}}
  #{P} .draw{{stroke-dasharray:1 1;stroke-dashoffset:0;animation:{P}-draw var(--dur,1.4s) cubic-bezier(.55,.1,.35,1) var(--d,0s) 1 both}}
  #{P} .pop{{animation:{P}-pop .6s ease-out var(--d,0s) 1 both}}
  #{P} .shim{{animation:{P}-shim 7s linear infinite}}
  #{P} .steam{{animation:{P}-steam 4.5s ease-in-out infinite}}
  #{P} .sunpulse{{transform-box:fill-box;transform-origin:50% 50%;animation:{P}-sun 5s ease-in-out infinite}}
  @keyframes {P}-draw{{from{{stroke-dashoffset:1}}to{{stroke-dashoffset:0}}}}
  @keyframes {P}-pop{{from{{opacity:0;transform:translateY(6px)}}to{{opacity:1;transform:none}}}}
  @keyframes {P}-shim{{to{{stroke-dashoffset:-140}}}}
  @keyframes {P}-steam{{0%,100%{{transform:translateY(0);opacity:.75}}50%{{transform:translateY(-5px);opacity:.35}}}}
  @keyframes {P}-sun{{0%,100%{{transform:scale(1)}}50%{{transform:scale(1.08)}}}}
  @media (prefers-reduced-motion: reduce){{#{P} .draw,#{P} .pop,#{P} .shim,#{P} .steam,#{P} .sunpulse{{animation:none!important}}}}
  @media print{{#{P} .draw,#{P} .pop,#{P} .shim,#{P} .steam,#{P} .sunpulse{{animation:none!important}} #{P} .paper{{fill:#FFFFFF}} #{P} .vig,#{P} .fib{{display:none}}}}
</style>"""


# ---------------------------------------------------------------- 코디 카드 필터 (looks_a/lib.py defs · STYLE 그대로)
def look_defs(p, sky=None):
    return f'''<defs>
  <filter id="{p}-wc-edge" x="-10%" y="-10%" width="120%" height="120%" color-interpolation-filters="sRGB">
    <feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="3" seed="3" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="6" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feMorphology in="d" operator="erode" radius="2" result="er"/>
    <feComposite in="d" in2="er" operator="out" result="ring"/>
    <feGaussianBlur in="ring" stdDeviation="0.7" result="ringb"/>
    <feColorMatrix in="ringb" type="matrix" values="0.6 0 0 0 0  0 0.56 0 0 0  0 0 0.58 0 0  0 0 0 0.8 0" result="ringc"/>
    <feTurbulence type="fractalNoise" baseFrequency="0.7" numOctaves="2" seed="9" result="g"/>
    <feColorMatrix in="g" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0.55 0 0 0 0.55" result="ga"/>
    <feComposite in="d" in2="ga" operator="in" result="dg"/>
    <feMerge><feMergeNode in="dg"/><feMergeNode in="ringc"/></feMerge>
  </filter>
  <filter id="{p}-wc-bleed" x="-20%" y="-20%" width="140%" height="140%" color-interpolation-filters="sRGB">
    <feTurbulence type="fractalNoise" baseFrequency="0.012 0.03" numOctaves="4" seed="4" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="34" xChannelSelector="R" yChannelSelector="G" result="d"/>
    <feGaussianBlur in="d" stdDeviation="3" result="b"/>
    <feTurbulence type="fractalNoise" baseFrequency="0.6" numOctaves="2" seed="7" result="g"/>
    <feColorMatrix in="g" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0.6 0 0 0 0.5" result="ga"/>
    <feComposite in="b" in2="ga" operator="in"/>
  </filter>
  <filter id="{p}-pen" x="-5%" y="-5%" width="110%" height="110%">
    <feTurbulence type="fractalNoise" baseFrequency="0.09" numOctaves="2" seed="5" result="n"/>
    <feDisplacementMap in="SourceGraphic" in2="n" scale="2.2" xChannelSelector="R" yChannelSelector="G"/>
  </filter>
  <filter id="{p}-press-grain" x="0" y="0" width="100%" height="100%">
    <feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="3" seed="8" result="t"/>
    <feColorMatrix in="t" type="matrix" values="0 0 0 0 0.23  0 0 0 0 0.16  0 0 0 0 0.14  -1.1 0 0 0 0.7"/>
  </filter>
  <filter id="{p}-soft2" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="1.6"/></filter>
  <filter id="{p}-soft" x="-30%" y="-30%" width="160%" height="160%"><feGaussianBlur stdDeviation="6"/></filter>
  <filter id="{p}-glow" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="14"/></filter>
  <filter id="{p}-shadow" x="-10%" y="-10%" width="125%" height="125%">
    <feGaussianBlur in="SourceAlpha" stdDeviation="9"/><feOffset dx="10" dy="14"/>
    <feComponentTransfer><feFuncA type="linear" slope="0.33"/></feComponentTransfer>
    <feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge>
  </filter>
  <pattern id="{p}-half" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(28)">
    <circle cx="3.5" cy="3.5" r="1.5" fill="{INK}"/>
  </pattern>
  <pattern id="{p}-knit" width="9" height="12" patternUnits="userSpaceOnUse">
    <path d="M1,0 l3.5,6 l3.5,-6 M1,6 l3.5,6 l3.5,-6" stroke="{INK}" stroke-width="0.6" fill="none" opacity="0.35"/>
  </pattern>
  <pattern id="{p}-tweed" width="6" height="6" patternUnits="userSpaceOnUse">
    <path d="M0,6 L6,0" stroke="{INK}" stroke-width="0.5" opacity="0.25"/>
  </pattern>
  {sky or ""}
</defs>'''


LOOK_STYLE = '''<style>
  @media (prefers-reduced-motion: no-preference) {{
    #{p}-record {{ animation: {p}-slide 1.6s cubic-bezier(.2,.7,.2,1) both; }}
    .{p}-shimmer {{ animation: {p}-sh 7s linear infinite; }}
    .{p}-steam {{ animation: {p}-st 6s ease-in-out infinite; }}
    .{p}-flutter {{ animation: {p}-fl 5s ease-in-out infinite; transform-box: fill-box; transform-origin: 90% 10%; }}
  }}
  @keyframes {p}-slide {{ from {{ transform: translateX(-260px); }} to {{ transform: translateX(0); }} }}
  @keyframes {p}-sh {{ from {{ stroke-dashoffset: 0; }} to {{ stroke-dashoffset: -240; }} }}
  @keyframes {p}-st {{ 0% {{ transform: translateY(6px); opacity: 0; }} 30% {{ opacity: .8; }} 100% {{ transform: translateY(-26px); opacity: 0; }} }}
  @keyframes {p}-fl {{ 0%,100% {{ transform: rotate(0deg); }} 50% {{ transform: rotate(-2.2deg); }} }}
</style>'''
