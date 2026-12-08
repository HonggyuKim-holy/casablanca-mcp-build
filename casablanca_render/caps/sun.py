# -*- coding: utf-8 -*-
"""C-SUN 일출·일몰 — 계산(NOAA 태양 위치 알고리즘) + 조회(공개 API) 교차 대조.

능력 계약(casablanca_v3/05_capabilities.md §3·§4 C-SUN):
  입력   도시 위경도 · 날짜 · 시간대(IANA 이름 — 서머타임은 zoneinfo가 반영)
  출력   일출·일몰 시각(조회값 + 계산값)
  품질선 두 값 차이 ≤ 5분
  검증   조회값 ↔ 천문 계산값 교차 대조
  없을 때 조회 두 곳 대조 → 그것도 없으면 「미확인」(일몰 역산 금지 표시)
  C-SUN은 1차부터 조회와 계산을 둘 다 한다(일몰 역산의 뿌리).

조회 대체 순서: 1 천문 기관(USNO aa.usno.navy.mil · 키 없음) → 2 일출몰 조회 서비스
(api.sunrise-sunset.org · 키 없음). 보내는 것은 위경도·날짜·시간대뿐(개인정보 없음).
시간 제한 8초 · 파일 캐시 out/cache/sun/(365일) · 오프라인이면 계산값만 + 「조회 미확인」
→ 계약대로 판정 「미확인」 · 일몰 역산 금지(allow_provisional=True일 때만 잠정 허용 + 2차 재조회 표시).

    from casablanca_render.caps.sun import compute, lookup, sun_times, light_row, light_table
    r = sun_times(25.033, 121.565, "2026-12-15", "Asia/Taipei")
    r["sunset"]  → "17:07"        r["verdict"] → "일치" | "일치(조회 1곳)" | "확인 필요" | "미확인"
    r["backcalc"] → "ok" | "provisional" | "forbidden"   (일몰 역산 허용 여부)
    row = light_row(25.033, 121.565, "2026-12-15", "Asia/Taipei", place="象山")

값을 지어내지 않는다: 못 구한 칸은 None, 이유는 notes에 적는다.
결과 dict마다 source(출처) · as_of(확인 날짜) · method(계산|조회|계산+조회)가 있다.
"""
import datetime as _dt
import http.client, json, math, os, re, tempfile, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(ROOT, "out", "cache", "sun")
CACHE_TTL_DAYS = 365         # 천문값은 안 변하지만 공급자 계산식이 바뀔 수 있어 1년마다 다시 받음
YEAR_MIN, YEAR_MAX = 1900, 2100   # NOAA 식 권장 범위(그 밖은 오차 큼 · timestamp 오류)
TZ_WARN_H = 3                # 남중이 현지 12시에서 3시간 넘게 벗어나면 시간대 의심
TIMEOUT = 8.0
FETCH_ERRORS = (urllib.error.URLError, TimeoutError, OSError, ValueError, http.client.HTTPException)
PARSE_ERRORS = (KeyError, TypeError, ValueError, AttributeError, IndexError)
TOLERANCE_MIN = 5            # 품질선: 조회 ↔ 계산 차 ≤ 5분
LEAD_MIN = (60, 80)          # 내용 계약 A13: 도착 = 일몰 −60~80분

# 천정각(도). 90.833 = 대기 굴절 34′ + 태양 반지름 16′ (NOAA 표준) · 96 = 시민박명 · 84 = 고도 +6°(금빛 시간 시작)
Z_SUN, Z_CIVIL, Z_GOLDEN = 90.833, 96.0, 84.0

SRC_CALC = "NOAA 태양 위치 알고리즘(Meeus 기반 · 대기 굴절 −0.833° 포함 · 표고 보정 없음) — casablanca_render.caps.sun"
PROVIDERS = {
    "usno": ("미 해군 천문대(USNO) 천문 응용부 rstt/oneday", "https://aa.usno.navy.mil/api/rstt/oneday"),
    "sunrise-sunset": ("sunrise-sunset.org 공개 API", "https://api.sunrise-sunset.org/json"),
}
DEFAULT_ORDER = ("usno", "sunrise-sunset")
EVENTS = ("civil_dawn", "sunrise", "solar_noon", "sunset", "civil_dusk")
COMPARE = ("civil_dawn", "sunrise", "sunset", "civil_dusk")
UA = "casablanca-render/1.0 (sun times)"


# ---------------------------------------------------------------- 입력 점검
def _check(lat, lon, day, tz):
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        raise ValueError(f"위경도는 숫자여야 합니다: {lat!r}, {lon!r}") from None
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        raise ValueError(f"위경도 범위 밖: 위도 {lat} (−90~90) · 경도 {lon} (−180~180)")
    if isinstance(day, _dt.datetime):
        day = day.date()
    elif isinstance(day, str):
        try:
            day = _dt.date.fromisoformat(day)
        except ValueError:
            raise ValueError(f"날짜는 YYYY-MM-DD: {day!r}") from None
    elif not isinstance(day, _dt.date):
        raise ValueError(f"날짜 형식을 모릅니다: {day!r}")
    if not (YEAR_MIN <= day.year <= YEAR_MAX):
        raise ValueError(f"연도 범위 밖: {day.year} ({YEAR_MIN}~{YEAR_MAX}만 계산)")
    if isinstance(tz, str):
        try:
            tzi = ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"시간대 이름을 모릅니다(IANA 이름, 예: Asia/Taipei): {tz!r}") from None
    else:
        raise ValueError(f"시간대는 IANA 이름 문자열: {tz!r}")
    return lat, lon, day, tzi


def _today():
    return _dt.date.today().isoformat()


# ---------------------------------------------------------------- NOAA 천문 계산
def _jd(t):
    """UTC datetime → 율리우스일."""
    return t.timestamp() / 86400.0 + 2440587.5


def _from_jd(jd):
    return _dt.datetime.fromtimestamp((jd - 2440587.5) * 86400.0, tz=_dt.timezone.utc)


def _sun(jd):
    """적위(도)와 균시차(분). NOAA General Solar Position 스프레드시트 식 그대로."""
    jc = (jd - 2451545.0) / 36525.0
    L0 = (280.46646 + jc * (36000.76983 + jc * 0.0003032)) % 360
    M = 357.52911 + jc * (35999.05029 - 0.0001537 * jc)
    e = 0.016708634 - jc * (0.000042037 + 0.0000001267 * jc)
    Mr = math.radians(M)
    C = (math.sin(Mr) * (1.914602 - jc * (0.004817 + 0.000014 * jc))
         + math.sin(2 * Mr) * (0.019993 - 0.000101 * jc) + math.sin(3 * Mr) * 0.000289)
    omega = math.radians(125.04 - 1934.136 * jc)
    lam = math.radians(L0 + C - 0.00569 - 0.00478 * math.sin(omega))
    eps0 = 23 + (26 + (21.448 - jc * (46.815 + jc * (0.00059 - jc * 0.001813))) / 60) / 60
    eps = math.radians(eps0 + 0.00256 * math.cos(omega))
    decl = math.degrees(math.asin(math.sin(eps) * math.sin(lam)))
    y = math.tan(eps / 2) ** 2
    L0r = math.radians(L0)
    eqt = 4 * math.degrees(y * math.sin(2 * L0r) - 2 * e * math.sin(Mr)
                           + 4 * e * y * math.sin(Mr) * math.cos(2 * L0r)
                           - 0.5 * y * y * math.sin(4 * L0r) - 1.25 * e * e * math.sin(2 * Mr))
    return decl, eqt


def _utc_min(jd):
    f = (jd - 0.5) % 1.0
    return f * 1440.0


def _wrap(m):
    """분 차이를 (−720, 720]로."""
    m = (m + 720.0) % 1440.0 - 720.0
    return 720.0 if m == -720.0 else m


def _transit(jd, lon):
    for _ in range(3):
        _, eqt = _sun(jd)
        jd += _wrap(720.0 - 4.0 * lon - eqt - _utc_min(jd)) / 1440.0
    return jd


def _cos_ha(lat, decl, zenith):
    la, d = math.radians(lat), math.radians(decl)
    return (math.cos(math.radians(zenith)) - math.sin(la) * math.sin(d)) / (math.cos(la) * math.cos(d))


def _event(noon, lat, lon, zenith, sign):
    """sign −1 = 아침(오르는 쪽) · +1 = 저녁. 없으면 (None, 'below'|'above')."""
    jd = noon
    for _ in range(5):
        decl, eqt = _sun(jd)
        c = _cos_ha(lat, decl, zenith)
        if c > 1:
            return None, "below"
        if c < -1:
            return None, "above"
        ha = math.degrees(math.acos(c))
        target = 720.0 - 4.0 * lon - eqt + sign * 4.0 * ha
        step = _wrap(target - _utc_min(jd))
        if jd == noon:                       # 첫 걸음은 방향을 강제(정오에서 ±HA)
            step = sign * abs(step) if abs(step) > 1 else step
        jd += step / 1440.0
        if abs(step) < 0.01:
            break
    return jd, None


def _fmt(t, day):
    """가장 가까운 분으로 반올림한 HH:MM. 날짜가 다르면 (+1일)/(−1일)."""
    if t is None:
        return None
    r = (t + _dt.timedelta(seconds=30)).replace(second=0, microsecond=0)
    s = r.strftime("%H:%M")
    dd = (r.date() - day).days
    return s if dd == 0 else f"{s}({dd:+d}일)"


def compute(lat, lon, day, tz):
    """계산값만(네트워크 없음). 극야·백야면 해당 칸 None + status.

    반환: date · tz · utc_offset · dst · sunrise · sunset · civil_dawn · civil_dusk · solar_noon
          · golden_start(저녁 고도 +6°) · day_length_min · status(정상|극야|백야) · civil_status
          · iso{칸: ISO 초 단위} · method="계산" · source · as_of
    """
    lat, lon, day, tzi = _check(lat, lon, day, tz)
    local_noon = _dt.datetime(day.year, day.month, day.day, 12, 0, tzinfo=tzi)
    noon = _transit(_jd(local_noon.astimezone(_dt.timezone.utc)), lon)
    decl, _ = _sun(noon)

    out_t, flags = {}, {}
    for key, z, s in (("sunrise", Z_SUN, -1), ("sunset", Z_SUN, 1), ("civil_dawn", Z_CIVIL, -1),
                      ("civil_dusk", Z_CIVIL, 1), ("golden_start", Z_GOLDEN, 1)):
        jd, flag = _event(noon, lat, lon, z, s)
        out_t[key] = _from_jd(jd).astimezone(tzi) if jd is not None else None
        flags[key] = flag
    out_t["solar_noon"] = _from_jd(noon).astimezone(tzi)

    def state(k):
        f = flags[k]
        return "정상" if f is None else ("극야" if f == "below" else "백야")

    status = state("sunrise") if flags["sunrise"] else state("sunset")
    civil = state("civil_dawn") if flags["civil_dawn"] else state("civil_dusk")
    if status == "정상":
        dl = round((out_t["sunset"] - out_t["sunrise"]).total_seconds() / 60)
    else:
        dl = 0 if status == "극야" else 1440
    off = local_noon.utcoffset()
    res = {
        "lat": lat, "lon": lon, "date": day.isoformat(), "tz": tzi.key,
        "utc_offset": _fmt_off(off), "dst": bool(local_noon.dst()),
        **{k: _fmt(out_t[k], day) for k in (*EVENTS, "golden_start")},
        "day_length_min": dl, "status": status, "civil_status": civil,
        "iso": {k: (v.isoformat(timespec="seconds") if v else None) for k, v in out_t.items()},
        "method": "계산", "source": SRC_CALC, "as_of": _today(),
        "notes": [],
    }
    if status == "극야":
        res["notes"].append("극야 — 해가 하루 종일 지평선 아래(일출·일몰 없음)")
    elif status == "백야":
        res["notes"].append("백야 — 해가 하루 종일 지평선 위(일출·일몰 없음)")
    if abs(lat) > 72:
        res["notes"].append("위도 72° 넘음 — NOAA 계산 오차가 커질 수 있음(조회값 우선)")
    sn = out_t["solar_noon"]
    noon_h = (sn - sn.replace(hour=12, minute=0, second=0, microsecond=0)).total_seconds() / 3600
    if abs(noon_h) > TZ_WARN_H:
        res["notes"].append(f"시간대 의심 — 남중 {res['solar_noon']}(현지 12시와 {noon_h:+.1f}시간 차) · "
                            f"위경도와 시간대({tzi.key})가 맞는지 확인 필요")
    return res


def _fmt_off(off):
    m = int(off.total_seconds() // 60)
    sg = "+" if m >= 0 else "-"
    m = abs(m)
    return f"{sg}{m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------- 조회(공개 API · 캐시)
def _http_get(url, timeout):
    """시험에서 바꿔 끼우는 자리. JSON 반환, 실패는 예외."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _fetch(url, timeout):
    """(응답, 오류 문구). 네트워크·HTTP·디코드 오류는 모두 오류 문구로(예외를 밖으로 내지 않음)."""
    try:
        data = _http_get(url, timeout)
    except FETCH_ERRORS as e:
        return None, f"{type(e).__name__}: {e}"
    if data is None:                                            # JSON null — 빈 응답
        return None, "응답 형식 다름: 빈 응답(null)"
    return data, None


def _cache_path(cache_dir, provider, lat, lon, day, tzname):
    tzs = re.sub(r"[^A-Za-z0-9]+", "-", tzname)
    return os.path.join(cache_dir, f"{provider}_{lat:.4f}_{lon:.4f}_{day.isoformat()}_{tzs}.json")


def _cache_read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _cache_write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _cache_drop(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _hhmm(s):
    m = re.match(r"\s*(\d{1,2}):(\d{2})", s or "")
    if not m:
        raise ValueError(f"시각 형식 다름: {s!r}")
    return int(m.group(1)) * 60 + int(m.group(2))


def _hhmm_to_iso(day, s, tzi):
    mins = _hhmm(s)
    t = _dt.datetime(day.year, day.month, day.day, mins // 60, mins % 60, tzinfo=tzi)
    return t.isoformat(timespec="seconds")


def _url(provider, lat, lon, day, tzi):
    base = PROVIDERS[provider][1]
    if provider == "usno":
        noon = _dt.datetime(day.year, day.month, day.day, 12, tzinfo=tzi)
        off = noon.utcoffset().total_seconds() / 3600       # 서머타임 포함 오프셋을 그대로 넘김(dst=false)
        q = {"date": day.isoformat(), "coords": f"{lat:.4f},{lon:.4f}", "tz": f"{off:g}", "dst": "false"}
    else:
        q = {"lat": f"{lat:.4f}", "lng": f"{lon:.4f}", "date": day.isoformat(), "formatted": "0", "tzid": tzi.key}
    return base + "?" + urllib.parse.urlencode(q)


_USNO = {"Begin Civil Twilight": "civil_dawn", "Rise": "sunrise", "Upper Transit": "solar_noon",
         "Set": "sunset", "End Civil Twilight": "civil_dusk"}
_SS = {"civil_twilight_begin": "civil_dawn", "sunrise": "sunrise", "solar_noon": "solar_noon",
       "sunset": "sunset", "civil_twilight_end": "civil_dusk"}
_EVENING = (("sunrise", "sunset"), ("civil_dawn", "civil_dusk"))


def _usno_rows(data):
    """USNO 응답 → ({칸: 'HH:MM'}, 지평선 상태, 박명 상태).

    「continuously above/below the Horizon」만 극야·백야로 읽는다.
    「continuously above the Twilight Limit」는 일출·일몰은 있는데 밤새 시민박명인 날(위도 60.6° 이상 하지 무렵)
    — 지평선 상태가 아니라 박명 상태(civil_status)로 따로 적는다.
    """
    rows = data["properties"]["data"]["sundata"]
    if not isinstance(rows, list):
        raise ValueError("sundata가 목록이 아님")
    times, status, civil = {}, "정상", "정상"
    for r in rows:
        if not isinstance(r, dict):
            raise ValueError("sundata 행이 dict가 아님")
        ph = str(r.get("phen") or "")
        low = ph.lower()
        if "continuously" in low:
            kind = "극야" if "below" in low else ("백야" if "above" in low else None)
            if kind and "horizon" in low:
                status = kind
            elif kind and "twilight" in low:
                civil = kind
            continue
        if ph in _USNO and r.get("time"):
            times[_USNO[ph]] = r["time"]
    if status != "정상" and civil == "정상" and not any(k in times for k in ("civil_dawn", "civil_dusk")):
        civil = status                                         # 지평선 백야면 박명도 하루 종일
    return times, status, civil


def _parse(provider, data, day, tzi, data_next=None):
    """원 응답 → {"iso": {칸: ISO|None}, "status", "civil_status", "need_next", "warnings"}.

    형식이 다르거나 쓸 값이 하나도 없으면 ValueError(캐시에 남기지 않음).
    USNO는 「그 날짜에 일어난 사건」을 적는다 — 남중 전의 Set/End Civil Twilight는 전날 저녁 것이므로
    이 날짜 값으로 쓰지 않고, 이 날 저녁 사건은 다음 날 표(data_next)의 남중 전 값에서 가져온다.
    """
    if not isinstance(data, dict):
        raise ValueError(f"응답이 dict가 아님({type(data).__name__})")
    iso, warn = dict.fromkeys(EVENTS), []
    need_next = False
    if provider == "usno":
        times, status, civil = _usno_rows(data)
        transit = _hhmm(times["solar_noon"]) if "solar_noon" in times else 12 * 60
        for k, s in times.items():
            if k in ("sunset", "civil_dusk") and _hhmm(s) < transit:
                warn.append(f"USNO {k} {s}는 전날 저녁 사건 — 이 날짜 값으로 쓰지 않음")
                continue
            if k in ("sunrise", "civil_dawn") and _hhmm(s) > transit:
                warn.append(f"USNO {k} {s}는 다음 주기 사건 — 이 날짜 값으로 쓰지 않음")
                continue
            iso[k] = _hhmm_to_iso(day, s, tzi)
        missing = [ev for mo, ev in _EVENING if iso[mo] and not iso[ev]]
        if missing:
            if data_next is None:
                need_next = True
            else:
                nxt = day + _dt.timedelta(days=1)
                t2 = _usno_rows(data_next)[0] if data_next else {}   # {} = 다음 날 표 못 받음
                tr2 = _hhmm(t2["solar_noon"]) if "solar_noon" in t2 else 12 * 60
                for ev in missing:
                    if ev in t2 and _hhmm(t2[ev]) < tr2:             # 다음 날 새벽 = 이 날 저녁 사건
                        iso[ev] = _hhmm_to_iso(nxt, t2[ev], tzi)
                    elif data_next:
                        warn.append(f"USNO 다음 날 표에도 {ev} 없음")
        if not any(iso.values()) and status == "정상":
            raise ValueError("USNO 응답에 사건 시각도 극야·백야 표시도 없음(빈 응답)")
    else:
        if data.get("status") != "OK":
            raise ValueError(f"조회 상태 {data.get('status')!r}")
        res = data["results"]
        if not isinstance(res, dict) or "sunrise" not in res or "sunset" not in res:
            raise ValueError("results에 sunrise·sunset 없음")
        marker = {}
        for k, v in _SS.items():
            s = str(res.get(k) or "")
            if s.startswith("1970-"):
                marker[v] = _dt.datetime.fromisoformat(s).astimezone(_dt.timezone.utc).second
            elif s:
                iso[v] = _dt.datetime.fromisoformat(s).astimezone(tzi).isoformat(timespec="seconds")
        deeper = any(str(res.get(k) or "")[:4] not in ("", "1970") for k in (
            "nautical_twilight_begin", "nautical_twilight_end",
            "astronomical_twilight_begin", "astronomical_twilight_end"))
        status = civil = "정상"
        if iso["sunrise"] is None and iso["sunset"] is None:
            # 이 서비스는 극야·백야 모두 1970 값을 준다. 박명(시민·항해·천문)이 하나라도 있으면 해가 아래 = 극야.
            # 박명도 전혀 없으면 1970 표지 초로 가른다(관찰: 극야 00:00:00 · 백야 00:00:01 UTC — 2026-12-04 롱이어비엔 조회)
            if iso["civil_dawn"] or iso["civil_dusk"] or deeper:
                status = "극야"
            else:
                status = "백야" if marker.get("sunrise") == 1 else "극야"
        if iso["civil_dawn"] is None and iso["civil_dusk"] is None:
            civil = "백야" if status in ("정상", "백야") else "극야"
        if not any(iso.values()) and status == "정상":
            raise ValueError("sunrise-sunset 응답에 쓸 값 없음")
        noon = iso["solar_noon"]
        if noon and _dt.date.fromisoformat(noon[:10]) != day:
            warn.append(f"조회 날짜 어긋남 — 요청 {day.isoformat()} · 응답 남중 {noon[:10]}")
    return {"iso": iso, "status": status, "civil_status": civil, "need_next": need_next, "warnings": warn}


def lookup(lat, lon, day, tz, provider="usno", *, timeout=TIMEOUT, cache=True, cache_dir=None):
    """공개 API 한 곳 조회. 실패하면 값 None + status "조회 미확인"(지어내지 않음 · 예외를 내지 않음).

    반환: provider · status(정상|극야|백야|조회 미확인) · civil_status · sunrise… (HH:MM) · iso · method="조회"
          · source · url · as_of(실제 받은 날짜 — 캐시면 처음 받은 날) · cached · error · warnings
    """
    lat, lon, day, tzi = _check(lat, lon, day, tz)
    if provider not in PROVIDERS:
        raise ValueError(f"조회 공급자를 모릅니다: {provider!r} (가능: {', '.join(PROVIDERS)})")
    cache_dir = cache_dir or CACHE_DIR
    url = _url(provider, lat, lon, day, tzi)
    path = _cache_path(cache_dir, provider, lat, lon, day, tzi.key)
    base = {"provider": provider, "source": PROVIDERS[provider][0], "url": url, "method": "조회",
            "date": day.isoformat(), "tz": tzi.key}

    def done(p, as_of, cached, extra=()):
        hm = {k: (_fmt(_dt.datetime.fromisoformat(v), day) if v else None) for k, v in p["iso"].items()}
        return {**base, "status": p["status"], "civil_status": p["civil_status"], "as_of": as_of,
                "cached": cached, "error": None, "warnings": list(p["warnings"]) + list(extra),
                "iso": p["iso"], **hm}

    def fail(err):
        return {**base, "status": "조회 미확인", "civil_status": None, "as_of": None, "cached": False,
                "error": err, "warnings": [], "iso": dict.fromkeys(EVENTS), **dict.fromkeys(EVENTS)}

    stale = None
    if cache:
        hit = _cache_read(path)
        p = None
        if isinstance(hit, dict) and "raw" in hit:
            try:
                p = _parse(provider, hit["raw"], day, tzi, hit.get("raw_next"))
            except PARSE_ERRORS:
                p = None
        if p is None or p["need_next"]:
            if hit is not None:
                _cache_drop(path)                               # 못 읽는 캐시는 지우고 새로 받음
        else:
            try:
                age = (_dt.date.today() - _dt.date.fromisoformat(hit.get("as_of") or "")).days
            except (TypeError, ValueError):
                age = CACHE_TTL_DAYS + 1
            if age <= CACHE_TTL_DAYS:
                return done(p, hit.get("as_of"), True)
            stale = (p, hit.get("as_of"))

    raw, err = _fetch(url, timeout)
    p = None
    if raw is not None:
        try:
            p = _parse(provider, raw, day, tzi)
        except PARSE_ERRORS as e:
            err = f"응답 형식 다름: {type(e).__name__}: {e}"
    if p is None:
        if stale:
            return done(stale[0], stale[1], True, [f"캐시 {CACHE_TTL_DAYS}일 지남 — 재조회 실패({err}) · 이전 값 사용"])
        return fail(err)
    raw_next, complete, extra = None, True, []
    if p["need_next"]:                                          # 자정 넘는 일몰 — 다음 날 표 한 번 더
        nxt = day + _dt.timedelta(days=1)
        raw_next, err2 = _fetch(_url(provider, lat, lon, nxt, tzi), timeout)
        try:
            p = _parse(provider, raw, day, tzi, raw_next if raw_next is not None else {})
        except PARSE_ERRORS as e:
            raw_next, err2 = None, f"응답 형식 다름: {type(e).__name__}: {e}"
            p = _parse(provider, raw, day, tzi, {})
        if raw_next is None:
            complete = False
            extra.append(f"다음 날 표 조회 실패({err2}) — 자정 넘는 저녁 사건 미확인")
    as_of = _today()
    if cache and complete:
        try:
            entry = {"as_of": as_of, "url": url, "raw": raw}
            if raw_next is not None:
                entry["raw_next"] = raw_next
            _cache_write(path, entry)
        except OSError:
            pass                                                # 캐시 실패는 결과에 영향 없음
    return done(p, as_of, False, extra)


# ---------------------------------------------------------------- 대조(계약 본체)
def _diff_min(a_iso, b_iso):
    """두 시각 차(분). 하루 주기로 감지 않는다 — 날짜가 다른 조회값은 그대로 큰 차로 드러난다."""
    a = _dt.datetime.fromisoformat(a_iso)
    b = _dt.datetime.fromisoformat(b_iso)
    return round(abs((a - b).total_seconds()) / 60, 1)


def _compare(a, b, la="계산", lb="조회"):
    diffs, bad = {}, []
    if a["status"] != b["status"]:
        bad.append(f"상태 엇갈림: {la} {a['status']} · {lb} {b['status']}")
    for k in COMPARE:
        x, y = a["iso"].get(k), b["iso"].get(k)
        if x and y:
            diffs[k] = _diff_min(x, y)
            if diffs[k] > TOLERANCE_MIN:
                days = round(diffs[k] / 1440)
                if days >= 1 and abs(diffs[k] - days * 1440) <= 30:
                    bad.append(f"{k} 조회 날짜 어긋남(약 {days}일 차: {la} {x[:16]} · {lb} {y[:16]})")
                else:
                    bad.append(f"{k} 차 {diffs[k]}분 > {TOLERANCE_MIN}분({la} {x[11:16]} · {lb} {y[11:16]})")
        elif bool(x) != bool(y):
            diffs[k] = None
            bad.append(f"{k}: 한쪽만 값 있음({la} {a.get(k)} · {lb} {b.get(k)})")
    return diffs, bad


def sun_times(lat, lon, day, tz, *, online=True, providers=DEFAULT_ORDER, lookups=1,
              timeout=TIMEOUT, cache=True, cache_dir=None, allow_provisional=False):
    """C-SUN 본체: 계산값 + 조회값(대체 순서대로 lookups곳) 교차 대조.

    providers  조회 대체 순서. 2차 게이트는 1차와 다른 공급자를 앞에 둔다(예: ("sunrise-sunset", "usno")).
    lookups    받을 조회 수(1 = 1차 · 2 = 조회 두 곳 대조까지). online=True면 1 이상.
    allow_provisional  조회가 하나도 없을 때 계산값만으로 잠정 역산을 허용할지(기본 False = 계약대로 금지).
                       True면 backcalc "provisional" + recheck_required=True(2차 게이트 재조회 필수).

    반환(표시 값 = 계산값 · 조회는 대조용):
      sunrise · sunset · civil_dawn · civil_dusk · solar_noon · golden_start · status · civil_status
      calc{…} · lookups[{…}] · diff_min{공급자: {칸: 분}} · max_diff_min · lookups_wanted · lookups_ok
      verdict  "일치"(≤5분) | "일치(조회 N곳)"(받으려던 수보다 적게 대조) | "확인 필요"(>5분·상태 엇갈림·날짜 어긋남)
               | "미확인"(조회 하나도 없음 — 계산값만)
      backcalc "ok" | "provisional"(allow_provisional일 때만) | "forbidden"(일몰 역산 금지)
      recheck_required · method · source · as_of · notes
    """
    if online:
        if not isinstance(lookups, int) or isinstance(lookups, bool) or lookups < 1:
            raise ValueError(f"lookups는 1 이상의 정수(조회 끄려면 online=False): {lookups!r}")
        providers = tuple(providers or ())
        if not providers:
            raise ValueError("조회 공급자가 비었음(조회 끄려면 online=False)")
        for p in providers:
            if p not in PROVIDERS:
                raise ValueError(f"조회 공급자를 모릅니다: {p!r} (가능: {', '.join(PROVIDERS)})")
    calc = compute(lat, lon, day, tz)
    looks = []
    if online:
        def one(p):
            return lookup(lat, lon, day, tz, p, timeout=timeout, cache=cache, cache_dir=cache_dir)
        first, rest = list(providers[:lookups]), list(providers[lookups:])
        if len(first) > 1:                                      # 두 곳 대조는 동시에 부른다(기다림 = 느린 한 곳)
            with ThreadPoolExecutor(len(first)) as ex:
                looks = list(ex.map(one, first))
        else:
            looks = [one(p) for p in first]
        for p in rest:                                          # 못 받은 만큼 다음 순위로
            if sum(l["status"] != "조회 미확인" for l in looks) >= lookups:
                break
            looks.append(one(p))
    got = [l for l in looks if l["status"] != "조회 미확인"]
    notes = list(calc["notes"])
    for l in looks:
        if l["status"] == "조회 미확인":
            notes.append(f"조회 실패 {l['provider']}: {l['error']}")
        notes += [f"[{l['provider']}] {w}" for w in l.get("warnings") or []]
    diffs, bad = {}, []
    for l in got:
        d, b = _compare(calc, l, "계산", f"조회 {l['provider']}")
        diffs[l["provider"]] = d
        bad += [f"[{l['provider']}] {x}" for x in b]
    if len(got) >= 2:                                           # 조회 두 곳끼리도 대조
        _, b = _compare(got[0], got[1], f"조회1 {got[0]['provider']}", f"조회2 {got[1]['provider']}")
        bad += [f"[조회끼리] {x}" for x in b]
    vals = [v for d in diffs.values() for v in d.values() if v is not None]
    maxd = max(vals) if vals else None

    if not got:
        verdict = "미확인"
        if not online:
            notes.append("조회 미확인 — 조회 끔(online=False) · 계산값만. 2차 게이트에서 조회 필수")
        else:
            notes.append("조회 미확인 — 조회 못 함(오프라인·시간 초과·응답 이상) · 계산값만. 2차 게이트에서 조회 필수")
    elif bad:
        verdict = "확인 필요"
        notes += bad
    elif online and len(got) < lookups:
        verdict = f"일치(조회 {len(got)}곳)"
    else:
        verdict = "일치"
    if online and got and len(got) < lookups:
        notes.append(f"조회 {lookups}곳 중 {len(got)}곳만 대조")

    recheck = False
    if calc["status"] != "정상":
        backcalc = "forbidden"
        notes.append("일몰 역산 금지 — 일몰 없음")
    elif verdict == "확인 필요":
        backcalc = "forbidden"
        notes.append("일몰 역산 금지 — 조회·계산 차 5분 초과(또는 상태·날짜 엇갈림)")
    elif verdict == "미확인":
        if allow_provisional:
            backcalc, recheck = "provisional", True
            notes.append("일몰 역산 잠정 — 계산값만(allow_provisional) · 2차 게이트 재조회 필수")
        else:
            backcalc = "forbidden"
            notes.append("일몰 역산 금지 — 조회 미확인(계약: 조회 없으면 역산 금지)")
    else:
        backcalc = "ok"

    as_of = max([calc["as_of"]] + [l["as_of"] for l in got if l["as_of"]])
    src = [calc["source"]] + [f"{l['source']} ({l['url']})" for l in got]
    return {
        "lat": calc["lat"], "lon": calc["lon"], "date": calc["date"], "tz": calc["tz"],
        "utc_offset": calc["utc_offset"], "dst": calc["dst"],
        **{k: calc[k] for k in (*EVENTS, "golden_start")},
        "status": calc["status"], "civil_status": calc["civil_status"], "day_length_min": calc["day_length_min"],
        "calc": calc, "lookups": looks, "diff_min": diffs, "max_diff_min": maxd,
        "lookups_wanted": lookups if online else 0, "lookups_ok": len(got),
        "verdict": verdict, "backcalc": backcalc, "recheck_required": recheck,
        "method": "계산+조회" if got else "계산", "source": src, "as_of": as_of, "notes": notes,
    }


# ---------------------------------------------------------------- 일몰 역산 · 빛의 시간표 한 줄
def _lead(lead):
    """lead → (lo, hi). None = 기본(60, 80) · 0 이상 정수 N · 0 이상 정수 두 개. 그 밖은 ValueError."""
    if lead is None:
        lead = LEAD_MIN

    def ok(x):
        return isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 24 * 60

    if ok(lead):
        return lead, lead
    if isinstance(lead, (tuple, list)) and len(lead) == 2 and all(ok(x) for x in lead):
        lo, hi = sorted(lead)
        return lo, hi
    raise ValueError(f"lead는 0~1440 정수 하나 또는 정수 두 개(예: 70, (60, 80)): {lead!r}")


def light_row(lat, lon, day, tz, *, place=None, lead=LEAD_MIN, result=None, **kw):
    """빛의 시간표 한 행: 목적지 도착 = 일몰 −lead분.

    lead    (60, 80) → 도착 창 일몰−80 ~ 일몰−60 · 정수 N → 일몰−N 한 시각 · None → 기본
    result  이미 받은 sun_times 결과(있으면 다시 조회하지 않음) · kw는 sun_times로 넘김(allow_provisional 등)

    반환: date · place · sunrise · golden_start · sunset · civil_dusk · arrive_from · arrive_by
          · lead_min · backcalc · verdict · recheck_required · label(한 줄 한국어) · method · source · as_of · notes
    """
    lo, hi = _lead(lead)
    r = result or sun_times(lat, lon, day, tz, **kw)
    row = {"date": r["date"], "place": place, "tz": r["tz"],
           "sunrise": r["sunrise"], "golden_start": r["golden_start"], "sunset": r["sunset"],
           "civil_dusk": r["civil_dusk"], "lead_min": [lo, hi], "arrive_from": None, "arrive_by": None,
           "backcalc": r["backcalc"], "verdict": r["verdict"], "status": r["status"],
           "recheck_required": bool(r.get("recheck_required")),
           "method": "계산" if r["method"] == "계산" else "계산+조회",
           "source": r["source"], "as_of": r["as_of"], "notes": list(r["notes"])}
    head = f"{place} · " if place else ""
    if r["backcalc"] == "forbidden":
        if r["status"] != "정상":
            why = r["status"]
        elif r["verdict"] == "미확인":
            why = "조회 미확인"
        else:
            why = "일몰 확인 필요"
        row["label"] = f"{head}일몰 {r['sunset'] or '없음'} — {why} · 일몰 역산 금지(대체 장면)"
        return row
    ss = _dt.datetime.fromisoformat(r["calc"]["iso"]["sunset"])
    d0 = _dt.date.fromisoformat(r["date"])
    row["arrive_from"] = _fmt(ss - _dt.timedelta(minutes=hi), d0)
    row["arrive_by"] = _fmt(ss - _dt.timedelta(minutes=lo), d0)
    win = row["arrive_by"] if lo == hi else f"{row['arrive_from']}~{row['arrive_by']}"
    lead_s = f"−{lo}분" if lo == hi else f"−{hi}~−{lo}분"
    tail = " · 조회 미확인(잠정 · 2차 게이트 재조회 필수)" if r["backcalc"] == "provisional" else ""
    row["label"] = f"{head}일몰 {r['sunset']} → 도착 {win} (일몰 {lead_s}){tail}"
    return row


def light_table(items, *, max_workers=8, **kw):
    """빛의 시간표 여러 행을 한 번에(도시·날짜마다 따로 조회 — 복사·보간 없음). 조회는 동시에.

    items  [{"lat", "lon", "date", "tz", "place"?, "lead"?}, ...]  → 같은 순서의 light_row 목록
    lead 형식은 조회 전에 모두 점검한다(잘못된 행 하나로 표 전체가 중간에 깨지지 않게).
    """
    if not items:
        return []
    for i, it in enumerate(items):
        try:
            _lead(it.get("lead"))
        except ValueError as e:
            raise ValueError(f"{i}번째 행: {e}") from None

    def one(it):
        return light_row(it["lat"], it["lon"], it["date"], it["tz"], place=it.get("place"),
                         lead=it.get("lead"), **kw)
    with ThreadPoolExecutor(min(max_workers, len(items))) as ex:
        return list(ex.map(one, items))
