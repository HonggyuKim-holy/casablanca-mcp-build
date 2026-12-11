# -*- coding: utf-8 -*-
"""get_pack(view="brief") — 브리프 쓰기용 압축 목록(장소 · 음식 · 쓸 수 있는 코디 · 제철 · 태그)."""
import re

from .text import cut, closed_label
from .day import clean_note

TAGS = ['knee', 'no_oily', 'no_sweet', 'no_spicy', 'no_alcohol', 'no_crowd', 'photo', 'kids']

BRIEF_HELP = (
    '브리프 = 판단만. 칸: pack · trip{start(YYYY-MM-DD), days(전체 날 수 · 늘), who(동행 한 줄), party(일행 수 · 늘), rel?, stay?(장소 키 · 밤마다면 목록), '
    'flights?{out,back}, budget?[하한,상한](원), steps?(하루 걸음 상한), tags?(아래 목록), visits?(「둘 다 처음」), '
    'headline?, title?, wish?, star?, theme?{concept(콘셉트 한 줄), palette[{hex,name}](현지 색 이름 3~5색)}} · '
    'rules[[조건,기준,방법]] · risks[[위험,판단 시각,대안]] · decide?[[시각·날,신호,결정]](현장 결정표) · ask?[질문] · assume?[가정] · '
    'days[{title, mood, big?(큰 장면 한 줄), screen[장면,판단,예약,옷,비], move?(그날 기본 수단 taxi|walk|mrt|bus|tram|train|ferry|drive|car|tour|bike|flight · 투어 차량은 tour · 자전거 bike · 비행기 flight), '
    'stops[[시각,장소키,메모,머묾분?,걷는분?,수단?(이 곳까지 오는 수단 · 그날 기본과 다를 때 · 배는 ferry · 트램 · 케이블카는 tram · '
    '같은 건물 · 이웃 가게는 walk — 안 적어도 좌표가 있으면 직선 800m 안은 걸어서로 잡음)]], meals[{t,p,dish?(음식 키),must[],no?[],why?,alt?}], '
    'look{card(코디 키),p,t(한 시각),title,mom?,each[1–3줄 · 날마다 · 혼자도 — 그 지역 사람들이 그 기온에 입는 수준 · 일행이면 전원 한 세트(같은 톤)]}, '
    'alt[[신호,대안]] — 「비」 줄 하나는 꼭(실내 장소 이름까지), cost[하한,상한](현지 통화)}]. '
    '그림 하한: 날마다 look 1 + 끼니마다 dish(5일이면 10장 이상). trip.start 는 이 자료의 달 안. '
    '모르는 값은 비워 두면 「⏳ 확인 필요」로 찍힌다. 7일 넘으면 앞 7일만. '
    '예: {"title":"도착 · 강가 노을","mood":"느리게","screen":["부두 노을","16:30 하늘 보고","명푸 전화 예약","코트","비 오면 실내 찻집"],'
    '"stops":[["14:10","tsa","도착"],["16:40","dadaocheng_wharf","노을",50,20]],'
    '"meals":[{"t":"18:30","p":"mingfu","dish":"food_m2","must":["烏魚腱"],"no":["튀김"]}],'
    '"look":{"card":"s2","p":"dadaocheng_wharf","t":"16:45","each":["모두 크림 · 카멜 톤 니트에 얇은 코트"]},"alt":[["비","국립고궁박물원 안으로"]],"cost":[2000,3000]}')


def _mark(p):
    bits = []
    if not p.get('ll'):
        bits.append('지도X')
    if p.get('role') == 'excluded' or '폐업' in (p.get('name') or ''):
        bits.append('쓰지 말 것')
    if p.get('closed'):
        bits.append('휴무 ' + cut(closed_label(p['closed']), 12))
    if p.get('booking'):
        bits.append(re.split(r'\s*·\s*', str(p['booking']))[0][:16])
    return ' · '.join(bits)


def _food_flags(f):
    fl = f.get('flags') or {}
    return ''.join(c for c, k in (('s', 'sweet'), ('o', 'oily_or_rich'), ('a', 'alcohol')) if fl.get(k))


def brief_view(pd):
    cfg = pd.cfg
    places = []
    for k, p in pd.places.items():
        memo = clean_note(p, 40) if p.get('role') != 'excluded' else ''
        places.append([k, p.get('name') or '', p.get('zh') or '', p.get('cat') or p.get('kind') or '',
                       p.get('area') or '', _mark(p), memo])
    foods = []
    for k, f in sorted(pd.foods.items()):
        d = f.get('dish') or {}
        foods.append([k, d.get('zh') or '', cut(d.get('ko') or '', 24), _food_flags(f)])
    looks = []
    for k in pd.usable_looks:
        lk = pd.looks[k]
        items = ((lk.get('woman') or {}).get('items') or [''])
        looks.append([k, lk.get('light') or '', cut((lk.get('setting') or {}).get('drawn_place') or '', 40),
                      cut(lk.get('outfit_family') or items[0], 40)])
    season = [[s.get('id'), s.get('short'), '%s~%s' % (s.get('from'), s.get('to'))] for s in cfg.get('season', [])]
    return {'id': pd.id, 'city': pd.meta.get('city'), 'month': pd.meta.get('month'),
            'dates_hint': '%s (날짜는 손님 것 · trip.start 로)' % (pd.meta.get('month') or ''),
            'places_cols': ['key', '이름', '한자', '종류', '동네', '표시', '메모'], 'places': places,
            'foods_cols': ['key', '요리', '이름', 'flags(s 단맛 · o 기름 · a 술)'], 'foods': foods,
            'looks_cols': ['key', '빛', '그려진 곳', '옷'], 'looks': looks,
            'season': season, 'tags': TAGS, 'brief_help': BRIEF_HELP} | (
        {'theme_fonts': _theme_fonts(pd)} if pd.meta.get('generic') or pd.meta.get('kind') == 'generic' else {})   # trip.theme.font 허용 목록(기본판만 · 261211)


def _theme_fonts(pd):
    from .theme import title_fonts
    return title_fonts(pd.dir)
