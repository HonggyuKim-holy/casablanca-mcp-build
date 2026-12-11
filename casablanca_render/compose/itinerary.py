# -*- coding: utf-8 -*-
"""하루 일정 줄 — stops · meals · look 을 시각순으로 합치고, 구간(수단·분·출발 시각) · 걸음 추정 · 지도 칸(map_spec)을 만든다."""
import contextvars
import re

from ..caps import geo as capgeo
from .text import tmin, hm, cut, person_menus

GEO_MODE = {'walk': 'walk', 'taxi': 'taxi', 'car': 'taxi', 'mrt': 'metro', 'bus': 'bus', 'drive': 'taxi', 'tram': 'bus', 'tour': 'taxi'}
MAP_MODE = {'walk': 'walk', 'taxi': 'car', 'car': 'car', 'mrt': 'train', 'bus': 'train',
            'ferry': 'train', 'drive': 'car', 'train': 'train', 'tram': 'train', 'tour': 'car', 'flight': 'train', 'bike': 'walk'}
# 팩 compose.json 에 없는 수단의 한국어 이름 · 요금 칸(팩 값이 먼저)
MODE_KO = {'taxi': '택시', 'car': '대절 차', 'walk': '걸어서', 'mrt': '지하철', 'bus': '버스',
           'ferry': '페리', 'drive': '운전', 'train': '기차', 'tram': '트램', 'tour': '투어 차량', 'flight': '비행기', 'bike': '자전거'}
FARES = {'ferry': '요금 ⏳', 'drive': '주차 · 기름 ⏳', 'train': '요금 ⏳', 'tram': '요금 ⏳', 'tour': '투어 요금 ⏳', 'flight': '항공권 ⏳',
         'bike': '대여 ⏳'}
# 비행기(국내선 · 공항 ↔ 공항) — 직선 ÷ 700km/h + 이착륙 · 지상 이동 30분(가정값 · 추정) · 손님이 준 출발 · 도착 시각이 있으면 그 시각을 믿음
# (261212 독립 검증 v1: 김포 → 제주가 「운전 → 제주국제공항 · 이동 ⏳ 확인 필요」 — 바다를 차로 건넘)
FLIGHT = (700.0, 1.0, 30)
FLIGHT_MIN_KM = 100.0   # 수단을 안 적은 공항 → 공항 구간이 이보다 멀면(또는 먼 공항 좌표) 비행기로 봄
# 자전거 — 직선 × 1.2 ÷ 13km/h + 빌리고 세우는 2분(가정값 · 추정 · 261212 독립 검증 v1 호이안 「시골길 자전거」가 「걸어서」)
BIKE = (13.0, 1.2, 2)
BIKE_MAX = 40
# 도시 속도표에 없는 수단 — 직선 km × 굴곡 ÷ 평균 시속 + 타고 내리는 분(가정값 · 추정)
OWN_SPEED = {'ferry': (28.0, 1.15, 20), 'train': (70.0, 1.25, 15)}

WALK_MAX = 35          # 그날 기본 수단이 walk 여도, 한 구간이 이보다 길게 나오면 걷는 길로 보지 않는다
# 수단을 따로 안 적은 짧은 구간은 그날 기본 수단 대신 걸어서(261211 해외 첫 판 — 200m가 「지하철 ≈11분」 · 건물 안이 택시)
SHORT_WALK_KM = 0.8    # 택시 · 대절 · 지하철 · 버스 · 트램 · 투어 날 — 직선 약 800m 안
LAND_WALK_KM = 1.0     # 기차 · 운전 날의 육상 구간 — 1km 안
FERRY_LAND_KM = 1.5    # 배 날 — 배 낱말 없는 두 곳 사이는 1.5km 안까지 걸어서(시드니 셸리 비치 → 코르소 1.1km 가 「페리 ≈23분」)
NEAR_WALK_KM = 0.1     # 같은 건물 · 공원 안 — 「걸어서 2~5분」
NEAR_WALK_MIN = (2, 5)
# 걸음 상한(trip.steps)을 맞추려 탈것으로 돌릴 때도 이 안은 늘 걸어서(261211 검증 — 다낭 내원교 → 호이안 구시가 190m 가 택시 · 구시가는 보행 구역)
KEEP_WALK_KM = 0.3
DRIVE_WALK_KM = 0.7       # 운전 날 · 걸어서 약 10분 안
DRIVE_WALK_KNEE_KM = 0.35  # 무릎 일행이면 약 5분 안
# 좌표 없이 직접 쓴 두 곳 「같은 건물」 판정 — 뒤 이름에 지점 · 층 표지가 있고 앞 이름이 넓은 곳이 아닐 때만(261211 검증 「센강 → 센강 유람선 바토무슈」)
BRANCH_RX = re.compile(r'(?:지점|본점|점|층|관|館|店|[0-9]+\s*F|B[0-9]+)\s*$|\b(?:branch|floor|level)\b', re.I)
BROAD_RX = re.compile(r'강|천$|거리|지구|시장|섬|공원|해변|해수욕장|광장|마을|구시가|river|street|district|market|island|park|beach|square|江|街|市場|夜市', re.I)
FERRY_WORDS = ('페리', '선착장', '여객선', '유람선', '배편', '부두', 'ferry', 'pier', 'boat')
# 앞 곳 이름이 트램 · 케이블카 승강장이면 다음 구간 기본 수단은 tram(261211 검증 — 피크 트램 승강장 → 빅토리아 피크가 택시)
TRAM_RX = re.compile(r'트램|케이블카|纜車|peak\s*tram', re.I)
TRAM_STOP_RX = re.compile(r'승강장|정류장|정거장|하부|역|station|terminus|站', re.I)   # 타는 곳일 때만 — 「루스벨트 아일랜드 트램」(타고 온 뒤 식당)은 아님
TRAM_MAX_KM = 5.0
# 운전 장거리(직선 30km 넘음) — 고속도로: 직선 × 1.15 ÷ 90km/h + 나들목 · 쉬는 곳 오가는 10분(가정값 · 추정)
# 시험판 실측 261211: 서울 → 안성휴게소 118분 · 안성 → 덕유산 209분(실제 약 60 · 100분)
# 단 30km 지점 도시 셈 값보다 짧게 잡지 않음(261211 검증: 29.9km 62분 → 30.1km 33분으로 거꾸로 · 같은 판에서 먼 곳이 더 빨리 나옴)
# → 거리가 늘면 분이 줄지 않음 · 30km 에서 이어짐 · 30km 를 조금 넘는 구간(약 68km 까지)은 30km 값에 머묾
DRIVE_FAR_KM = 30.0
DRIVE_FAR = (90.0, 1.15, 10)
# 해외 30km 넘는 차 구간 — 고속도로인지 모르는 지방 2차로가 많아 국내 고속도로 셈(90km/h · 1.15)으로 재면 크게 짧음
# (261212 독립 검증: 트빌리시 공항 → 시그나기 80km 「≈72분」 · 실제 약 1시간 35분 ⏳). 직선 × 1.25 ÷ 75km/h + 10분(가정값 · 추정) ·
# 30km 값(시내 셈)보다 짧게 잡지 않아 30km 경계에서 분이 거꾸로 줄지 않음
DRIVE_FAR_ABROAD = (75.0, 1.25, 10)
# 시외 · 고속버스(직선 30km 넘는 bus 구간) — 시내버스 속도로 재면 2배 넘게 부풂(261211 독립 검증 4차: 동서울 → 인제 112km 「≈275분」 ·
# 실제 약 1시간 50분~2시간). 고속도로 · 국도: 직선 × 1.2 ÷ 80km/h + 터미널 타고 내리는 15분(가정값 · 추정)
BUS_FAR = (80.0, 1.2, 15)
# 영동(태백산맥 동쪽)으로 넘는 30km 넘는 차 구간 — 고갯길 · 굽은 고속도로라 굴곡 · 속도를 따로(261211 독립 검증 3차:
# 서울 마포 → 안목해변 「≈149분」 · 실제 2시간 40분–3시간). 산맥을 넘지 않는 길(안성 → 덕유산 · 서울 → 통영)은 그대로.
DRIVE_RIDGE = (85.0, 1.3, 10)
# 제주 한라산을 넘는 남북 구간(평화로 · 516로) — 직선보다 굽고 느림(중문 → 동문시장 31km 「≈42분」 · 실제 50–55분)
ISLAND_RIDGE = 1.3
# 기차 장거리(직선 40km 넘음) — 고속철(KTX · SRT · 신칸센 등): 직선 × 1.15 ÷ 190km/h + 역 오가기 · 타고 내리기 · 정차 여유 45분(가정값 · 추정)
# 시험판 실측 261211: 용산 → 전주 KTX 「≈216분」(실제 약 1시간 40분~2시간) — 일반 기차 속도(70km/h)로 재던 것
# → 서울 → 부산 약 2시간 45분 · 용산 → 전주 약 1시간 55분 · 서울 → 강릉 약 1시간 45분
# 국내는 따로 적지 않으면 고속철로 봄(장거리 손님 대부분) · 이름 · 메모에 무궁화 · 새마을 · ITX 같은 일반 열차 낱말이 있으면 85km/h.
# 해외는 고속철 낱말이 있을 때만 고속철(없으면 전처럼 70km/h). 40km 지점 값보다 짧게 잡지 않음(거리가 늘면 분이 줄지 않게).
TRAIN_FAR_KM = 40.0
TRAIN_FAST = (190.0, 1.15, 45)
TRAIN_SLOW = (85.0, 1.2, 20)
FAST_RAIL_RX = re.compile(r'KTX|SRT|고속철|고속\s*열차|신칸센|新幹線|shinkansen|高鐵|高铁|\bHSR\b|\bTGV\b|\bICE\b|Eurostar|유로스타|\bAVE\b|Frecciarossa', re.I)
SLOW_RAIL_RX = re.compile(r'무궁화|새마을|\bITX\b|누리로|일반\s*열차|완행|통근\s*열차', re.I)
# 기차 날이어도 같은 도시 안 짧은 구간(직선 3km 안 · 수단을 안 적은 구간)은 기차가 아님 — 택시로(261211 영상 시험 오사카: 교토 시내 1~3km 가 모두 「기차 ≈16분」).
# 1km 안은 해외 짧은 구간 걸어서 규칙(LAND_WALK_KM)이 먼저.
TRAIN_LOCAL_KM = 3.0
# 해외 기차 날 · 기차 낱말도 역 · 공항도 없는 두 곳 사이는 5km 안까지 택시(261211 독립 검증: 교토 도후쿠지 → 난젠지 4.2km 「기차 ≈19분」)
TRAIN_CITY_KM = 5.0
TRAIN_METRO_KM = 15.0   # 해외 기차 날 · 같은 도시 안 식당 · 숙소로 가는 구간(역 아님)은 지하철로 봄

RAIL_WORD_RX = re.compile(r'기차|열차|철도|KTX|SRT|ITX|신칸센|新幹線|train|rail|JR\b|TGV|ICE\b|Eurostar', re.I)
# 두 끝이 모두 역인 고속철 구간(역 → 역) — 역까지 오가는 몫을 빼고 고정분을 거리에 따라 15 → 45분(261211 독립 검증:
# 서울 → 천안아산 85km 76분 · 서울 → 대전 97분이던 것). 120km 안은 15분 · 220km 부터 45분(장거리 값은 전처럼 현실 범위).
ST2ST_FIXED = (15.0, 45.0, 120.0, 220.0)
STATION_RX = re.compile(r'(?<![지무광구전영])역(?=$|\s|\(|·)|station|駅|站|gare|bahnhof|stazione|estaci', re.I)
# 해외 기차 · 종류를 안 적은 40km 넘는 구간 — 장거리는 대개 고속 · 특급이라 일반 열차 70km/h 로 재면 2배로 부풂(300km ≈336분 · 261211 독립 검증)
# → 시속 140 · 굴곡 1.15 · 타고 내리는 30분(가정값 · 추정 · 40km 지점 값보다 짧게 잡지 않음)
TRAIN_MID = (140.0, 1.15, 30)
# 시간표 존중 — brief 가 출발 · 도착 시각을 다 줬고 그 사이(앞 곳 머묾을 뺀 승차 분)가 추정의 80% 이상이면 기차 시간표로 보고 경고 · 머묾 줄임을 하지 않음
# 시간표가 추정보다 길어도(추정의 2배 안) 시간표를 믿음 — 손님이 준 출발 시각을 버리고 「다음 시각 − 추정」으로 거꾸로 셈하지 않음
# (261211 독립 검증: 평창 「08:01 서울역 출발」 다음 줄이 「08:23 기차 · ≈72분」 — 시간표 08:01→09:35 · 94분)
RAIL_TRUST = 0.8
RAIL_TRUST_LOOSE = 0.6     # 해외 · 종류를 모르는 기차(신쾌속 · 특급일 수 있음)는 추정 폭이 커서 60%부터 믿음
RAIL_TRUST_MAX = 2.0
BOARD_FAR_KM = 60       # 숙소 「출발」 간격을 추정의 2배까지 믿는 차 구간(하노이 → 짱안 같은 먼 길)
BOARD_NEAR_MAX = 1.3    # 그보다 가까운 차 · 택시는 1.3배까지
RAIL_ROUND_MAX = 1.3
ISLE_INNER_MIN = 5      # 섬 안 장소 → 섬 선착장
FLIGHT_TRUST_MAX = 1.3  # 비행기 시간표는 추정의 1.3배까지만(제주 → 김포 「≈130분」 — 261212 독립 검증 v2)
# 「렌터카 반납 · 탑승」처럼 타기 전 할 일(반납 · 수속 · 체크아웃)이 함께 적힌 칸은 그 시각이 곧 출발이 아님 — 머묾을 뺀다
PREP_RX = re.compile(r'반납|수속|체크\s?아웃|check-?out|짐\s?(?:찾|부치|맡)|return', re.I)
BOARD_RX = re.compile(r'출발|탑승|타기|타고|승차|board|depart', re.I)
# 이름 붙은 장거리 열차(레일젯 · 유로시티 · ICE · TGV …) — 「레일젯 탑승」 정시 줄은 시간표로 믿음(261212 독립 검증 v1 프라하 → 빈)
NAMED_RAIL_RX = re.compile(r'레일젯|railjet|유로시티|eurocity|\bEC\b|\bIC\b|\bICE\b|TGV|떼제베|유로스타|eurostar|\bAVE\b|프레차|frecci|인터시티|intercity', re.I)
# 쾌속 · 신쾌속 · 특급 · 급행(해외) — 고속철은 아니지만 일반 열차보다 빠름: 직선 × 1.15 ÷ 110km/h + 10분(가정값 · 추정)
# (261211 독립 검증: 오사카역 → 교토역 43km 「≈57–60분」 · 실제 JR 신쾌속 약 30분)
TRAIN_RAPID = (110.0, 1.15, 10)
RAPID_RAIL_RX = re.compile(r'신쾌속|쾌속|특급|급행|新快速|快速|特急|急行|\brapid\b|\bexpress\b|limited\s*express', re.I)
# 해외 · 종류 모르는 40km 안 기차는 40km 지점의 중간 속도 값(≈50분)보다 길게 잡지 않음(거리가 늘면 분이 줄지 않게 · 40km 넘는 구간과 이어짐)
# 공항을 낀 지하철 · 버스 20km 넘는 구간 — 공항철도 · 리무진 급행: 직선 × 1.15 ÷ 75km/h + 15분(가정값 · 추정)
# (261211 독립 검증: 간사이 공항 → 난바 「지하철 ≈94분」 · 실제 40–50분)
AIR_RAIL_KM = 20.0
AIR_RAIL = (75.0, 1.15, 15)
# 머묾을 줄여도 이 아래로는 줄이지 않음 — 끼니 30분 · 역 · 공항(타는 곳) 10분(261211 독립 검증: 저녁 「체류 8분」 · 역 「체류 3분」)
MEAL_MIN = 30
HUB_MIN = 10
# 못 닿는 시각을 판에 ⚠ 로 적는 기준 — 추정 오차 안(10분 또는 이동 분의 15%)은 경고만
LATE_SHOW_MIN = 10
LATE_SHOW_PART = 0.15


def _late_shown(late, minutes):
    """판에 ⚠ 를 찍는 늦음인가 — 경고 · 되돌림도 같은 문턱(2–5분 늦음을 손님 경고로 내던 것 · 261212 독립 검증 v2 싱가포르)."""
    return late > max(LATE_SHOW_MIN, LATE_SHOW_PART * minutes)
# 국내 지방 · 섬(큰 도시 밖) 차 구간 — 시내 속도(약 22km/h)로 재면 2배로 부풂(261211 독립 검증: 공도 → 칠장사 21.5km 49분 · 진부역 → 월정사 11km 32분)
# → 굴곡 1.25 · 앞 2km(경로)는 25km/h · 그 뒤 65km/h · 타고 내리는 3분(가정값 · 추정)
RURAL_ROAD = (65.0, 1.25, 2.0, 25.0, 3)
# 고속도로 없는 섬(제주 · 울릉) — 30km 넘어도 지방 도로 공식(RURAL_ROAD) 그대로(261211 독립 검증: 비자림 → 중문 46km 「≈45분」)
# 육지 지방의 30km 넘는 고속도로 굴곡은 1.15 그대로 — 길에 따라 1.1(안성 → 덕유산 · 실제 약 100분)부터 1.37(서울 → 강릉 · 영동선)까지
# 달라 한 값으로 올리면 맞던 구간이 틀어짐(시험판 통영 실측과 맞춘 값)
# 국내 지방 · 바닷가 끝(곶 · 항 · 해변 · 섬)을 낀 15km 넘는 차 구간 — 길이 만 · 반도를 돌거나 다리를 건너 직선보다 훨씬 김
# (261212 독립 검증: 포항역 → 호미곶 직선 21km 「≈29분」 · 영일만을 돌아 약 40분 ⏳ / 학동 → 부산역 직선 53km 「≈51분」 · 거가대교 약 80분 ⏳)
# → 굴곡 1.6 · 지방 도로 속도(RURAL_ROAD) · 30km 넘어도 고속도로 셈을 쓰지 않음(가정값 · 추정). 바다 낱말 없는 내륙 구간은 그대로.
COAST_KM = 15.0
COAST_DETOUR = 1.6
COAST_RX = re.compile(r'곶|(?<![가-힣])섬(?![가-힣])|[가-힣]섬(?=$|\s|\(|·)|포구|해변|해수욕장|등대|해안|몽돌|[가-힣]항(?=$|\s|\(|·)')
COAST_KINDS = {'sea', 'beach', 'harbor', 'port', 'island', 'coast', 'lighthouse'}
METRO_RX = re.compile(r'서울|부산|대구|인천|광주|대전|울산|seoul|busan|daegu|incheon|gwangju|daejeon|ulsan', re.I)
CAR_MODES = ('taxi', 'car', 'drive', 'tour')
# 무릎 일행이어도 평지 300m 안은 걸어서 — 계단 · 언덕 낱말이 있을 때만 탈것(261211 독립 검증: 술탄아흐메트 190m 「택시 ≈4분」)
KNEE_WALK_KM = 0.3
STEEP_RX = re.compile(r'계단|언덕|오르막|비탈|고개|가파|stairs?|steps|hill|slope|steep', re.I)
# 이 판의 trip(knee 태그 · 걸음 상한) — compose · 여행 중 반영이 판을 셀 때 넣어 둠(legs 를 부르는 곳이 많아 인자로 다 넘기지 않음)
TRIP = contextvars.ContextVar('casablanca_trip', default=None)


def mode_ko(pd, mode):
    return (pd.cfg.get('mode_ko') or {}).get(mode) or MODE_KO.get(mode, mode)


def fare(pd, mode):
    return (pd.cfg.get('fares') or {}).get(mode) or FARES.get(mode, '⏳')


def _st2st_fixed(km):
    lo, hi, a, b = ST2ST_FIXED
    return lo + (hi - lo) * min(1.0, max(0.0, (km - a) / (b - a)))


def _car(km, mode, city, rural):
    """차 구간(택시 · 대절 · 운전 · 투어) 30km 안 — 지방 · 섬이면 시외 속도, 아니면 도시 속도표."""
    if rural:
        if km < 0.03:
            return 0
        kmh, detour, town, town_kmh, fixed = RURAL_ROAD
        r = km * detour
        return max(1, int(round(min(r, town) / town_kmh * 60 + max(0.0, r - town) / kmh * 60 + fixed)))
    return capgeo.travel_minutes(km, GEO_MODE.get(mode, 'taxi'), city).get('minutes')


def _ridge(pd, la, lb):
    """국내 차 구간이 산줄기를 넘나 → 'east'(영서 ↔ 영동) · 'halla'(제주 남 ↔ 북) · None."""
    if not (pd.cfg.get('domestic') and la and lb):
        return None
    if island(pd):
        lo, hi = sorted((la[0], lb[0]))
        mid = all(126.3 <= p[1] <= 126.75 for p in (la, lb))   # 한라산 가운데를 넘는 남북 길만 — 해안을 도는 동서 길(중문 → 성산)은 아님
        return 'halla' if mid and lo < 33.32 and hi > 33.45 else None


    def east(p):        # 태백산맥 마루 동쪽(대관령 128.75° · 미시령 128.45° 사이를 이은 선)
        return 37.0 <= p[0] <= 38.7 and p[1] > 128.75 - (p[0] - 37.7) * 0.6
    a, b = east(la), east(lb)
    if a == b:
        return None
    w = lb if a else la
    return 'east' if 35.8 <= w[0] <= 38.7 else None


def _coast(a, b, rural):
    """국내 지방(섬 아님) 차 구간의 한쪽 끝이 바닷가(곶 · 항 · 해변 · 섬)인가."""
    if rural is not True:
        return False
    for it in (a, b):
        p = it.get('place') or {}
        if (p.get('kind_in') or p.get('kind')) in COAST_KINDS or COAST_RX.search(str(it.get('name') or p.get('name') or '')):
            return True
    return False


def _estimate(km, mode, city, rail=None, rural=False, st2st=False, air=False, ridge=None, coast=False, abroad=False):
    """→ 이동 분(0 = 같은 자리). rail: 기차 구간의 종류(fast 고속철 · rapid 쾌속 · 특급 · slow 일반 열차 · None 모름).
    rural: 국내 지방 · 섬의 차 구간(True · 'island' 고속도로 없는 섬). st2st: 두 끝이 모두 역인 고속철 구간(고정분을 거리에 따라).
    air: 한쪽 끝이 공항(지하철 · 버스는 공항철도 · 리무진 속도). ridge: 차 구간이 산줄기를 넘음(_ridge)."""
    if mode == 'flight':
        if km < 0.03:
            return 0
        kmh, detour, fixed = FLIGHT
        return max(1, int(round(km * detour / kmh * 60 + fixed)))
    if mode == 'bike':
        if km < 0.03:
            return 0
        kmh, detour, fixed = BIKE
        return max(1, int(round(km * detour / kmh * 60 + fixed)))
    if mode in CAR_MODES and ridge == 'halla':
        return _estimate(km * ISLAND_RIDGE, mode, city, rail, rural, st2st, air)
    if mode == 'train' and rail == 'fast' and st2st and km >= 0.03:
        kmh, detour, _ = TRAIN_FAST
        return max(1, int(round(km * detour / kmh * 60 + _st2st_fixed(km))))
    if mode == 'train' and rail == 'rapid' and km >= 0.03:
        kmh, detour, fixed = TRAIN_RAPID
        return max(1, int(round(km * detour / kmh * 60 + fixed)))
    if mode == 'train' and km > TRAIN_FAR_KM:
        kmh, detour, fixed = TRAIN_FAST if rail == 'fast' else TRAIN_SLOW if rail == 'slow' else TRAIN_MID
        floor = _estimate(TRAIN_FAR_KM, 'train', city, rail)
        return max(floor, int(round(km * detour / kmh * 60 + fixed)))
    if mode in OWN_SPEED:
        if km < 0.03:
            return 0
        kmh, detour, fixed = OWN_SPEED[mode]
        m = max(1, int(round(km * detour / kmh * 60 + fixed)))
        if mode == 'train' and rail is None:   # 해외 · 종류 모름 — 40km 넘는 구간(중간 속도)의 40km 값보다 길게 잡지 않음
            kmh2, detour2, fixed2 = TRAIN_MID
            m = min(m, int(round(TRAIN_FAR_KM * detour2 / kmh2 * 60 + fixed2)))
        return m
    if mode == 'bus' and km > DRIVE_FAR_KM and not air:   # 시외 · 고속버스
        kmh, detour, fixed = BUS_FAR
        return max(1, int(round(km * detour / kmh * 60 + fixed)))
    if coast and mode in CAR_MODES and km > COAST_KM:   # 바닷가 끝 · 만을 돌거나 다리를 건너는 길(지방 도로 속도 · 굴곡 1.6)
        kmh, _, town, town_kmh, fixed = RURAL_ROAD
        r = km * COAST_DETOUR
        m = max(1, int(round(min(r, town) / town_kmh * 60 + max(0.0, r - town) / kmh * 60 + fixed)))
        return max(m, _estimate(km, mode, city, rail, rural, st2st, air, ridge) or 0)
    if mode in CAR_MODES and km > DRIVE_FAR_KM and rural == 'island':   # 고속도로 없는 섬 — 지방 도로 공식 그대로
        return _car(km, mode, city, rural)
    if mode in CAR_MODES and km > DRIVE_FAR_KM:   # 30km 넘는 차 구간은 운전 · 택시 모두 고속도로 속도(261211 독립 검증: 택시 60km 109분)
        kmh, detour, fixed = DRIVE_RIDGE if ridge == 'east' else DRIVE_FAR_ABROAD if abroad else DRIVE_FAR
        floor = _car(DRIVE_FAR_KM, mode, city, rural) or 1
        return max(floor, int(round(km * detour / kmh * 60 + fixed)))
    if mode in CAR_MODES:
        return _car(km, mode, city, rural)
    m = capgeo.travel_minutes(km, GEO_MODE.get(mode, 'taxi'), city).get('minutes')
    if mode in ('mrt', 'bus', 'tram') and air and km >= 0.03:
        # 공항철도 · 공항 리무진 — 시내 속도로 재지 않음 · 시내 셈과 이어 붙여 20km 경계에서 분이 거꾸로 줄지 않게(261211 독립 검증 3차)
        kmh, detour, fixed = AIR_RAIL
        a_ = max(1, int(round(km * detour / kmh * 60 + fixed)))
        return min(m, a_) if m else a_
    return m


def _station(it):
    """역인가 — 장소 종류 station 이거나 이름 끝이 「역」 · station · 駅 · 站(공항 · 터미널은 아님)."""
    p = it.get('place') or {}
    if p.get('kind') == 'station':
        return True
    if p.get('kind') == 'airport' or re.search(r'공항|airport|터미널|terminal', str(it.get('name') or ''), re.I):
        return False
    return bool(STATION_RX.search(re.sub(r'\s*\(.*?\)\s*', ' ', str(it.get('name') or '')).strip()))


def _hubby(it):
    """역 · 공항 · 터미널(타는 곳)인가."""
    return (it.get('place') or {}).get('cat') == 'hub' or _station(it) or bool(re.search(r'공항|airport|터미널|terminal|空港|機場|机场', str(it.get('name') or ''), re.I))


def _ferryish(a, b):
    txt = ' '.join('%s %s' % (x.get('name') or '', x.get('note') or '') for x in (a, b)).lower()
    return any(w in txt for w in FERRY_WORDS)


def _pier(x):
    """그 곳 자체가 배 타는 곳 · 배 위인가(이름 · 메모에 배 낱말)."""
    return _ferryish(x, {})


def island(pd):
    """국내 · 고속도로 없는 섬(제주 · 울릉) 판인가 — 도시 가운데 좌표로."""
    c = pd.cfg.get('center') or []
    if not (pd.cfg.get('domestic') and len(c) == 2):
        return False
    return (c[0] < 34.0 and 126.0 <= c[1] <= 127.1) or (37.3 <= c[0] <= 37.6 and 130.7 <= c[1] <= 131.0)


def _ll_far(it):
    """좌표 — 도시에서 먼 공항(출발 공항)은 지도에서 뺐지만 비행 거리 셈에는 씀(far_ll)."""
    p = it.get('place') or {}
    return p.get('ll') or p.get('far_ll')


def _airport(it):
    return bool(re.search(r'공항|airport|空港|機場|机场', '%s %s' % (it.get('name') or '', it.get('key') or ''), re.I)) \
        or (it.get('place') or {}).get('kind') == 'airport'
MAX_MAP_PLACES = 12
MAX_MAP_SEGS = 14
NEAR_MIN = 30          # 들르는 곳과 같은 곳 끼니를 한 줄로 합치는 시각 차(분)
MERGED_MEAL_MIN = 60   # 머묾이 끝난 뒤 같은 곳 끼니를 합칠 때 끼니 몫으로 더하는 분


def _norm_name(s):
    return re.sub(r'[\s·・\-_()（）\[\]「」『』.,，、]+', '', str(s or '')).lower()


def same_place(a, b):
    """같은 곳인가 — 둘 다 장소 키가 있으면 키로 · 하나라도 직접 쓴 이름(key=None)이면 정규화한 이름으로(261211 해외 첫 판 「라오허 야시장 → 라오허 야시장」)."""
    if a.get('key') and b.get('key'):
        return a['key'] == b['key']
    na = _norm_name(a.get('name'))
    return bool(na) and na == _norm_name(b.get('name'))


def _echo(name, note):
    """메모가 장소 이름과 같거나 이름의 앞 · 뒷부분 낱말뿐인가."""
    n = re.sub(r'\s+', '', str(note or ''))
    nm = re.sub(r'\s+', '', re.sub(r'\(.*?\)', '', str(name or '')))
    return len(n) >= 2 and bool(nm) and (n == nm or nm.endswith(n) or nm.startswith(n))


def merge_day(day, pd):

    """→ [item] · item = {t, ts, key, place, name, zh, note, stay, w, m, kinds:set, meal:idx|None, look:bool}"""
    items = []

    def add(ts, key, name, note, kind, stay=None, w=None, m=None, meal=None):
        p = pd.places.get(key) if key else None
        nm_ = (p or {}).get('name') or name or ''
        if _echo(nm_, note):
            note = ''        # 메모가 이름을 되풀이(「오죽헌 — 오죽헌」 · 「전라감영 — 감영」 · 261211 독립 검증 3차)
        items.append({'t': tmin(ts), 'ts': ts, 'key': key, 'place': p, 'name': nm_,
                      'zh': (p or {}).get('zh') or '', 'note': note or '', 'stay': stay, 'w': w, 'm': m,
                      'kinds': {kind}, 'meal': meal, 'look': False, 'order': len(items)})

    for s in day['stops']:
        add(s['t'], s['p'], s['name'], s['n'], 'stop', s['stay'], s['w'], s['m'])
    dom = bool(pd.cfg.get('domestic'))
    for j, ml in enumerate(day['meals']):
        if dom:   # 국내: 요리 이름이 먼저 · must 는 「꼭: …」으로 따로(261211 ⑧ 「남부시장 — 수란」)
            note = ml['title'] or ml.get('dish_name') or (ml['must'][0] if ml['must'] else '')
            if not ml['title'] and ml.get('dish_name') and ml['must']:
                note += ' · 꼭: ' + cut(' · '.join(ml['must']), 40)
        else:
            note = ml['title'] or (ml['must'][0] if ml['must'] else ml.get('dish_name') or '')
        pm = person_menus(ml.get('why'))
        if pm:   # 한 사람만 못 먹는 음식 — 그 사람 메뉴를 끼니 줄에 따로(채팅 답 · 일정표 · 261211 독립 검증 4차 여수 신혼)
            note = (note + ''.join(' · %s: %s' % (w, cut(m, 16)) for w, m in pm)).lstrip(' ·')
        add(ml['t'], ml['p'], ml['name'], note, 'meal', meal=j)
    items.sort(key=lambda x: (x['t'], x['order']))
    merged = []

    def near(a, b):
        """같은 장소 한 줄로 합칠까 — 같은 시각이면 늘 · 들르는 곳과 끼니가 30분 안이면(261211 ⑧ 부산 · 강릉)
        · 해외는 들르는 곳 머묾 안에 든 끼니도(261211 해외 첫 판 — 17:30 야시장 1시간 · 17:40 끼니가 두 줄로 갈림)."""
        if a['t'] == b['t']:
            return True
        if not ((a['meal'] is None) != (b['meal'] is None) and 'stop' in (a['kinds'] | b['kinds'])):
            return False
        if abs(b['t'] - a['t']) <= NEAR_MIN:
            return True
        if a['meal'] is not None and b['meal'] is None and b['t'] - a['t'] <= MERGED_MEAL_MIN + 10:
            # 끼니가 끝나는 무렵 같은 곳에서 이어지는 일정(남부시장 국밥 10:10 → 시장 구경 10:50) — 국내도 한 줄 「시장 구경 10:50」
            # (두 줄이면 「같은 곳이 하루에 두 번」 되돌림 · 261211 독립 검증 3차 전주)
            return True

        # 해외: 바로 앞 줄(사이에 다른 곳 없음)과 같은 곳의 끼니는 시각이 벌어져도 한 줄에 「식사 HH:MM」(261211 독립 검증 다낭
        # 「12:30 롯데마트 · 14:00 롯데마트」 · 「12:30 리조트 · 18:30 리조트」) · 국내는 전처럼 30분 넘으면 두 줄(261209 팀 결정)
        return not dom
    for it in items:
        if merged and same_place(merged[-1], it) and near(merged[-1], it):
            prev = merged[-1]
            if not prev['key'] and it['key']:   # 직접 쓴 이름 줄에 장소 키가 있는 쪽을 물려받음
                prev.update(key=it['key'], place=it['place'], name=it['name'], zh=it['zh'])
            prev['kinds'] |= it['kinds']
            note = it['note']
            if it['meal'] is not None:
                prev['meal'] = it['meal']
                if it['t'] != prev['t']:   # 들름 11:50 · 끼니 12:20 을 한 줄로 — 끼니 시각을 잃지 않게 「식사 12:20」 · 끼니 카드도 그 시각(261211 지적)
                    prev['meal_ts'] = it['ts']
                    note = ('식사 %s · %s' % (it['ts'], note)) if note else '식사 %s' % it['ts']
            late_stop = it['meal'] is None and prev['meal'] is not None and it['t'] != prev['t']
            if late_stop:   # 끼니 13:00 → 같은 곳 들름 13:45 — 뒤 일정 시각을 잃지 않게 「유람선 타기 13:45」(261211 독립 검증 이스탄불 3일)
                note = ('%s %s' % (note, it['ts'])) if note else '%s부터' % it['ts']
            if note and note not in prev['note']:
                prev['note'] = (prev['note'] + ' · ' + note).strip(' ·')
            for f in ('stay', 'w', 'm'):
                prev[f] = prev[f] if prev[f] is not None else it[f]
            if late_stop and it['stay'] is not None:
                prev['stay'] = max(prev['stay'] or 0, it['t'] - prev['t'] + it['stay'])   # 머묾은 뒤 일정이 끝나는 시각까지
            if it['meal'] is not None and prev['stay'] is not None and it['t'] > prev['t'] + prev['stay']:
                prev['stay'] = it['t'] - prev['t'] + MERGED_MEAL_MIN   # 머묾 뒤 같은 곳 끼니까지 그 곳에 있음
            continue
        merged.append(it)
    lk = day.get('look')
    if lk:
        t0 = tmin(lk['t']) if lk.get('t') else None
        target = None
        cands = [it for it in merged if lk.get('p') and it['key'] == lk['p']]
        if lk.get('p') and not cands:
            ts = (lk.get('t') or '').split('–')[0] or (merged[-1]['ts'] if merged else '12:00')
            p = pd.places.get(lk['p'])
            it = {'t': tmin(ts), 'ts': ts, 'key': lk['p'], 'place': p, 'name': (p or {}).get('name') or '', 'zh': (p or {}).get('zh') or '',
                  'note': lk.get('title') or '', 'stay': None, 'w': None, 'm': None, 'kinds': {'look'}, 'meal': None,
                  'look': True, 'order': 999}
            merged.append(it)
            merged.sort(key=lambda x: (x['t'], x['order']))
            target = it
        else:
            pool = cands or [it for it in merged if (it['place'] or {}).get('cat') == 'sun'] or merged
            if pool:
                target = min(pool, key=lambda it: abs(it['t'] - t0)) if t0 is not None else pool[0]
        if target:
            target['look'] = True
    return merged


def _with_parent(pd, k):
    p = pd.places.get(k) or {}
    par = p.get('parent')
    return [k, par] if p.get('parent_coord') and par in pd.places else [k]


def _hint_minutes(pd, a, b, mode):
    """팩 이동 힌트(같은 좌표를 쓰는 부모 장소 힌트까지)."""
    for aa in _with_parent(pd, a):
        for bb in _with_parent(pd, b):
            if aa == bb:
                continue
            for h in pd.hint(aa, bb):
                hm_ = h.get('mode')
                ok = (hm_ in ('car', 'taxi') and mode in ('taxi', 'car')) or (hm_ == 'walk' and mode == 'walk')
                if ok and isinstance(h.get('min'), (int, float)):
                    lo, hi = int(h['min']), int(h.get('max') or h['min'])
                    return hi, lo, bool(h.get('approx'))
    return None


def _inside(a, b):
    """좌표 없이 직접 쓴 곳 — 앞 곳 이름(또는 그 마지막 낱말 · 「타이베이 101」의 「101」)이 뒤 곳 지점 표지 바로 앞에 있으면
    같은 건물(「타이베이 101」 → 「딘타이펑 101점」 · 261211 독립 검증 3차)."""
    if BROAD_RX.search(str(a['name'] or '')):
        return False
    nb_raw = str(b['name'] or '').strip()
    if not BRANCH_RX.search(nb_raw):
        return False
    na, nb = _norm_name(a['name']), _norm_name(b['name'])
    if len(na) >= 2 and na != nb and na in nb:
        return True
    toks = re.findall(r'[0-9A-Za-z가-힣]+', re.sub(r'\(.*?\)', ' ', str(a['name'] or '')))
    last = toks[-1] if len(toks) >= 2 else ''
    return bool(last) and (len(last) >= 3 or last.isdigit()) and bool(
        re.search(r'(?<![0-9A-Za-z가-힣])%s\s*(?:지점|본점|점|층|관|館|店)\s*$' % re.escape(last), nb_raw))



def _rail(a, b, dom):
    """기차 구간의 종류 — 두 곳 이름 · 메모에 일반 열차 낱말이면 slow · 고속철 낱말이면 fast · 국내는 낱말이 없어도 fast · 해외는 None."""
    txt = ' '.join('%s %s %s' % (x.get('name') or '', x.get('note') or '', (x.get('place') or {}).get('note') or '') for x in (a, b))
    if SLOW_RAIL_RX.search(txt):
        return 'slow'
    if FAST_RAIL_RX.search(txt) or dom:
        return 'fast'
    if RAPID_RAIL_RX.search(txt):
        return 'rapid'
    return None


def _base_mode(a, b, day, dom):
    """수단을 안 적은 구간의 기본 수단 — 그날 수단 · 해외는 앞 곳이 트램 · 케이블카 승강장이면 tram."""
    if b['m']:
        return b['m']
    nm = '%s %s' % (a['name'], (a['place'] or {}).get('zh') or '')
    if not dom and TRAM_RX.search(nm) and TRAM_STOP_RX.search(nm):
        la, lb = (a['place'] or {}).get('ll'), (b['place'] or {}).get('ll')
        if not (la and lb) or capgeo.haversine_km(la, lb) <= TRAM_MAX_KM:
            return 'tram'
    return day['move'] or 'taxi'


def _walk_cands(items, day, pd, trip):
    """해외 · 수단을 안 적은 짧은 구간 → {구간 번호: km}(걸어서로 바꿀 수 있는 것 · 좌표 없는 같은 건물은 0). 국내는 늘 {}(국내 판은 그대로).
    무릎(knee) 일행 · 그날 운전(drive)이면 100m 안 같은 건물만(261211 검증)."""
    dom = bool(pd.cfg.get('domestic'))
    if dom and day['move'] != 'drive':
        return {}
    knee = 'knee' in (trip.get('tags') or ())
    slow = knee or day['move'] == 'drive'
    out = {}
    for i in range(1, len(items)):
        a, b = items[i - 1], items[i]
        if b['m'] or same_place(a, b):
            continue
        mode = _base_mode(a, b, day, False)
        if mode == 'walk' or (dom and mode != 'drive'):
            continue
        la, lb = (a['place'] or {}).get('ll'), (b['place'] or {}).get('ll')
        km = capgeo.haversine_km(la, lb) if la and lb else None
        if km is None:
            if not _inside(a, b):
                continue
            km = 0.0
        elif km < 0.03:
            continue
        lim = FERRY_LAND_KM if mode == 'ferry' else LAND_WALK_KM if mode in ('train', 'drive') else SHORT_WALK_KM
        if km > lim or (mode == 'ferry' and _pier(a) and _pier(b)):   # 한쪽만 선착장이면 땅 위 짧은 구간(261211 독립 검증: 에미뇌뉘 선착장 → 쾨프테 식당 1.1km 「페리 ≈23분」)
            continue
        if slow and km > NEAR_WALK_KM:
            steep = STEEP_RX.search(' '.join('%s %s %s' % (x['name'], x['note'], (x['place'] or {}).get('note') or '') for x in (a, b)))
            # 운전 날의 짧은 구간 — 걸어서 10분 안(약 700m · 무릎이면 5분 · 계단 · 언덕이면 아님)은 걸어서
            # (261211 독립 검증 4차: 메디나 안 「운전 ≈4분」 · JBR 해변 → 식당가 50m 「운전 ≈4분」)
            drive_ok = day['move'] == 'drive' and mode == 'drive' and km <= (DRIVE_WALK_KNEE_KM if knee else DRIVE_WALK_KM) \
                and not (knee and steep)
            if not drive_ok and not (knee and day['move'] != 'drive' and km <= KNEE_WALK_KM and not steep):
                continue
        out[i - 1] = km
    return out


def legs(items, day, pd, warn, n, trip=None):
    """이웃 두 곳 사이 구간 → [leg | None] (len = len(items)-1).
    해외 짧은 구간 걸어서는 걸음 상한(trip.steps)을 넘지 않는 만큼만 — 가까운 구간부터 · 300m 안은 늘 걸어서."""
    if trip is None:
        trip = TRIP.get() or {}
    dom = bool(pd.cfg.get('domestic'))
    cand = _walk_cands(items, day, pd, trip)
    allow = set(cand)
    cap = trip.get('steps')
    if cand and cap:
        quiet = lambda *_: None
        allow = {j for j, km in cand.items() if km <= KEEP_WALK_KM}
        if steps(items, _legs(items, day, pd, quiet, n, allow, dom), pd)[0] <= cap:
            for j in sorted(set(cand) - allow, key=lambda j: (cand[j], j)):
                if steps(items, _legs(items, day, pd, quiet, n, allow | {j}, dom), pd)[0] <= cap:
                    allow.add(j)
    return _legs(items, day, pd, warn, n, allow, dom)


def _keep_stay(a, day, dep):
    """머묾을 줄이지 않을 곳인가 — 그날 큰 장면(big) · 코디 장면 · 절반 넘게 깎아야 하는 곳(끼니 · 타는 곳은 따로 바닥이 있음)."""
    if a['meal'] is not None or _hubby(a) or not a['stay']:
        return False
    if a.get('look'):
        return True
    nm, big = _norm_name(re.sub(r'\(.*?\)', '', str(a['name'] or ''))), _norm_name(day.get('big'))
    if len(nm) >= 2 and nm in big:
        return True
    return dep - a['t'] < a['stay'] / 2


def _legs(items, day, pd, warn, n, allow, dom):
    city = pd.cfg.get('geo_city')
    rural = dom and not METRO_RX.search('%s %s' % (pd.cfg.get('city') or '', city or ''))
    if rural and island(pd):
        rural = 'island'
    out = []
    for it in items:
        it.pop('late_t', None)
    isle = None      # 배로 들어간 섬 — (선착장 좌표, 섬 좌표, 섬 이름)
    ferry_in = None  # 들어간 배 — (선착장 키, 배 분, 섬 쪽 장소 키): 같은 날 같은 선착장으로 나오는 배는 같은 분(+ 섬 안 이동)
    for i in range(1, len(items)):
        a, b = items[i - 1], items[i]
        if same_place(a, b):
            out.append(None)
            continue
        if isle and out and out[-1] and out[-1].get('mode') != 'ferry':
            lb_ = (b['place'] or {}).get('ll')
            if lb_ and b['m'] != 'ferry' and not _pier(b) and capgeo.haversine_km(lb_, isle[0]) + 0.5 < capgeo.haversine_km(lb_, isle[1]):
                # 섬을 나오는 배 칸이 없음(261212 독립 검증 v1: 우도 → 섭지코지가 「운전 ≈16분」 · 바다를 차로 건넘)
                warn('배 칸 없음: %d일 %s→%s — 배로 들어간 %s에서 나올 때도 그 곳 수단 칸에 ferry'
                     % (n, cut(a['name'], 10), cut(b['name'], 10), cut(isle[2], 10)))
                isle = None
        mode = _base_mode(a, b, day, dom)
        la, lb = (a['place'] or {}).get('ll'), (b['place'] or {}).get('ll')
        km = capgeo.haversine_km(la, lb) if la and lb else None
        if mode == 'flight' or (not b['m'] and _airport(a) and _airport(b)):
            fa, fb = _ll_far(a), _ll_far(b)
            fkm = capgeo.haversine_km(fa, fb) if fa and fb else None
            if mode == 'flight' or (fkm is not None and fkm > FLIGHT_MIN_KM) or (fkm is None and km is None):
                mode, km = 'flight', fkm   # 공항 → 공항 먼 구간은 비행기(수단 칸을 안 적어도)
        if mode == 'bike' and not b['m'] and out and out[-1] and out[-1].get('mode') in ('taxi', 'car', 'drive', 'bus', 'tour', 'train', 'flight'):
            # 자전거 날이라도 택시 · 차로 온 곳에는 자전거가 없음 — 다음 구간도 택시로(261212 독립 검증 v2 호이안 껌탄 → 해 진 뒤 자전거 31분)
            mode = 'taxi'
            warn('%d일 %s→%s: 앞 구간을 %s로 와서 자전거가 없음 — 택시로 잡음 · 자전거면 그 곳 수단 칸에 bike'
                 % (n, cut(a['name'], 10), cut(b['name'], 10), mode_ko(pd, out[-1].get('mode'))))
        if i - 1 in allow:
            if mode == 'ferry' and km is not None:
                warn('%d일 %s→%s: 배 날이지만 %dm 거리라 걸어서로 잡음 · 물을 건너면 그 곳 수단 칸에 ferry'
                     % (n, cut(a['name'], 10), cut(b['name'], 10), int(round(km * 1000))))
            mode = 'walk'
        elif mode == 'train' and not b['m'] and km is not None and km <= TRAIN_LOCAL_KM:
            mode = 'taxi'   # 기차 날의 같은 도시 안 짧은 구간(수단을 안 적은 곳)
        elif (mode == 'train' and not b['m'] and not dom and km is not None and km <= TRAIN_CITY_KM
              and not _hubby(a) and not _hubby(b)
              and not RAIL_WORD_RX.search(' '.join('%s %s' % (x['name'], x['note']) for x in (a, b)))):
            mode = 'taxi'   # 해외 기차 날 · 역도 기차 낱말도 없는 5km 안(같은 도시 안 사찰 사이)
        elif (mode == 'train' and not b['m'] and not dom and km is not None and km <= TRAIN_METRO_KM and not _hubby(b)
              and (b['place'] or {}).get('cat') in ('food', 'stay', 'cafe')
              and not RAIL_WORD_RX.search('%s %s' % (b['name'], b['note']))):
            mode = 'mrt'    # 해외 기차 날 · 같은 도시 안 식당 · 숙소로 가는 구간은 지하철(261211 독립 검증 3차 오사카역 → 구시카쓰 다루마 「기차」)
        elif (mode != 'train' and mode != 'drive' and not b['m'] and km is not None and km > TRAIN_FAR_KM
              and ((_station(a) and _station(b))
                   or ((_station(a) or _station(b))
                       and RAIL_WORD_RX.search(' '.join('%s %s' % (x['name'], x['note']) for x in (a, b)))))):
            mode = 'train'  # 수단 칸을 안 적은 역 ↔ 역 먼 구간(용산역 → 전주역 「택시 ≈154분」 · 261211 독립 검증 3차)
        elif (mode == 'ferry' and not b['m'] and km is not None and not (_pier(a) and _pier(b))
              and km <= (FERRY_LAND_KM if (_pier(a) or _pier(b)) else TRAIN_CITY_KM)):
            # 배 날 · 땅 위 구간 — 두 곳 다 배 낱말 없는 5km 안(카드쾨이 시장 → 위스퀴다르 해안 「페리 ≈30분」) ·
            # 한쪽만 선착장인 1.5km 안(에미뇌뉘 선착장 → 쾨프테 식당 1.1km 「페리 ≈23분」 · 무릎 일행이라 걸어서가 아닐 때) — 261211 독립 검증
            mode = 'taxi'
        mk = mode_ko(pd, mode)
        minutes, label, near_in = None, None, False
        rail = _rail(a, b, dom) if mode == 'train' else None
        hint = _hint_minutes(pd, a['key'], b['key'], mode) if a['key'] and b['key'] else None
        if (not hint and not dom and mode == 'walk' and not b['m']
                and ((km is not None and 0.03 <= km <= NEAR_WALK_KM) or (km is None and _inside(a, b)))):
            lo, hi = NEAR_WALK_MIN
            hint = (hi, lo, False)
            near_in = True
        if hint:
            hi, lo, approx = hint
            minutes = hi
            label = '%s %d~%d분' % (mk, lo, hi) if (lo != hi and not approx) else '%s ≈%d분' % (mk, hi)
        elif km is not None:
            minutes = _estimate(km, mode, city, rail, rural=rural, st2st=bool(rail == 'fast' and _station(a) and _station(b)),
                                air=_airport(a) or _airport(b), ridge=_ridge(pd, la, lb), coast=_coast(a, b, rural), abroad=not dom)
            if minutes == 0:
                out.append({'mode': mode, 'minutes': 0, 'label': '같은 건물', 'same': True, 'dep': None})
                continue
            if mode == 'walk' and minutes > WALK_MAX and pd.cfg.get('generic'):
                # 걸어서 못 갈 거리 — 수단을 안 준 구간(그날 기본 walk)은 서버가 고쳐 잡고, 걸음 수에 넣지 않는다
                was = minutes
                mode = 'ferry' if (_ferryish(a, b) and km > 2) else 'taxi'
                mk = mode_ko(pd, mode)
                minutes = _estimate(km, mode, city, rural=rural, ridge=_ridge(pd, la, lb), coast=_coast(a, b, rural), abroad=not dom)
                warn('%d일 %s→%s: 걸어서 ≈%d분 거리 — %s(≈%d분)로 잡음 · 맞는 수단인지 확인'
                     % (n, cut(a['name'], 10), cut(b['name'], 10), was, mk, minutes))
            label = '%s ≈%d분' % (mk, minutes)
            if mode == 'bike' and minutes > BIKE_MAX:
                warn('%d일 %s→%s: 자전거 ≈%d분 — %d분 넘는 길은 탈것을 섞을 것'
                     % (n, cut(a['name'], 10), cut(b['name'], 10), minutes, BIKE_MAX))
        elif mode == 'flight' and a['t'] is not None and b['t'] is not None and b['t'] > a['t']:
            minutes = b['t'] - a['t']      # 좌표 없는 공항 — 손님 · 모델이 준 출발 · 도착 시각(항공 시간표)을 그대로
            label = '%s ≈%d분' % (mk, minutes)
        else:
            label = '%s · 이동 ⏳ 확인 필요' % mk
        if (mode == 'ferry' and isle and ferry_in and not hint and minutes is not None and b['key'] and b['key'] == ferry_in[0]
                and ferry_in[1]):
            # 같은 뱃길 왕복 — 들어갈 때 믿은 분을 다시 씀(섬 쪽 끝이 다른 곳이면 섬 안 이동 몇 분 더) · 통영 한산도 30분 / 43분(261212 독립 검증 v2)
            minutes = ferry_in[1] + (0 if a['key'] == ferry_in[2] else ISLE_INNER_MIN)
            label = '%s ≈%d분' % (mk, minutes)
            same_way = True
        else:
            same_way = False
        if minutes is not None:
            # 출발 = 다음 곳 시각 − 이동 분(거꾸로 잡음) — 도착지에서 몇 시간씩 비어 기다리지 않게
            dep = b['t'] - minutes
            gap = b['t'] - a['t']
            floor = MEAL_MIN if a['meal'] is not None else HUB_MIN if _hubby(a) else 0
            sit = 0 if (BOARD_RX.search(a['note'] or '') and not PREP_RX.search(a['note'] or '')) else min(a['stay'] or 0, max(0, gap))   # 「KTX 타고 출발 · 탑승」 = 그 시각이 곧 출발
            # 해외 · 종류 모르는 기차 · 비행기 · 국내 고속철 낱말(KTX · SRT)이 적힌 역 ↔ 역은 60%부터 시간표를 믿음
            # (261212 독립 검증 v1: 용산 08:00 → 광주송정 09:50 KTX 를 추정 142분의 80% 아래라 버리고 「⚠ ≈10:22 도착」)
            explicit_fast = mode == 'train' and rail == 'fast' and bool(FAST_RAIL_RX.search(' '.join(
                '%s %s' % (x['name'], x['note']) for x in (a, b))))
            trust = RAIL_TRUST_LOOSE if ((mode == 'train' and rail is None) or mode in ('flight', 'ferry') or explicit_fast) else RAIL_TRUST
            # 해외 · 정시(:00 · :30) 두 시각은 시간표라기보다 어림 — 추정보다 30% 넘게 길면 믿지 않음
            # (261211 독립 검증 3차: 오사카역 08:00 → 교토역 09:00 「기차 ≈60분」 · 신쾌속 실제 약 30분)
            # 「레일젯 탑승」처럼 타는 줄이라고 밝힌 시각은 정시여도 시간표로(261212 독립 검증 v1: 프라하 09:30 → 빈 13:30 을 「≈155분」)
            tmax = RAIL_ROUND_MAX if (not dom and mode != 'flight' and a['t'] % 30 == 0 and b['t'] % 30 == 0
                                      and not (NAMED_RAIL_RX.search(a['note'] or '') and BOARD_RX.search(a['note'] or ''))) else (
                FLIGHT_TRUST_MAX if mode == 'flight' else RAIL_TRUST_MAX)
            if gap - sit < trust * minutes:
                sit = 0                                  # 머묾까지 빼면 너무 짧음 — 앞 곳 시각에 바로 탐
            ride = gap - sit
            timetable = mode in ('train', 'flight', 'ferry') or (mode == 'bus' and km is not None and km > DRIVE_FAR_KM)   # 배도 시간표(출항 시각)   # 시외 · 고속버스도 시간표
            # 숙소 · 역 칸 메모에 「출발」이 있으면 그 시각이 곧 나서는 시각 — 추정보다 모델 간격이 길면(2배 안) 모델 시각을 믿음
            # (261211 독립 검증 4차 하노이: 「07:30 숙소 출발」 다음 줄이 「08:44 운전 ≈76분」 · 짱안 10:00)
            # 60km 안쪽 차 · 택시는 추정의 1.3배까지만 — 모델 간격엔 여유 시간이 섞여 15km 택시가 ≈60분 · 42km 차가 ≈90분이 되던 것(261212 호이안 · 카헤티)
            bmax = RAIL_TRUST_MAX if (km is None or km >= BOARD_FAR_KM) else BOARD_NEAR_MAX
            board = not timetable and mode in ('drive', 'car', 'taxi', 'bus') and bool(BOARD_RX.search(a['note'] or '')) and minutes <= gap <= bmax * minutes
            if not same_way and ((timetable and gap > 0 and trust * minutes <= ride <= tmax * minutes) or (board and ride == gap)):
                # 손님 · 모델이 준 기차 시간표(출발 · 도착 시각) — 추정보다 짧든 길든(2배 안) 시간표를 믿음(경고 · 머묾 줄임 없음)
                # 승차 분 = 다음 시각 − (앞 시각 + 머묾) · 출발 = 앞 시각 + 머묾(261211 독립 검증 평창 · 전주 · 오사카)
                dep, minutes = a['t'] + sit, ride
                label = '%s ≈%d분' % (mk, minutes)
            elif dep < a['t']:
                keep = min(MEAL_MIN, a['stay'] if a['stay'] is not None else MEAL_MIN) if a['meal'] is not None else 0   # 끼니는 바닥까지 먹고 나섬
                if _late_shown(a['t'] + keep + minutes - b['t'], minutes):   # 판에 ⚠ 를 찍는 크기일 때만(몇 분 차이는 추정 오차 · 261212 독립 검증 v2)
                    warn('%d일 %s→%s 시간이 모자람(%s 도착 뒤%s 이동 ≈%d분이면 %s 도착 · 일정은 %s)'
                         % (n, cut(a['name'], 10), cut(b['name'], 10), a['ts'], (' 끼니 %d분 ·' % keep) if keep else '', minutes,
                            hm(a['t'] + keep + minutes), b['ts']))
                dep = a['t'] + keep
                if dep + minutes - b['t'] > max(LATE_SHOW_MIN, LATE_SHOW_PART * minutes):
                    b['late_t'] = dep + minutes      # 판의 그 줄에 ⚠ · 끝날 도착 시각은 계산 값으로(추정 오차 안의 몇 분은 표시 안 함)
            elif floor and dep - a['t'] < min(floor, a['stay'] if a['stay'] is not None else floor):
                # 끼니 · 타는 곳의 머묾을 바닥 아래로 줄이지 않음 — 다음 곳이 늦어지는 것으로 알림
                keep = min(floor, a['stay'] if a['stay'] is not None else floor)
                dep = a['t'] + keep
                if dep + minutes - b['t'] > max(LATE_SHOW_MIN, LATE_SHOW_PART * minutes):
                    b['late_t'] = dep + minutes
                if _late_shown(dep + minutes - b['t'], minutes):
                    warn('%d일 %s→%s 시간이 모자람(%s %d분은 줄이지 않음 · 이동 ≈%d분이면 %s 도착 · 일정은 %s)'
                         % (n, cut(a['name'], 10), cut(b['name'], 10), '끼니' if a['meal'] is not None else '타는 곳', keep, minutes, hm(dep + minutes), b['ts']))
            elif a['stay'] is not None and a['t'] + a['stay'] > dep and _keep_stay(a, day, dep):
                # 그날 큰 장면 · 코디 장면 · 머묾을 절반 넘게 깎아야 하는 곳은 줄이지 않음 — 다음 곳이 늦어지는 것으로 알림
                # (261212 독립 검증 v1 호이안: 06:05 출발 55분 차에 미선 유적 「체류 5분」 · 손님 경고 없음)
                dep = a['t'] + a['stay']
                if dep + minutes - b['t'] > max(LATE_SHOW_MIN, LATE_SHOW_PART * minutes):
                    b['late_t'] = dep + minutes
                if _late_shown(dep + minutes - b['t'], minutes):
                    warn('%d일 %s→%s 시간이 모자람(%s 머묾 %d분 그대로면 이동 ≈%d분 뒤 %s 도착 · 일정은 %s)'
                         % (n, cut(a['name'], 10), cut(b['name'], 10), cut(a['name'], 10), a['stay'], minutes, hm(dep + minutes), b['ts']))
            elif a['stay'] is not None and a['t'] + a['stay'] > dep:
                warn('%d일 %s 머묾 %d분이면 %s에 늦음 — %s 출발(머묾 %d분)로 잡음'
                     % (n, cut(a['name'], 10), a['stay'], b['ts'], hm(dep), dep - a['t']))
            elif a['stay'] is not None and dep - (a['t'] + a['stay']) > 90:
                warn('%d일 %s 머묾 %d분 뒤 %s 출발까지 %d분이 빔 — 일정이나 머묾을 채우세요'
                     % (n, cut(a['name'], 10), a['stay'], hm(dep), dep - a['t'] - a['stay']))
        elif a['stay'] is not None:
            dep = min(a['t'] + a['stay'], b['t'])   # 머묾이 다음 일정 시각을 넘어도 출발이 다음 곳 시각보다 늦게 찍히지 않게(시각 역순 방지)
        else:
            dep = a['t']
        out.append({'mode': mode, 'minutes': minutes, 'label': label, 'same': False, 'dep': dep, **({'near': True} if near_in else {})})
        if mode == 'ferry' and la and lb and km and km > 1.0:
            if not isle:
                ferry_in = (a['key'], minutes, b['key'])
            isle = None if isle else (la, lb, b['name'])   # 들어가는 배 · 나오는 배가 번갈아
    return out


LEAD_MIN = 30      # 전날 숙소 → 그날 첫 곳이 이보다 오래 걸리면 「숙소 출발 ≈HH:MM」 줄
LEAD_EARLY_MIN = 15   # 첫 곳이 해 뜰 무렵(일출 + 30분 안)이면 15분 넘게만 걸려도 — 새벽은 나설 시각이 가장 필요한 날(강릉 정동진)
LEAD_EARLY_AFTER = 30


def day_moves(lg, lead=None):
    """→ (이동 횟수, 합 분) — 「숙소 출발」 구간까지 센다(표 머리 · 요약 · 라이너 노트가 같은 수를 쓰게)."""
    ls = [l for l in lg if l and not l.get('same')] + ([lead] if lead else [])
    return len(ls), sum(l.get('minutes') or 0 for l in ls)


def lead_leg(pd, stay_key, first, day, sunrise=None):
    """전날 숙소에서 그날 첫 곳까지 → {mode, minutes, dep} | None(같은 곳 · 좌표 없음 · 걸어서 · 30분 안).
    sunrise(분): 첫 곳이 일출 + 30분 안이면 기준을 15분으로."""
    if not stay_key or not first or first.get('key') == stay_key or first.get('t') is None:
        return None
    sp = pd.places.get(stay_key) or {}
    la, lb = sp.get('ll'), (first.get('place') or {}).get('ll')
    if not (la and lb) or (first.get('place') or {}).get('cat') == 'stay':
        return None
    km = capgeo.haversine_km(la, lb)
    mode = first.get('m') or day.get('move') or 'taxi'
    if mode == 'walk':
        mode = 'taxi'
    if mode in ('train', 'ferry') and (_hubby(first) or _pier(first)):
        return None                     # 역 · 선착장까지는 따로 — 첫 곳이 역 · 선착장이면 그 시각이 곧 나설 시각
    if mode == 'ferry' and km <= FERRY_LAND_KM:
        mode = 'taxi'                   # 배 날이라도 물을 안 건너는 가까운 첫 곳
    if mode == 'train' and km <= TRAIN_CITY_KM:
        mode = 'taxi'
    dom = bool(pd.cfg.get('domestic'))
    rural = dom and not METRO_RX.search('%s %s' % (pd.cfg.get('city') or '', pd.cfg.get('geo_city') or ''))
    if rural and island(pd):
        rural = 'island'
    rail = _rail({'name': sp.get('name'), 'note': ''}, first, dom) if mode == 'train' else None
    m = _estimate(km, mode, pd.cfg.get('geo_city'), rail, rural=rural, air=_airport(first), ridge=_ridge(pd, la, lb),
                  coast=_coast({'name': sp.get('name'), 'place': sp}, first, rural), abroad=not dom)
    early = sunrise is not None and first['t'] <= sunrise + LEAD_EARLY_AFTER
    if not m or m <= (LEAD_EARLY_MIN if early else LEAD_MIN):
        return None

    return {'mode': mode, 'minutes': m, 'dep': first['t'] - m}


MEAL_CAP = 90      # 머묾분을 안 준 끼니는 다음 일정까지 비어 있어도 90분까지만 체류로 셈


def stay_minutes(items, lg):
    """머무는 분(주어진 값 → 다음 출발 − 도착 · 끼니는 90분까지)."""
    out = []
    for i, it in enumerate(items):
        if it['stay'] is not None:
            dep = lg[i].get('dep') if i < len(lg) and lg[i] and not lg[i].get('same') else None
            if dep is None and i + 1 < len(items) and i < len(lg) and (lg[i] is None or lg[i].get('same')) \
                    and items[i + 1]['t'] is not None and it['t'] is not None and items[i + 1]['t'] >= it['t']:
                dep = items[i + 1]['t']   # 같은 건물 안 다음 일정 — 앞 머묾은 다음 시각까지(Villa 32 08:00 2시간 30분 · 08:30 식당 · 261211 독립 검증 3차)
            out.append(min(it['stay'], max(0, dep - it['t'])) if dep is not None else it['stay'])

        elif i < len(lg) and lg[i] and lg[i].get('dep') is not None:
            out.append(max(0, lg[i]['dep'] - it['t']))
        elif i + 1 < len(items) and (i >= len(lg) or lg[i] is None or lg[i].get('same')):
            out.append(max(0, items[i + 1]['t'] - it['t']))
        else:
            out.append(None)
        if it['stay'] is None and it['meal'] is not None and out[-1]:
            out[-1] = min(out[-1], MEAL_CAP)
    return out


SIT_CATS = ('food', 'stay', 'hub', 'cafe')
SIT_WALK_MAX = 10
WALK_PLACE = re.compile(r'market|street|시장|夜市|市場|거리|골목|옛\s*거리|老街|아케이드|arcade', re.I)


SIT_KINDS = re.compile(r'^(?:cafe|coffee|tea|restaurant|food|dining|bar|hotel|stay|hostel|inn|lodging)', re.I)


def _walk_place(it):
    """시장 · 야시장 · 거리처럼 걸어 다니는 곳인가 — 종류가 카페 · 식당 · 숙소면 이름에 「거리 · market」이 있어도 아님(261211 2차 독립 검증)."""
    pl = it['place'] or {}
    kind = str(pl.get('kind') or '')
    if SIT_KINDS.match(kind):
        return False
    return bool(WALK_PLACE.search('%s %s %s' % (kind, it['name'], pl.get('zh') or '')))


def steps(items, lg, pd):
    cfg = pd.cfg
    spm = cfg.get('steps_per_min', 100)
    wd = cfg.get('walk_default', {})
    total = cfg.get('base_steps', 1500)
    walks = []
    for it in items:
        cat = (it['place'] or {}).get('cat')
        w = it['w'] if it['w'] is not None else wd.get(cat, 0) if it['place'] else 0
        if cat in SIT_CATS and w > SIT_WALK_MAX and not _walk_place(it):   # 시장 · 야시장 · 거리는 걸어 다니는 곳   # 261210 테스트: 식당 · 숙소에 걷기 50 · 30분 → 엄마 무릎 일정이 하루 1만 보 —
            w = SIT_WALK_MAX                      # 앉는 곳의 「걷기 분」은 오가는 이동(택시 · 지하철 칸)과 겹쳐 센 것이라 가게 안팎 10분까지만
        total += w * spm
        if it['w']:
            walks.append(it['name'])
    for l in lg:
        if l and l['mode'] == 'walk' and l['minutes'] and not l.get('near'):
            # 같은 건물 · 공원 안 2~5분(타이베이 101 → 딘타이펑 101점)은 머무는 곳 걸음(기본 걸음)에 든 것으로 봄 — 261211 독립 검증 3차
            total += l['minutes'] * spm

    return int(round(total, -2)), walks


def _map_key(it, pd):
    p = it['place']
    if not p or not p.get('ll'):
        return None
    par = p.get('parent')
    if p.get('parent_coord') and par in pd.places and pd.places[par].get('ll'):
        return par
    return it['key']


def map_spec(n, side, day, items, lg, pd, sun, date_line, prev_title, warn):
    places, segs, order = {}, [], 0
    dropped = []
    for it in items:
        k = _map_key(it, pd)
        if not k:
            if (it['key'] or it['name']) and not (it['place'] or {}).get('far_ll'):   # 먼 출발 공항은 지도 밖이 당연 — 경고 안 함
                dropped.append(it['name'])
            continue
        p = pd.places[k]
        if k not in places:
            if len(places) >= MAX_MAP_PLACES:
                dropped.append(it['name'])
                continue
            e = {'lines': []}
            if p.get('cat') == 'stay':
                nm = p.get('name') or k
                e['name'] = '★ 숙소 · ' + (nm if len(nm) <= 8 else nm.split(' ')[0])
            else:
                order += 1
                e['no'] = str(order)
            places[k] = e
        e = places[k]
        if pd.meta.get('generic') and 'll' not in e:      # 기본판: 팩 places.json 에 없는 곳 — 지도 칸을 직접 준다
            from .generic import KINDS
            kd = KINDS.get(p.get('kind'), KINDS['landmark'])
            nm = it['name'] if k == it['key'] and it['name'] else p.get('name')     # 칸 이름을 고친 곳(국내 끝날 「서울 도착」)도 지도에 같게
            e.update({'ll': p['ll'], 'name': e.get('name') or cut(nm or k, 12), 'icon': kd[2], 'cat': kd[1]})
            if p.get('zh') and re.search(r'[぀-ヿ㐀-鿿]', p['zh']):
                e['zh'] = cut(p['zh'], 10)
        if (p.get('cat') == 'sun' or it['look']) and p.get('cat') != 'stay':
            e['sun'] = True
        if len(e['lines']) < 6:
            e['lines'].append([it['ts'], cut(it['note'] or it['name'], 16)])
    for nm in dropped:
        if nm:
            warn('%d일 지도: %s은 좌표가 없어 지도에서 뺌' % (n, cut(nm, 16)))
    for i, l in enumerate(lg):
        if not l or l.get('same'):
            continue
        a, b = _map_key(items[i], pd), _map_key(items[i + 1], pd)
        if not a or not b or a == b or a not in places or b not in places:
            continue
        if len(segs) >= MAX_MAP_SEGS:
            warn('%d일 지도: 선이 %d개를 넘어 뒤를 뺌' % (n, MAX_MAP_SEGS))
            break
        segs.append({'a': a, 'b': b, 'label': cut(l['label'].replace(' · 이동 ⏳ 확인 필요', ' ⏳'), 18),
                     'mode': MAP_MODE.get(l['mode'], 'car')})
    out = {'track': 'TRACK %d · %s' % (n, side), 'head': cut(day['title'], 24),
            'relay': cut('%s → %s' % (cut(prev_title, 10), cut(day['big'], 16)), 30),
            'date_line': date_line, 'sun': [sun['sunrise'][:5], sun['sunset'][:5]],
            'places': places, 'segs': segs}
    if pd.meta.get('generic') and (pd.geo or {}).get('sunset_bearing') is not None:
        out['sunset_bearing'] = pd.geo['sunset_bearing']
    return out
