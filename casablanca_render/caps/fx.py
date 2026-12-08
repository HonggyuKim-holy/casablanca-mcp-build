# -*- coding: utf-8 -*-
"""C-FX 환율 — 통화 쌍·날짜의 환율과 원화 환산표.

능력 계약(casablanca_v3/05_capabilities.md §3 · §4):
  입력  통화 쌍 · 날짜          출력  환율 · 조회 날짜 · 출처
  품질선 조회 날짜 표시          검증  두 출처 차 ≤ 1%
  없을 때 환산표에 「환율 확인 필요」 표시 — 값을 지어내지 않는다.
  대체 순서 1 중앙은행·공식 고시 → 2 환율 조회(웹).

공급자(모두 키 없음 · 사용자 정보는 보내지 않음 — 통화 코드와 날짜만):
  1 frankfurter   유럽중앙은행(ECB) 기준환율. ECB가 고시하지 않는 통화(TWD 등)는 건너뜀.
                  주말·휴일 날짜는 직전 고시일 값이 온다(as_of에 그대로 적음).
  2 open-er-api   open.er-api.com(ExchangeRate-API 무료판) — 최신값만(과거 날짜면 건너뜀).
  3 currency-api  fawazahmed0 currency-api(jsDelivr · 거울 pages.dev) — 날짜별 · 민간 집계.

    from casablanca_render.caps.fx import get_rate, conversion_table
    r = get_rate("TWD", "KRW", "2026-12-01", verify=True)
    t = conversion_table("TWD", rate_result=r)      # 다시 조회하지 않고 계산만

결과는 모두 dict: status("ok" | "확인 필요") · 출처 · as_of(값의 기준일) · checked_at(조회 시각)
· method("조회" | "계산") · cached · elapsed_ms. 실패면 rate=None, label="환율 확인 필요".
네트워크: 요청마다 시간 제한(기본 8초) · 파일 캐시(out/cache/caps/) · 오프라인이면 「확인 필요」.
"""
import datetime as _dt
import hashlib, json, math, os, time, urllib.error, urllib.request
from decimal import Decimal, ROUND_HALF_UP

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.environ.get("CASA_CACHE_DIR") or os.path.join(ROOT, "out", "cache", "caps")
TIMEOUT = 8.0
UA = "casablanca-render/caps (+public API · no user data)"

FAIL_LABEL = "환율 확인 필요"
VERIFY_PCT = 1.0                  # 두 출처 차 허용(%) — 능력 계약 품질선
LATEST_TTL = 6 * 3600             # 최신값 캐시 6시간(고시는 하루 한 번)
SETTLED_DAYS = 2                  # 요청일이 이만큼 지났으면 고시가 끝난 값 — 영구 캐시해도 된다
VERIFY_MAX_GAP = 3                # 두 출처 기준일 차 허용(영업일) — 넘으면 같은 날 값 비교가 아니다

# ECB 기준환율 고시 통화(frankfurter /v1/currencies, 2026-12-04 확인) + EUR
ECB = frozenset("AUD BRL CAD CHF CNY CZK DKK EUR GBP HKD HUF IDR ILS INR ISK JPY KRW MXN MYR NOK "
                "NZD PHP PLN RON SEK SGD THB TRY USD ZAR".split())
# 반드시 되는 통화(시험으로 지킴). TWD는 ECB 고시가 없어 2·3순위로 간다.
SUPPORTED = ("TWD", "EUR", "JPY", "USD", "ISK", "THB", "TRY", "CHF", "KRW")

# 환산표 기본 단위 — 현지에서 자주 내는 지폐·가격대
UNITS = {
    "TWD": (100, 500, 1000), "THB": (100, 500, 1000), "TRY": (100, 500, 1000),
    "JPY": (1000, 5000, 10000), "ISK": (1000, 5000, 10000),
    "USD": (1, 10, 100), "EUR": (1, 10, 100), "CHF": (1, 10, 100),
    "KRW": (1000, 10000, 50000),
}
SYMBOL = {"TWD": "NT$", "JPY": "¥", "USD": "$", "EUR": "€", "THB": "฿", "TRY": "₺",
          "CHF": "CHF ", "ISK": "ISK ", "KRW": "₩"}


# ---------------------------------------------------------------- 공통(네트워크 · 캐시 · 시각)
def _now_iso():
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _http_get(url, timeout):
    """바이트를 돌려준다. 시험에서는 이 함수를 바꿔 끼운다(네트워크 없이)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _get_json(url, *, ttl=None, timeout=TIMEOUT, cache_dir=None, use_cache=True):
    """(json, cached) — 실패하면 예외.

    ttl  초 · None(영구 — 지난 날짜의 고시값처럼 안 바뀌는 것) · 또는 응답 body → (초 | None | False) 함수.
         함수가 False를 돌려주면 캐시에 쓰지 않는다(오류 응답 · 요청과 다른 날짜 값 등).
         정한 ttl은 캐시 파일에 같이 적어 두고, 읽을 때 그 값을 따른다.
    """
    d = cache_dir or CACHE_DIR
    path = os.path.join(d, hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json")
    if use_cache and os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                box = json.load(f)
            life = box["ttl"] if "ttl" in box else (0 if callable(ttl) else ttl)
            if life is None or time.time() - box["fetched_at"] < life:
                return box["body"], True
        except (OSError, ValueError, KeyError, TypeError):
            pass                                   # 깨진 캐시는 무시하고 새로 받는다
    body = json.loads(_http_get(url, timeout).decode("utf-8"))
    life = ttl(body) if callable(ttl) else ttl
    if use_cache and life is not False:
        try:
            os.makedirs(d, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"url": url, "fetched_at": time.time(), "ttl": life, "body": body}, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass                                   # 캐시를 못 써도 값은 돌려준다
    return body, False


def _date(v):
    if v is None or v == "latest":
        return None
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    return _dt.date.fromisoformat(str(v))


def _dated_ttl(day, date_of):
    """날짜 지정 조회의 캐시 수명. 돌려받은 날짜가 요청일과 같거나 요청일이 SETTLED_DAYS일 이상 지났을 때만 영구.
    그 밖(자정 직후라 직전 영업일 값이 온 경우 등)은 LATEST_TTL만. 값이 없는 응답은 캐시하지 않는다."""
    def ttl(body):
        try:
            got = date_of(body)
        except (KeyError, TypeError, AttributeError):
            return False
        if not got:
            return False
        if day is None:
            return LATEST_TTL
        if got == day.isoformat() or (_dt.date.today() - day).days >= SETTLED_DAYS:
            return None
        return LATEST_TTL
    return ttl


def _rate_ok(rate):
    """유한한 양수만 환율로 받는다(NaN·무한대·0 이하는 거절)."""
    return (isinstance(rate, (int, float)) and not isinstance(rate, bool)
            and math.isfinite(rate) and rate > 0)


def _bizdays(a, b):
    """두 날짜 사이 영업일(월~금) 수 — 앞 날짜 다음 날부터 뒤 날짜까지."""
    lo, hi = sorted((a, b))
    return sum(1 for i in range(1, (hi - lo).days + 1) if (lo + _dt.timedelta(days=i)).weekday() < 5)


def _ms(t0):
    return round((time.perf_counter() - t0) * 1000, 1)


# ---------------------------------------------------------------- 공급자
def _frankfurter(base, quote, day, **kw):
    if base not in ECB or quote not in ECB:
        raise LookupError(f"ECB 고시 통화 아님({base if base not in ECB else quote})")
    url = f"https://api.frankfurter.dev/v1/{day.isoformat() if day else 'latest'}?base={base}&symbols={quote}"
    body, cached = _get_json(url, ttl=_dated_ttl(day, lambda b: b["rates"][quote] and b["date"]), **kw)
    return float(body["rates"][quote]), body["date"], url, cached


def _open_er(base, quote, day, **kw):
    if day and (_dt.date.today() - day).days > 1:
        raise LookupError("최신값만 제공(과거 날짜 불가)")
    url = f"https://open.er-api.com/v6/latest/{base}"
    body, cached = _get_json(url, ttl=lambda b: LATEST_TTL if b.get("result") == "success" else False, **kw)
    if body.get("result") != "success":
        raise ValueError(f"응답 오류: {body.get('error-type') or body.get('result')}")
    as_of = _dt.datetime.strptime(body["time_last_update_utc"], "%a, %d %b %Y %H:%M:%S %z").date().isoformat()
    return float(body["rates"][quote]), as_of, url, cached


def _currency_api(base, quote, day, **kw):
    tag = day.isoformat() if day else "latest"
    b, q = base.lower(), quote.lower()
    urls = (f"https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{tag}/v1/currencies/{b}.json",
            f"https://{tag}.currency-api.pages.dev/v1/currencies/{b}.json")
    err = None
    for url in urls:                               # 본 주소 → 거울
        try:
            body, cached = _get_json(url, ttl=_dated_ttl(day, lambda x: x[b][q] and x["date"]), **kw)
            return float(body[b][q]), body["date"], url, cached
        except Exception as e:                     # noqa: BLE001 — 거울로 넘어간다
            err = e
    raise err


PROVIDERS = (
    ("frankfurter", "Frankfurter — 유럽중앙은행(ECB) 기준환율", "중앙은행 고시", _frankfurter),
    ("open-er-api", "open.er-api.com — ExchangeRate-API 무료판", "민간 집계", _open_er),
    ("currency-api", "fawazahmed0 currency-api (jsDelivr)", "민간 집계(오픈소스)", _currency_api),
)


def _ask(base, quote, day, skip=(), **kw):
    """대체 순서대로 시도. (성공 dict | None, 시도 기록)"""
    tried = []
    for pid, name, kind, fn in PROVIDERS:
        if pid in skip:
            continue
        t0 = time.perf_counter()
        try:
            rate, as_of, url, cached = fn(base, quote, day, **kw)
            if not _rate_ok(rate):
                raise ValueError(f"환율 값 아님({rate!r})")
            return {"id": pid, "name": name, "kind": kind, "url": url, "rate": rate,
                    "as_of": as_of, "cached": cached, "elapsed_ms": _ms(t0)}, tried
        except Exception as e:                     # noqa: BLE001 — 다음 순위로
            tried.append({"id": pid, "error": f"{type(e).__name__}: {e}"[:200], "elapsed_ms": _ms(t0)})
    return None, tried


# ---------------------------------------------------------------- 공개 함수
def get_rate(base, quote="KRW", date=None, *, verify=False, timeout=TIMEOUT, cache_dir=None, use_cache=True):
    """base 1단위 = quote 몇 단위. date=None이면 최신 고시.

    verify=False(1차): 대체 순서 1순위(못 쓰면 다음) 한 곳만.
    verify=True(2차 게이트): 다른 출처 하나 더 불러 차 ≤ 1%면 「일치」, 넘으면 status="확인 필요".
    """
    t0 = time.perf_counter()
    base, quote = str(base).upper().strip(), str(quote).upper().strip()
    kw = {"timeout": timeout, "cache_dir": cache_dir, "use_cache": use_cache}
    out = {"capability": "C-FX", "method": "조회", "base": base, "quote": quote,
           "requested_date": str(date) if date is not None else "latest", "checked_at": _now_iso()}
    try:                                           # 잘못된 입력은 예외 대신 「확인 필요」로
        if not (len(base) == 3 and base.isalpha() and base.isascii()
                and len(quote) == 3 and quote.isalpha() and quote.isascii()):
            raise ValueError(f"통화 코드는 영문 3자(ISO 4217): {base}/{quote}")
        day = _date(date)
    except (ValueError, TypeError) as e:
        out.update(status="확인 필요", rate=None, as_of=None, source=None, cached=False, label=FAIL_LABEL,
                   error=f"입력 오류 — {type(e).__name__}: {e}"[:200], notes=["입력 오류 — 조회하지 않음"],
                   tried=[], elapsed_ms=_ms(t0))
        return out
    out["requested_date"] = day.isoformat() if day else "latest"
    notes = []
    ask_day = day
    if day and day > _dt.date.today():             # 미래(여행일 등)는 고시가 아직 없다 → 최신 고시값
        ask_day = None
        notes.append(f"미래 날짜({day.isoformat()}) — 최신 고시값(as_of) 사용")
    if base == quote:
        out.update(status="ok", rate=1.0, as_of=out["requested_date"], label=None, cached=False,
                   source={"id": "identity", "name": "같은 통화", "kind": "계산", "url": None},
                   method="계산", notes=[], tried=[], elapsed_ms=_ms(t0))
        return out
    first, tried = _ask(base, quote, ask_day, **kw)
    if not first:
        out.update(status="확인 필요", rate=None, as_of=None, source=None, cached=False,
                   label=FAIL_LABEL, notes=["모든 출처 조회 실패 — 값을 채우지 않음"], tried=tried,
                   elapsed_ms=_ms(t0))
        return out
    if ask_day and first["as_of"] != ask_day.isoformat():
        notes.append(f"{ask_day.isoformat()} 고시 없음(주말·휴일 등) → {first['as_of']} 값")
    out.update(status="ok", rate=first["rate"], as_of=first["as_of"], label=None, cached=first["cached"],
               source={k: first[k] for k in ("id", "name", "kind", "url")}, notes=notes, tried=tried)
    if verify:
        # 같은 날 값끼리 비교해야 「차 ≤ 1%」가 뜻이 있다 — 기준일이 VERIFY_MAX_GAP 영업일 넘게 벌어진
        # 출처는 건너뛰고 다음 순위를 본다.
        skip, second, stale = [first["id"]], None, []
        while True:
            cand, tried2 = _ask(base, quote, ask_day, skip=tuple(skip), **kw)
            out["tried"] += tried2
            if not cand:
                break
            gap = _as_of_gap(first["as_of"], cand["as_of"])
            if gap is not None and gap <= VERIFY_MAX_GAP:
                second = cand
                break
            stale.append(f"{cand['id']} 기준일 {cand['as_of']}(차 {gap if gap is not None else '?'}영업일)")
            skip.append(cand["id"])
        if not second:
            out["verification"] = {"status": "검증 불가", "threshold_pct": VERIFY_PCT,
                                   "max_gap_bizdays": VERIFY_MAX_GAP,
                                   "note": "두 번째 출처 조회 실패" if not stale
                                   else "기준일이 너무 다른 출처만 있음: " + " · ".join(stale)}
            out.update(status="확인 필요", label=FAIL_LABEL)
        else:
            diff = abs(first["rate"] - second["rate"]) / second["rate"] * 100
            ok = diff <= VERIFY_PCT
            out["verification"] = {"status": "일치" if ok else "불일치", "threshold_pct": VERIFY_PCT,
                                   "diff_pct": round(diff, 3), "second_rate": second["rate"],
                                   "second_as_of": second["as_of"], "max_gap_bizdays": VERIFY_MAX_GAP,
                                   "as_of_gap_bizdays": _as_of_gap(first["as_of"], second["as_of"]),
                                   "second_source": {k: second[k] for k in ("id", "name", "kind", "url")}}
            out["cached"] = out["cached"] and second["cached"]
            if not ok:
                out.update(status="확인 필요", label=FAIL_LABEL)
    out["elapsed_ms"] = _ms(t0)
    return out


def _as_of_gap(a, b):
    """두 기준일(YYYY-MM-DD) 사이 영업일 수. 읽을 수 없으면 None."""
    try:
        return _bizdays(_dt.date.fromisoformat(str(a)), _dt.date.fromisoformat(str(b)))
    except (ValueError, TypeError):
        return None


def round_krw(x):
    """원화 반올림 규칙(사사오입): 1만 원 미만 → 10원 단위, 1만 원 이상 → 100원 단위.
    여행 지면에서 「≈」로 쓰는 어림값이라 1원 단위는 거짓 정밀도다."""
    step = Decimal(10) if Decimal(str(x)) < 10000 else Decimal(100)
    return int((Decimal(str(x)) / step).quantize(Decimal(1), rounding=ROUND_HALF_UP) * step)


def _money(code, v):
    s = f"{v:,.0f}" if float(v).is_integer() else f"{v:,.2f}"
    return SYMBOL.get(code, code + " ") + s


def conversion_table(base, quote="KRW", amounts=None, date=None, *, rate_result=None, verify=False, **kw):
    """환산표. rate_result(get_rate 결과)를 주면 조회 없이 계산만(method="계산").
    환율이 「ok」가 아니면 금액 칸을 비우고 「환율 확인 필요」를 적는다(값을 지어내지 않음)."""
    t0 = time.perf_counter()
    base, quote = str(base).upper(), str(quote).upper()
    r = rate_result if rate_result is not None else get_rate(base, quote, date, verify=verify, **kw)
    amounts = tuple(amounts or UNITS.get(base, (1, 10, 100)))
    ok = r.get("status") == "ok" and _rate_ok(r.get("rate"))
    rows = []
    for a in amounts:
        if ok:
            v = a * r["rate"]
            conv = round_krw(v) if quote == "KRW" else float(Decimal(str(v)).quantize(Decimal("0.01"), ROUND_HALF_UP))
            rows.append({"amount": a, "amount_label": _money(base, a), "value": conv,
                         "value_label": "≈ " + _money(quote, conv)})
        else:
            rows.append({"amount": a, "amount_label": _money(base, a), "value": None, "value_label": FAIL_LABEL})
    src = r.get("source") or {}
    return {"capability": "C-FX", "method": "계산" if rate_result is not None else "조회+계산",
            "status": "ok" if ok else "확인 필요", "label": None if ok else FAIL_LABEL,
            "base": base, "quote": quote, "rate": r.get("rate"), "as_of": r.get("as_of"),
            "checked_at": r.get("checked_at"), "source": r.get("source"), "verification": r.get("verification"),
            "rounding": "사사오입 · 1만 원 미만 10원 단위 · 1만 원 이상 100원 단위" if quote == "KRW" else "소수 둘째 자리",
            "caption": (f"{r.get('as_of')} {src.get('name', '')} 기준 · 어림값(≈)" if ok else FAIL_LABEL),
            "rows": rows, "cached": bool(r.get("cached")),
            "elapsed_ms": _ms(t0)}
