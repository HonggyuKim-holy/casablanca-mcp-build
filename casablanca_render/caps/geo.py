# -*- coding: utf-8 -*-
"""C-GEO 좌표·거리 — 능력 계약 05_capabilities.md §3 · §4 C-GEO 행의 계산 코드(대체 순서 2).

입력 장소 목록 → 위경도 · 숙소 기준 방위·거리 · 이동 분 · 장면 사이 구간표.
LLM이 웹 검색으로 하던 일을 함수 한 번으로. 판단(어느 길이 더 좋은가)은 여기서 하지 않는다.

    from casablanca_render.caps import geo
    geo.haversine_km((25.0558, 121.5483), (25.0567, 121.5083))      # 약 4.0
    geo.compass8(244)                                               # "남서"
    geo.from_stay((25.0558, 121.5483), (25.0567, 121.5083))         # 방위·거리
    geo.travel_minutes(4.0, "taxi", city="taipei")                  # 「≈N분 · 추정」
    geo.lookup("mingfu", pack="packs/taipei-2026-12")               # 팩 → Nominatim → 「확인 필요」
    geo.legs(["mandarin", "dadaocheng_wharf", "mingfu"], pack=..., mode="taxi", city="taipei")
    geo.verify_leg(a_ll, b_ll, mode="walk", claimed_km=3.9)        # 두 공급자 거리 차 ≤ 20%(①=다른 공급자)

계약 지키기
  - 값을 지어내지 않는다. 못 구하면 ll=None · status「확인 필요」(이동 분이면 「추정 · 확인 필요」).
  - 같은 장소 한 값: 팩에 좌표가 있으면 그것만 쓴다(Nominatim · 호출자 좌표로 덮지 않음).
  - 좌표 확인 상태는 이어진다: 미확인 좌표로 낸 방위·거리·검증은 ✔가 되지 않는다.
  - Nominatim은 이름이 검색어를 담은 후보만 받는다(엉뚱한 같은 이름·첫 결과 짐작 금지).
  - 모든 결과에 source(출처) · as_of(확인 날짜 YYYY-MM-DD) · method(조회|계산|추정) · ms(걸린 시간).
  - 이동 분은 언제나 「추정」. 도시별 속도 표는 엔진 가정값이지 조회값이 아니다.

네트워크
  - 키 없는 공개 API만: Nominatim(OSM) · OSRM 공개 경로 서버. 보내는 것은 장소 이름·좌표뿐.
  - User-Agent 「casablanca-renderer」 · Nominatim 초당 1회 · 시간 제한 8초 · 파일 캐시 out/cache/geo/.
  - 환경 변수 CASABLANCA_OFFLINE=1 이면 네트워크를 부르지 않는다(캐시는 읽음).
  - 오프라인·오류·빈 응답이면 예외 없이 「확인 필요」로 떨어진다.
"""
import contextlib, datetime, hashlib, json, math, os, re, threading, time, unicodedata
import urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(ROOT, "out", "cache", "geo")
UA = "casablanca-renderer"
TIMEOUT = 8.0
EARTH_R_KM = 6371.0088          # 평균 지구 반지름(IUGG)
NOMINATIM = "https://nominatim.openstreetmap.org/search"
OSRM = {                        # 공개 데모 서버 — 실패 허용
    "foot": "https://routing.openstreetmap.de/routed-foot/route/v1/driving/",
    "car": "https://router.project-osrm.org/route/v1/driving/",
}
VERIFY_MAX_DIFF = 0.20          # 계약: 이동 구간 두 공급자 거리 차 ≤ 20%
NEED = "확인 필요"
EST_NEED = "추정 · 확인 필요"

DIR8 = ("북", "북동", "동", "남동", "남", "남서", "서", "북서")

# 이동 분 추정 표 — 엔진 가정값(조회값 아님). 결과에는 언제나 「추정」이 붙는다.
#   kmh: 평균 속도 · fixed: 승하차·대기·역까지 걷기 고정 분 · detour: 직선 → 실제 길 굴곡계수
WALK = {"kmh": 4.5, "fixed": 0, "detour": 1.3}
CITY_KM = 8.0                                  # 시내 속도로 재는 앞 구간(경로 km)
OUT_KMH = {"taxi": 50.0, "bus": 35.0}          # 그 뒤 교외 · 고속 구간 평균 속도
SPEEDS = {
    "default": {"taxi": {"kmh": 22, "fixed": 3, "detour": 1.3},
                "metro": {"kmh": 30, "fixed": 10, "detour": 1.2},
                "bus": {"kmh": 15, "fixed": 8, "detour": 1.3}},
    "taipei": {"taxi": {"kmh": 22, "fixed": 3, "detour": 1.3},
               "metro": {"kmh": 32, "fixed": 10, "detour": 1.2},
               "bus": {"kmh": 16, "fixed": 8, "detour": 1.3}},
    "seoul": {"taxi": {"kmh": 20, "fixed": 3, "detour": 1.3},
              "metro": {"kmh": 32, "fixed": 10, "detour": 1.2},
              "bus": {"kmh": 15, "fixed": 8, "detour": 1.3}},
    "tokyo": {"taxi": {"kmh": 18, "fixed": 3, "detour": 1.3},
              "metro": {"kmh": 33, "fixed": 10, "detour": 1.2},
              "bus": {"kmh": 13, "fixed": 8, "detour": 1.3}},
}
MODE_ALIAS = {"walk": "walk", "foot": "walk", "도보": "walk", "걷기": "walk",
              "taxi": "taxi", "car": "taxi", "택시": "taxi", "차": "taxi",
              "metro": "metro", "subway": "metro", "train": "metro", "mrt": "metro", "지하철": "metro",
              "bus": "bus", "버스": "bus"}
MODE_KO = {"walk": "도보", "taxi": "택시", "metro": "지하철", "bus": "버스"}
CITY_ALIAS = {"taipei": "taipei", "타이베이": "taipei", "台北": "taipei", "臺北": "taipei",
              "seoul": "seoul", "서울": "seoul", "tokyo": "tokyo", "도쿄": "tokyo", "東京": "tokyo"}
TABLE_SRC = "C-GEO 이동 분 가정표(엔진 가정값 · 조회 아님)"


def _today():
    return datetime.date.today().isoformat()


def _offline():
    return os.environ.get("CASABLANCA_OFFLINE", "").strip() not in ("", "0", "false", "no")


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000, 2)


def _isnum(v):
    """좌표 성분으로 받는 수: int · float(bool · 문자열은 받지 않음)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _ll(x):
    """[lat,lng] · (lat,lng) · {"lat","lng"|"lon"} · {"ll":[..]} → (lat, lng) 또는 None.

    문자열·bytes·bool은 좌표로 받지 않는다("25.05,121.54"를 글자 단위로 읽어 엉뚱한 좌표를
    만들지 않게). 성분도 int·float만(문자열 숫자·bool 거부). 길이는 정확히 2."""
    if x is None or isinstance(x, (str, bytes, bytearray, bool)):
        return None
    if isinstance(x, dict):
        if "ll" in x:
            return _ll(x["ll"])
        lat = x.get("lat")
        lng = x.get("lng", x.get("lon"))
        x = (lat, lng)
    if not isinstance(x, (list, tuple)) or len(x) != 2:
        return None
    if not (_isnum(x[0]) and _isnum(x[1])):
        return None
    lat, lng = float(x[0]), float(x[1])
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return (lat, lng)


def _ll_text(lat, lng):
    """외부 응답(Nominatim lat/lon 문자열) → (lat, lng) 또는 None. 외부 응답 전용."""
    try:
        return _ll((float(lat), float(lng)))
    except (TypeError, ValueError):
        return None


def _status_of(x, status=None):
    """좌표 입력의 확인 상태. 명시 status가 우선, 다음 lookup 결과 dict의 status. 모르면 None."""
    if status is not None:
        return status
    if isinstance(x, dict):
        if x.get("provider") == "nominatim":
            return NEED
        return x.get("status")
    return None


def _unverified(st):
    """확인 상태가 ✔가 아니라고 밝혀져 있으면 True(None = 모름 → False)."""
    return st is not None and st != "✔"


# ---------------------------------------------------------------- 계산(네트워크 없음)
def haversine_km(a, b):
    """두 좌표 사이 대권 거리(km). 좌표가 잘못되면 ValueError."""
    p, q = _ll(a), _ll(b)
    if p is None or q is None:
        raise ValueError("좌표가 잘못됨: %r → %r" % (a, b))
    la1, lo1, la2, lo2 = map(math.radians, (p[0], p[1], q[0], q[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * EARTH_R_KM * math.asin(min(1.0, math.sqrt(h)))


def bearing_deg(a, b):
    """a에서 b로 가는 처음 방위각(도, 0=북 · 시계 방향 · 0 이상 360 미만)."""
    p, q = _ll(a), _ll(b)
    if p is None or q is None:
        raise ValueError("좌표가 잘못됨: %r → %r" % (a, b))
    if p[0] >= 89.9999:     # 북극에서는 어디로 가도 남
        return 180.0
    if p[0] <= -89.9999:    # 남극에서는 어디로 가도 북
        return 0.0
    la1, la2 = math.radians(p[0]), math.radians(q[0])
    dlo = math.radians(q[1] - p[1])
    y = math.sin(dlo) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(dlo)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def compass8(deg):
    """방위각 → 한국어 8방위(북 · 북동 · 동 · 남동 · 남 · 남서 · 서 · 북서). 경계는 22.5°."""
    if isinstance(deg, bool) or not isinstance(deg, (int, float)) or not math.isfinite(deg):
        raise ValueError("방위각은 유한한 수: %r" % (deg,))
    return DIR8[int(((float(deg) % 360.0) + 22.5) // 45) % 8]


def from_stay(stay, place, stay_status=None, place_status=None):
    """숙소 기준 방위·거리. 좌표가 없으면 값 None · 「확인 필요」.

    좌표의 확인 상태를 이어받는다: stay_status · place_status(또는 lookup 결과 dict의 status)
    가운데 하나라도 ✔가 아니면 결과도 「확인 필요」. 계산이 맞아도 입력 좌표가 미확인이면 ✔ 아님."""
    t0 = time.perf_counter()
    p, q = _ll(stay), _ll(place)
    s1, s2 = _status_of(stay, stay_status), _status_of(place, place_status)
    base = {"method": "계산", "source": "하버사인 대권 거리 · 처음 방위각(C-GEO 계산 코드)",
            "as_of": _today()}
    if p is None or q is None:
        return dict(base, km=None, bearing=None, direction=None, status=NEED,
                    note="숙소 또는 장소 좌표 없음", ms=_ms(t0))
    weak = [n for n, s in (("숙소", s1), ("장소", s2)) if _unverified(s)]
    status = NEED if weak else "✔"
    cnote = ("좌표 미확인(%s) — 거리·방위도 확인 필요" % "·".join(weak)) if weak else ""
    km = haversine_km(p, q)
    if km < 0.03:   # 같은 건물(부모 좌표 공유 등) — 방위 의미 없음
        return dict(base, km=round(km, 3), bearing=None, direction="같은 자리", status=status,
                    note=" · ".join(x for x in ("30m 안 — 같은 건물·부모 좌표", cnote) if x), ms=_ms(t0))
    deg = bearing_deg(p, q)
    return dict(base, km=round(km, 3), bearing=round(deg, 1), direction=compass8(deg),
                status=status, note=cnote, ms=_ms(t0))


def _norm_mode(mode):
    m = MODE_ALIAS.get(str(mode or "").strip().lower())
    if m is None:
        raise ValueError("모르는 이동 수단: %r (walk · taxi · metro · bus)" % (mode,))
    return m


def _norm_city(city):
    return CITY_ALIAS.get(str(city or "").strip().lower(), "default")


def travel_minutes(km, mode="walk", city=None):
    """직선 거리(km) → 이동 분 추정. 언제나 method「추정」 · status「추정 · 확인 필요」.

    도보 = 직선 × 1.3 ÷ 4.5km/h. 택시·지하철·버스 = 직선 × 굴곡계수 ÷ 도시 평균 속도 + 승하차 고정 분.
    도시가 표에 없으면 default 줄을 쓰고 note에 적는다."""
    t0 = time.perf_counter()
    m = _norm_mode(mode)
    c = _norm_city(city)
    row = WALK if m == "walk" else SPEEDS[c][m]
    base = {"mode": m, "city": c, "method": "추정", "source": TABLE_SRC, "as_of": _today(),
            "status": EST_NEED, "basis": dict(row)}
    if km is None:
        return dict(base, minutes=None, label="%s ? 분" % MODE_KO[m], note="거리 없음", ms=_ms(t0))
    if isinstance(km, bool):
        raise ValueError("거리는 수: %r" % (km,))
    km = float(km)
    if not math.isfinite(km):
        raise ValueError("거리는 유한한 수: %r" % km)
    if km < 0:
        raise ValueError("거리는 0 이상: %r" % km)
    if km < 0.03:   # 같은 건물·부모 좌표 — 승하차 고정 분만 붙은 이동 시간을 만들지 않는다
        return dict(base, minutes=0, route_km=0.0, label="같은 자리",
                    note="30m 안 — 이동 없음", ms=_ms(t0))
    route_km = km * row["detour"]
    mins = route_km / row["kmh"] * 60 + row["fixed"]
    far = OUT_KMH.get(m)
    if far and route_km > CITY_KM:   # 시내 속도로 교외까지 재면 2~3배로 부풀음(261209: 35km 택시 128분) — 시내 밖 구간은 도로 속도로
        mins = CITY_KM / row["kmh"] * 60 + (route_km - CITY_KM) / far * 60 + row["fixed"]
    n = max(1, int(round(mins)))
    note = "" if c != "default" or not city else "도시 %r 표 없음 — 기본 속도" % city
    return dict(base, minutes=n, route_km=round(route_km, 3),
                label="%s ≈%d분" % (MODE_KO[m], n), note=note, ms=_ms(t0))


# ---------------------------------------------------------------- 팩 좌표
_PACK_MEMO = {}


def _pack_file(pack):
    if not pack:
        return None
    f = pack if str(pack).endswith(".json") else os.path.join(pack, "places.json")
    if not os.path.isabs(f) and not os.path.exists(f):
        f = os.path.join(ROOT, f)
    return f if os.path.isfile(f) else None


def load_pack(pack):
    """팩 places.json → {"places": [...], "bbox": {...}, "as_of": "YYYY-MM-DD", "file": 경로}. 없으면 None."""
    f = _pack_file(pack)
    if f is None:
        return None
    key = (f, os.path.getmtime(f))
    if key not in _PACK_MEMO:
        with open(f, encoding="utf-8") as fp:
            d = json.load(fp)
        # 확인 날짜 = 사실 확인(fact_checker) 날짜. 여행 날짜(about 앞쪽)와 헷갈리지 않게 그 뒤 날짜만 본다
        m = re.search(r"fact_checker\s*(20\d\d-\d\d-\d\d)", str(d.get("about", "")))
        # 날짜가 없으면 None — 파일 수정 시각은 확인 날짜가 아니다(그 팩 좌표는 「확인 필요」로 떨어짐)
        as_of = m.group(1) if m else None
        _PACK_MEMO[key] = {"places": d.get("places") or [], "bbox": d.get("bbox"),
                           "pack": d.get("pack"), "as_of": as_of, "file": f}
    return _PACK_MEMO[key]


def _fold(s):
    t = unicodedata.normalize("NFKC", str(s or "")).lower().replace("臺", "台")
    return re.sub(r"[\s·・()（）\-_,，、]", "", t)


def _pack_find(pk, q):
    """key → name → zh 순으로 정확히 맞는 한 곳. 없으면 None(비슷한 이름 짐작 안 함)."""
    fq = _fold(q)
    for field in ("key", "name", "zh"):
        for p in pk["places"]:
            if _fold(p.get(field)) == fq and fq:
                return p
    return None


# ---------------------------------------------------------------- 캐시 · 네트워크
_NET_LOCK = threading.Lock()
_LAST_NOMINATIM = [0.0]
NOMINATIM_LIMIT = 5             # 후보 몇 개를 받아 이름이 맞는 것만 고른다
OSRM_MAX_SNAP_M = 300           # 출발·도착점이 도로에 맞춰진 거리 한도 — 넘으면 다른 곳 경로


def _cache_path(kind, key):
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
    return os.path.join(CACHE_DIR, "%s_%s.json" % (kind, h))


def _cache_get(kind, key):
    f = _cache_path(kind, key)
    try:
        with open(f, encoding="utf-8") as fp:
            d = json.load(fp)
        return d if isinstance(d, dict) and d.get("key") == key else None
    except (OSError, ValueError):
        return None


def _cache_put(kind, key, value):
    """캐시 쓰기. 폴더를 못 만들거나 못 쓰면 조용히 건너뛴다(캐시는 속도용 — 결과에 영향 없음)."""
    tmp = None
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        f = _cache_path(kind, key)
        tmp = f + ".%d.%d.tmp" % (os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump({"key": key, "as_of": _today(), "value": value}, fp, ensure_ascii=False)
        os.replace(tmp, f)
        return True
    except OSError:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return False


@contextlib.contextmanager
def _proc_lock(name):
    """프로세스 사이 잠금(캐시 폴더의 잠금 파일). 잠금을 못 잡으면 None을 넘기고 프로세스 안 잠금만으로 간다."""
    fp = None
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        fp = open(os.path.join(CACHE_DIR, name + ".lock"), "a+b")
        fp.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fp.fileno(), msvcrt.LK_LOCK, 1)   # 최대 약 10초 기다림
        else:
            import fcntl
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX)
    except (OSError, ImportError):
        if fp is not None:
            fp.close()
        fp = None
    try:
        yield fp
    finally:
        if fp is not None:
            try:
                fp.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            fp.close()


def _last_call(name, write=None):
    """프로세스 사이에서 나누는 마지막 호출 시각(time.time). 못 읽으면 0."""
    f = os.path.join(CACHE_DIR, name + ".last")
    try:
        if write is not None:
            with open(f, "w", encoding="utf-8") as fp:
                fp.write("%.3f" % write)
            return write
        with open(f, encoding="utf-8") as fp:
            return float(fp.read().strip() or 0)
    except (OSError, ValueError):
        return 0.0


def _get_json(url, throttle=False):
    """GET → JSON. 오프라인·오류면 (None, 이유). Nominatim은 초당 1회(스레드·프로세스 모두)."""
    if _offline():
        return None, "오프라인(CASABLANCA_OFFLINE)"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        if throttle:
            with _NET_LOCK, _proc_lock("nominatim"):
                last = max(_LAST_NOMINATIM[0], _last_call("nominatim"))
                wait = 1.0 - (time.time() - last)
                if wait > 0:
                    time.sleep(min(wait, 1.0))
                try:
                    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                        body = r.read()
                finally:
                    _LAST_NOMINATIM[0] = time.time()
                    _last_call("nominatim", _LAST_NOMINATIM[0])
        else:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                body = r.read()
        return json.loads(body.decode("utf-8")), ""
    except Exception as e:  # 네트워크 실패는 「확인 필요」로 떨어뜨린다
        return None, "%s: %s" % (type(e).__name__, str(e)[:120])


def _in_bbox(ll, bbox):
    if not ll or not isinstance(bbox, dict):
        return None
    try:
        return (bbox["lat_min"] <= ll[0] <= bbox["lat_max"]) and (bbox["lng_min"] <= ll[1] <= bbox["lng_max"])
    except (KeyError, TypeError):
        return None


def _name_hit(query, cand):
    """후보 이름(name, 없으면 display_name 첫 토막)과 검색어 맞음 정도: 2 같음 · 1 담음 · 0 아님.

    display_name 전체는 보지 않는다 — 「桃園機場捷運 … 台北車站」처럼 주소줄에 검색어가 섞인
    다른 장소(엉뚱한 같은 이름)를 통과시키지 않게."""
    fq = _fold(query)
    if not fq:
        return 0
    fn = _fold(cand.get("name") or str(cand.get("display_name") or "").split(",")[0])
    return 2 if fn == fq else (1 if fq in fn else 0)


def nominatim_url(query, bbox=None):
    """Nominatim 검색 URL(캐시 열쇠). bbox는 우선 범위(viewbox · bounded=0) — 범위 밖도 받되 표시한다."""
    params = {"q": query, "format": "jsonv2", "limit": str(NOMINATIM_LIMIT)}
    if bbox:
        params.update(viewbox="%s,%s,%s,%s" % (bbox["lng_min"], bbox["lat_max"], bbox["lng_max"], bbox["lat_min"]),
                      bounded="0")
    return NOMINATIM + "?" + urllib.parse.urlencode(params)


def nominatim(query, bbox=None, cache=True):
    """Nominatim(OSM) 장소 검색. 이름이 검색어를 담은 후보 가운데 첫 것만 받는다.

    결과 {ll, display, osm, name, in_bbox, candidates, as_of, cached, error}.
    이름이 맞는 후보가 없으면 ll=None(첫 결과를 짐작으로 쓰지 않음)."""
    url = nominatim_url(query, bbox)
    raw, cached, as_of = None, False, _today()
    if cache:
        hit = _cache_get("nominatim", url)
        if hit is not None and isinstance(hit.get("value"), dict) and isinstance(hit["value"].get("results"), list):
            raw, cached, as_of = hit["value"]["results"], True, hit.get("as_of") or _today()
    if raw is None:
        data, err = _get_json(url, throttle=True)
        if data is None:
            return {"ll": None, "display": None, "osm": None, "name": None, "in_bbox": None, "candidates": 0,
                    "as_of": _today(), "cached": False, "error": err}
        if not isinstance(data, list):
            return {"ll": None, "display": None, "osm": None, "name": None, "in_bbox": None, "candidates": 0,
                    "as_of": _today(), "cached": False, "error": "응답 해석 실패(목록 아님)"}
        raw = [{k: c.get(k) for k in ("lat", "lon", "name", "display_name", "osm_type", "osm_id")}
               for c in data if isinstance(c, dict)]
        if cache:   # 빈 결과도 캐시(같은 헛조회 반복 금지) · 고르는 규칙은 읽을 때마다 다시 적용
            _cache_put("nominatim", url, {"results": raw})
    # 이름이 같은 후보 먼저(「九份」이 「九份溝」보다 앞), 다음 이름이 검색어를 담은 후보. 같은 등급 안에서는 Nominatim 순서
    ranked = sorted(((-_name_hit(query, c), i, c) for i, c in enumerate(raw)), key=lambda t: (t[0], t[1]))
    for score, _, c in ranked:
        ll = _ll_text(c.get("lat"), c.get("lon"))
        if ll is None or score == 0:
            continue
        return {"ll": list(ll), "display": c.get("display_name"), "name": c.get("name"),
                "osm": "%s/%s" % (c.get("osm_type"), c.get("osm_id")), "in_bbox": _in_bbox(ll, bbox),
                "match": "같음" if score == -2 else "담음",
                "candidates": len(raw), "as_of": as_of, "cached": cached, "error": ""}
    err = "결과 없음" if not raw else "이름이 맞는 결과 없음(후보 %d · 첫 후보 %r)" % (
        len(raw), raw[0].get("name") or str(raw[0].get("display_name") or "")[:40])
    return {"ll": None, "display": None, "osm": None, "name": None, "in_bbox": None, "candidates": len(raw),
            "as_of": as_of, "cached": cached, "error": err}


def osrm_km(a, b, mode="walk", cache=True):
    """OSRM 공개 서버 경로 거리(km). 실패면 (None, 이유, cached). 예외 없음.

    출발·도착점이 도로에 맞춰진 거리(waypoints[].distance)가 OSRM_MAX_SNAP_M을 넘으면
    다른 곳의 경로이므로 쓰지 않는다."""
    p, q = _ll(a), _ll(b)
    if p is None or q is None:
        return None, "좌표 없음", False
    try:
        m = _norm_mode(mode)
    except ValueError as e:
        return None, str(e), False
    prof = "foot" if m == "walk" else "car"
    url = OSRM[prof] + "%.6f,%.6f;%.6f,%.6f?overview=false" % (p[1], p[0], q[1], q[0])
    val, cached = None, False
    if cache:
        hit = _cache_get("osrm", url)
        if hit is not None and isinstance(hit.get("value"), dict) and "km" in hit["value"]:
            val, cached = hit["value"], True
    if val is None:
        data, err = _get_json(url)
        if data is None:
            return None, err, False
        try:
            if data.get("code") != "Ok":
                return None, "OSRM %s" % data.get("code"), False
            km = round(float(data["routes"][0]["distance"]) / 1000.0, 3)
            snaps = [float(w.get("distance") or 0) for w in (data.get("waypoints") or []) if isinstance(w, dict)]
        except (AttributeError, KeyError, IndexError, TypeError, ValueError) as e:
            return None, "OSRM 응답 해석 실패: %s" % e, False
        val = {"km": km, "snap_m": round(max(snaps), 1) if snaps else None}
        if cache:
            _cache_put("osrm", url, val)
    if val.get("snap_m") is not None and val["snap_m"] > OSRM_MAX_SNAP_M:
        return None, "OSRM 도로 맞춤 거리 %.0fm > %dm — 그 좌표의 경로가 아님" % (val["snap_m"], OSRM_MAX_SNAP_M), cached
    return val["km"], "", cached


# ---------------------------------------------------------------- 조회
def lookup(place, pack=None, online=True, cache=True):
    """장소 하나 → 좌표. 순서: ① 팩 places.json(key·이름·중문 정확히 일치) ② 호출자 좌표 ③ Nominatim ④ 「확인 필요」.

    place: 키·이름 문자열 · [lat,lng] · {"key"?, "name"?, "zh"?, "ll"?, "source"?, "verified"?}.
    같은 장소 한 값: 팩에 그 장소 좌표가 있으면 호출자 좌표는 쓰지 않고 caller_ll · 메모로만 남긴다.
    호출자 좌표는 기본 「확인 필요」 — verified=True(지도·장소 조회 MCP 등 확인된 출처)일 때만 ✔.
    결과: {query, key, name, ll:[lat,lng]|None, source, precision, as_of, method, status, provider, ms, ...}"""
    t0 = time.perf_counter()
    if isinstance(place, (list, tuple)):
        place = {"ll": place}
    given = None
    if isinstance(place, dict):
        q = place.get("key") or place.get("name") or place.get("zh") or ""
        given = _ll(place.get("ll"))
        if place.get("ll") is not None and given is None:
            given = False   # 좌표를 주었으나 형식이 틀림
    else:
        q = "" if isinstance(place, (bool, bytes, bytearray)) or place is None else str(place)
    pk = load_pack(pack)
    hit = _pack_find(pk, q) if pk and q else None
    if hit is None and isinstance(place, dict) and pk:
        for alt in (place.get("name"), place.get("zh")):
            hit = hit or (_pack_find(pk, alt) if alt else None)
    out = {"query": q, "key": hit.get("key") if hit else (place.get("key") if isinstance(place, dict) else None),
           "name": hit.get("name") if hit else (place.get("name") if isinstance(place, dict) else None)}
    if hit is not None and _ll(hit.get("ll")) is not None:
        coord = hit.get("coord") or {}
        prec = coord.get("precision") or ""
        approx = "≈" in prec or "≈" in (coord.get("source") or "") or "부모" in (coord.get("source") or "")
        pack_ll = list(_ll(hit["ll"]))
        notes = []
        if pk["as_of"] is None:
            notes.append("팩에 확인 날짜(fact_checker) 없음")
        res = dict(out, ll=pack_ll,
                   source="팩 %s places.json · %s" % (pk.get("pack"), coord.get("source") or "출처 미표기"),
                   precision=prec or None, as_of=pk["as_of"], method="조회",
                   status=NEED if (approx or pk["as_of"] is None) else "✔", provider="pack")
        if given:
            d = haversine_km(given, pack_ll)
            res["caller_ll"] = list(given)
            res["caller_source"] = place.get("source")
            if d >= 0.03:
                res["disagree_km"] = round(d, 3)
                notes.append("호출자 좌표가 팩과 %.2fkm 다름 — 팩 값 사용(같은 장소 한 값)" % d)
            else:
                notes.append("호출자 좌표 = 팩 좌표")
        if notes:
            res["note"] = " · ".join(notes)
        res["ms"] = _ms(t0)
        return res
    if given:
        verified = place.get("verified") is True
        return dict(out, ll=list(given), source=place.get("source") or "호출자 입력",
                    precision=place.get("precision"), as_of=place.get("as_of") or _today(), method="입력",
                    status="✔" if verified else NEED, provider="input",
                    note="" if verified else "호출자 좌표 — 확인된 출처 표시(verified) 없음", ms=_ms(t0))
    # 팩에 없거나 좌표 null → Nominatim. 중문 이름이 있으면 그것으로(현지 표기가 OSM에 잘 맞음)
    queries = []
    if hit is not None:
        queries += [hit.get("zh"), hit.get("name")]
    elif isinstance(place, dict):
        queries += [place.get("zh"), place.get("name")]
    queries.append(q if hit is None else None)
    queries = [s for i, s in enumerate(queries) if s and s not in queries[:i]]
    errs = ["입력 좌표 형식 틀림"] if given is False else []
    bbox = pk.get("bbox") if pk else None
    if online:
        for s in queries:
            r = nominatim(s, bbox=bbox, cache=cache)
            if r["ll"]:
                note = "OSM 이름 일치 첫 결과 — 지도 앱 확인 전"
                if r["in_bbox"] is False:
                    note += " · 팩 범위(bbox) 밖 — 다른 같은 이름 장소일 수 있음"
                return dict(out, ll=r["ll"], source="Nominatim(OpenStreetMap) · %s · %s" % (r["osm"], r["display"]),
                            precision="OSM 지오코딩(지도 앱 확인 전)", as_of=r["as_of"], method="조회",
                            status=NEED, provider="nominatim", cached=r["cached"], nominatim_query=s,
                            in_bbox=r["in_bbox"], note=note, ms=_ms(t0))
            errs.append("%s → %s" % (s, r["error"] or "결과 없음"))
    else:
        errs.append("네트워크 조회 끔")
    return dict(out, ll=None, source=None, precision=None, as_of=_today(), method="조회",
                status=NEED, provider=None, note=" · ".join(errs) or "검색어 없음", ms=_ms(t0))


def _coord_grade(r):
    """구간 계산에 쓸 좌표 등급: ✔ 확인 · ≈ 팩 근사(주소 기준·부모 좌표) · 미확인(OSM 첫 결과·출처 없는 입력)."""
    if r.get("status") == "✔":
        return "✔"
    if r.get("provider") == "pack":
        return "≈"
    return "미확인"


def legs(places, pack=None, stay=None, mode="taxi", city=None, online=True, cache=True, online_budget_s=None):
    """장소 목록(장면 순서) → 장면 사이 구간표 + 숙소 기준 방위·거리.

    places: 키·이름 또는 dict(ll 포함 가능). 장면마다 {"mode": ...}를 주면 그 구간 수단.
    stay: 숙소 키·dict·[lat,lng]. 없으면 팩에서 cat=="stay" 가 places 안에 처음 나오는 곳.
    끝점 좌표가 미확인(Nominatim·출처 없는 입력)이면 그 구간은 분·km를 내지 않는다(km_unverified만).
    반환 {"places":[lookup + from_stay], "legs":[{a,b,km,bearing,direction,minutes,label,...}], "ms"}"""
    t0 = time.perf_counter()
    end = None if online_budget_s is None else t0 + float(online_budget_s)

    def look(p):   # online_budget_s: 네트워크 조회는 이 시간 안에서만(넘으면 캐시·팩만 · 「확인 필요」)
        on = online and (end is None or time.perf_counter() < end)
        r = lookup(p, pack=pack, online=on, cache=cache)
        if online and not on and r.get("ll") is None:
            r["note"] = (r.get("note") or "") + " · 조회 시간 상한(%gs) 넘음 — 다시 부르면 이어서 찾음" % online_budget_s
        return r
    stay_ll, stay_name, stay_status = None, None, None
    if stay is not None:   # 숙소 먼저(모든 장소의 기준)
        r = look(stay)
        stay_ll, stay_name, stay_status = _ll(r["ll"]), r.get("name") or r["query"] or None, r["status"]
    found = [look(p) for p in places]
    if stay is None:
        pk = load_pack(pack)
        for r in found:
            hit = _pack_find(pk, r["key"]) if pk and r.get("key") else None
            if hit and hit.get("cat") == "stay" and _ll(r["ll"]):
                stay_ll, stay_name, stay_status = _ll(r["ll"]), r["name"], r["status"]
                break
    for r in found:
        r["from_stay"] = (from_stay(stay_ll, r["ll"], stay_status=stay_status, place_status=r["status"])
                          if stay_ll else None)
    rows = []
    for i in range(len(found) - 1):
        a, b = found[i], found[i + 1]
        seg_mode = places[i + 1].get("mode") if isinstance(places[i + 1], dict) and places[i + 1].get("mode") else mode
        row = {"a": a["key"] or a["query"], "b": b["key"] or b["query"], "mode": _norm_mode(seg_mode),
               "method": "계산 + 추정", "as_of": _today(),
               "source": "좌표: %s / %s · 분: %s" % (a.get("provider") or a.get("method"),
                                                   b.get("provider") or b.get("method"), TABLE_SRC)}
        ko = MODE_KO[row["mode"]]
        if a["ll"] is None or b["ll"] is None:
            miss = [x["query"] for x in (a, b) if x["ll"] is None]
            rows.append(dict(row, km=None, bearing=None, direction=None, minutes=None,
                             label="%s ? 분" % ko, status=EST_NEED,
                             note="좌표 없음: " + ", ".join(miss)))
            continue
        grades = (_coord_grade(a), _coord_grade(b))
        km = haversine_km(a["ll"], b["ll"])
        if "미확인" in grades:
            weak = [x["key"] or x["query"] for x, g in zip((a, b), grades) if g == "미확인"]
            rows.append(dict(row, km=None, km_unverified=round(km, 3), bearing=None, direction=None,
                             minutes=None, label="%s ? 분 · 좌표 미확인" % ko, status=EST_NEED,
                             coord_check="미확인", note="좌표 미확인(%s) — 지도 앱으로 확인 뒤 다시 계산"
                             % ", ".join(weak)))
            continue
        t = travel_minutes(km, row["mode"], city)
        deg = bearing_deg(a["ll"], b["ll"]) if km >= 0.03 else None
        note = "직선 거리 × 굴곡계수 — 지도 서비스 경로 아님"
        if "≈" in grades:
            note += " · 좌표 ≈(주소 기준·부모 좌표) 포함"
        rows.append(dict(row, km=round(km, 3), bearing=round(deg, 1) if deg is not None else None,
                         direction=compass8(deg) if deg is not None else "같은 자리",
                         minutes=t["minutes"], label=t["label"], route_km=t["route_km"],
                         coord_check="≈" if "≈" in grades else "✔", status=EST_NEED, note=note))
    return {"stay": {"name": stay_name, "ll": list(stay_ll) if stay_ll else None, "status": stay_status},
            "places": found, "legs": rows, "ms": _ms(t0)}


# ---------------------------------------------------------------- 검증(2차 게이트)
def verify_leg(a, b, mode="walk", claimed_km=None, online=True, cache=True, city=None,
               a_status=None, b_status=None):
    """계약 검증: 이동 구간 두 공급자 거리 차 ≤ 20%.

    공급자 ① claimed_km — 다른 공급자(지도·장소 조회 MCP 등)가 준 경로 거리.
    공급자 ② OSRM 공개 서버 경로 거리(도보 = routed-foot · 택시 = 차량).
    ✔는 ①이 따로 있을 때만. claimed_km 없이 같은 좌표로 계산한 값(직선 × 굴곡)과의 대조는
    「굴곡 가정 점검」일 뿐이라 ok=None. 끝점 좌표가 미확인(a_status·b_status 또는 lookup 결과의
    status가 ✔ 아님)이면 ok=None · 「확인 필요」. 지하철·버스는 OSRM 경로로 대조할 수 없어 ok=None.
    ②가 실패하면 ok=None · status「확인 필요」(실패 허용 — 통과로 치지 않음)."""
    t0 = time.perf_counter()
    m = _norm_mode(mode)
    c = _norm_city(city)
    p, q = _ll(a), _ll(b)
    base = {"mode": m, "city": c, "method": "조회 ↔ 조회", "as_of": _today(), "threshold": VERIFY_MAX_DIFF}
    if p is None or q is None:
        return dict(base, ok=None, status=NEED, note="좌표 없음", ms=_ms(t0))
    if m in ("metro", "bus"):
        return dict(base, ok=None, status=NEED, check="대조 불가",
                    note="%s — OSRM 공개 서버에 대중교통 경로 없음(차량 경로와 비교하지 않음)" % MODE_KO[m], ms=_ms(t0))
    row = WALK if m == "walk" else SPEEDS[c][m]
    if claimed_km is not None:
        km1, src1, independent = float(claimed_km), "호출자 거리(claimed_km · 다른 공급자)", True
    else:
        km1 = round(haversine_km(p, q) * row["detour"], 3)
        src1, independent = "계산 코드(같은 좌표 직선 × 굴곡 %.1f)" % row["detour"], False
    km2, err, cached = (osrm_km(p, q, m, cache=cache) if online else (None, "네트워크 조회 끔", False))
    prof = "foot" if m == "walk" else "car"
    src2 = "OSRM 공개 서버(%s)" % OSRM[prof].split("/route/")[0]
    if km2 is None:
        return dict(base, ok=None, status=NEED, km_a=km1, source_a=src1, km_b=None, source_b=src2,
                    note="두 번째 공급자 실패: " + err, ms=_ms(t0))
    hi = max(km1, km2)
    diff = 0.0 if hi == 0 else abs(km1 - km2) / hi
    within = diff <= VERIFY_MAX_DIFF
    out = dict(base, km_a=km1, source_a=src1, km_b=km2, source_b=src2, diff=round(diff, 4),
               within=within, cached=cached)
    weak = [n for n, x, s in (("출발", a, a_status), ("도착", b, b_status)) if _unverified(_status_of(x, s))]
    if weak:
        return dict(out, ok=None, status=NEED, check="좌표 미확인",
                    note="끝점 좌표 미확인(%s) — 같은 좌표끼리의 대조는 좌표 오류를 못 잡음" % "·".join(weak), ms=_ms(t0))
    if not independent:
        return dict(out, ok=None, method="계산 ↔ 조회", check="굴곡 가정 점검",
                    status=("굴곡 가정 점검 · " if within else "굴곡 가정 엇갈림 · ") + NEED,
                    note="공급자 ①이 같은 좌표의 계산값 — 두 공급자 대조 아님(claimed_km 필요)", ms=_ms(t0))
    return dict(out, ok=within, check="두 공급자 대조",
                status="✔" if within else "엇갈림 · " + NEED, ms=_ms(t0))
