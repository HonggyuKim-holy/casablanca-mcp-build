# -*- coding: utf-8 -*-
"""그림 지도 — 일정 하나(MapSpec)를 받아 타이베이 지도와 같은 화풍의 SVG를 그린다.

화풍(바뀌지 않는 것): 수채 번짐 · 세피아 펜 · 종이 결 · 망점 · 금빛 일몰 화살표 · LP 시절 글자.
지형(도시마다): 팩의 geo.json — 해안선 · 강 · 산 · 도시 중심 · 해 지는 방위.
배치(날마다): 손으로 맞춘 값이 있으면 그 값, 없으면 자동 배치.

    from casablanca_render.maps import build, load_geo
    svg = build(spec, load_geo("packs/taipei-2026-12/geo.json"))

MapSpec (JSON) ─ 필수는 *
  id*            "map-d1"  (영소문자·숫자·하이픈 · SVG 안 모든 id의 머리)
  track* head* relay* date_line*      머리 글줄
  sun*           ["06:32", "17:07"]   일출 · 일몰
  sunset_bearing 244                  없으면 geo.json 값
  title, desc    접근성 제목 · 설명    없으면 자동
  places*        {key: {ll*:[lat,lng], name*, zh?, icon*, cat*(stay|food|nature|hub|sun),
                        no?, sun?(true면 일몰 광선), lines*:[[시각|null, 할 일], ...]}}
  segs*          [{a*, b*, label*, mode*(car|walk|train|boat|plane), long?}]
                 long 없으면: 걷기가 아니고 라벨의 분이 15 이상이면 굵은 화살표
  note?          ["첫 줄(붉게)", "둘째 줄", ...]
  journey?       {title, a_code, a_name, b_code, b_name, lines:[...], sun_note}  (탑승권 띠)
  orient?        [{icon, ll, label}]          방문 안 하는 표지물(예: t101)
  rivernames?    [{text, ll, rot}]            강 이름 손글씨
  peaknames?     ["觀音山"]                    이름을 적을 산
  stay_move?     [[from_key, to_key]]          숙소 옮김 굵은 띠(없으면 stay가 둘 이상일 때 자동)
  foot?          ["각주 줄", ...]               없으면 자동
  seed?          정수 — 손맛 흔들림 씨앗(없으면 spec 내용의 해시)

손으로 맞춘 배치(있으면 이긴다 · 없으면 자동):
  layout   {center:[lat,lng], cx, cy, S, p, rw, city:[rx,ry]|null, mtscale, rose:[x,y]}
  places.* lab:[dx,dy,"start|middle|end"] · bo:[dx,dy] · nudge:[dx,dy] · t · s
  segs.*   ra · rb · bend · at:[x,y] · lo:[dx,dy] · anchor
  note     {lines, at:[x,y], rot}   journey.at:[x,y] · journey.rot

입력 검사: validate_spec — 틀린 칸은 SpecError(ValueError)로 「어느 칸 · 왜」를 알린다(숫자 칸에 글자 등).
표지물(orient): 축척에 넣어도 축척이 ORIENT_FIT 이상 남으면 넣고, 아니면 창 가장자리 화살표 + 이름 + 거리.
점검: collisions(lay) · hard_collisions(lay) · report(lay) — 라벨↔주인 아이콘 거리 · 선 라벨↔제 선 거리 ·
      엉뚱한 곳을 가리킴(ambig) · 강/산 이름 · 표지물 · 일몰 해 덮음(soft)까지 비용과 보고서에 넣는다.
화풍 값(팔레트 · 필터 · 서체 스택)은 style.py 한 곳. 빠진 글자 점검은 glyphs.check_glyphs.
속도: 짝 비용을 numpy 행렬로 한 번만 계산 + 같은 spec 캐시 → 자동 배치 한 장 약 0.5~2.5초.

투영: 방위 보존 · 거리 거듭제곱(r^p) — 숙소에서 멀수록 줄인다.
결정적: 같은 spec → 바이트까지 같은 SVG. 모든 글은 이스케이프, id는 spec id로 시작,
스크립트 · 외부 참조 없음(HTML 안에 그대로 넣어도 된다).
"""
import hashlib, json, math, random, re, time

import numpy as np

W, H = 1000, 1320
WIN = (46, 226, 954, 1170)          # 지도 창
SAFE = (58, 238, 942, 1160)         # 글자가 들어가야 하는 안쪽

from .style import (INK, GOLD, GOLDDK, BRICK, ROE, SILT, NIGHT, VIOLET, DUSK, PAPER, SULPH, MISC, RAIN, TANG,  # noqa: F401
                    NATURE, CAT, MAP_FONT as FONT, MAP_TEXTURE_SEEDS, map_defs, map_style)

FOOT_RULE_P = "위 = 북. 방위는 좌표 그대로, 거리는 숙소에서 멀수록 줄여 그림(축척 왜곡). 「≈」 이동 분은 추정 — 출발 전 지도 앱으로 확인."
FOOT_RULE_1 = "위 = 북. 방위·거리 모두 좌표 비율 그대로. 「≈」 이동 분은 추정 — 출발 전 지도 앱으로 확인."


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;").replace("'", "&#39;"))


def load_geo(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 글자 폭 (팩 글꼴 실측 평균 · em)
_EM = {
    "hand": dict(hang=.61, cjk=1.0, dig=.34, lat=.41, sp=.28, pun=.27),
    "body": dict(hang=.864, cjk=1.0, dig=.6, lat=.58, sp=.25, pun=.3),
    "kr": dict(hang=.91, cjk=1.0, dig=.54, lat=.57, sp=.31, pun=.36),
    "lat": dict(hang=.9, cjk=1.0, dig=.535, lat=.62, sp=.26, pun=.33),
    "kai": dict(hang=.9, cjk=1.0, dig=.535, lat=.62, sp=.26, pun=.33),
}


def text_w(s, fam, size, bold=False):
    m = _EM[fam]; w = 0.0
    for ch in str(s):
        o = ord(ch)
        if 0xAC00 <= o <= 0xD7A3 or 0x3130 <= o <= 0x318F: w += m["hang"]
        elif 0x3400 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF: w += m["cjk"]
        elif ch.isdigit(): w += m["dig"]
        elif ch == " ": w += m["sp"]
        elif ch.isascii() and ch.isalpha(): w += m["lat"]
        elif ch in ":;·.,()[]-/'\"!?~|": w += m["pun"]
        else: w += 1.0                       # 기호 → 대체 글꼴, 넓게
    return w * size * (1.05 if bold else 1.0)


# ---------------------------------------------------------------- 투영
class Proj:
    def __init__(self, lat0, lon0, cx, cy, S, p):
        self.lat0, self.lon0, self.cx, self.cy, self.S, self.p = lat0, lon0, cx, cy, S, p
        self.kx = 111.32 * math.cos(math.radians(lat0)); self.ky = 110.57

    def unit(self, lat, lon):
        x = (lon - self.lon0) * self.kx; y = (lat - self.lat0) * self.ky
        r = math.hypot(x, y)
        if r < 1e-9: return (0.0, 0.0)
        rr = r ** self.p
        return (rr * x / r, -rr * y / r)

    def __call__(self, lat, lon):
        ux, uy = self.unit(lat, lon)
        return (self.cx + self.S * ux, self.cy + self.S * uy)

    def ppk(self, r_km):
        """r_km 거리에서 1km가 몇 px인가"""
        return self.S * self.p * max(r_km, 1e-3) ** (self.p - 1)


def densify(pts, step=0.0025):
    out = []
    for (a, b) in zip(pts, pts[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1]); n = max(1, int(d / step))
        for i in range(n):
            t = i / n; out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    out.append(tuple(pts[-1])); return out


def cr_path(P, closed=False, jit=0.0, rnd=None):
    """Catmull-Rom → cubic Bezier, 손맛 흔들림"""
    if rnd and jit:
        P = [(x + rnd.uniform(-jit, jit), y + rnd.uniform(-jit, jit)) for x, y in P]
    if len(P) < 2: return ""
    pts = P[:]
    if closed: pts = [P[-1]] + P + [P[0], P[1]]
    else: pts = [P[0]] + P + [P[-1]]
    d = "M%.1f %.1f" % pts[1]
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d += " C%.1f %.1f %.1f %.1f %.1f %.1f" % (c1 + c2 + p2)
    if closed: d += "Z"
    return d


def thin(P, mind=6):
    out = [P[0]]
    for p in P[1:]:
        if math.hypot(p[0] - out[-1][0], p[1] - out[-1][1]) >= mind: out.append(p)
    if out[-1] != P[-1]: out.append(P[-1])
    return out


# ---------------------------------------------------------------- defs · style (화풍은 style.py 한 곳)
def defs(P, ts):
    return map_defs(P, ts)


def style_block(P):
    return map_style(P)


# ---------------------------------------------------------------- 랜드마크 선화 (중심 0,0)
def g(x, y, s, body, extra=""):
    return f'<g {extra}><g transform="translate({x:.1f} {y:.1f}) scale({s})">{body}</g></g>'

PEN = f'fill="none" stroke="{INK}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"'
PENT = f'fill="none" stroke="{INK}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"'
GLD = f'fill="none" stroke="{GOLD}" stroke-width="2" stroke-linecap="round" opacity=".95"'


def ic_hotel(P, c):
    return f'''<circle r="46" fill="{DUSK}" opacity=".28" filter="url(#{P}-wc-edge)"/>
<circle r="40" fill="none" stroke="{BRICK}" stroke-width="4"/><circle r="32" fill="{PAPER}" stroke="{BRICK}" stroke-width="2"/>
<path d="M-15 20V-12h30v32M-15 -12l15-9 15 9M-9 20v-9a5 5 0 0 1 10 0v9M5 -4v4M-9 -4v4M5 6v4M-9 6v4" {PEN}/>
<path d="M-15 -12l15-9 15 9" {GLD}/>'''

def ic_airport(P, c):
    return f'''<g transform="rotate(10)"><rect x="-70" y="-7" width="140" height="14" rx="3" fill="{RAIN}" opacity=".35" filter="url(#{P}-wc-edge)"/>
<path d="M-70 -7h140M-70 7h140" {PENT}/><path d="M-58 0h14M-34 0h14M-10 0h14M14 0h14M38 0h14" stroke="{INK}" stroke-width="1.6" stroke-dasharray="0" opacity=".7"/></g>
<path d="M-6 -30l4 0 7 12 13 0c4 0 4 4 0 4l-13 0-7 12-4 0 4-12-9 0-3 4-3 0 2-6-2-6 3 0 3 4 9 0z" fill="{NIGHT}" opacity=".85" transform="translate(0 2)"/>'''

def ic_wharf(P, c):
    return f'''<path d="M-44 14c18-5 36 5 58 0s28-4 34 0" fill="none" stroke="{SILT}" stroke-width="3" opacity=".6"/>
<path d="M-36 4h56M-30 4v14M-16 4v14M-2 4v14M12 4v14" {PEN}/>
<path d="M28 4v-36M22 -32h12M28 -32c0 -3 0 -3 0 -3" {PEN}/><circle cx="28" cy="-26" r="4.5" fill="{GOLD}"/>
<circle cx="28" cy="-26" r="11" fill="{GOLD}" opacity=".25" class="sunpulse"/>
<path d="M-40 -8l10 -18 10 18z" fill="{BRICK}" opacity=".55" filter="url(#{P}-wc-edge)"/><path d="M-40 -8l10 -18 10 18zM-30 -26v-6" {PENT}/>'''

def ic_alley(P, c):
    return f'''<path d="M-30 26V-22l10-8M30 26V-22l-10-8M-20 -30V20M20 -30V20" {PEN}/>
<path d="M-30 -2h-8M30 -2h8" {PENT}/><path d="M-10 -20h20" {PENT}/>
<ellipse cx="0" cy="-4" rx="9" ry="11" fill="{BRICK}" filter="url(#{P}-wc-edge)"/><path d="M0 -15v-5M-5 7h10" {PENT}/>
<ellipse cx="0" cy="-4" rx="18" ry="20" fill="{GOLD}" opacity=".22"/>'''

def ic_market(P, c):
    return f'''<path d="M-34 -14h68l-6 14h-56z" fill="{BRICK}" opacity=".45" filter="url(#{P}-wc-edge)"/>
<path d="M-34 -14h68l-6 14h-56zM-22 -14l-4 14M-8 -14l-2 14M8 -14l2 14M22 -14l4 14M-28 0v24M28 0v24" {PEN}/>
<path d="M-16 14c0 10 32 10 32 0z" fill="{TANG}" stroke="{INK}" stroke-width="1.8"/>
<g class="steam"><path d="M-6 8c-4-6 4-8 0-14M5 8c-4-6 4-8 0-14" fill="none" stroke="{INK}" stroke-width="1.3" opacity=".6"/></g>'''

def ic_grass(P, c):
    plumes = ""
    for (x, h, a) in [(-34, 30, -12), (-20, 40, -6), (-6, 34, -14), (10, 44, -4), (24, 36, -10), (38, 28, -8)]:
        plumes += f'<path d="M{x} 18q{a/3} {-h/2} {a} {-h}" fill="none" stroke="{INK}" stroke-width="1.4"/>'
        plumes += f'<path d="M{x+a} {18-h}q6 6 2 14q-6 -4 -2 -14z" fill="{MISC}" stroke="{GOLD}" stroke-width="1"/>'
    return f'''<path d="M-56 22q30 -26 58 -14t56 -2v18h-114z" fill="{NATURE}" opacity=".38" filter="url(#{P}-wc-edge)"/>
<path d="M-56 22q30 -26 58 -14t56 -2" {PENT}/>{plumes}'''

def ic_farm(P, c):
    return f'''<path d="M-30 18V-4h40v22" fill="{PAPER}" stroke="none"/>
<path d="M-36 -2l26 -18 26 18" fill="{BRICK}" opacity=".5" filter="url(#{P}-wc-edge)"/>
<path d="M-30 18V-4h40v22M-36 -2l26 -18 26 18M-16 18V6h10v12" {PEN}/>
<path d="M22 14c0-8 6-12 12-10l2-6 3 3 3-2-2 5c4 4 2 12-6 12h-10z" fill="{TANG}" stroke="{INK}" stroke-width="1.6"/>
<path d="M27 16v4M32 16v4" {PENT}/><circle cx="37" cy="-1" r="2" fill="{BRICK}"/>'''

def ic_peak(P, c):
    return f'''<path d="M-62 26l34 -40 14 10 18 -34 30 34 28 30z" fill="url(#{P}-mt)" filter="url(#{P}-wc-edge)"/>
<path d="M-62 26l34 -40 14 10 18 -34 30 34 28 30" {PEN}/>
<path d="M-62 26l34 -40 14 10 18 -34 30 34" {GLD}/>
<path d="M-4 -38a8 8 0 0 1 16 0z" fill="{TANG}" stroke="{INK}" stroke-width="1.6"/><path d="M4 -38v-8" {PENT}/>
<path d="M-40 20q4 -10 6 -14M-30 22q2 -8 6 -12M30 20q-2 -8 -6 -12" fill="none" stroke="{MISC}" stroke-width="2"/>'''

def ic_hotpot(P, c):
    return f'''<path d="M-30 -2h60c0 22-14 30-30 30s-30-8-30-30z" fill="{BRICK}" opacity=".55" filter="url(#{P}-wc-edge)"/>
<path d="M-30 -2h60c0 22-14 30-30 30s-30-8-30-30zM-36 -2h72M-30 4h-8M30 4h8M-22 28l-4 6M22 28l4 6" {PEN}/>
<path d="M-18 -6q6 -4 12 0t12 0 12 0" fill="none" stroke="{NATURE}" stroke-width="2.4"/>
<g class="steam"><path d="M-12 -10c-6-8 6-12 0-22M2 -10c-6-8 6-12 0-22M14 -10c-6-8 6-12 0-20" fill="none" stroke="{INK}" stroke-width="1.4" opacity=".55"/></g>'''

def ic_crab(P, c):
    return f'''<path d="M-46 14q46 14 92 0" fill="none" stroke="{SILT}" stroke-width="3" opacity=".6"/>
<path d="M-40 4h40l-6 10h-28z" fill="{RAIN}" opacity=".5"/><path d="M-40 4h40l-6 10h-28zM-20 4v-26M-20 -22l14 18" {PEN}/>
<ellipse cx="26" cy="-6" rx="15" ry="10" fill="{ROE}" filter="url(#{P}-wc-edge)"/>
<path d="M14 -2l-8 6M16 2l-6 8M38 -2l8 6M36 2l6 8M18 -14q-6 -10 -12 -8q2 6 8 6M34 -14q6 -10 12 -8q-2 6 -8 6" {PENT}/>
<circle cx="22" cy="-12" r="1.6" fill="{INK}"/><circle cx="30" cy="-12" r="1.6" fill="{INK}"/>'''

def ic_breakwater(P, c):
    tet = ""
    for x in (-30, -16, -2, 12):
        tet += f'<path d="M{x} 10l6 -10 6 10z" fill="{MISC}" stroke="{INK}" stroke-width="1.4"/>'
    return f'''<path d="M-50 12q50 12 100 0" fill="none" stroke="{SILT}" stroke-width="3" opacity=".55"/>
<path d="M-42 10h70" {PEN}/>{tet}
<path d="M24 -4h26l-5 8h-18z" fill="{BRICK}" opacity=".55"/><path d="M24 -4h26l-5 8h-18zM36 -4v-22l10 18" {PENT}/>'''

def ic_lighthouse(P, c):
    return f'''<path d="M-9 26l3 -50h12l3 50z" fill="{TANG}" stroke="{INK}" stroke-width="2"/>
<path d="M-8 14h16M-7 2h14M-6 -10h12" stroke="{NIGHT}" stroke-width="6"/>
<path d="M-8 -24h16v-8h-16z" fill="{NIGHT}"/><path d="M-10 -32h20l-10 -8z" fill="{INK}"/>
<path d="M8 -28l40 -10M8 -28l40 4" stroke="{GOLD}" stroke-width="2" opacity=".7"/>
<path d="M-30 26h60" {PEN}/>'''

def ic_villa(P, c):
    return f'''<path d="M-44 22h70" {PEN}/>
<path d="M-38 22V2h40v20" fill="{PAPER}" stroke="{INK}" stroke-width="2"/><path d="M-42 4l24 -14 24 14" {PEN}/>
<path d="M-30 22v-10h10v10" {PENT}/>
<path d="M24 22v-24" stroke="{INK}" stroke-width="2.4"/><path d="M8 -2q16 -8 32 0q-16 -4 -32 0zM10 -12q14 -8 28 0q-14 -4 -28 0zM14 -22q10 -6 20 0" fill="{NATURE}" stroke="{INK}" stroke-width="1.2"/>
<ellipse cx="-4" cy="28" rx="26" ry="6" fill="{SULPH}" stroke="{INK}" stroke-width="1.4"/>
<g class="steam"><path d="M-14 22c-6-8 6-12 0-24M0 22c-6-8 6-12 0-24M12 22c-6-8 6-12 0-20" fill="none" stroke="{TANG}" stroke-width="3" opacity=".9"/>
<path d="M-14 22c-6-8 6-12 0-24M0 22c-6-8 6-12 0-24" fill="none" stroke="{INK}" stroke-width="1" opacity=".35"/></g>'''

def ic_ramen(P, c):
    return f'''<path d="M-26 0h52c0 18-12 24-26 24s-26-6-26-24z" fill="{TANG}" stroke="{INK}" stroke-width="2"/>
<path d="M-26 0h52" stroke="{ROE}" stroke-width="3"/><path d="M-16 6h32M-10 12h20" stroke="{BRICK}" stroke-width="1.4" stroke-dasharray="3 3"/>
<path d="M10 -2l20 -26M16 -2l20 -24" {PENT}/>
<g class="steam"><path d="M-10 -4c-6-8 6-12 0-20M4 -4c-6-8 6-12 0-20" fill="none" stroke="{INK}" stroke-width="1.3" opacity=".55"/></g>'''

def ic_fort(P, c):
    cren = "".join(f'<rect x="{x}" y="-34" width="7" height="7" fill="{BRICK}" stroke="{INK}" stroke-width="1"/>' for x in (-28, -14, 0, 14))
    return f'''<rect x="-30" y="-28" width="52" height="50" fill="{BRICK}" filter="url(#{P}-wc-edge)"/>
<path d="M-30 22V-28h52v50" {PEN}/>{cren}
<path d="M-18 22v-14a6 6 0 0 1 12 0v14M6 -14h8v8h-8z" {PENT}/>
<path d="M-30 -28h52" {GLD}/>
<path d="M30 22v-62" stroke="{INK}" stroke-width="1.8"/><path d="M30 -40h16l-4 5 4 5h-16" fill="{TANG}" stroke="{INK}" stroke-width="1.2"/>
<path d="M-40 22h80" {PEN}/>'''

def ic_college(P, c):
    return f'''<rect x="-32" y="-6" width="64" height="26" fill="{BRICK}" opacity=".55" filter="url(#{P}-wc-edge)"/>
<path d="M-32 20V-6h64v26M-36 -6l36 -10 36 10M-22 20v-10M-8 20v-10M8 20v-10M22 20v-10" {PEN}/>
<path d="M-30 -10v-16l4 -6 4 6v12M22 -12v-14l4 -6 4 6v16" {PENT}/><path d="M-36 -6l36 -10 36 10" {GLD}/>'''

def ic_bridge(P, c):
    return f'''<path d="M-56 18q56 -24 112 0" fill="none" stroke="{TANG}" stroke-width="7"/>
<path d="M-56 18q56 -24 112 0" {PEN}/>
<path d="M-4 6l16 -50" stroke="{TANG}" stroke-width="6"/><path d="M-4 6l16 -50" {PEN}/>
<path d="M12 -44l-48 54M12 -44l-30 48M12 -44l30 50M12 -44l46 58" fill="none" stroke="{INK}" stroke-width="1" opacity=".75"/>
<path d="M12 -44l-48 54M12 -44l46 58" {GLD}/>
<path d="M-60 26q60 8 120 0" fill="none" stroke="{ROE}" stroke-width="3" opacity=".55"/>'''

def ic_tangyuan(P, c):
    return f'''<path d="M-26 0h52c0 18-12 24-26 24s-26-6-26-24z" fill="{TANG}" stroke="{INK}" stroke-width="2"/>
<ellipse cx="0" cy="2" rx="24" ry="5" fill="#E7C795" opacity=".85"/>
<circle cx="-8" cy="1" r="6" fill="#FBF7EF" stroke="{INK}" stroke-width="1.2"/><circle cx="7" cy="2" r="6" fill="#FBF7EF" stroke="{INK}" stroke-width="1.2"/>
<path d="M-18 4l4 -3M14 6l5 -2" stroke="{NATURE}" stroke-width="2.2"/>
<g class="steam"><path d="M-8 -6c-6-8 6-12 0-20M6 -6c-6-8 6-12 0-20" fill="none" stroke="{INK}" stroke-width="1.3" opacity=".55"/></g>'''

def ic_arcade(P, c):
    arches = "".join(f'<path d="M{x} 20v-18a9 9 0 0 1 18 0v18" fill="none" stroke="{INK}" stroke-width="1.8"/>' for x in (-36, -18, 0, 18))
    return f'''<rect x="-38" y="-24" width="76" height="44" fill="{MISC}" opacity=".7" filter="url(#{P}-wc-edge)"/>
<path d="M-38 -24h76M-38 -8h76M-38 20h76" {PEN}/>{arches}
<path d="M-28 -18h8M-4 -18h8M20 -18h8" {PENT}/><ellipse cx="-27" cy="4" rx="4" ry="5" fill="{BRICK}"/><ellipse cx="9" cy="4" rx="4" ry="5" fill="{BRICK}"/>'''

def ic_tower101(P, c):
    return f'''<g opacity=".55"><path d="M-6 30V-40h12v70M-10 30h20M-6 -40l6 -26 6 26" {PENT}/>
<path d="M-8 10h16M-8 -6h16M-8 -22h16" {PENT}/></g>'''

def ic_grandhotel(P, c):
    return f'''<g opacity=".55"><path d="M-34 14h68M-30 14v-14h60v14M-38 0l38 -16 38 16" {PENT}/>
<path d="M-38 0l38 -16 38 16" stroke="{BRICK}" stroke-width="2" fill="none"/></g>'''

def ic_villa_stay(P, c):
    return f'''<circle r="54" fill="{SULPH}" opacity=".35" filter="url(#{P}-wc-edge)"/>
<circle r="48" fill="none" stroke="{BRICK}" stroke-width="4"/><circle r="40" fill="{PAPER}" stroke="{BRICK}" stroke-width="2"/>
<g transform="translate(2 -4) scale(.78)">{ic_villa(P, c)}</g>'''

def ic_museum(P, c):
    cols = "".join(f'<path d="M{x} 18V-6" {PEN}/>' for x in (-22, -8, 8, 22))
    return f'''<path d="M-38 -8l38 -22 38 22z" fill="{c}" opacity=".45" filter="url(#{P}-wc-edge)"/>
<path d="M-38 -8l38 -22 38 22zM-34 -6h68M-36 18h72M-40 24h80" {PEN}/>{cols}
<path d="M-38 -8l38 -22 38 22" {GLD}/><circle cy="-16" r="3.5" fill="{GOLD}"/>'''

def ic_garden(P, c):
    return f'''<ellipse cx="-14" cy="-4" rx="26" ry="22" fill="{NATURE}" opacity=".42" filter="url(#{P}-wc-edge)"/>
<path d="M-14 22v-22M-14 0l-12 -10M-14 -6l10 -10" {PEN}/>
<path d="M-36 -6q4 -26 22 -28q20 2 22 26q-10 12 -22 8q-14 6 -22 -6z" {PENT}/>
<path d="M10 22v-16h28v16M6 6l18 -12 18 12" {PEN}/><path d="M6 6l18 -12 18 12" {GLD}/>
<path d="M-40 24h84" {PENT}/><circle cx="-4" cy="-18" r="3" fill="{BRICK}"/><circle cx="-24" cy="-10" r="3" fill="{BRICK}"/>'''

def ic_temple(P, c):
    return f'''<path d="M-30 20V0h60v20" fill="{c}" opacity=".45" filter="url(#{P}-wc-edge)"/>
<path d="M-30 20V0h60v20M-44 0q22 -6 44 -22q22 16 44 22M-38 -10q19 -4 38 -18q19 14 38 18M-10 20V6h20v14" {PEN}/>
<path d="M-44 0q22 -6 44 -22q22 16 44 22" {GLD}/><path d="M0 -22v-8" {PENT}/><circle cy="-32" r="3" fill="{GOLD}"/>'''

def ic_pin(P, c):
    """모르는 아이콘 → 일반 핀(장소 성격 색)"""
    return f'''<circle r="30" fill="{c}" opacity=".22" filter="url(#{P}-wc-edge)"/>
<path d="M0 26c-10 -16 -22 -24 -22 -38a22 22 0 0 1 44 0c0 14 -12 22 -22 38z" fill="{PAPER}" stroke="{INK}" stroke-width="2.2" stroke-linejoin="round"/>
<circle cy="-12" r="8" fill="{c}" filter="url(#{P}-wc-edge)"/><path d="M-12 -30q12 -8 24 0" {GLD}/>'''

ICONS = dict(villa_stay=ic_villa_stay, hotel=ic_hotel, airport=ic_airport, wharf=ic_wharf, alley=ic_alley, market=ic_market,
             grass=ic_grass, farm=ic_farm, peak=ic_peak, hotpot=ic_hotpot, crab=ic_crab, breakwater=ic_breakwater,
             lighthouse=ic_lighthouse, villa=ic_villa, ramen=ic_ramen, fort=ic_fort, college=ic_college,
             bridge=ic_bridge, tangyuan=ic_tangyuan, arcade=ic_arcade, t101=ic_tower101, grand=ic_grandhotel,
             museum=ic_museum, garden=ic_garden, temple=ic_temple, pin=ic_pin)

# 아이콘이 차지하는 칸 (x0, y0, x1, y1) · 동선이 비켜 가는 반지름
ICON_BOX = dict(hotel=(-46, -46, 46, 46), villa_stay=(-54, -54, 54, 54), airport=(-70, -30, 70, 20),
                wharf=(-44, -37, 46, 20), alley=(-38, -30, 38, 26), market=(-34, -26, 34, 26), grass=(-56, -28, 58, 22),
                farm=(-36, -20, 40, 20), peak=(-62, -46, 58, 26), hotpot=(-38, -32, 38, 34), crab=(-46, -22, 46, 18),
                breakwater=(-50, -26, 50, 18), lighthouse=(-30, -40, 48, 26), villa=(-44, -22, 40, 34),
                ramen=(-26, -28, 36, 24), fort=(-40, -40, 46, 22), college=(-36, -32, 36, 20), bridge=(-60, -44, 58, 26),
                tangyuan=(-26, -26, 26, 24), arcade=(-38, -24, 38, 20), t101=(-9, -60, 9, 27), grand=(-34, -16, 34, 14),
                museum=(-40, -30, 40, 24), garden=(-40, -34, 44, 24), temple=(-44, -32, 44, 20), pin=(-30, -34, 30, 30))


def icon_of(name):
    return name if name in ICONS else "pin"


def icon_r(name, s=1.0):
    b = ICON_BOX[icon_of(name)]
    return (0.5 * (max(-b[0], b[2]) + max(-b[1], b[3])) + 6) * s


# ---------------------------------------------------------------- 수단 아이콘
def mode_icon(kind, x, y):
    if kind == "car":
        return f'<g transform="translate({x:.1f} {y:.1f})"><path d="M-11 2v-5l4 -5h12l4 5v5z" fill="{PAPER}" stroke="{INK}" stroke-width="1.6"/><circle cx="-6" cy="3" r="2.6" fill="{INK}"/><circle cx="6" cy="3" r="2.6" fill="{INK}"/></g>'
    if kind == "walk":
        return f'<g transform="translate({x:.1f} {y:.1f})" fill="{INK}"><ellipse cx="-4" cy="-2" rx="2.6" ry="4.2" transform="rotate(-12 -4 -2)"/><ellipse cx="4" cy="3" rx="2.6" ry="4.2" transform="rotate(-12 4 3)"/></g>'
    if kind == "plane":
        return f'<g transform="translate({x:.1f} {y:.1f}) rotate(-20)"><path d="M-12 0h24M2 0l-6 -9h-4l4 9-4 9h4z M-10 0l-3 -4h-2l2 4-2 4h2z" fill="{INK}" stroke="{INK}" stroke-width="1.6" stroke-linejoin="round"/></g>'
    if kind == "train":
        return f'<g transform="translate({x:.1f} {y:.1f})"><rect x="-9" y="-10" width="18" height="15" rx="4" fill="{PAPER}" stroke="{INK}" stroke-width="1.6"/><path d="M-9 -3h18" stroke="{INK}" stroke-width="1.4"/><circle cx="-4" cy="1" r="1.6" fill="{INK}"/><circle cx="4" cy="1" r="1.6" fill="{INK}"/><path d="M-7 9l-3 3M7 9l3 3" stroke="{INK}" stroke-width="1.6" stroke-linecap="round"/></g>'
    if kind == "boat":
        return f'<g transform="translate({x:.1f} {y:.1f})"><path d="M-12 0h24l-5 6h-14z" fill="{PAPER}" stroke="{INK}" stroke-width="1.6" stroke-linejoin="round"/><path d="M0 0v-12l8 9h-8" fill="none" stroke="{INK}" stroke-width="1.4" stroke-linejoin="round"/></g>'
    return ""


# ---------------------------------------------------------------- 탑승권 띠 (가는 길 · 오는 길)
def ticket_size(j):
    return 452, 174 + 27 * len(j.get("lines", []))


def ticket(P, x, y, rot, j):
    lines = j.get("lines", [])
    rows = "".join(
        f'<text x="24" y="{162 + i*27}" class="f-body" font-size="18.5" fill="{INK}">{esc(t)}</text>' for i, t in enumerate(lines))
    return f'''<g class="pop" style="--d:.1s"><g transform="translate({x:.0f} {y:.0f}) rotate({rot})">
<rect x="6" y="8" width="452" height="{180 + 27*len(lines)}" rx="6" fill="#000" opacity=".12" filter="url(#{P}-soft)"/>
<rect width="452" height="{174 + 27*len(lines)}" rx="6" fill="{TANG}" stroke="{INK}" stroke-width="1.4"/>
<rect width="452" height="40" rx="6" fill="{NIGHT}"/><rect y="30" width="452" height="10" fill="{NIGHT}"/>
<text x="20" y="27" class="f-lat" font-size="17" letter-spacing="4" fill="{GOLD}">{esc(j.get("title", ""))}</text>
<text x="24" y="92" class="f-lat" font-size="40" font-weight="700" fill="{INK}">{esc(j.get("a_code", ""))}</text>
<text x="24" y="118" class="f-hand" font-size="26" fill="{INK}">{esc(j.get("a_name", ""))}</text>
<text x="428" y="92" text-anchor="end" class="f-lat" font-size="40" font-weight="700" fill="{INK}">{esc(j.get("b_code", ""))}</text>
<text x="428" y="118" text-anchor="end" class="f-hand" font-size="26" fill="{INK}">{esc(j.get("b_name", ""))}</text>
<path d="M140 78 Q226 34 312 78" fill="none" stroke="{INK}" stroke-width="2" stroke-dasharray="2 7" stroke-linecap="round"/>
<g transform="translate(226 55) rotate(4)"><path d="M-16 0h32M3 0l-8 -12h-5l5 12-5 12h5z M-13 0l-4 -5h-3l3 5-3 5h3z" fill="{INK}" stroke="{INK}" stroke-width="2" stroke-linejoin="round"/></g>
<circle cx="226" cy="98" r="9" fill="{ROE}"/><path d="M212 98h-14M240 98h14" stroke="{GOLD}" stroke-width="2"/>
<text x="226" y="128" text-anchor="middle" class="f-hand" font-size="22" fill="{GOLDDK}">{esc(j.get("sun_note", ""))}</text>
<path d="M0 136h452" stroke="{INK}" stroke-width="1" stroke-dasharray="4 5" opacity=".5"/>
{rows}
<circle cx="0" cy="136" r="9" fill="{PAPER}"/><circle cx="452" cy="136" r="9" fill="{PAPER}"/>
</g></g>'''


def note_size(lines):
    return max(text_w(l, "hand", 27) for l in lines) + 56, 30 * len(lines) + 34


# ---------------------------------------------------------------- 칸 겹침 도구
def r_ov(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0]); h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if (w > 0 and h > 0) else 0.0


def r_out(r, box=SAFE):
    """r 중 box 밖 넓이"""
    area = (r[2] - r[0]) * (r[3] - r[1])
    return area - r_ov(r, box)


def r_pad(r, p):
    return (r[0] - p, r[1] - p, r[2] + p, r[3] + p)


def pt_in(pt, r):
    return r[0] <= pt[0] <= r[2] and r[1] <= pt[1] <= r[3]


def qbez(a, m, b, t):
    u = 1 - t
    return (u * u * a[0] + 2 * u * t * m[0] + t * t * b[0], u * u * a[1] + 2 * u * t * m[1] + t * t * b[1])


def qtan(a, m, b, t):
    dx = 2 * (1 - t) * (m[0] - a[0]) + 2 * t * (b[0] - m[0]); dy = 2 * (1 - t) * (m[1] - a[1]) + 2 * t * (b[1] - m[1])
    l = math.hypot(dx, dy) or 1.0
    return dx / l, dy / l


# ---------------------------------------------------------------- 라벨 덩어리 (이름 + 시각 줄)
def label_shape(v):
    """라벨 줄 폭 · 위아래(ly 기준) — 후보마다 다시 재지 않도록 한 번만"""
    nm, zh = v["name"], v.get("zh", "")
    widths = [text_w(nm, "hand", 38) + ((8 + text_w(zh, "kai", 22)) if zh else 0)]
    tops = [(-30, 9)]
    yy = 31
    for tm, act in v.get("lines", []):
        if tm: widths.append(text_w(tm, "lat", 24, True) + 8 + text_w(act, "body", 20))
        else: widths.append(text_w(act, "body", 19))
        tops.append((yy - 20, yy + 7)); yy += 27
    return widths, tops


def label_rects(v, lx, ly, anc, shape=None):
    """장소 라벨 줄마다 칸"""
    widths, tops = shape or label_shape(v)
    tops = [(ly + t, ly + b) for t, b in tops]
    out = []
    for w, (t, b) in zip(widths, tops):
        x0 = lx if anc == "start" else (lx - w / 2 if anc == "middle" else lx - w)
        out.append((x0, t, x0 + w, b))
    return out


def label_size(v):
    rs = label_rects(v, 0, 0, "start")
    return max(r[2] for r in rs), rs[-1][3] - rs[0][1]


def seg_label_rect(label, x, y, anc):
    wl = 30 + text_w(label, "body", 21, True)
    left = x if anc == "start" else (x - wl / 2 if anc == "middle" else x - wl)
    return (left, y - 22, left + wl, y + 6), left


# ---------------------------------------------------------------- 씨앗 · spec 정리
_ID = re.compile(r"^[a-z][a-z0-9-]{0,40}$")


def spec_hash(spec):
    return hashlib.sha256(json.dumps(spec, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _minutes(label):
    m = 0
    for n, u in re.findall(r"(\d+)\s*(시간|분)", str(label)):
        m += int(n) * (60 if u == "시간" else 1)
    return m


def _is_long(sg):
    if "long" in sg: return bool(sg["long"])
    return sg.get("mode", "car") != "walk" and _minutes(sg.get("label", "")) >= 15


# ---------------------------------------------------------------- 입력 검사 (LLM이 만든 spec도 받는다)
class SpecError(ValueError):
    """MapSpec이 규격에 맞지 않음 — 메시지에 어느 칸인지 적는다."""


MODES = ("car", "walk", "train", "boat", "plane")
CATS = ("stay", "food", "nature", "hub", "sun")
ANCHORS = ("start", "middle", "end")


def _fail(where, msg, v):
    raise SpecError(f"MapSpec {where}: {msg} (받은 값: {v!r})"[:300])


def _num(v, where, lo=None, hi=None):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        _fail(where, "숫자여야 합니다", v)
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        _fail(where, f"{lo}~{hi} 사이여야 합니다", v)
    return v


def _int(v, where):
    if isinstance(v, bool) or not isinstance(v, int): _fail(where, "정수여야 합니다", v)
    return v


def _str(v, where):
    if not isinstance(v, str): _fail(where, "글자(문자열)여야 합니다", v)
    return v


def _list(v, where, n=None):
    if not isinstance(v, (list, tuple)): _fail(where, "목록이어야 합니다", v)
    if n is not None and len(v) != n: _fail(where, f"항목이 {n}개여야 합니다", v)
    return v


def _pair(v, where):
    _list(v, where, 2)
    for i, x in enumerate(v): _num(x, f"{where}[{i}]")
    return v


def _ll(v, where):
    _pair(v, where); _num(v[0], f"{where}[0](위도)", -90, 90); _num(v[1], f"{where}[1](경도)", -180, 180)
    return v


def _dict(v, where):
    if not isinstance(v, dict): _fail(where, "객체(dict)여야 합니다", v)
    return v


# 개수 상한 — 자동 배치 비용은 장소·선 수에 따라 가파르게 는다(장소 20곳 ≈ 110초). 손 지도 최대 = 장소 6 · 선 6.
MAX_PLACES, MAX_SEGS, MAX_LINES, MAX_NOTE, MAX_ORIENT, MAX_RIVERNAMES, MAX_PEAKNAMES, MAX_FOOT = 12, 14, 6, 8, 6, 8, 8, 6
LAYOUT_BUDGET_S = 8.0       # 자동 배치 시간 예산(초) — 넘으면 그때까지 가장 나은 판(lay["timed_out"])


def _cap(v, where, n):
    if isinstance(v, (list, dict)) and len(v) > n:
        _fail(where, f"{n}개까지입니다({len(v)}개)", None)


def validate_spec(spec):
    """규격 검사. 틀리면 SpecError(ValueError)로 어느 칸이 왜 틀렸는지 알린다."""
    _dict(spec, "(전체)")
    _cap(spec.get("places"), "places", MAX_PLACES); _cap(spec.get("segs"), "segs", MAX_SEGS)
    nt = spec.get("note"); _cap(nt.get("lines") if isinstance(nt, dict) else nt, "note", MAX_NOTE)
    _cap(spec.get("orient"), "orient", MAX_ORIENT); _cap(spec.get("rivernames"), "rivernames", MAX_RIVERNAMES)
    _cap(spec.get("peaknames"), "peaknames", MAX_PEAKNAMES); _cap(spec.get("foot"), "foot", MAX_FOOT)
    _cap(spec.get("stay_move"), "stay_move", MAX_PLACES)
    if isinstance(spec.get("journey"), dict): _cap(spec["journey"].get("lines"), "journey.lines", MAX_NOTE)
    for k, v in (spec.get("places") or {}).items() if isinstance(spec.get("places"), dict) else ():
        if isinstance(v, dict): _cap(v.get("lines"), f"places.{k}.lines", MAX_LINES)
    for k in ("id", "track", "head", "relay", "date_line"):
        if k not in spec: _fail(k, "필수 칸이 없습니다", None)
        _str(spec[k], k)
    if "sun" not in spec: _fail("sun", "필수 칸이 없습니다", None)
    for i, x in enumerate(_list(spec["sun"], "sun", 2)): _str(x, f"sun[{i}]")
    if "sunset_bearing" in spec: _num(spec["sunset_bearing"], "sunset_bearing", 0, 360)
    for k in ("seed", "texture_seed"):
        if k in spec: _int(spec[k], k)
    for k in ("title", "desc"):
        if spec.get(k) is not None: _str(spec[k], k)
    places = spec.get("places")
    if not isinstance(places, dict) or not places: _fail("places", "장소가 하나 이상 있는 객체여야 합니다", places)
    for k, v in places.items():
        w = f"places.{k}"; _dict(v, w)
        for f in ("ll", "name", "icon", "cat", "lines"):
            if f not in v: _fail(f"{w}.{f}", "필수 칸이 없습니다", None)
        _ll(v["ll"], f"{w}.ll"); _str(v["name"], f"{w}.name"); _str(v["icon"], f"{w}.icon")
        if v["cat"] not in CATS: _fail(f"{w}.cat", f"{'|'.join(CATS)} 중 하나여야 합니다", v["cat"])
        if v.get("zh") is not None: _str(v["zh"], f"{w}.zh")
        if v.get("no") is not None and (isinstance(v["no"], bool) or not isinstance(v["no"], (str, int))):
            _fail(f"{w}.no", "글자나 정수여야 합니다", v["no"])
        for i, ln in enumerate(_list(v["lines"], f"{w}.lines")):
            _list(ln, f"{w}.lines[{i}]", 2)
            if ln[0] is not None: _str(ln[0], f"{w}.lines[{i}][0](시각)")
            _str(ln[1], f"{w}.lines[{i}][1]")
        if "lab" in v:
            _list(v["lab"], f"{w}.lab", 3); _num(v["lab"][0], f"{w}.lab[0]"); _num(v["lab"][1], f"{w}.lab[1]")
            if v["lab"][2] not in ANCHORS: _fail(f"{w}.lab[2]", "start|middle|end 중 하나여야 합니다", v["lab"][2])
        for f in ("bo", "nudge"):
            if f in v: _pair(v[f], f"{w}.{f}")
        if "t" in v: _num(v["t"], f"{w}.t", 0, 60)
        if "s" in v: _num(v["s"], f"{w}.s", .2, 3)
    segs = _list(spec.get("segs"), "segs")
    for i, sg in enumerate(segs):
        w = f"segs[{i}]"; _dict(sg, w)
        for f in ("a", "b", "label", "mode"):
            if f not in sg: _fail(f"{w}.{f}", "필수 칸이 없습니다", None)
        for f in ("a", "b"):
            if sg[f] not in places: _fail(f"{w}.{f}", "places에 없는 장소 키입니다", sg[f])
        _str(sg["label"], f"{w}.label")
        if sg["mode"] not in MODES: _fail(f"{w}.mode", f"{'|'.join(MODES)} 중 하나여야 합니다", sg["mode"])
        for f in ("ra", "rb", "bend"):
            if f in sg: _num(sg[f], f"{w}.{f}")
        for f in ("at", "lo"):
            if f in sg: _pair(sg[f], f"{w}.{f}")
        if "anchor" in sg and sg["anchor"] not in ANCHORS: _fail(f"{w}.anchor", "start|middle|end 중 하나여야 합니다", sg["anchor"])
    note = spec.get("note")
    if note is not None:
        if isinstance(note, dict):
            for i, x in enumerate(_list(note.get("lines"), "note.lines")): _str(x, f"note.lines[{i}]")
            if "at" in note: _pair(note["at"], "note.at")
            if "rot" in note: _num(note["rot"], "note.rot", -45, 45)
            if not note["lines"]: _fail("note.lines", "한 줄 이상이어야 합니다", note["lines"])
        else:
            for i, x in enumerate(_list(note, "note")): _str(x, f"note[{i}]")
            if not note: _fail("note", "한 줄 이상이어야 합니다", note)
    jr = spec.get("journey")
    if jr is not None:
        _dict(jr, "journey")
        for f in ("title", "a_code", "a_name", "b_code", "b_name", "sun_note"):
            if jr.get(f) is not None: _str(jr[f], f"journey.{f}")
        for i, x in enumerate(_list(jr.get("lines", []), "journey.lines")): _str(x, f"journey.lines[{i}]")
        if "at" in jr: _pair(jr["at"], "journey.at")
        if "rot" in jr: _num(jr["rot"], "journey.rot", -45, 45)
    for i, o in enumerate(_list(spec.get("orient", []), "orient")):
        w = f"orient[{i}]"; _dict(o, w); _ll(o.get("ll"), f"{w}.ll"); _str(o.get("label", ""), f"{w}.label")
        if "icon" in o: _str(o["icon"], f"{w}.icon")
        if "lab" in o: _pair(o["lab"], f"{w}.lab")
    for i, rn in enumerate(_list(spec.get("rivernames", []), "rivernames")):
        w = f"rivernames[{i}]"; _dict(rn, w); _str(rn.get("text"), f"{w}.text"); _ll(rn.get("ll"), f"{w}.ll")
        if "rot" in rn: _num(rn["rot"], f"{w}.rot", -360, 360)
    for i, x in enumerate(_list(spec.get("peaknames", []), "peaknames")): _str(x, f"peaknames[{i}]")
    if spec.get("stay_move") is not None:
        for i, mv in enumerate(_list(spec["stay_move"], "stay_move")):
            _list(mv, f"stay_move[{i}]")
            if len(mv) not in (2, 4): _fail(f"stay_move[{i}]", "[from, to] 또는 [from, to, dx, dy]여야 합니다", mv)
            for j in (0, 1):
                if mv[j] not in places: _fail(f"stay_move[{i}][{j}]", "places에 없는 장소 키입니다", mv[j])
            for j in range(2, len(mv)): _num(mv[j], f"stay_move[{i}][{j}]")
    if spec.get("foot") is not None:
        for i, x in enumerate(_list(spec["foot"], "foot")): _str(x, f"foot[{i}]")
    L = spec.get("layout")
    if L is not None:
        _dict(L, "layout")
        if "center" in L: _ll(L["center"], "layout.center")
        for f in ("cx", "cy", "S", "rw", "mtscale"):
            if f in L: _num(L[f], f"layout.{f}")
        if "p" in L: _num(L["p"], "layout.p", .1, 1.5)
        if "S" in L and L["S"] <= 0: _fail("layout.S", "0보다 커야 합니다", L["S"])
        if L.get("city") is not None: _pair(L["city"], "layout.city")
        if "rose" in L: _pair(L["rose"], "layout.rose")
    return spec


# ---------------------------------------------------------------- 자동 배치
LABEL_GAPS = (10, 30, 52)   # 장소 라벨 ↔ 아이콘 칸 틈 후보
LABEL_FAR = 60              # 라벨 덩어리 ↔ 주인 아이콘 칸 거리(px) — 넘으면 「멀다」(시험 실패)
SEG_FAR = 48                # 선 라벨 ↔ 제 선 거리(px) — 넘으면 「멀다」(시험 실패)
AMBIG_EPS = .5              # 선 라벨이 남의 선에 이만큼이라도 더 가까우면 「엉뚱한 선의 라벨」(제 선이 가까워도 예외 없음)
W_CROSS = 1500              # 동선이 글 칸을 지나감(글이 선에 잘림) 벌점
W_BETWEEN = 900             # 장소 이름과 주인 아이콘 사이에 남의 글이 끼어듦 벌점
SEG_ROOM_W = .8             # 이어진 두 장소 사이 틈 ≥ 선 라벨 폭 × 이 값 (자동 배치 · 틈 넓힌 판에서)
SEG_ROOM = 40               # 동선으로 이어진 두 장소 아이콘 사이 최소 틈(자동 배치 · 선 라벨 자리)
SEG_BENDS = (.16, -.16, .3, -.3, .05, -.42, .42)    # 동선 굽힘 후보
SEG_TS = (.5, .36, .64, .24, .76)              # 선 라벨 자리(선 위 비율) 후보
SEG_GAPS = (6, 20, 40)                         # 선 라벨 ↔ 선 틈 후보
KICK_ROUNDS, KICK_ITEMS, KICK_ALTS, KICK_MIN = 3, 6, 4, 250.0   # 국소 최솟값 벗어나기: 회차 · 비싼 품목 수 · 후보 수 · 이 비용 넘는 품목만
# 자동 판 시도 순서 ((동선 틈, 기타 틈), 거리 압축 배율, 축척 배율). 처음으로 출판을 막는 문제가 없는 판에서 멈춘다.
# 끝까지 깨끗한 판이 없으면 6판을 다 보고 문제가 가장 적은 판을 돌려준다(report["hard"]에 남음 · 한 장 수 초).
AUTO_TRIES = (((40, 10), .82, 1.0), ((40, 10), 1.0, 1.0), ((90, 50), .82, .7), ((40, 40), .82, .85),
              ((90, 50), .82, .85), ((40, 10), 1.0, .85))
P_MIN = .4                  # 거리 압축 지수 하한(자동 판 · 몇 단계 시도에서 낮춤)
ORIENT_FIT = .8             # 표지물을 축척 맞춤에 넣어도 축척이 이 비율 이상 남으면 넣는다. 아니면 가장자리 화살표


def r_dist(a, b):
    """두 칸 사이 거리(겹치면 0)"""
    dx = max(b[0] - a[2], a[0] - b[2], 0.0); dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return math.hypot(dx, dy)


def r_union(rs):
    return (min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs))


def _seg_rect_pairs(A, B, R):
    """선분들 A→B (n,2) × 칸들 R (m,4) → 지나가는 (선분 번호, 칸 번호) 배열 둘 (상자 거르기 + Liang-Barsky)"""
    A = np.asarray(A, float).reshape(-1, 2); B = np.asarray(B, float).reshape(-1, 2); R = np.asarray(R, float).reshape(-1, 4)
    if not len(A) or not len(R): return np.zeros(0, int), np.zeros(0, int)
    sx0 = np.minimum(A[:, 0], B[:, 0])[:, None]; sx1 = np.maximum(A[:, 0], B[:, 0])[:, None]
    sy0 = np.minimum(A[:, 1], B[:, 1])[:, None]; sy1 = np.maximum(A[:, 1], B[:, 1])[:, None]
    si, ri = np.nonzero((sx0 <= R[None, :, 2]) & (sx1 >= R[None, :, 0]) & (sy0 <= R[None, :, 3]) & (sy1 >= R[None, :, 1]))
    if not len(si): return si, ri
    ax, ay = A[si, 0], A[si, 1]; dx, dy = B[si, 0] - ax, B[si, 1] - ay; r = R[ri]
    t0 = np.zeros(len(si)); t1 = np.ones(len(si)); ok = np.ones(len(si), bool)
    for pp, qq in ((-dx, ax - r[:, 0]), (dx, r[:, 2] - ax), (-dy, ay - r[:, 1]), (dy, r[:, 3] - ay)):
        z = pp == 0
        ok &= ~(z & (qq < 0))
        t = qq / np.where(z, 1.0, pp)
        t0 = np.where(pp < 0, np.maximum(t0, t), t0)
        t1 = np.where(pp > 0, np.minimum(t1, t), t1)
    k = ok & (t0 <= t1)
    return si[k], ri[k]


def _seg_rect_hit(A, B, R):
    """선분들 A→B (n,2) × 칸들 R (m,4) → 지나가나 (n,m)"""
    A = np.asarray(A, float).reshape(-1, 2); R = np.asarray(R, float).reshape(-1, 4)
    out = np.zeros((len(A), len(R)), bool)
    si, ri = _seg_rect_pairs(A, B, R); out[si, ri] = True
    return out


def poly_hits(pts, R):
    """꺾은선 pts (k,2)가 칸들 R (m,4)을 지나가나 → (m,) bool"""
    P = np.asarray(pts, float)
    if len(P) < 2 or not len(R): return np.zeros(len(R), bool)
    return _seg_rect_hit(P[:-1], P[1:], R).any(axis=0)


def _shrink(r, d=2):
    return (r[0] + d, r[1] + d, r[2] - d, r[3] - d)


def _ink(r):
    """글 칸(폭 추정은 넉넉하게 잡는다 · 실측보다 5~10% 넓음) → 실제 글자가 차지할 안쪽 칸. 「선이 글을 가로지름」 판정용"""
    d = max(2.0, .05 * (r[2] - r[0]))
    return (r[0] + d, r[1] + 3, r[2] - d, r[3] - 3)


def _name_link(rects, ib):
    """장소 이름 칸(1/4 · 가운데 · 3/4 세 점) → 주인 아이콘 가운데 선분 셋 (이 띠에 남의 글이 끼면 주인이 흐려진다)"""
    nm = rects[0]; cy = (nm[1] + nm[3]) / 2; w = nm[2] - nm[0]; c = ((ib[0] + ib[2]) / 2, (ib[1] + ib[3]) / 2)
    return [((nm[0] + w * f, cy), c) for f in (.25, .5, .75)]


def _rect_pts_d(R, P):
    """칸들 R (n,4) ↔ 점들 P (..., k, 2) 최소 거리 → (n, ...)"""
    R = np.asarray(R, float); P = np.asarray(P, float)
    sh = (R.shape[0],) + (1,) * (P.ndim - 1)
    x0, y0, x1, y1 = (R[:, i].reshape(sh) for i in range(4))
    px, py = P[..., 0][None], P[..., 1][None]
    dx = np.maximum(np.maximum(x0 - px, px - x1), 0.0); dy = np.maximum(np.maximum(y0 - py, py - y1), 0.0)
    return np.sqrt(dx * dx + dy * dy).min(axis=-1)


class _Items:
    """후보 칸 중 하나씩 고르기: 정적 장애물 비용 + 서로 겹침 비용을 줄인다(ICM, 결정적).
    짝 비용은 품목 쌍마다 행렬로 한 번만 계산한다(numpy) — 지도 한 장 수십 초 → 1초 안팎."""

    def __init__(self):
        self.items = []
        self.extra = []      # (i, j, 행렬) — 짝 비용 덧붙임(선 라벨이 남의 선에 더 가까움 등)

    def add(self, kind, key, cands):
        for cd in cands:
            rs = cd["rects"]
            cd["bb"] = (min(r[0] for r in rs) - 3, min(r[1] for r in rs) - 3, max(r[2] for r in rs) + 3, max(r[3] for r in rs) + 3)
        self.items.append(dict(kind=kind, key=key, cands=cands, pick=None))
        return len(self.items) - 1

    W_PAIR = {  # (kind, kind) → (고정 벌점, 넓이 배율)
        "lab": {"lab": (500, 3), "seg": (500, 3), "badge": (300, 2), "box": (600, 3), "curve": (300, 0)},
        "seg": {"lab": (500, 3), "seg": (500, 3), "badge": (300, 2), "box": (600, 3), "curve": (300, 0)},
        "badge": {"lab": (300, 2), "seg": (300, 2), "badge": (300, 2), "box": (400, 2), "curve": (20, 0)},
        "box": {"lab": (600, 3), "seg": (600, 3), "badge": (400, 2), "box": (3000, 5), "curve": (40, 0)},
        "curve": {"lab": (300, 0), "seg": (300, 0), "badge": (20, 0), "box": (40, 0), "curve": (4, 0)},
    }

    def _prep(self):
        for it in self.items:
            R, cid = [], []
            for ci, cd in enumerate(it["cands"]):
                R.extend(cd["rects"]); cid.extend([ci] * len(cd["rects"]))
            it["R"] = np.asarray(R, float); it["cid"] = np.asarray(cid, int)
            it["S"] = np.asarray([cd["static"] for cd in it["cands"]], float)
            it["U"] = r_union([cd["bb"] for cd in it["cands"]])
            it["bi"] = np.asarray([-1 if cd.get("bi") is None else cd["bi"] for cd in it["cands"]], int)
        self.M = {}
        n = len(self.items)
        for i in range(n):
            for j in range(i + 1, n):
                m = self._pairmat(self.items[i], self.items[j])
                if m is not None: self.M[(i, j)] = m
        for (i, j, m) in self.extra:
            key = (i, j) if i < j else (j, i); mm = m if i < j else m.T
            self.M[key] = self.M[key] + mm if key in self.M else mm.copy()
        self.MT = {(j, i): m.T for (i, j), m in self.M.items()}
        self.nb = [[j for j in range(n) if (i, j) in self.M or (i, j) in self.MT] for i in range(n)]

    def _pairmat(self, it, jt):
        ka, kb = it["kind"], jt["kind"]
        ni, nj = len(it["cands"]), len(jt["cands"])
        M = None
        Ui = r_pad(it["U"], 3)
        if r_ov(Ui, jt["U"]) > 0:
            A = it["R"]; B = jt["R"]
            ra = np.nonzero((A[:, 0] - 3 < jt["U"][2]) & (A[:, 2] + 3 > jt["U"][0]) & (A[:, 1] - 3 < jt["U"][3]) & (A[:, 3] + 3 > jt["U"][1]))[0]
            rb = np.nonzero((B[:, 0] < Ui[2]) & (B[:, 2] > Ui[0]) & (B[:, 1] < Ui[3]) & (B[:, 3] > Ui[1]))[0]
            if len(ra) and len(rb):
                a = A[ra]; b = B[rb]
                w = np.minimum(a[:, None, 2] + 3, b[None, :, 2]) - np.maximum(a[:, None, 0] - 3, b[None, :, 0])
                h = np.minimum(a[:, None, 3] + 3, b[None, :, 3]) - np.maximum(a[:, None, 1] - 3, b[None, :, 1])
                o = np.where((w > 0) & (h > 0), w * h, 0.0)
                if o.any():
                    fix, mul = self.W_PAIR[ka][kb]
                    c = np.where(o > 0, fix + mul * o, 0.0)
                    M = np.zeros((ni, nj))
                    ua, sa = np.unique(it["cid"][ra], return_index=True)
                    ub, sb_ = np.unique(jt["cid"][rb], return_index=True)
                    M[np.ix_(ua, ub)] = np.add.reduceat(np.add.reduceat(c, sa, axis=0), sb_, axis=1)
        # 동선 라벨은 제 동선이 고른 굽힘에서 만든 후보여야 한다
        if it["key"] == jt["key"] and {ka, kb} == {"seg", "curve"}:
            sb = it["bi"] if ka == "seg" else jt["bi"]
            cb = jt["bi"] if ka == "seg" else it["bi"]
            bad = (sb[:, None] != -1) & (sb[:, None] != cb[None, :])
            if ka != "seg": bad = bad.T
            if bad.any():
                if M is None: M = np.zeros((ni, nj))
                M[bad] = 5000.0
        return M

    def _vec(self, i):
        it = self.items[i]; v = it["S"].copy()
        for j in self.nb[i]:
            pj = self.items[j]["pick"]
            if pj is None: continue
            m = self.M[(i, j)] if i < j else self.MT[(i, j)]
            v += m[:, pj]
        return v

    def _run(self, order, passes):
        for it in self.items: it["pick"] = None
        for i in order:
            self.items[i]["pick"] = int(np.argmin(self._vec(i)))
        for _ in range(passes):
            changed = False
            for i in order:
                it = self.items[i]; v = self._vec(i)
                best = int(np.argmin(v))
                if best != it["pick"] and v[best] < v[it["pick"]] - 1e-6:
                    it["pick"] = best; changed = True
            if not changed: break
        tot = sum(float(it["S"][it["pick"]]) for it in self.items)
        for (i, j), m in self.M.items():
            tot += float(m[self.items[i]["pick"], self.items[j]["pick"]])
        return tot

    def solve(self, passes=10):
        """몇 가지 정해진 순서로 풀어 가장 싼 판(결정적)"""
        self._prep()
        n = len(self.items); idx = list(range(n))
        kinds = lambda ks: [i for i in idx if self.items[i]["kind"] in ks]
        orders = [idx, idx[::-1], kinds(("box",)) + kinds(("lab",)) + kinds(("curve",)) + kinds(("seg",)) + kinds(("badge",)),
                  kinds(("lab", "box")) + kinds(("seg", "curve", "badge"))]
        best = None
        for o in orders:
            c = self._run(o, passes)
            if best is None or c < best[0] - 1e-6: best = (c, [it["pick"] for it in self.items])
        for it, pk in zip(self.items, best[1]): it["pick"] = pk
        return self._kick(best[0], passes)

    def _total(self):
        tot = sum(float(it["S"][it["pick"]]) for it in self.items)
        for (i, j), m in self.M.items():
            tot += float(m[self.items[i]["pick"], self.items[j]["pick"]])
        return tot

    def _contrib(self, i):
        return float(self._vec(i)[self.items[i]["pick"]])

    def _kick(self, cur, passes):
        """국소 최솟값 벗어나기(결정적): 가장 비싼 품목 몇 개를 다른 후보로 억지로 옮기고, 하나를 고정한 채
        이웃을 다시 고른 뒤 풀어 준다. 전체 비용이 줄면 받아들인다."""
        n = len(self.items); order = list(range(n))
        for _round in range(KICK_ROUNDS):
            improved = False
            worst = sorted(range(n), key=lambda i: -self._contrib(i))[:KICK_ITEMS]
            for i in worst:
                if self._contrib(i) < KICK_MIN: break
                it = self.items[i]; keep = [x["pick"] for x in self.items]
                alts = [int(c) for c in np.argsort(self._vec(i), kind="stable")[:KICK_ALTS + 1] if int(c) != it["pick"]][:KICK_ALTS]
                for c in alts:
                    it["pick"] = c
                    for _ in range(2):                    # i 고정 · 나머지 다시 고르기
                        for j in self.nb[i]:
                            v = self._vec(j); self.items[j]["pick"] = int(np.argmin(v))
                    for _ in range(passes):               # 모두 풀어 주기
                        changed = False
                        for j in order:
                            v = self._vec(j); bj = int(np.argmin(v))
                            if bj != self.items[j]["pick"] and v[bj] < v[self.items[j]["pick"]] - 1e-6:
                                self.items[j]["pick"] = bj; changed = True
                        if not changed: break
                    t = self._total()
                    if t < cur - 1e-6:
                        cur = t; keep = [x["pick"] for x in self.items]; improved = True
                    else:
                        for x, pk in zip(self.items, keep): x["pick"] = pk
            if not improved: break
        return cur


def _static_cost(kind, rects, own, icons, ray_pts, soft):
    """정적 장애물: 아이콘 칸 · 일몰 광선 점 · 창 밖 · 부드러운 장애물(강 이름 · 산 이름 · 표지물)"""
    c = 0.0
    big = kind == "box"
    for r in rects:
        out = r_out(r)
        if out > 0: c += 3000 + 10 * out
        rp = r_pad(r, 4)
        for k, ib in icons.items():
            if k == own: continue
            o = r_ov(rp, ib)
            if o > 0: c += (900 if big else 400) + (4 if big else 2) * o
        for p in ray_pts:
            if pt_in(p, rp): c += 25
        for s, _nm in soft:
            o = r_ov(rp, s)
            if o > 4: c += (60 + 1.0 * o) if big else (250 + 2.0 * o)
    return c


def _static_many(kind, rect_lists, own, icons, ray_pts, soft):
    """_static_cost를 후보 여럿에 한꺼번에(numpy) — 값은 같다"""
    big = kind == "box"
    R = np.asarray([r for rs in rect_lists for r in rs], float)
    cid = np.repeat(np.arange(len(rect_lists)), [len(rs) for rs in rect_lists])

    def ov(A, B):    # (n,4) × (m,4) → 겹친 넓이 (n,m)
        w = np.minimum(A[:, None, 2], B[None, :, 2]) - np.maximum(A[:, None, 0], B[None, :, 0])
        h = np.minimum(A[:, None, 3], B[None, :, 3]) - np.maximum(A[:, None, 1], B[None, :, 1])
        return np.where((w > 0) & (h > 0), w * h, 0.0)
    area = (R[:, 2] - R[:, 0]) * (R[:, 3] - R[:, 1])
    out = area - ov(R, np.asarray([SAFE], float))[:, 0]
    c = np.where(out > 0, 3000 + 10 * out, 0.0)
    Rp = R + np.asarray([-4, -4, 4, 4], float)
    ib = [b for k, b in icons.items() if k != own]
    if ib:
        o = ov(Rp, np.asarray(ib, float))
        c += np.where(o > 0, (900 if big else 400) + (4 if big else 2) * o, 0.0).sum(axis=1)
    if ray_pts:
        P = np.asarray(ray_pts, float)
        inside = ((P[None, :, 0] >= Rp[:, None, 0]) & (P[None, :, 0] <= Rp[:, None, 2]) &
                  (P[None, :, 1] >= Rp[:, None, 1]) & (P[None, :, 1] <= Rp[:, None, 3]))
        c += 25.0 * inside.sum(axis=1)
    if soft:
        o = ov(Rp, np.asarray([s for s, _ in soft], float))
        c += np.where(o > 4, (60 + 1.0 * o) if big else (250 + 2.0 * o), 0.0).sum(axis=1)
    return np.bincount(cid, weights=c, minlength=len(rect_lists))


def _soft_hits(rects, soft):
    return sorted({nm for r in rects for s, nm in soft if r_ov(r, s) > 4})


def _mtscale(L, pj):
    return L.get("mtscale", max(.8, min(1.15, .6 + .012 * pj.ppk(5.0))))


def _peak_label(pk, pj, mtscale):
    x, y = pj(*pk["ll"]); hh = pk.get("h", .6)
    sc = mtscale * (0.75 + 0.55 * hh); h_ = 70 * sc * (0.6 + hh * 0.6)
    return x, y + h_ * .35 + 26


def _km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(h)))


def _orient_inside(x, y):
    return WIN[0] + 30 < x < WIN[2] - 30 and WIN[1] + 60 < y < WIN[3] - 40


EDGE_FS = (30, 18)          # 창 밖 표지물 표시: 이름 · 「지도 밖 · ≈Nkm」 글자 크기 (작고 흐리면 안 보인다)


def orient_edge_geom(label, sub, ex, ey, dx, dy):
    """창 가장자리 표시: 화살표 끝 (ex, ey), 방향 (dx, dy) → (그릴 값, 칸)"""
    w1 = text_w(label, "hand", EDGE_FS[0]); w2 = text_w(sub, "body", EDGE_FS[1], True); w = max(w1, w2) + 12
    side = "x" if abs(dx) * 1.6 > abs(dy) else "y"
    if side == "x":
        anc = "start" if dx < 0 else "end"
        lx = ex + (40 if dx < 0 else -40); ly = ey - 4
        x0 = lx - 6 if anc == "start" else lx - w + 6
        r = (min(x0, ex - 20), min(ly - 30, ey - 20), max(x0 + w, ex + 20), max(ly + 30, ey + 20))
    else:
        anc = "middle"; lx = ex
        ly = ey + 56 if dy < 0 else ey - 50
        r = (min(lx - w / 2, ex - 20), min(ly - 30, ey - 20), max(lx + w / 2, ex + 20), max(ly + 30, ey + 20))
    return dict(ex=ex, ey=ey, dx=dx, dy=dy, lx=lx, ly=ly, anc=anc, label=label, sub=sub), r


def _layout(spec, geo, shrink, pk=1.0, room=None):
    """투영 + 겹침 풀기 + (동선 굽힘 · 라벨 · 상자) 함께 고르기 → (배치 dict, 비용)"""
    places = spec["places"]; keys = list(places)
    L = spec.get("layout", {}) or {}
    orients = spec.get("orient", []) or []
    # ---- 투영
    stay = [k for k in keys if places[k].get("cat") == "stay"]
    if "center" in L: center = tuple(L["center"])
    elif stay: center = tuple(places[stay[0]]["ll"])
    else:
        center = (sum(places[k]["ll"][0] for k in keys) / len(keys), sum(places[k]["ll"][1] for k in keys) / len(keys))
    pj0 = Proj(center[0], center[1], 0, 0, 1, 1)
    rs = [math.hypot((places[k]["ll"][1] - center[1]) * pj0.kx, (places[k]["ll"][0] - center[0]) * pj0.ky) for k in keys]
    if "p" in L: p = L["p"]
    else:
        nz = [r for r in rs if r > 0.05]
        p = 1.0
        if nz:
            ratio = max(nz) / max(min(nz), 0.4)
            if ratio > 2.5: p = max(0.45, min(1.0, math.log(2.5) / math.log(ratio)))
        p = max(P_MIN, min(1.0, p * pk))
    auto_S = not all(k in L for k in ("cx", "cy", "S"))
    orient_fit = False
    if not auto_S:
        pj = Proj(center[0], center[1], L["cx"], L["cy"], L["S"], p)
    else:
        ax0, ay0, ax1, ay1 = WIN[0] + 170, WIN[1] + 130, WIN[2] - 170, WIN[3] - 130
        pu = Proj(center[0], center[1], 0, 0, 1, p)

        def fit(us):
            x0, x1 = min(a for a, b in us), max(a for a, b in us); y0, y1 = min(b for a, b in us), max(b for a, b in us)
            cs = []
            if x1 - x0 > 1e-9: cs.append((ax1 - ax0) / (x1 - x0))
            if y1 - y0 > 1e-9: cs.append((ay1 - ay0) / (y1 - y0))
            S = min(cs) if cs else 150.0
            return min(S, 700.0 / max(p, .1)), (x0, x1, y0, y1)
        u = [pu.unit(*places[k]["ll"]) for k in keys]
        S, bb = fit(u)
        if orients:
            uo = u + [pu.unit(*o["ll"]) for o in orients]
            So, bbo = fit(uo)
            if So >= ORIENT_FIT * S - 1e-9: S, bb, orient_fit = So, bbo, True
        S *= shrink
        x0, x1, y0, y1 = bb
        mx, my = (ax0 + ax1) / 2, (ay0 + ay1) / 2
        pj = Proj(center[0], center[1], mx - S * (x0 + x1) / 2, my - S * (y0 + y1) / 2, S, p)
    mtscale = _mtscale(L, pj)
    pos = {k: pj(*places[k]["ll"]) for k in keys}
    nudged = []
    for k in keys:
        if "nudge" in places[k]:
            n = places[k]["nudge"]; pos[k] = (pos[k][0] + n[0], pos[k][1] + n[1])
    # ---- 겹침 풀기 (자동 배치일 때만 · 손 nudge 없는 곳만 · 중심 숙소는 고정)
    movable = [k for k in keys if "nudge" not in places[k] and not (stay and k == stay[0])]
    if auto_S:
        orig = dict(pos)
        lo_x, lo_y, hi_x, hi_y = WIN[0] + 70, WIN[1] + 70, WIN[2] - 70, WIN[3] - 70
        # 동선으로 이어진 두 곳은 선 라벨이 들어갈 틈(SEG_ROOM)을 더 둔다
        room_l, room_o = (room if isinstance(room, tuple) else (SEG_ROOM if room is None else room, 10))
        # 동선으로 이어진 두 곳: 선 라벨 폭의 SEG_ROOM_W배는 비워 둔다(짧은 선 옆 라벨이 아이콘을 덮지 않게)
        linked = {}
        for sg in spec["segs"]:
            kk = frozenset((sg["a"], sg["b"]))
            linked[kk] = max(linked.get(kk, 0.0), room_l, SEG_ROOM_W * (30 + text_w(sg["label"], "body", 21, True)) if room_l > 10 else room_l)
        for _ in range(60):
            moved = False
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    ra = icon_r(places[a]["icon"], places[a].get("s", 1)); rb = icon_r(places[b]["icon"], places[b].get("s", 1))
                    dmin = ra + rb + linked.get(frozenset((a, b)), room_o)
                    dx, dy = pos[b][0] - pos[a][0], pos[b][1] - pos[a][1]; d = math.hypot(dx, dy)
                    if d >= dmin: continue
                    if d < 1e-6: dx, dy, d = 1.0, 0.0, 1.0
                    ma, mb = a in movable, b in movable
                    if not (ma or mb): continue
                    push = dmin - d + 1; ux, uy = dx / d, dy / d
                    fa = .5 if (ma and mb) else (1.0 if ma else 0.0); fb = 1.0 - fa
                    pos[a] = (pos[a][0] - ux * push * fa, pos[a][1] - uy * push * fa)
                    pos[b] = (pos[b][0] + ux * push * fb, pos[b][1] + uy * push * fb)
                    moved = True
            for k in movable:
                pos[k] = (min(max(pos[k][0], lo_x), hi_x), min(max(pos[k][1], lo_y), hi_y))
            if not moved: break
        for k in keys:
            if math.hypot(pos[k][0] - orig[k][0], pos[k][1] - orig[k][1]) > 6: nudged.append(k)
    icons = {}
    for k in keys:
        b = ICON_BOX[icon_of(places[k]["icon"])]; s = places[k].get("s", 1.0); x, y = pos[k]
        icons[k] = (x + b[0] * s, y + b[1] * s, x + b[2] * s, y + b[3] * s)
    # ---- 일몰 광선 점
    bearing = spec.get("sunset_bearing", geo.get("sunset_bearing", 244))
    vb = (math.sin(math.radians(bearing)), -math.cos(math.radians(bearing)))
    ray_pts = []
    for k in keys:
        if places[k].get("sun"):
            x, y = pos[k]
            for t in range(48, 162, 8): ray_pts.append((x + vb[0] * t, y + vb[1] * t))
    # ---- 동선 굽힘 후보 (고르기는 라벨과 함께)
    segs = spec["segs"]; seg_opts = []
    win_in = (WIN[0] + 20, WIN[1] + 20, WIN[2] - 20, WIN[3] - 20)
    for i, sg in enumerate(segs):
        a, b = pos[sg["a"]], pos[sg["b"]]
        dx, dy = b[0] - a[0], b[1] - a[1]; Ln = math.hypot(dx, dy) or 1.0
        ux, uy = dx / Ln, dy / Ln; nx, ny = -uy, ux
        ra = sg.get("ra", icon_r(places[sg["a"]]["icon"], places[sg["a"]].get("s", 1)))
        rb = sg.get("rb", icon_r(places[sg["b"]]["icon"], places[sg["b"]].get("s", 1)))
        if ra + rb > Ln * .8: f = Ln * .8 / (ra + rb); ra, rb = ra * f, rb * f
        a2 = (a[0] + ux * ra, a[1] + uy * ra); b2 = (b[0] - ux * rb, b[1] - uy * rb)
        bends = [sg["bend"]] if "bend" in sg else list(SEG_BENDS)
        opts = []
        for bi, bend in enumerate(bends):
            m = ((a2[0] + b2[0]) / 2 + nx * Ln * bend, (a2[1] + b2[1]) / 2 + ny * Ln * bend)
            pts = [qbez(a2, m, b2, t / 48) for t in range(49)]
            c = bi * 0.5 + abs(abs(bend) - .2) * 10
            for pt in pts:
                for k, ib in icons.items():
                    if k in (sg["a"], sg["b"]): continue
                    if pt_in(pt, r_pad(ib, 6)): c += 80
                if not pt_in(pt, win_in): c += 20
            opts.append(dict(a=sg["a"], b=sg["b"], bi=bi, bend=bend, a2=a2, b2=b2, m=m, pts=pts, L=Ln, static=c))
        seg_opts.append(opts)
    # ---- 부드러운 장애물: 강 이름 · 산 이름 · 표지물 (덮으면 비용 · report에 남김)
    soft = []
    for rn in spec.get("rivernames", []):
        x, y = pj(*rn["ll"]); w = text_w(rn["text"], "kai", 24)
        rot = math.radians(rn.get("rot", 0)); cs, sn = math.cos(rot), math.sin(rot)
        cn = [(x + px * cs - py * sn, y + px * sn + py * cs) for px, py in ((0, -22), (w, -22), (w, 6), (0, 6))]
        soft.append(((min(q[0] for q in cn), min(q[1] for q in cn), max(q[0] for q in cn), max(q[1] for q in cn)), rn["text"]))
    for k in keys:                                   # 일몰 해 · 빛 무리
        if places[k].get("sun"):
            x, y = pos[k]
            sx, sy = x + vb[0] * 142, y + vb[1] * 142; gx, gy = x + vb[0] * 95, y + vb[1] * 95
            soft.append(((sx - 22, sy - 22, sx + 22, sy + 22), "일몰 해"))
            soft.append(((gx - 34, gy - 34, gx + 34, gy + 34), "일몰 빛"))
    pnames = set(spec.get("peaknames", L.get("peaknames", [])) or [])
    for pkk in geo.get("peaks", []):
        if pkk["name"] not in pnames: continue
        x, ty = _peak_label(pkk, pj, mtscale); w = text_w(pkk["name"], "kai", 22)
        soft.append(((x - w / 2, ty - 20, x + w / 2, ty + 5), pkk["name"]))
    orient_draw, orient_edge, orient_state = [], [], []
    oc = pos[stay[0]] if stay else ((WIN[0] + WIN[2]) / 2, (WIN[1] + WIN[3]) / 2)
    for oi, o in enumerate(orients):
        x, y = pj(*o["ll"])
        if _orient_inside(x, y):
            lab = o.get("lab", [0, 62]); w = text_w(o.get("label", ""), "hand", 24)
            lx, ly = x + lab[0], y + lab[1]
            soft.append(((x - 12, y - 60, x + 12, y + 28), o.get("label", "") or o.get("icon", "")))
            soft.append(((lx - w / 2, ly - 20, lx + w / 2, ly + 6), o.get("label", "")))
            orient_draw.append((o, x, y, lx, ly))
            orient_state.append(dict(label=o.get("label", ""), state="fit" if orient_fit else "inside"))
        else:
            orient_edge.append((oi, o, x, y))
            orient_state.append(dict(label=o.get("label", ""), state="edge"))
    # ---- 후보 칸
    IT = _Items()
    curve_item = {}
    for i, opts in enumerate(seg_opts):
        curve_item[i] = IT.add("curve", i, [dict(rects=[(q[0] - 6, q[1] - 6, q[0] + 6, q[1] + 6) for q in o["pts"]], payload=o,
                                                 bi=o["bi"], static=o["static"]) for o in opts])
    # 표지물이 창 밖: 가장자리 화살표 + 이름 (자리 몇 곳 중 고름)
    IB = (WIN[0] + 40, WIN[1] + 50, WIN[2] - 40, WIN[3] - 40)
    for (oi, o, x, y) in orient_edge:
        dx, dy = x - oc[0], y - oc[1]; dl = math.hypot(dx, dy) or 1.0; dx, dy = dx / dl, dy / dl
        ts_ = []
        if dx > 1e-9: ts_.append((IB[2] - oc[0]) / dx)
        if dx < -1e-9: ts_.append((IB[0] - oc[0]) / dx)
        if dy > 1e-9: ts_.append((IB[3] - oc[1]) / dy)
        if dy < -1e-9: ts_.append((IB[1] - oc[1]) / dy)
        t0 = max(0.0, min(ts_)) if ts_ else 0.0
        ex, ey = oc[0] + dx * t0, oc[1] + dy * t0
        tx, ty = (0.0, 1.0) if abs(dx) * 1.6 > abs(dy) else (1.0, 0.0)
        ref = places[stay[0]]["ll"] if stay else center
        sub = f"지도 밖 · ≈{_km(ref, o['ll']):.0f}km"
        cl = []
        for ci, sh in enumerate((0, -60, 60, -120, 120)):
            qx = min(max(ex + tx * sh, IB[0]), IB[2]); qy = min(max(ey + ty * sh, IB[1]), IB[3])
            ddx, ddy = x - qx, y - qy; dd = math.hypot(ddx, ddy) or 1.0
            payload, r = orient_edge_geom(o.get("label", ""), sub, qx, qy, ddx / dd, ddy / dd)
            cl.append(dict(rects=[r], payload=payload, static=ci * 6 + _static_cost("box", [r], None, icons, ray_pts, soft)))
        IT.add("box", f"orient{oi}", cl)
    jr = spec.get("journey")
    if jr:
        tw_, th_ = ticket_size(jr)
        if "at" in jr: cands = [((jr["at"][0], jr["at"][1]), jr.get("rot", -2))]
        else:
            yb = WIN[3] - th_ - 14
            cands = [((52, 214), -2), ((WIN[2] - tw_ - 4, 214), 1.5), ((52, yb), -1.5), ((WIN[2] - tw_ - 4, yb), 1.5)]
        cl = []
        for ci, ((x, y), rot) in enumerate(cands):
            r = (x, y, x + tw_ + 8, y + th_ + 10)
            rr = [(max(r[0], SAFE[0]), max(r[1], SAFE[1]), min(r[2], SAFE[2]), min(r[3], SAFE[3]))]
            cl.append(dict(rects=[r], payload=(x, y, rot), static=ci * 4 + _static_cost("box", rr, None, icons, ray_pts, [])))
        IT.add("box", "journey", cl)
    note = spec.get("note")
    if note:
        nl = note["lines"] if isinstance(note, dict) else note
        nw, nh = note_size(nl)
        if isinstance(note, dict) and "at" in note: cands = [(tuple(note["at"]), note.get("rot", -1.5))]
        else:
            xl, xr, xc = SAFE[0] + 12, SAFE[2] - nw - 12, (SAFE[0] + SAFE[2] - nw) / 2
            yt, yb, ym = SAFE[1] + 22, SAFE[3] - nh - 12, (SAFE[1] + SAFE[3] - nh) / 2
            cands = [((xl, yb), -1.5), ((xr, yb), 1.5), ((xc, yb), -1), ((xl, ym), -1.5), ((xr, ym), 1.5),
                     ((xl, yt), -1.5), ((xr, yt), 1.5), ((xc, yt), 1)]
        cl = []
        for ci, ((x, y), rot) in enumerate(cands):
            r = (x, y - 12, x + nw, y + nh + 3)
            cl.append(dict(rects=[r], payload=(x, y, rot, nl), static=ci * 3 + _static_cost("box", [r], None, icons, ray_pts, soft)))
        IT.add("box", "note", cl)
    # 나침반 (해 지는 쪽 화살표 · 글 포함)
    def rose_rect(cx_, cy_):
        sx, sy = cx_ + vb[0] * 92, cy_ + vb[1] * 92
        tw2 = text_w(f"해 지는 쪽 {bearing}°", "hand", 24) / 2
        xs = [cx_ - 48, cx_ + 48, sx - 12, sx + 12, sx - 4 - tw2, sx - 4 + tw2]
        ys = [cy_ - 76, cy_ + 48, sy - 12, sy + 12, sy + 36 - 20, sy + 36 + 6]
        return (min(xs), min(ys), max(xs), max(ys))
    if "rose" in L: rc = [tuple(L["rose"])]
    else:
        rc = []
        for (cx_, cy_) in [(890, 1080), (180, 1080), (890, 330), (180, 330), (540, 1080)]:
            r = rose_rect(cx_, cy_)
            dx_ = max(0, SAFE[0] - r[0]) - max(0, r[2] - SAFE[2]); dy_ = max(0, SAFE[1] - r[1]) - max(0, r[3] - SAFE[3])
            rc.append((cx_ + dx_, cy_ + dy_))
    cl = []
    for ci, (cx_, cy_) in enumerate(rc):
        r = rose_rect(cx_, cy_)
        cl.append(dict(rects=[r], payload=(cx_, cy_), static=ci * 5 + _static_cost("box", [r], None, icons, ray_pts, soft)))
    IT.add("box", "rose", cl)
    # 장소 라벨 — 주인 아이콘에서 멀수록 · 남의 아이콘에 더 가까울수록 비싸다
    order = sorted(keys, key=lambda k: -len(places[k].get("lines", [])))
    for k in order:
        v = places[k]; x, y = pos[k]; ib = icons[k]
        if "lab" in v:
            lb = v["lab"]; cand = [(x + lb[0], y + lb[1], lb[2], 0)]
        else:
            bw, bh = label_size(v); cand = []
            for gi, gap in enumerate(LABEL_GAPS):
                gb = gi * 20
                cand += [
                    (ib[2] + gap, y - bh / 2 + 30, "start", 0 + gb), (ib[0] - gap, y - bh / 2 + 30, "end", 1 + gb),
                    (x, ib[3] + gap + 26, "middle", 2 + gb), (x, ib[1] - gap - bh + 34, "middle", 3 + gb),
                    (x - 14, ib[3] + gap + 28, "start", 4 + gb), (x + 14, ib[3] + gap + 28, "end", 4 + gb),
                    (x - 14, ib[1] - gap - bh + 30, "start", 5 + gb), (x + 14, ib[1] - gap - bh + 30, "end", 5 + gb),
                    (ib[2] + gap, y - 8, "start", 6 + gb), (ib[0] - gap, y - 8, "end", 6 + gb),
                    (ib[2] + gap, y - bh + 44, "start", 6 + gb), (ib[0] - gap, y - bh + 44, "end", 6 + gb),
                ]
        cl = []
        others = [ob for kk, ob in icons.items() if kk != k]
        shp = label_shape(v)
        all_rects = [label_rects(v, lx, ly, anc, shp) for (lx, ly, anc, base) in cand]
        stat = _static_many("lab", all_rects, k, icons, ray_pts, soft)
        for ci_, (lx, ly, anc, base) in enumerate(cand):
            rects = all_rects[ci_]
            d_own = r_dist(r_union(rects), ib)
            nm = rects[0]; dn = r_dist(nm, ib); do = min((r_dist(nm, ob) for ob in others), default=1e9)
            c = base + float(stat[ci_])
            if "lab" not in v:
                c += 7 * max(0.0, d_own - 14)
                if do + 6 < dn: c += 600                  # 이름이 남의 아이콘에 더 가깝다 → 엉뚱한 곳을 가리킴
                if d_own > LABEL_FAR: c += 2000
            cl.append(dict(rects=rects, payload=(lx, ly, anc), static=c, d_own=d_own, d_name=dn, d_other=do))
        IT.add("lab", k, cl)
    # 선 라벨 (굽힘 후보마다 만들고, 제 굽힘과 맞는 것만 싸다) — 제 선에서 멀수록 비싸다
    seg_items = {}
    for i, sg in enumerate(segs):
        cand = []
        for o in seg_opts[i]:
            a2, m, b2 = o["a2"], o["m"], o["b2"]; bi = o["bi"] if len(seg_opts[i]) > 1 else None
            if "at" in sg:
                cand = [(sg["at"][0], sg["at"][1], sg.get("anchor", "middle"), 0, None, o["bi"])]; break
            if "lo" in sg:
                mid = qbez(a2, m, b2, .5)
                cand.append((mid[0] + sg["lo"][0], mid[1] + sg["lo"][1], sg.get("anchor", "middle"), 0, bi, o["bi"])); continue
            wl = 30 + text_w(sg["label"], "body", 21, True)
            for ti, t in enumerate(SEG_TS):
                c0 = qbez(a2, m, b2, t); tx, ty = qtan(a2, m, b2, t); nx, ny = -ty, tx
                ext = abs(nx) * wl / 2 + abs(ny) * 14
                for gi, gap in enumerate(SEG_GAPS):
                    for sgn in (1, -1):
                        cxp, cyp = c0[0] + sgn * nx * (ext + gap), c0[1] + sgn * ny * (ext + gap)
                        cand.append((cxp, cyp + 8, "middle", ti * 6 + gi * 5 + (0 if sgn > 0 else 1), bi, o["bi"]))
        hand = "at" in sg or "lo" in sg
        cl = []
        rr = [seg_label_rect(sg["label"], x, y, anc)[0] for (x, y, anc, _b, _bi, _o) in cand]
        obis = np.asarray([c_[5] for c_ in cand]); dl = np.zeros(len(cand))
        for ob in sorted(set(obis.tolist())):
            mk = obis == ob
            dl[mk] = _rect_pts_d(np.asarray(rr, float)[mk], seg_opts[i][ob]["pts"])
        stat = _static_many("seg", [[r] for r in rr], None, icons, ray_pts, soft)
        for ci_, (x, y, anc, base, bi, obi) in enumerate(cand):
            r = rr[ci_]; d_line = float(dl[ci_])
            c = base + float(stat[ci_])
            if not hand:
                c += 4 * max(0.0, d_line - 8)
                if d_line > SEG_FAR: c += 2000
            cl.append(dict(rects=[r], payload=(x, y, anc), bi=bi, static=c, d_line=d_line))
        seg_items[i] = IT.add("seg", i, cl)
    # 선 라벨이 남의 선에 더 가까우면 그 선의 라벨로 읽힌다 → 짝 비용
    for i, si in seg_items.items():
        if "at" in segs[i] or "lo" in segs[i]: continue
        cds = IT.items[si]["cands"]
        R = np.asarray([cd["rects"][0] for cd in cds], float); own = np.asarray([cd["d_line"] for cd in cds])
        for j, cj in curve_item.items():
            if j == i: continue
            P = np.asarray([o["pts"] for o in seg_opts[j]], float)            # (m, k, 2)
            d = _rect_pts_d(R, P)                                             # (n, m)
            pen = np.where(d + AMBIG_EPS < own[:, None], 1500.0, 0.0)
            if pen.any(): IT.extra.append((si, cj, pen))
    # 동선이 글 칸을 지나가면(제 선 · 남의 선 모두) 글이 잘린다 → 짝 비용
    txt_items = [ii for ii, it in enumerate(IT.items) if it["kind"] in ("lab", "seg")]
    cseg = {}
    for j in curve_item:                                   # 굽힘 후보마다 꺾은선 → 선분 (시작, 끝, 굽힘 번호)
        P = np.asarray([o["pts"] for o in seg_opts[j]], float)
        cseg[j] = (P[:, :-1].reshape(-1, 2), P[:, 1:].reshape(-1, 2), np.repeat(np.arange(len(P)), P.shape[1] - 1))
    for ii in txt_items:
        it = IT.items[ii]; cds = it["cands"]
        Rs = np.asarray([_ink(r) for cd in cds for r in cd["rects"]], float)
        cid = np.repeat(np.arange(len(cds)), [len(cd["rects"]) for cd in cds])
        for j, cj in curve_item.items():
            A_, B_, bid = cseg[j]
            si, ri = _seg_rect_pairs(A_, B_, Rs)
            if not len(si): continue
            pen = np.zeros((len(cds), len(seg_opts[j])))
            pen[cid[ri], bid[si]] = float(W_CROSS)
            IT.extra.append((ii, cj, pen))
    # 장소 이름 ↔ 주인 아이콘 사이에 남의 글(장소 라벨 · 선 라벨 · 상자)이 끼면 주인이 흐려진다 → 짝 비용
    for ii in [ii for ii, it in enumerate(IT.items) if it["kind"] == "lab" and "lab" not in places[it["key"]]]:
        it = IT.items[ii]; ib = icons[it["key"]]
        links = [ln for cd in it["cands"] for ln in _name_link(cd["rects"], ib)]
        A_ = np.asarray([a for a, _b in links], float); B_ = np.asarray([b for _a, b in links], float)
        lid = np.repeat(np.arange(len(it["cands"])), 3)
        for jj, jt in enumerate(IT.items):
            if jj == ii or jt["kind"] not in ("lab", "seg", "box"): continue
            Rj = np.asarray([_shrink(r) for cd in jt["cands"] for r in cd["rects"]], float)
            cid = np.repeat(np.arange(len(jt["cands"])), [len(cd["rects"]) for cd in jt["cands"]])
            si, ri = _seg_rect_pairs(A_, B_, Rj)
            if not len(si): continue
            pen = np.zeros((len(it["cands"]), len(jt["cands"])))
            pen[lid[si], cid[ri]] = 1.0
            IT.extra.append((ii, jj, np.where(pen > 0, float(W_BETWEEN), 0.0)))
    # 번호 동그라미
    for k in keys:
        v = places[k]
        if not v.get("no"): continue
        x, y = pos[k]; ib = icons[k]
        if "bo" in v: cand = [(x + v["bo"][0], y + v["bo"][1], 0)]
        else:
            cand = [(ib[0] + 4, ib[1] + 4, 0), (ib[2] - 4, ib[1] + 4, 3), (ib[0] + 4, ib[3] - 4, 6), (ib[2] - 4, ib[3] - 4, 9),
                    (ib[0] - 10, y, 12), (ib[2] + 10, y, 12), (x, ib[1] - 12, 14)]
        cl = []
        for (bx, by, base) in cand:
            r = (bx - 18, by - 18, bx + 18, by + 18)
            cl.append(dict(rects=[r], payload=(bx, by), static=base + _static_cost("badge", [r], k, icons, ray_pts, soft)))
        IT.add("badge", k, cl)
    cost = IT.solve()
    picks = {(it["kind"] if it["kind"] != "box" else it["key"], it["key"]): it["cands"][it["pick"]]["payload"] for it in IT.items}
    geo_segs = [picks[("curve", i)] for i in range(len(segs))]
    edge = [picks[(f"orient{oi}", f"orient{oi}")] for (oi, _o, _x, _y) in orient_edge]
    return dict(pj=pj, p=p, pos=pos, icons=icons, segs=geo_segs, picks=picks, orient=orient_draw, orient_edge=edge,
                orient_state=orient_state, nudged=nudged, bearing=bearing, vb=vb, items=IT.items, auto_S=auto_S,
                soft=soft, mtscale=mtscale), cost


_CACHE = {}
_CACHE_MAX = 64


def layout(spec, geo):
    """자동 배치: 축척(줄임)과 거리 압축(p)을 몇 단계 바꿔 가며 가장 덜 겹치는 판을 고른다(결정적).
    같은 (spec, geo)는 한 프로세스 안에서 캐시한다(같은 판 다시 찍기 · 보고서 = 0초)."""
    validate_spec(spec)
    # spec_hash는 sort_keys라 places 순서를 못 본다. 순서는 배치에 영향을 주므로(첫 숙소 = 중심 · 풀이 순서) 키에 넣는다
    # → 같은 spec이면 늘 같은 판, 순서만 다른 spec이 서로의 캐시를 받지 않는다(호출 순서와 무관).
    ck = (spec_hash(spec), tuple(spec["places"]), spec_hash(geo))
    if ck in _CACHE: return _CACHE[ck]
    L = spec.get("layout", {}) or {}
    if all(k in L for k in ("cx", "cy", "S")): tries = [(1.0, 1.0, 10)]
    elif "p" in L: tries = [(s_, 1.0, rm) for (rm, _k, s_) in AUTO_TRIES if _k == 1.0] or [(1.0, 1.0, SEG_ROOM)]
    else: tries = [(s_, k_, rm) for (rm, k_, s_) in AUTO_TRIES]
    best = None; t0 = time.perf_counter(); timed_out = False
    for s, k, rm in tries:
        if best is not None and time.perf_counter() - t0 > LAYOUT_BUDGET_S:
            timed_out = True; break               # 시간 예산 — 그때까지 가장 나은 판
        lay, cost = _layout(spec, geo, s, k, rm)
        total = cost + (1 - s) * 400 + (1 - k) * 300
        key = (len(hard_collisions(lay)) if len(tries) > 1 else 0, total)     # 출판을 막는 문제가 적은 판이 먼저
        if best is None or key < best[0]: best = (key, lay, cost)
        if key[0] == 0: break                     # 정해진 순서에서 처음 깨끗한 판 = 답 (결정적 · 시간 절약)
    lay = best[1]; lay["cost"] = best[2]; lay["timed_out"] = timed_out
    if len(_CACHE) >= _CACHE_MAX: _CACHE.pop(next(iter(_CACHE)))
    _CACHE[ck] = lay
    return lay


def collisions(lay):
    """검사용 목록. 종류:
      overlap 글 칸끼리 겹침 · outside 창 밖 · icon 글이 아이콘을 덮음 / 동선이 남의 아이콘을 지남(curve)
      line    동선이 글 칸 둘레(3px)를 스침 · soft 글이 강 이름 · 산 이름 · 표지물을 덮음
      cross   동선(제 것 · 남의 것)이 글 칸 안을 지나감 — 글이 선에 잘림
      far     장소 라벨이 주인 아이콘에서 LABEL_FAR 넘게 · 선 라벨이 제 선에서 SEG_FAR 넘게 떨어짐
      ambig   장소 이름이 남의 아이콘에 더 가깝다 · 선 라벨이 남의 선에 조금이라도(AMBIG_EPS) 더 가깝다
      between 장소 이름과 주인 아이콘 사이에 남의 글이 끼어 있다"""
    out = []
    its = lay["items"]
    soft = lay.get("soft", [])
    curves = {it["key"]: it["cands"][it["pick"]]["payload"] for it in its if it["kind"] == "curve"}
    for i, a in enumerate(its):
        cd = a["cands"][a["pick"]]
        if a["kind"] == "curve":
            o = cd["payload"]
            for k, ib in lay["icons"].items():
                if k not in (o["a"], o["b"]) and any(pt_in(q, ib) for q in o["pts"]): out.append(("icon", "curve", a["key"], k))
            continue
        ra = cd["rects"]
        for r in ra:
            if r_out(r, (WIN[0], 200, WIN[2], WIN[3]) if a["kind"] == "box" else SAFE) > 1: out.append(("outside", a["kind"], a["key"]))
            for k, ib in lay["icons"].items():
                if a["kind"] == "badge" and k == a["key"]: continue
                if r_ov(r, ib) > 4: out.append(("icon", a["kind"], a["key"], k))
            if a["kind"] in ("lab", "seg") and any(pt_in(q, r_pad(r, 3)) for gs in lay["segs"] for q in gs["pts"]):
                out.append(("line", a["kind"], a["key"]))
            if a["kind"] in ("lab", "seg"):
                for j, o in curves.items():
                    if poly_hits(o["pts"], [_ink(r)])[0]: out.append(("cross", a["kind"], a["key"], j))
        if a["kind"] in ("lab", "seg", "badge"):
            for nm in _soft_hits(ra, soft): out.append(("soft", a["kind"], a["key"], nm))
        if a["kind"] == "lab":
            ib = lay["icons"][a["key"]]; d_own = r_dist(r_union(ra), ib)
            if d_own > LABEL_FAR: out.append(("far", "lab", a["key"], round(d_own)))
            nm = ra[0]; dn = r_dist(nm, ib)
            for k, ob in lay["icons"].items():
                if k != a["key"] and r_dist(nm, ob) + 6 < dn: out.append(("ambig", "lab", a["key"], k))
            lk = _name_link(ra, ib)
            for b in its:
                if b is a or b["kind"] not in ("lab", "seg", "box"): continue
                rbs = [_shrink(r) for r in b["cands"][b["pick"]]["rects"]]
                if _seg_rect_hit([x for x, _y in lk], [y for _x, y in lk], rbs).any():
                    out.append(("between", "lab", a["key"], b["kind"], b["key"]))
        if a["kind"] == "seg":
            own = curves[a["key"]]["pts"]
            d = float(_rect_pts_d([ra[0]], own)[0])
            if d > SEG_FAR: out.append(("far", "seg", a["key"], round(d)))
            for j, o in curves.items():
                if j != a["key"] and float(_rect_pts_d([ra[0]], o["pts"])[0]) + AMBIG_EPS < d:
                    out.append(("ambig", "seg", a["key"], j))
        for b in its[i + 1:]:
            if b["kind"] == "curve": continue
            rb = b["cands"][b["pick"]]["rects"]
            if any(r_ov(x, y) > 4 for x in ra for y in rb):
                out.append(("overlap", a["kind"], a["key"], b["kind"], b["key"]))
    return sorted(set(out), key=str)


HARD = ("overlap", "outside", "far", "ambig", "cross", "between")


def hard_collisions(lay):
    """출판을 막아야 하는 것: 글끼리 겹침 · 창 밖 · 글이 아이콘을 덮음 · 라벨이 멀거나 엉뚱한 곳을 가리킴 ·
    동선이 글을 가로지름 · 이름과 주인 아이콘 사이에 남의 글"""
    return [c for c in collisions(lay) if c[0] in HARD or (c[0] == "icon" and c[1] != "curve")]


def report(lay):
    """배치 보고서(JSON으로 쓸 수 있는 값만)"""
    its = lay["items"]
    lab = {it["key"]: round(it["cands"][it["pick"]].get("d_own", 0.0), 1) for it in its if it["kind"] == "lab"}
    seg = {str(it["key"]): round(it["cands"][it["pick"]].get("d_line", 0.0), 1) for it in its if it["kind"] == "seg"}
    return dict(p=round(lay["p"], 3), S=round(lay["pj"].S, 1), cost=round(lay.get("cost", 0.0), 1),
                collisions=[list(c) for c in collisions(lay)], hard=[list(c) for c in hard_collisions(lay)],
                nudged=lay["nudged"], orient=lay.get("orient_state", []), label_dist=lab, seg_label_dist=seg)


# ---------------------------------------------------------------- 그리기
def build(spec, geo, return_layout=False):
    """MapSpec → SVG 문자열. 규격에 안 맞으면 SpecError(ValueError)."""
    validate_spec(spec)
    P = spec["id"]
    if not _ID.match(str(P)): P = "map-" + spec_hash(spec)[:10]
    h = spec_hash(spec)
    seed = spec.get("seed", int(h[:8], 16))
    rnd = random.Random(seed)
    if "texture_seed" in spec: tsd = random.Random(spec["texture_seed"]); ts = [tsd.randint(1, 999) for _ in range(6)]
    elif "seed" in spec: ts = list(MAP_TEXTURE_SEEDS)                   # 손으로 맞춘 판 = 원래 질감
    else: ts = [int(h[8 + i * 4: 12 + i * 4], 16) % 997 + 1 for i in range(6)]
    places = spec["places"]; keys = list(places); L = spec.get("layout", {}) or {}
    lay = layout(spec, geo)
    pj, pos, picks, p = lay["pj"], lay["pos"], lay["picks"], lay["p"]
    bearing, vb = lay["bearing"], lay["vb"]
    ppk2 = pj.ppk(2.0); ppk5 = pj.ppk(5.0)
    rw = L.get("rw", max(16, min(34, 10 + .22 * ppk2)))
    mtscale = lay["mtscale"]
    out = []; A = out.append
    title = spec.get("title") or f'{spec["track"]} · {spec["date_line"]} 그림 지도 — {spec["head"]}'
    if spec.get("desc"): desc = spec["desc"]
    else:
        st = [k for k in keys if places[k].get("cat") == "stay"]
        # 실제 출발점 = 첫 선의 출발지(없으면 첫 장소). 같은 곳을 여러 번 지나면 n번째 방문엔 그곳의 n번째 시각 줄 —
        # 시각 줄이 모자라면 시각을 붙이지 않는다(체크인 시각이 마지막 귀환에 다시 붙지 않게).
        times = {k: [t for t, _ in places[k].get("lines", []) if t] for k in keys}
        seen = {}
        start = spec["segs"][0]["a"] if spec["segs"] else keys[0]
        seen[start] = 1
        # 출발지를 다시 지나지 않으면 그곳의 마지막 시각 줄이 떠나는 때(아침 → 체크아웃 → 출발), 다시 오면 첫 줄
        again = any(sg["b"] == start for sg in spec["segs"])
        st0 = (times[start][0] if again else times[start][-1]) if times[start] else ""
        parts = []
        for sg in spec["segs"]:
            k = sg["b"]; i = seen.get(k, 0); seen[k] = i + 1
            tm = times[k][i] if i < len(times[k]) else ""
            parts.append(f'{sg["label"]} → {places[k]["name"]}' + (f"({tm})" if tm else ""))
        desc = ((f'{places[st[0]]["name"]} 중심 지도. ' if st else "") + f'{places[start]["name"]}' + (f"({st0})" if st0 else "")
                + " 출발 → " + " → ".join(parts) + ".")
    A(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-labelledby="{P}-t {P}-d" id="{P}">')
    A(f'<title id="{P}-t">{esc(title)}</title>')
    A(f'<desc id="{P}-d">{esc(desc)}</desc>')
    A(style_block(P))
    A("<defs>" + defs(P, ts))
    A(f'<mask id="{P}-win" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}"><rect x="46" y="226" width="908" height="944" rx="30" fill="#fff" filter="url(#{P}-edgefade)"/></mask>')
    A(f'<clipPath id="{P}-clip"><rect x="20" y="200" width="960" height="990"/></clipPath>')
    # 동선 타이밍 · 마스크
    t = 0.6; seg_masks = []; timing = []
    for i, sg in enumerate(spec["segs"]):
        gs = lay["segs"][i]; a2, m, b2 = gs["a2"], gs["m"], gs["b2"]
        d = f"M{a2[0]:.1f} {a2[1]:.1f} Q{m[0]:.1f} {m[1]:.1f} {b2[0]:.1f} {b2[1]:.1f}"
        ex, ey = b2[0] - m[0], b2[1] - m[1]; el = math.hypot(ex, ey) or 1.0
        dur = max(0.9, min(2.2, gs["L"] / 260))
        seg_masks.append(f'<mask id="{P}-m{i}" maskUnits="userSpaceOnUse" x="0" y="0" width="{W}" height="{H}"><path d="{d}" pathLength="1" class="draw" style="--d:{t:.2f}s;--dur:{dur:.2f}s" fill="none" stroke="#fff" stroke-width="22" stroke-linecap="round"/></mask>')
        timing.append(dict(d=d, t=t, dur=dur, end=(b2, ex / el, ey / el)))
        t += dur + 0.35
    A("".join(seg_masks)); A("</defs>")
    # 장소 등장 시각
    pt_ = {}
    for i, sg in enumerate(spec["segs"]):
        pt_.setdefault(sg["a"], .2 if i == 0 else timing[i]["t"] - .2)
        pt_.setdefault(sg["b"], timing[i]["t"] + timing[i]["dur"] - .2)
    ptime = {k: places[k].get("t", pt_.get(k, .2)) for k in keys}

    # 종이
    A(f'<rect class="paper" width="{W}" height="{H}" fill="{PAPER}"/>')
    A(f'<rect class="fib" width="{W}" height="{H}" filter="url(#{P}-fiber)" opacity=".55"/>')
    # 지형
    A(f'<g mask="url(#{P}-win)" clip-path="url(#{P}-clip)">')
    A(f'<rect x="20" y="200" width="960" height="990" fill="#EFE4D0" opacity=".7"/>')
    if geo.get("coast"):
        coast = thin([pj(*q) for q in densify(geo["coast"], 0.003)], 5)
        sea_d = cr_path(coast, jit=1.2, rnd=rnd)
        north = geo.get("sea", "north") == "north"
        far = -3000 if north else 4400
        sea_fill = sea_d + f" L4000 {coast[-1][1]:.0f} L4000 {far} L-4000 {far} L-4000 {coast[0][1]:.0f} Z"
        A(f'<path d="{sea_fill}" fill="url(#{P}-sea)" filter="url(#{P}-wc-bleed)"/>')
        A(f'<path d="{sea_d}" fill="none" stroke="{INK}" stroke-width="2.2" stroke-linecap="round" filter="url(#{P}-pen)" opacity=".85"/>')
        for j in range(0, len(coast) - 3, 3):
            x, y = coast[j]; x2, y2 = coast[j + 2]
            if not (20 < x < 980 and 200 < y < 1190): continue
            vx, vy = x2 - x, y2 - y; vl = math.hypot(vx, vy) or 1
            nx, ny = vy / vl, -vx / vl
            if (ny > 0) == north: nx, ny = -nx, -ny
            for k in (1, 2):
                off = 12 * k + rnd.uniform(-3, 3)
                px, py = x + nx * off, y + ny * off
                A(f'<path d="M{px - vx*.4:.1f} {py - vy*.4:.1f} q{vx*.2 + nx*4:.1f} {vy*.2 + ny*4:.1f} {vx*.4:.1f} {vy*.4:.1f}" fill="none" stroke="{SILT}" stroke-width="1.4" opacity="{.55 - k*.12:.2f}"/>')
    pnames = set(spec.get("peaknames", L.get("peaknames", [])) or [])
    for pk in geo.get("peaks", []):
        x, y = pj(*pk["ll"]); hh = pk.get("h", .6)
        if not (-200 < x < 1200 and 0 < y < 1400): continue
        sc = mtscale * (0.75 + 0.55 * hh)
        w_, h_ = 120 * sc, 70 * sc * (0.6 + hh * 0.6)
        pts = [(x - w_, y + h_ * .35), (x - w_ * .55, y - h_ * .2), (x - w_ * .2, y - h_ * .55), (x, y - h_),
               (x + w_ * .25, y - h_ * .6), (x + w_ * .6, y - h_ * .25), (x + w_, y + h_ * .35)]
        A(f'<path d="{cr_path(pts, jit=3, rnd=rnd)} Z" fill="url(#{P}-mt)" filter="url(#{P}-wc-bleed)" opacity=".8"/>')
        A(f'<path d="{cr_path(pts[1:-1], jit=2, rnd=rnd)}" fill="none" stroke="{INK}" stroke-width="1.8" opacity=".75" filter="url(#{P}-pen)"/>')
        A(f'<path d="{cr_path(pts[2:-2], jit=1, rnd=rnd)}" fill="none" stroke="{GOLD}" stroke-width="1.6" opacity=".7" transform="translate(2 3)"/>')
        if pk["name"] in pnames:
            A(f'<text x="{x:.0f}" y="{y + h_*.35 + 26:.0f}" text-anchor="middle" class="f-kai" font-size="22" fill="{INK}" opacity=".6">{esc(pk["name"])}</text>')
    for rv in geo.get("rivers", []):
        wid = rw * rv.get("width", 1.0)
        rp = thin([pj(*q) for q in densify(rv["pts"], 0.0015)], 5)
        d = cr_path(rp, jit=0.8, rnd=rnd)
        A(f'<path d="{d}" fill="none" stroke="{SILT}" stroke-width="{wid:.0f}" stroke-linecap="round" opacity=".5" filter="url(#{P}-wc-bleed)"/>')
        A(f'<path d="{d}" fill="none" stroke="#9DB3B3" stroke-width="{wid*.45:.0f}" stroke-linecap="round" opacity=".55"/>')
        A(f'<path d="{d}" fill="none" stroke="{TANG}" stroke-width="2" stroke-dasharray="14 30" opacity=".8" class="shim"/>')
    for rn in spec.get("rivernames", []):
        x, y = pj(*rn["ll"]); rot = rn.get("rot", 0)
        A(f'<text x="{x:.0f}" y="{y:.0f}" transform="rotate({rot} {x:.0f} {y:.0f})" class="f-kai" font-size="24" fill="{SILT}" opacity=".9">{esc(rn["text"])}</text>')
    city = L["city"] if "city" in L else None
    if "city" not in L and geo.get("city"):
        cg = geo["city"]; r = pj.S * cg.get("r_km", 3.0) ** pj.p
        city = [min(r, 420), min(r, 420) * cg.get("ry", .77)]
    if city:
        cll = geo.get("city", {}).get("ll", [25.045, 121.535])
        cx_, cy_ = pj(*cll)
        A(f'<ellipse cx="{cx_:.0f}" cy="{cy_:.0f}" rx="{city[0]:.0f}" ry="{city[1]:.0f}" fill="{DUSK}" opacity=".07" filter="url(#{P}-wc-bleed)"/>')
        A(f'<ellipse cx="{cx_:.0f}" cy="{cy_:.0f}" rx="{city[0]:.0f}" ry="{city[1]:.0f}" fill="url(#{P}-dots)" filter="url(#{P}-wc-bleed)" opacity="1"/>')
    A('</g>')
    # 표지물
    for (o, x, y, lx, ly) in lay["orient"]:
        A(g(x, y, 0.9, ICONS[icon_of(o.get("icon", "pin"))](P, INK)))
        A(f'<text x="{lx:.0f}" y="{ly:.0f}" text-anchor="middle" class="f-hand halo-s" font-size="24" fill="{INK}" opacity=".7">{esc(o.get("label", ""))}</text>')
    # 표지물이 창 밖 → 가장자리 화살표(그쪽 방향) + 이름 + 거리
    for e in lay.get("orient_edge", []):
        ex, ey, dx, dy = e["ex"], e["ey"], e["dx"], e["dy"]; px, py = -dy, dx
        A(f'<g><path d="M{ex - dx*40:.1f} {ey - dy*40:.1f} L{ex:.1f} {ey:.1f}" stroke="{INK}" stroke-width="3" stroke-linecap="round" stroke-dasharray="4 6"/>'
          f'<path d="M{ex - dx*15 + px*10:.1f} {ey - dy*15 + py*10:.1f} L{ex:.1f} {ey:.1f} L{ex - dx*15 - px*10:.1f} {ey - dy*15 - py*10:.1f}" fill="none" stroke="{INK}" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
          f'<text x="{e["lx"]:.0f}" y="{e["ly"]:.0f}" text-anchor="{e["anc"]}" class="f-hand halo-s" font-size="{EDGE_FS[0]}" fill="{INK}">{esc(e["label"])}</text>'
          f'<text x="{e["lx"]:.0f}" y="{e["ly"] + 24:.0f}" text-anchor="{e["anc"]}" class="f-body halo-s" font-size="{EDGE_FS[1]}" font-weight="600" fill="{INK}">{esc(e["sub"])}</text></g>')
    # 일몰 광선
    for k in keys:
        if places[k].get("sun"):
            x, y = pos[k]; vx, vy = vb
            A(f'<circle cx="{x + vx*95:.0f}" cy="{y + vy*95:.0f}" r="60" fill="url(#{P}-sunglow)"/>')
            for off in (-14, 0, 14):
                bb = math.radians(bearing + off * .6); wx, wy = math.sin(bb), -math.cos(bb)
                A(f'<path d="M{x + wx*48:.0f} {y + wy*48:.0f} L{x + wx*130:.0f} {y + wy*130:.0f}" stroke="{GOLD}" stroke-width="{3 if off == 0 else 1.6}" stroke-dasharray="{"" if off == 0 else "5 6"}" stroke-linecap="round" opacity=".95"/>')
            A(f'<circle cx="{x + vx*142:.0f}" cy="{y + vy*142:.0f}" r="13" fill="{ROE}" class="sunpulse"/>')
            A(f'<circle cx="{x + vx*142:.0f}" cy="{y + vy*142:.0f}" r="19" fill="none" stroke="{GOLD}" stroke-width="1.6"/>')
    # 숙소 옮김
    moves = spec.get("stay_move")
    if moves is None:
        st = [k for k in keys if places[k].get("cat") == "stay"]
        moves = [[st[0], st[-1]]] if len(st) >= 2 and st[0] != st[-1] else []
    for mv in moves:
        a, b = pos[mv[0]], pos[mv[1]]
        if len(mv) >= 4: ox, oy = mv[2], mv[3]
        else:
            dx, dy = b[0] - a[0], b[1] - a[1]; ox, oy = -dy * .15, dx * .15
        A(f'<path d="M{a[0]:.0f} {a[1]:.0f} Q{(a[0]+b[0])/2 + ox:.0f} {(a[1]+b[1])/2 + oy:.0f} {b[0]:.0f} {b[1]:.0f}" fill="none" stroke="{BRICK}" stroke-width="16" opacity=".16" stroke-linecap="round"/>')
    # 동선
    for i, sg in enumerate(spec["segs"]):
        tm = timing[i]; d = tm["d"]
        if _is_long(sg):
            A(f'<g mask="url(#{P}-m{i})"><path d="{d}" fill="none" stroke="{PAPER}" stroke-width="9" stroke-linecap="round" opacity=".8"/>'
              f'<path d="{d}" fill="none" stroke="{INK}" stroke-width="4.6" stroke-linecap="round" filter="url(#{P}-pen)"/>'
              f'<path d="{d}" fill="none" stroke="{GOLD}" stroke-width="1.6" stroke-linecap="round" transform="translate(1.5 2)" opacity=".9"/></g>')
            (bx, by), ex, ey = tm["end"]; px, py = -ey, ex
            ah = f"M{bx - ex*20 + px*11:.1f} {by - ey*20 + py*11:.1f} L{bx:.1f} {by:.1f} L{bx - ex*20 - px*11:.1f} {by - ey*20 - py*11:.1f}"
            A(f'<path d="{ah}" fill="none" stroke="{INK}" stroke-width="4.4" stroke-linecap="round" stroke-linejoin="round" class="pop" style="--d:{tm["t"] + tm["dur"] - .1:.2f}s"/>')
        else:
            A(f'<g mask="url(#{P}-m{i})"><path d="{d}" fill="none" stroke="{INK}" stroke-width="3.6" stroke-dasharray="1 9" stroke-linecap="round"/></g>')
    for i, sg in enumerate(spec["segs"]):
        tm = timing[i]; x, y, anc = picks[("seg", i)]
        r, left = seg_label_rect(sg["label"], x, y, anc)
        icx = left + 12
        A(f'<g class="pop" style="--d:{tm["t"] + tm["dur"]*.5:.2f}s">')
        A(mode_icon(sg.get("mode", "car"), icx, y - 7))
        A(f'<text x="{icx + 18:.0f}" y="{y:.0f}" class="f-body halo-s" font-size="21" font-weight="600" fill="{INK}">{esc(sg["label"])}</text>')
        A('</g>')
    # 장소
    for k in keys:
        v = places[k]; x, y = pos[k]
        col = CAT.get(v.get("cat"), BRICK)
        A(g(x, y, v.get("s", 1.0), ICONS[icon_of(v.get("icon", "pin"))](P, col), f'class="pop" style="--d:{ptime[k]:.2f}s"'))
    for k in keys:
        v = places[k]; col = CAT.get(v.get("cat"), BRICK)
        if v.get("no"):
            bx, by = picks[("badge", k)]
            A(f'<g class="pop" style="--d:{ptime[k]:.2f}s"><circle cx="{bx:.0f}" cy="{by:.0f}" r="17" fill="{col}" stroke="{PAPER}" stroke-width="3"/>'
              f'<text x="{bx:.0f}" y="{by + 7:.0f}" text-anchor="middle" class="f-lat" font-size="21" font-weight="700" fill="{TANG}">{esc(v["no"])}</text></g>')
        lx, ly, anc = picks[("lab", k)]
        A(f'<g class="pop" style="--d:{ptime[k] + .15:.2f}s">')
        zh = v.get("zh", "")
        A(f'<text x="{lx:.0f}" y="{ly:.0f}" text-anchor="{anc}" class="halo"><tspan class="f-hand" font-size="38" fill="{INK}">{esc(v["name"])}</tspan>'
          + (f'<tspan class="f-kai" font-size="22" fill="{col}" dx="8">{esc(zh)}</tspan>' if zh else "") + '</text>')
        yy = ly + 31
        for tm_, act in v.get("lines", []):
            if tm_:
                A(f'<text x="{lx:.0f}" y="{yy:.0f}" text-anchor="{anc}" class="halo-s"><tspan class="f-lat" font-size="24" font-weight="700" fill="{GOLDDK}">{esc(tm_)}</tspan><tspan class="f-body" font-size="20" fill="{INK}" dx="8">{esc(act)}</tspan></text>')
            else:
                A(f'<text x="{lx:.0f}" y="{yy:.0f}" text-anchor="{anc}" class="f-body halo-s" font-size="19" fill="{INK}" opacity=".85">{esc(act)}</text>')
            yy += 27
        A('</g>')
    # 머리
    A(f'<text x="52" y="66" class="f-lat" font-size="22" letter-spacing="5" fill="{BRICK}">{esc(spec["track"])}</text>')
    A(f'<text x="52" y="118" class="f-kr" font-size="44" font-weight="700" fill="{INK}">{esc(spec["head"])}</text>')
    A(f'<text x="52" y="160" class="f-hand" font-size="32" fill="{INK}" opacity=".85">{esc(spec["relay"])}</text>')
    sun = spec.get("sun", ["", ""])
    A(f'<g transform="translate(948 40)">'
      f'<rect x="-286" y="0" width="286" height="96" rx="6" fill="{NIGHT}" opacity=".92"/>'
      f'<rect x="-280" y="6" width="274" height="84" rx="4" fill="none" stroke="{GOLD}" stroke-width="1.4"/>'
      f'<text x="-143" y="40" text-anchor="middle" class="f-lat" font-size="30" fill="{TANG}"><tspan fill="{GOLD}">☀</tspan> {esc(sun[0])} <tspan fill="{GOLD}" dx="6">☾</tspan> {esc(sun[1])}</text>'
      f'<text x="-143" y="72" text-anchor="middle" class="f-body" font-size="17" fill="{MISC}">일출 · 일몰 — 해 지는 쪽 {bearing:g}°</text></g>')
    A(f'<text x="948" y="166" text-anchor="end" class="f-body" font-size="17" fill="{INK}" opacity=".7">{esc(spec["date_line"])}</text>')
    # 나침반
    cx_, cy_ = picks[("rose", "rose")]; vx, vy = vb
    A(f'<g>'
      f'<circle cx="{cx_:.0f}" cy="{cy_:.0f}" r="46" fill="{PAPER}" opacity=".85"/>'
      f'<circle cx="{cx_:.0f}" cy="{cy_:.0f}" r="46" fill="none" stroke="{INK}" stroke-width="1.4" stroke-dasharray="2 5"/>'
      f'<path d="M{cx_:.0f} {cy_ - 44:.0f}l-9 26h18z" fill="{INK}"/><path d="M{cx_:.0f} {cy_ + 44:.0f}l-6 -22h12z" fill="none" stroke="{INK}" stroke-width="1.4"/>'
      f'<text x="{cx_:.0f}" y="{cy_ - 54:.0f}" text-anchor="middle" class="f-lat" font-size="22" font-weight="700" fill="{INK}">N</text>'
      f'<path d="M{cx_:.0f} {cy_:.0f} L{cx_ + vx*74:.0f} {cy_ + vy*74:.0f}" stroke="{GOLD}" stroke-width="4" stroke-linecap="round"/>'
      f'<path d="M{cx_ + vx*74 + (-vy)*9 - vx*14:.0f} {cy_ + vy*74 + vx*9 - vy*14:.0f} L{cx_ + vx*78:.0f} {cy_ + vy*78:.0f} L{cx_ + vx*74 - (-vy)*9 - vx*14:.0f} {cy_ + vy*74 - vx*9 - vy*14:.0f}" fill="none" stroke="{GOLD}" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>'
      f'<circle cx="{cx_ + vx*92:.0f}" cy="{cy_ + vy*92:.0f}" r="10" fill="{ROE}"/>'
      f'<text x="{cx_ + vx*92 - 4:.0f}" y="{cy_ + vy*92 + 36:.0f}" text-anchor="middle" class="f-hand halo-s" font-size="24" fill="{GOLDDK}">해 지는 쪽 {bearing:g}°</text>'
      f'</g>')
    # 탑승권
    if spec.get("journey"):
        x, y, rot = picks[("journey", "journey")]
        A(ticket(P, x, y, rot, spec["journey"]))
    # 메모 쪽지
    if spec.get("note"):
        nx_, ny_, rot, lines = picks[("note", "note")]
        wmax, hh = note_size(lines)
        A(f'<g class="pop" style="--d:{t:.2f}s"><g transform="translate({nx_:.0f} {ny_:.0f}) rotate({rot})">'
          f'<path d="M0 3 L{wmax:.0f} 0 L{wmax-3:.0f} {hh} L4 {hh+3} Z" fill="{TANG}" opacity=".93" stroke="{INK}" stroke-width="1" stroke-dasharray="3 4"/>'
          f'<rect x="{wmax/2-40:.0f}" y="-12" width="80" height="22" fill="{GOLD}" opacity=".45" transform="rotate(-3 {wmax/2:.0f} 0)"/>')
        for i, l in enumerate(lines):
            A(f'<text x="22" y="{40 + i*30}" class="f-hand" font-size="27" fill="{BRICK if i == 0 else INK}">{esc(l)}</text>')
        A('</g></g>')
    # 범례 + 각주
    ly = 1214
    A(f'<path d="M46 {ly - 24} H954" stroke="{INK}" stroke-width="1" opacity=".35" stroke-dasharray="2 4"/>')
    x = 52
    for cat, txt in [("stay", "숙소·식사"), ("nature", "자연·유적"), ("hub", "공항·교통"), ("sun", "☀ 일몰 장소")]:
        A(f'<circle cx="{x + 10}" cy="{ly}" r="10" fill="{CAT[cat]}"/><text x="{x + 28}" y="{ly + 7}" class="f-body" font-size="19" fill="{INK}">{txt}</text>')
        x += 28 + len(txt) * 19 + 26
    A(f'<path d="M{x} {ly} h52" stroke="{INK}" stroke-width="4.6" stroke-linecap="round"/><path d="M{x+40} {ly-8} l12 8 -12 8" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>'
      f'<text x="{x + 62}" y="{ly + 7}" class="f-body" font-size="19" fill="{INK}">차 15분 이상</text>')
    x += 62 + 120
    A(f'<path d="M{x} {ly} h44" stroke="{INK}" stroke-width="3.6" stroke-dasharray="1 9" stroke-linecap="round"/>'
      f'<text x="{x + 54}" y="{ly + 7}" class="f-body" font-size="19" fill="{INK}">가까운 길</text>')
    foot = spec.get("foot")
    if foot is None:
        foot = [FOOT_RULE_P if p < .98 else FOOT_RULE_1]
        extra = []
        auto_n = [places[k]["name"].replace("★ ", "") for k in lay["nudged"]]
        if auto_n: extra.append("·".join(auto_n) + " — 서로 가까워 떼어 그림")
        if geo.get("foot_src"): extra.append(geo["foot_src"])
        if extra: foot.append(" · ".join(extra))
    else:
        foot = list(foot)
        auto_n = [places[k]["name"].replace("★ ", "") for k in lay["nudged"]]
        if auto_n and not any(n in " ".join(foot) for n in auto_n):
            line = "·".join(auto_n) + " — 서로 가까워 떼어 그림"
            if len(foot) < 3: foot.append(line)
            else: foot[2] = foot[2] + " · " + line
    for i, line in enumerate(foot[:3]):
        A(f'<text x="52" y="{1252 + i*25}" class="f-body" font-size="16.5" fill="{INK}" opacity=".78">{esc(line)}</text>')
    A(f'<rect width="{W}" height="{H}" filter="url(#{P}-press-grain)" opacity=".22" style="mix-blend-mode:multiply" class="fib"/>')
    A(f'<rect class="vig" width="{W}" height="{H}" fill="url(#{P}-vig)"/>')
    A('</svg>')
    svg = "\n".join(out)
    return (svg, lay) if return_layout else svg
