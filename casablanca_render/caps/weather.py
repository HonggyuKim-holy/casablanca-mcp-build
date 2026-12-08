# -*- coding: utf-8 -*-
"""C-WEATHER 날씨 — 평년값(지면용) · 당일 예보(현장판용) · 옷차림 층 수 힌트.

능력 계약(casablanca_v3/05_capabilities.md §3 · §4):
  입력  지역 · 날짜     출력  평년 최고·최저·강수·일교차(현장판은 당일 예보)
  품질선 출처·기간 표시  검증  기상 기관 우선     없을 때 「평년값 미확인」
  대체 순서 1 기상 기관 → 2 날씨 조회(웹).

공급자(키 없음 · 위경도와 날짜만 보냄):
  평년값  Open-Meteo Historical Weather API(archive-api.open-meteo.com) — ECMWF ERA5 재분석 격자값.
          ※ 기상 기관(ECMWF)이 만든 자료지만 관측소 30년 평년값(WMO)은 아니다.
            「최근 10년 · 같은 날짜 ±3일 평균」으로 적고, 결과에 source_kind로 밝힌다.
  예보    Open-Meteo Forecast API(api.open-meteo.com) — 각국 기상 기관 수치예보 결합(best match) · 16일 안.

    from casablanca_render.caps.weather import normals, forecast, layers_hint
    n = normals(25.0330, 121.5654, "2026-12-18", place="타이베이")
    h = layers_hint(n)                 # 계산만 — 조회 없음

지역 이름 → 위경도는 C-GEO 몫이라 여기서는 위경도를 받는다(place는 표시용 이름).
결과 dict: status · label · 출처 · period(기간) · as_of · checked_at · method · cached · elapsed_ms.
"""
import datetime as _dt
import time, urllib.parse

from .fx import TIMEOUT, _get_json, _ms, _now_iso, _date

FAIL_NORMALS = "평년값 미확인"
FAIL_FORECAST = "예보 미확인"
FORECAST_DAYS = 16                 # Open-Meteo 예보 범위(오늘 포함 16일)
ARCHIVE_LAG = 7                    # 재분석 자료는 며칠 늦게 들어온다 — 넉넉히 7일 전까지만 쓴다
WET_MM = 1.0                       # 강수일 = 일 강수량 1.0mm 이상(WMO·기상청 강수일 기준)
MIN_COVERAGE = 0.8                 # 기대 일수의 80% 미만이면 평년값으로 쓰지 않는다
FORECAST_TTL = 3 * 3600            # 예보 캐시 3시간

NOT_STATION = "ERA5 재분석 · 관측소 평년값 아님"   # 라벨·캡션에 꼭 붙인다(읽는 사람이 관측소 평년값으로 오해하지 않게)
SRC_ARCHIVE = {"id": "open-meteo-archive", "name": "Open-Meteo Historical Weather API (ECMWF ERA5 재분석)",
               "kind": "기상 기관 재분석 격자값 — 관측소 평년값 아님"}
SRC_FORECAST = {"id": "open-meteo-forecast", "name": "Open-Meteo Forecast API (기상 기관 수치예보 결합)",
                "kind": "기상 기관 수치예보"}

# WMO 날씨 코드 → 한국어(Open-Meteo 문서의 코드 표)
WMO = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "서리 안개",
       51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비", 56: "어는 이슬비", 57: "강한 어는 이슬비",
       61: "약한 비", 63: "비", 65: "강한 비", 66: "어는 비", 67: "강한 어는 비",
       71: "약한 눈", 73: "눈", 75: "강한 눈", 77: "싸락눈", 80: "약한 소나기", 81: "소나기",
       82: "강한 소나기", 85: "약한 눈 소나기", 86: "강한 눈 소나기", 95: "뇌우",
       96: "우박 동반 뇌우", 99: "강한 우박 동반 뇌우"}


def _md_in(year, md):
    """그해의 같은 월·일(2/29는 평년이면 2/28)."""
    m, d = md
    try:
        return _dt.date(year, m, d)
    except ValueError:
        return _dt.date(year, m, 28)


def _inputs(lat, lon, date, years=1, window=0):
    """입력 검사 — (lat, lon, day). 잘못되면 ValueError(호출한 쪽이 「미확인」으로 돌려준다)."""
    try:
        la, lo = float(lat), float(lon)
    except (TypeError, ValueError):
        raise ValueError(f"위경도가 숫자가 아님: {lat!r}, {lon!r}") from None
    if not (-90 <= la <= 90 and -180 <= lo <= 180):
        raise ValueError(f"위경도 범위 밖: {la}, {lo}")
    try:
        day = _date(date)
    except (TypeError, ValueError):
        raise ValueError(f"날짜 형식 오류(YYYY-MM-DD): {date!r}") from None
    if day is None:
        raise ValueError("날짜가 없음")
    if not (isinstance(years, int) and 1 <= years <= 40):
        raise ValueError(f"years는 1~40 정수: {years!r}")
    if not (isinstance(window, int) and 0 <= window <= 15):
        raise ValueError(f"window는 0~15 정수: {window!r}")
    return la, lo, day


def _bad_input(kind, method, fail, place, lat, lon, date, src, err, t0, blank):
    out = {"capability": "C-WEATHER", "kind": kind, "method": method, "place": place,
           "lat": lat, "lon": lon, "date": str(date), "checked_at": _now_iso(), "source": dict(src),
           "status": fail, "label": fail, "cached": False, "error": f"입력 오류 — {err}"[:200]}
    out.update(blank, elapsed_ms=_ms(t0))
    return out


def _avg(xs):
    return round(sum(xs) / len(xs), 1) if xs else None


def normals(lat, lon, date, *, years=10, window=3, place="", today=None,
            timeout=TIMEOUT, cache_dir=None, use_cache=True):
    """최근 years년, 같은 날짜 ±window일의 평균 최고·최저·일교차와 강수일 비율.

    한 번의 요청으로 years년 구간을 받아 날짜 창만 골라 낸다(연도별 요청 10번보다 빠르다).
    """
    t0 = time.perf_counter()
    try:
        lat, lon, day = _inputs(lat, lon, date, years, window)
        today = _date(today) or _dt.date.today()
    except ValueError as e:
        return _bad_input("normals", "조회+계산", FAIL_NORMALS, place, lat, lon, date, SRC_ARCHIVE, e, t0,
                          dict(tmax_avg=None, tmin_avg=None, diurnal_avg=None, wet_day_ratio=None,
                               precip_avg_mm=None))
    out = {"capability": "C-WEATHER", "kind": "normals", "method": "조회+계산", "place": place,
           "lat": round(lat, 4), "lon": round(lon, 4), "date": day.isoformat(),
           "checked_at": _now_iso(), "source": dict(SRC_ARCHIVE)}
    md = (day.month, day.day)
    limit = today - _dt.timedelta(days=ARCHIVE_LAG)
    yrs, y = [], today.year
    while len(yrs) < years and y > today.year - years - 3:
        if _md_in(y, md) + _dt.timedelta(days=window) <= limit:
            yrs.append(y)
        y -= 1
    yrs.sort()
    # 창은 「기준 연도 → (시작, 끝)」. 12/31 ±3일처럼 창이 해를 넘으면 자료 날짜의 연도가 기준 연도와 달라지므로,
    # 자료 날짜는 연도로 찾지 않고 어느 창에든 들어가는지로 고른다(창끼리는 겹치지 않는다).
    wins = {y: (_md_in(y, md) - _dt.timedelta(days=window), _md_in(y, md) + _dt.timedelta(days=window)) for y in yrs}
    spans = sorted(wins.values())
    start, end = spans[0][0], spans[-1][1]
    q = {"latitude": f"{float(lat):.4f}", "longitude": f"{float(lon):.4f}", "start_date": start.isoformat(),
         "end_date": end.isoformat(), "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
         "timezone": "auto"}
    url = "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(q, safe=",")
    out["source"]["url"] = url
    out["period"] = {"years": [yrs[0], yrs[-1]], "n_years": len(yrs), "window_days": window,
                     "label": f"{yrs[0]}–{yrs[-1]}년 {md[0]}/{md[1]} ±{window}일 평균(최근 {len(yrs)}년 · {NOT_STATION})"}
    try:
        body, cached = _get_json(url, ttl=lambda b: None if isinstance(b.get("daily"), dict) else False,
                                 timeout=timeout, cache_dir=cache_dir, use_cache=use_cache)
        dd = body["daily"]
        tx, tn, dr, wet, pr = [], [], [], 0, []
        for t, a, b, p in zip(dd["time"], dd["temperature_2m_max"], dd["temperature_2m_min"], dd["precipitation_sum"]):
            d = _dt.date.fromisoformat(t)
            if not any(s <= d <= e for s, e in spans) or a is None or b is None or p is None:
                continue
            tx.append(a); tn.append(b); dr.append(a - b); pr.append(p); wet += p >= WET_MM
        expect = len(yrs) * (2 * window + 1)
        if len(tx) < MIN_COVERAGE * expect:
            raise ValueError(f"자료 부족 {len(tx)}/{expect}일")
    except Exception as e:                         # noqa: BLE001 — 값을 지어내지 않고 미확인으로
        out.update(status=FAIL_NORMALS, label=FAIL_NORMALS, cached=False, error=f"{type(e).__name__}: {e}"[:200],
                   tmax_avg=None, tmin_avg=None, diurnal_avg=None, wet_day_ratio=None, precip_avg_mm=None,
                   elapsed_ms=_ms(t0))
        return out
    out.update(status="ok", label=None, cached=cached, n_days=len(tx),
               tmax_avg=_avg(tx), tmin_avg=_avg(tn), diurnal_avg=_avg(dr),
               wet_day_ratio=round(wet / len(tx), 2), wet_day_rule=f"일 강수 {WET_MM}mm 이상",
               precip_avg_mm=_avg(pr), as_of=f"{start.isoformat()}~{end.isoformat()}",
               grid={"lat": body.get("latitude"), "lon": body.get("longitude"), "elevation_m": body.get("elevation"),
                     "timezone": body.get("timezone")},
               caption=(f"평년(최근 {len(yrs)}년 {md[0]}/{md[1]} ±{window}일) 최고 {_avg(tx)}° · 최저 {_avg(tn)}° · "
                        f"비 온 날 {round(wet / len(tx) * 100)}% — {SRC_ARCHIVE['name']} · 관측소 평년값 아님"),
               elapsed_ms=_ms(t0))
    return out


def forecast(lat, lon, date, *, place="", today=None, timeout=TIMEOUT, cache_dir=None, use_cache=True):
    """현장판용 당일 예보. 오늘부터 16일 안의 날짜만(밖이면 「예보 미확인」)."""
    t0 = time.perf_counter()
    blank = dict(tmax=None, tmin=None, diurnal=None, precip_mm=None, precip_prob_pct=None,
                 weather_code=None, weather_label=None, cached=False)
    try:
        lat, lon, day = _inputs(lat, lon, date)
        today = _date(today) or _dt.date.today()
    except ValueError as e:
        return _bad_input("forecast", "조회", FAIL_FORECAST, place, lat, lon, date, SRC_FORECAST, e, t0, blank)
    out = {"capability": "C-WEATHER", "kind": "forecast", "method": "조회", "place": place,
           "lat": round(lat, 4), "lon": round(lon, 4), "date": day.isoformat(),
           "checked_at": _now_iso(), "source": dict(SRC_FORECAST)}
    if not (0 <= (day - today).days < FORECAST_DAYS):
        out.update(status=FAIL_FORECAST, label=FAIL_FORECAST, error=f"예보 범위 밖(오늘부터 {FORECAST_DAYS}일 안만)",
                   elapsed_ms=_ms(t0), **blank)
        return out
    q = {"latitude": f"{float(lat):.4f}", "longitude": f"{float(lon):.4f}", "start_date": day.isoformat(),
         "end_date": day.isoformat(), "timezone": "auto",
         "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,weather_code"}
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(q, safe=",")
    out["source"]["url"] = url
    try:
        body, cached = _get_json(url, ttl=lambda b: FORECAST_TTL if isinstance(b.get("daily"), dict) else False,
                                 timeout=timeout, cache_dir=cache_dir, use_cache=use_cache)
        dd = body["daily"]
        i = dd["time"].index(day.isoformat())
        tx, tn = dd["temperature_2m_max"][i], dd["temperature_2m_min"][i]
        if tx is None or tn is None:
            raise ValueError("기온 값 없음")
    except Exception as e:                         # noqa: BLE001
        out.update(status=FAIL_FORECAST, label=FAIL_FORECAST, error=f"{type(e).__name__}: {e}"[:200],
                   elapsed_ms=_ms(t0), **blank)
        return out
    code = (dd.get("weather_code") or [None])[i]
    prob = (dd.get("precipitation_probability_max") or [None])[i]
    out.update(status="ok", label=None, cached=cached, tmax=tx, tmin=tn, diurnal=round(tx - tn, 1),
               precip_mm=(dd.get("precipitation_sum") or [None])[i], precip_prob_pct=prob,
               weather_code=code, weather_label=WMO.get(code), as_of=day.isoformat(),
               grid={"lat": body.get("latitude"), "lon": body.get("longitude"), "elevation_m": body.get("elevation"),
                     "timezone": body.get("timezone")},
               caption=f"{day.isoformat()} 예보 최고 {tx}° · 최저 {tn}°"
                       + (f" · 강수 확률 {prob}%" if prob is not None else "") + f" — {SRC_FORECAST['name']}",
               elapsed_ms=_ms(t0))
    return out


# ---------------------------------------------------------------- 코디 도우미(계산)
# 근거: 국내에서 흔히 쓰는 「기온별 옷차림」 표(28°↑ 민소매·반팔 / 23~27° 반팔·얇은 셔츠 /
# 20~22° 얇은 가디건 / 17~19° 맨투맨·얇은 니트 / 12~16° 자켓·가디건 / 9~11° 트렌치·야상 /
# 5~8° 코트·히트텍 / 4°↓ 패딩)을 「겹쳐 입는 층 수」로 묶은 것. 기상청 공식 기준이 아니며,
# 평년값에는 바람·습도·햇볕이 없어 체감과 다를 수 있다(문서에 「힌트」로만 쓴다).
# (하한 °C, 층 수, 예시) — 위에서부터 첫 번째로 맞는 줄
LAYER_RULES = (
    (23, 1, "반팔·얇은 셔츠"),
    (17, 2, "긴팔 + 얇은 겉옷(가디건)"),
    (9, 3, "긴팔 + 니트·맨투맨 + 자켓"),
    (5, 4, "내의 + 긴팔 + 니트 + 코트"),
    (-99, 5, "내의 + 긴팔 + 니트 + 경량 패딩 + 두꺼운 겉옷"),
)
BIG_SWING = 10.0                   # 일교차 10° 이상 = 「큼」(기상청 일교차 주의 표현 관행)
UMBRELLA_RATIO = (0.35, 0.2)       # 강수일 비율: 35%↑ 방수 겉옷+우산 · 20%↑ 접이 우산
UMBRELLA_PROB = 50                 # 예보 강수 확률 50%↑ 우산


def _layers(t):
    for lo, n, ex in LAYER_RULES:
        if t >= lo:
            return n, ex
    return LAYER_RULES[-1][1], LAYER_RULES[-1][2]


def layers_hint(w):
    """normals() 또는 forecast() 결과 → 낮/아침저녁 층 수와 챙길 것. 조회 없이 계산만."""
    t0 = time.perf_counter()
    tx = w.get("tmax_avg", w.get("tmax")) if w else None
    tn = w.get("tmin_avg", w.get("tmin")) if w else None
    base = {"capability": "C-WEATHER", "kind": "layers_hint", "method": "계산",
            "rule": "기온별 옷차림 표 → 층 수(공식 기준 아님)", "based_on": (w or {}).get("kind")}
    if not w or w.get("status") != "ok" or tx is None or tn is None:
        base.update(status=(w or {}).get("label") or FAIL_NORMALS, label=(w or {}).get("label") or FAIL_NORMALS,
                    day_layers=None, night_layers=None, extras=[], text=None, elapsed_ms=_ms(t0))
        return base
    dn, dex = _layers(tx)
    nn, nex = _layers(tn)
    extras = []
    swing = w.get("diurnal_avg", w.get("diurnal"))
    if swing is not None and swing >= BIG_SWING:
        extras.append(f"일교차 {swing}° — 벗고 입기 쉬운 겉옷")
    r = w.get("wet_day_ratio")
    if r is not None:
        if r >= UMBRELLA_RATIO[0]:
            extras.append(f"비 온 날 {round(r * 100)}% — 방수 겉옷 · 접이 우산")
        elif r >= UMBRELLA_RATIO[1]:
            extras.append(f"비 온 날 {round(r * 100)}% — 접이 우산")
    p = w.get("precip_prob_pct")
    if p is not None and p >= UMBRELLA_PROB:
        extras.append(f"강수 확률 {p}% — 우산")
    text = f"낮 {dn}겹({dex}) · 아침저녁 {nn}겹({nex})"
    if extras:
        text += " · " + " · ".join(extras)
    base.update(status="ok", label=None, day_layers=dn, night_layers=nn, day_example=dex, night_example=nex,
                extras=extras, text=text, source=w.get("source"), period=w.get("period"), elapsed_ms=_ms(t0))
    return base
