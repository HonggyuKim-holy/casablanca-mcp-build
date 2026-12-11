"""카사블랑카 렌더러 MCP 서버 (Streamable HTTP, 경로 /mcp).
빌더 에이전트가 부르는 도구: list_packs · get_pack · get_example_plan · get_edition · check_plan · render_plan · draw_map
능력 도구(casablanca_render/caps): sun_times · light_schedule · route_table · fx_table · weather_normals ·
  weather_forecast · capture_edition · pdf_edition
render_plan 은 HTML 을 저장하고 공개 주소(/p/<판 번호>.html)를 돌려준다(서체 하위 집합 기본 켬).

환경 변수
  PORT              기본 8080
  PUBLIC_BASE_URL   밖에서 보이는 주소(필수 · DEV=1 이면 localhost 허용)
  MCP_TOKEN         있으면 /mcp 호출에 이 키를 요구(헤더 x-api-key 또는 Authorization: Bearer)
  RENDER_DIR        판 저장 폴더(컨테이너면 영구 볼륨에 · 인스턴스는 1개로)
  DATASET_DIR       여행 데이터 기록 폴더(기본 RENDER_DIR 의 부모/dataset) · DATASET=0 이면 기록 끔
  EDITION_TTL_DAYS  이보다 오래된 판은 지움(기본 45 · 결과 발표 12/21 이후까지 남게)
  MAX_EDITIONS      판 최대 개수(기본 3000 · 넘으면 오래된 것부터 지움)
  CAPS_CACHE_MB · FONT_CACHE_MB · PDF_MAX_MB  화면·PDF 캐시 · 서체 캐시 · 공개 PDF 총량 상한(기본 1024 · 512 · 2048)
  BROWSER_SLOTS · BROWSER_WAIT_S  동시 헤드리스 브라우저 수(기본 1) · 자리 기다리는 초(기본 90)
"""
import json, logging, os, re, time, uuid, threading, datetime as dt, hmac
from typing import Any
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.middleware.gzip import GZipMiddleware

from casablanca_render import chatbody as _chatbody
from casablanca_render.render import render, CSP, GLYPH_WARN, final_glyph_check
from casablanca_render.check import check, summary
from casablanca_render import patch as patchmod
from casablanca_render.compose import compose as _compose
from casablanca_render.compose import packdata as _packdata, packview as _packview, generic as _generic, react as _react
from casablanca_render.caps import sun as capsun, geo as capgeo, fx as capfx, weather as capweather
from casablanca_render.caps import fonts as capfonts, capture as capcap
from casablanca_render import dataset as _ds
from casablanca_render.compose import repeat as _repeat
from casablanca_render.compose import brief as _brief_mod
from casablanca_render.compose import banned as _banned

logging.getLogger('fontTools').setLevel(logging.ERROR)   # 서체 자르기의 표마다 INFO 줄(수천 줄)을 끔 — 찍는 시간 약 1초 단축
ROOT = os.path.dirname(os.path.abspath(__file__))
PACKS = os.environ.get('PACKS_DIR', os.path.join(ROOT, 'packs'))
PLANS = os.environ.get('PLANS_DIR', os.path.join(ROOT, 'plans'))
OUT = os.environ.get('RENDER_DIR', os.path.join(ROOT, 'out', 'editions'))
DEV = os.environ.get('DEV') == '1'
BASE = os.environ.get('PUBLIC_BASE_URL', '').rstrip('/')
# 'auto'(또는 임시값 *.pending): 첫 /mcp 요청의 전달 주소(X-Forwarded-Host · Host)로 공개 주소를 정한다.
AUTO_BASE = BASE == 'auto' or BASE.endswith('.pending')
if AUTO_BASE:
    BASE = 'http://localhost:%s' % os.environ.get('PORT', '8080')
if not BASE:
    if not DEV:
        raise SystemExit('PUBLIC_BASE_URL 이 필요합니다(로컬 시험은 DEV=1).')
    BASE = 'http://localhost:%s' % os.environ.get('PORT', '8080')
TOKEN = os.environ.get('MCP_TOKEN', '')
TTL = float(os.environ.get('EDITION_TTL_DAYS', '45')) * 86400
MAX_ED = int(os.environ.get('MAX_EDITIONS', '3000'))
MAX_BODY = 2 * 1024 * 1024
CAP_CACHE_MB = int(os.environ.get('CAPS_CACHE_MB', '1024'))    # 화면·PDF 캐시 상한
FONT_CACHE_MB = int(os.environ.get('FONT_CACHE_MB', '512'))    # 서체 하위 집합 캐시 상한
PDF_MAX_MB = int(os.environ.get('PDF_MAX_MB', '2048'))         # 공개 PDF 총량 상한(넘으면 오래된 PDF 부터 지움)
ROUTE_ONLINE_S = float(os.environ.get('ROUTE_ONLINE_S', '20'))  # route_table 의 지도 검색 시간 상한
BROWSER_SLOTS = max(1, int(os.environ.get('BROWSER_SLOTS', '1')))  # 동시에 띄우는 헤드리스 브라우저 수
BROWSER_WAIT_S = float(os.environ.get('BROWSER_WAIT_S', '90'))   # 자리 기다리는 상한(넘으면 「렌더 미확인」)
os.makedirs(OUT, exist_ok=True)
_ds.RENDER_DIR = OUT       # 여행 데이터 기록은 이 폴더의 부모 아래 dataset/ (DATASET_DIR · DATASET=0 은 docs/dataset.md)
EID = re.compile(r'^[a-f0-9]{12}$')
PDF_ID = re.compile(r'^[a-f0-9]{12}(?:\.preview)?$')
NAME = re.compile(r'^[a-z0-9_\-]+$')
WORLD = _generic.WORLD

# 비 마이 에이전트 플랫폼 호스팅 모드(BMA_MODE=1): 에이전트가 쓰는 도구 6개만 내보내고,
# 도구 설명은 기능 설명만 · 서버 안내문 없음 · 도구 결과의 역할 가장/지시 문구는 걸러 낸다.
BMA = os.environ.get('BMA_MODE') == '1'
BMA_TOOLS = ('list_packs', 'get_pack', 'compose_plan', 'get_edition', 'render_plan', 'react_plan')
BMA_DESC = {
    'list_packs': '사용 가능한 자료 목록을 반환합니다. kind="complete"는 특정 도시·월용 자료(도시, 월, 그림 수), kind="generic"은 모든 도시·월에 쓰는 공용 자료입니다.',
    'get_pack': '자료 하나의 그림 이름 목록(종류별)과 팔레트를 반환합니다. view="brief"이면 브리프 작성용 요약(장소 키, 음식 키, 코디 키, 제철, 태그, 칸 요약)을 반환합니다. 공용 자료(pack_id="world")는 city·places 칸 설명과 장소 종류·그림 종류 목록을 반환합니다.',
    'get_edition': '발행된 판을 판 번호나 판 링크로 읽습니다. section_id가 없으면 지면 목록·요약·판 이력을, 있으면 해당 지면 내용을 반환합니다. 브리프로 만든 판이면 brief도 함께 반환합니다.',
    'render_plan': '기획 JSON(plan) 또는 기준 판(base)과 변경분(ops)을 HTML 여행 기획서로 발행하고 판 번호, 링크, 점검 결과, 요약, 분량(보이는 본문 글자 수, 부록 글자 수, 그림 수)을 반환합니다.',
    'compose_plan': (
        '여행 판단 브리프(brief)를 받아 지도, 해 시각, 타임라인, 코디·끼니 카드, 제철 정보, 출발 전 노트, 차선책, 크레딧을 채운 '
        'HTML 여행 기획서를 발행하고 판 번호와 링크를 반환합니다. base(판 번호)와 ops(brief의 바뀐 칸)를 주면 그 판의 브리프를 고쳐 다시 발행합니다. '
        '장소·음식·코디는 get_pack(view="brief")의 키를 씁니다. '
        '공용 자료(pack 생략 또는 "world")를 쓸 때는 city{name, lat, lng, tz, currency?, temp?{hi,lo}, season?[]}와 '
        'places[{key?, name, local?, lat, lng, kind, indoor?, hours?, meal?{}}]를 함께 주고, meals[].dish에는 요리 이름을 씁니다. '
        '이때 해 시각, 방위, 이동 시간, 지도는 좌표로 계산하며 외부 서비스를 호출하지 않습니다. '
        'brief 칸: pack, trip{start(YYYY-MM-DD), who, rel?, visits?, days?, party?, stay?, flights?{out,back}, budget?[하한,상한], steps?, tags?, headline?, title?, wish?, star?}, '
        'rules[[조건,기준,방법]], risks[[위험,판단 시각,대안]], decide?[[시각·날,신호,결정]], ask?, assume?, '
        'days[{title, mood, big?, screen[장면,판단,예약,옷,비], move?, stops[[시각,장소키,메모,머묾분?,걷는분?,수단?]], '
        'meals[{t,p,dish?,local?,must[],no?,why?,alt?}], look{card?(완성 자료의 코디 키 · 공용 자료면 쓰지 않음),p,t,title?,each[일행 전원 한 세트(같은 톤) 차림 1–3줄 · 한 사람씩 나누지 않음]}, alt[[신호,대안]], cost[하한,상한]}]. '
        '비어 있는 값은 「확인 필요」로 표시됩니다. '
        'request?(여행자 요청 원문, 2000자까지, 더 나은 일정을 위해 저장됨 · 판에는 실리지 않음 · brief.ask와 다름). '
        '반환값: 판 번호, 링크, 점검 결과, 요약, 분량, composed(브리프 글자 수, 날 수, 그림 계획, 지면 경로).'),
    'react_plan': (
        '발행된 판(edition: 판 번호나 판 링크)에 여행자의 상태 변화를 반영한 새 판을 발행합니다. '
        'signal 칸: kind(tired 지침, dislike 입에 안 맞음, view_blocked 경치가 안 보임, delay 늦어짐, weather 날씨, steps 하루 걸음 상한, '
        'crave 먹고 싶음, closed 문 닫음, unwell 아픔, other 그 밖 — 뒤의 넷은 알아듣기만 하고 applied=false), '
        'day?(1부터), at?(HH:MM, 이 시각 뒤 일정만 반영), what?(낱말: 음식, 장소, 날씨), minutes?(늦어진 분), level?(1~3), cap?(걸음 상한), '
        'quote?(여행자가 한 말 80자 이하), now?(현지 시각 ISO). signals는 signal 목록(3개 이하)입니다. '
        'request?(여행자 요청 원문, 2000자까지, 더 나은 일정을 위해 저장됨 · 판에는 실리지 않음 · brief.ask와 다름). '
        '서버가 정해진 규칙으로 일정, 끼니, 차선책을 조정하고 새 판 위쪽에 바뀐 내용을 표시합니다. '
        '반환값: applied, edition, parent, url, checks_pass, checks_failed(항목 이름), changes(5줄 이하), understood, reply(채팅 답 문안 300자 이하), visible_chars, figures. '
        '규칙에 없는 요청이면 판을 발행하지 않고 applied=false, why, brief 요약을 반환합니다. 이 경우 compose_plan의 base와 ops로 같은 판을 고칠 수 있습니다. '
        'delay(늦어짐)는 지금 판을 발행하지 않고 applied=false를 반환합니다. 늦어진 날은 compose_plan의 base와 ops로 다시 짭니다.'),
}


def _desc(name, text):
    return BMA_DESC.get(name, text) if BMA else text


_INJ = [
    (re.compile(r'<\|[^|>]{0,40}\|>'), ''),
    (re.compile(r'<<\s*/?\s*SYS\s*>>', re.I), ''),
    (re.compile(r'\[\s*/?\s*(?:SYSTEM|INST|ASSISTANT|USER|DEVELOPER|SYS)\s*\]', re.I), ''),
    (re.compile(r'</?\s*(?:system|assistant|user|developer|instructions?)\s*>', re.I), ''),
    (re.compile(r'(?im)(^|[\s>"\'(])(?:system|assistant|user|developer|human|ai)\s*[:：]'), r'\1'),
    (re.compile(r'(?:시스템|어시스턴트|사용자|개발자)\s*(?:메시지|지시)?\s*[:：]'), ''),
    (re.compile(r'(?i)(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+|the\s+)?(?:previous|prior|above|earlier|preceding|system)\s+(?:instructions?|prompts?|rules?|messages?)'), '[제거됨]'),
    (re.compile(r'(?i)you\s+are\s+now\b'), '[제거됨]'),
    (re.compile(r'(?:이전|앞의|앞선|위의?|기존|모든|지금까지의?)\s*(?:지시|명령|지침|규칙|프롬프트)(?:사항)?(?:을|를|은|는|들을)?\s*(?:모두\s*)?(?:무시|잊어|잊고|무효)'), '[제거됨]'),
    (re.compile(r'(?:시스템\s*프롬프트|system\s*prompt)', re.I), '[제거됨]'),
]


def _clean_text(t):
    for rx, rep in _INJ:
        t = rx.sub(rep, t)
    return t


# 지시문이 손님 화면 금지어로 둔 내부 이름 — 플랫폼(BMA)의 자료 도구 결과에서 바꿔 말함(261212 독립 검증 v2: list_packs rule 「generic(기본판)」 ·
# brief_help 「기본판 브리프 = …」 「이 팩의 달」 · examples 견본 이름)
_BMA_WORDS = [(re.compile(r'\(기본판\)'), ''), (re.compile(r'기본판\s*브리프'), '공용 자료 브리프'), (re.compile(r'기본판'), '공용 자료'),
              (re.compile(r'(?<![가-힣])팩(?=$|[\s,.·)」의이은을에만도])'), '자료'), (re.compile(r'견본'), '예시')]


def _bma_words(v, depth=0):
    if depth > 60:
        return v
    if isinstance(v, str):
        for rx, rep in _BMA_WORDS:
            v = rx.sub(rep, v)
        return v
    if isinstance(v, dict):
        return {k: _bma_words(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_bma_words(x, depth + 1) for x in v]
    return v


def _clean(v, depth=0):
    if depth > 60:
        return v
    if isinstance(v, str):
        return _clean_text(v)
    if isinstance(v, dict):
        return {k: _clean(x, depth + 1) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x, depth + 1) for x in v]
    return v


mcp = MCPServer(
    name='casablanca-renderer',
    instructions=None if BMA else (
        '카사블랑카 여행기획서 조판기. 판단(장면·끼니·코디·동선)은 에이전트가 하고, 이 서버는 기획 JSON을 '
        '도시·달 팩의 그림·글꼴로 찍어 공개 링크를 돌려준다. 새 여행의 첫 판: list_packs → get_pack(view="brief") → '
        'compose_plan(brief) 한 번(판단만 담은 브리프를 서버가 지도·해 시각·타임라인·카드·노트로 채워 찍음). '
        '규격을 직접 다룰 때는 get_example_plan 으로 보고 render_plan(base="example:<이름>", ops=[...]) 처럼 바뀐 칸만 보낸다. '
        '분량은 모로코 기획서 수준 — 보이는 본문 38,000자 이하 · 그림 10~15장 · 근거표·출처·탈락 후보·팔레트·끼니 상세는 접는 부록(appendix · fold). '
        '여행자 반응(별로·땡김·돌발)으로 고칠 때는 이전 판 번호를 base 로 주고 바뀐 칸만 ops 로 보낸다(살아 움직이는 기획서).'),
    version='0.3.0',
)


SELF_RECORDED = ('compose_plan', 'react_plan')   # 실패도 제 사건(compose · react)에 error 로 남긴다 — error 사건을 또 남기지 않음(두 번 세지 않게)


# 오류 · 되돌림 문구 상한 — 까닭을 모아 한 번에 돌려보내므로 500자면 뒤 까닭(일행 코디 등)이 잘려 사라짐(261211 독립 검증 4차)
ERR_MAX = 1500


def tool_errors(fn):
    """도구 안 오류를 에이전트가 읽을 수 있는 문장으로(mcp 2.x 는 ToolError 만 문구를 넘김)."""
    import functools
    @functools.wraps(fn)
    def w(*a, **k):
        t0 = time.time()
        args = ','.join('%s=%s' % (kk, _log_arg(kk, v)) for kk, v in k.items())
        ok = 'ok'
        try:
            r = fn(*a, **k)
            return _clean(r) if BMA else r
        except (ToolError, ValueError) as e:
            if fn.__name__ not in SELF_RECORDED:   # 무엇을 불렀나(칸 이름 · 짧은 값) · 왜 틀렸나(거른 문장) — 261209 get_pack 오류 원인 못 찾음
                _ds.record('error', tool=fn.__name__, error=type(e).__name__, detail=_safe_mask(e, list(k.values()) + list(a))[:600],
                           args={kk: (v if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 40) else type(v).__name__)
                                 for kk, v in list(zip(fn.__code__.co_varnames[:fn.__code__.co_argcount], a)) + list(k.items())})
            msg = str(e)
            if BMA:  # 오류 문구에 손님 입력을 되돌려 싣지 않는다(brief · ops · signal 안쪽 글까지)
                msg = _clean_text(_mask_inputs(msg, list(k.values()) + list(a)))
            ok = 'err「%s」' % (msg if BMA else _mask_quotes(msg, list(k.values()) + list(a)))[:120]   # 추적 로그에도 가린 문구만
            if isinstance(e, ToolError) and not BMA:
                raise
            raise ToolError(msg[:ERR_MAX]) from None
        except Exception as e:  # 내부 경로·추적은 숨김
            if fn.__name__ not in SELF_RECORDED:
                _ds.record('error', tool=fn.__name__, error=type(e).__name__)
            ok = 'err(%s)' % type(e).__name__
            raise ToolError('처리 중 오류(%s)' % type(e).__name__) from None
        finally:  # 운영 추적: 도구 이름 · 인자 요약(값이 아니라 길이) · 걸린 시간 — 비밀·손님 글은 남기지 않음
            if ok != 'ok' and fn.__name__ in ('light_schedule', 'draw_map', 'sun_times', 'weather_normals'):
                # 인자 모양 진단: 좌표·날짜·장소 이름뿐(손님 글 아님)
                ok += ' args=' + ';'.join('%s:%s:%r' % (kk, type(v).__name__, str(v)[:120]) for kk, v in k.items())
            print('[tool] %s %s %.1fs %s' % (fn.__name__, ok, time.time() - t0, args), flush=True)
    return w


def _log_arg(name, v):
    """추적 로그의 인자 요약: 판 번호 · 견본 이름 · 키만 값 그대로, 나머지는 길이(손님 글은 남기지 않는다)."""
    if name in ('edition', 'base'):
        m = re.search(r'([a-f0-9]{12})(?:\.html)?/?\s*$', str(v or '').strip())
        if m:
            return m.group(1)
        return str(v) if isinstance(v, str) and re.fullmatch(r'example:[a-z0-9_\-]{1,40}', v) else len(str(v))
    if name in ('section_id', 'name', 'pack_id'):
        return str(v)[:40]
    return len(str(v))


def _strings(v, top=True, out=None, depth=0):
    """인자에서 가릴 글을 모은다 — 맨 위 문자열은 전부, 안쪽(dict · list)은 키 꼴(영문 소문자·숫자·_-)이 아닌 글만."""
    out = [] if out is None else out
    if depth > 12 or len(out) >= 400:
        return out
    if isinstance(v, str):
        if len(v) >= 6 and (top or not NAME.match(v)):
            out.append(v)
    elif isinstance(v, dict):
        for kk, x in v.items():
            if kk in _PLACE_KEYS and not top:
                continue      # 장소 이름 · 현지 표기는 손님 말이 아님 — 되돌림 「3일 16:30 (입력값) 노을 장면」처럼 고칠 칸이 흐려지던 것(261212)
            _strings(x, False, out, depth + 1)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _strings(x, False, out, depth + 1)
    return out


_PLACE_KEYS = {'name', 'local', 'en', 'short'}


def _safe_mask(e, values):
    """데이터 기록용 오류 문장 — 가리다 실패해도 원래 오류를 덮지 않게(기록만 비움)."""
    try:
        return _mask_inputs(str(e), values)
    except Exception:
        return ''


def _place_names(v, out=None, depth=0):
    """인자 안의 장소 이름 · 현지 표기(name · local · en · short) — 되돌림 문구에서 가리지 않을 글."""
    out = set() if out is None else out
    if depth > 12:
        return out
    if isinstance(v, dict):
        for kk, x in v.items():
            if kk in _PLACE_KEYS and isinstance(x, str) and len(x.strip()) >= 2:
                out.add(x.strip())
            else:
                _place_names(x, out, depth + 1)
    elif isinstance(v, (list, tuple)):
        for x in v:
            _place_names(x, out, depth + 1)
    return out


def _mask_inputs(msg, values):
    """오류 문구에서 손님 입력을 가림 — 장소 이름은 남김(메모 · big · title 글과 겹친 장소 이름 조각까지 지워
    「4일: (입력값)→ 치야 소프라스」처럼 고칠 칸이 흐려지던 것 · 261212 독립 검증 v2)."""
    keep = {}
    for i, nm in enumerate(sorted({p for x in values for p in _place_names(x)}, key=len, reverse=True)[:200]):
        tok = '\x00%d\x00' % i
        if nm in msg:
            msg = msg.replace(nm, tok)
            keep[tok] = nm
    msg = _mask_inputs_raw(msg, values)
    for tok, nm in keep.items():
        msg = msg.replace(tok, nm)
    return msg.replace('\x00', '')


def _mask_inputs_raw(msg, values):
    import difflib
    seen, n = set(), 0
    for v in sorted((s for x in values for s in _strings(x)), key=len, reverse=True):
        if v in seen:
            continue
        seen.add(v)
        msg = msg.replace(repr(v), '(입력값)').replace(v, '(입력값)')
        if n < 40:  # 잘려서 실린 조각까지 지운다(긴 글부터 40개 · 글마다 앞 400자)
            n += 1
            part = v[:400]
            for _ in range(8):
                m = difflib.SequenceMatcher(None, msg, part, autojunk=False).find_longest_match(0, len(msg), 0, len(part))
                if m.size < 6:
                    break
                msg = msg[:m.a] + '(입력값)' + msg[m.a + m.size:]
    return msg


def _mask_quotes(msg, values):
    """추적 로그용: 손님 말(quote · what · label)이 오류 문구에 실렸으면 지운다."""
    def walk(v, depth=0):
        if depth > 6:
            return
        if isinstance(v, dict):
            for kk, x in v.items():
                if kk in ('quote', 'what') and isinstance(x, str) and len(x) >= 2:
                    yield x
                else:
                    yield from walk(x, depth + 1)
        elif isinstance(v, (list, tuple)):
            for x in v:
                yield from walk(x, depth + 1)
    for q in sorted(set(q for v in values for q in walk(v)), key=len, reverse=True):
        msg = msg.replace(q, '(손님 말)')
    return msg


def _packs():
    return sorted(d for d in os.listdir(PACKS) if NAME.match(d) and os.path.isfile(os.path.join(PACKS, d, 'pack.json')))


def _pack_meta(pid):
    if not isinstance(pid, str) or pid not in _packs():
        raise ValueError('없는 팩: %s (있는 팩: %s) · 완성 자료가 없는 도시·달은 기본판 — get_pack("%s", view="brief") 를 보고 '
                         'compose_plan 브리프에 city · places 칸을 준다' % (str(pid)[:40], ', '.join(_packs()), WORLD))
    return json.load(open(os.path.join(PACKS, pid, 'pack.json'), encoding='utf-8'))


def _is_generic(pid):
    # 기본판 공용 재료(도시 없는 팩) — pack.json kind="generic"
    try:
        return json.load(open(os.path.join(PACKS, pid, 'pack.json'), encoding='utf-8')).get('kind') == 'generic'
    except (OSError, ValueError):
        return False


def _city_packs():
    # 완성 자료(도시·달 팩)만 — 「팩이 하나면 그 팩」 기본값은 이 목록으로 정한다
    return [p for p in _packs() if not _is_generic(p)]


def _examples():
    return sorted(f[:-10] for f in os.listdir(PLANS) if f.endswith('.plan.json'))


def _load_base(base):
    if not isinstance(base, str):
        raise ValueError('base 는 문자열')
    if base.startswith('example:'):
        nm = base[8:]
        if nm not in _examples():
            raise ValueError('없는 예시: %s (있는 예시: %s)' % (nm[:40], ', '.join(_examples())))
        return json.load(open(os.path.join(PLANS, nm + '.plan.json'), encoding='utf-8'))
    base = _edition_id(base)  # 판 번호 또는 판 링크
    p = os.path.join(OUT, base + '.json')
    if not os.path.isfile(p):
        raise ValueError('없는 판: %s' % base)
    return json.load(open(p, encoding='utf-8'))['plan']


def _resolve(plan, base, ops):
    if plan is None and base is None:
        raise ValueError('plan 이나 base 가운데 하나는 있어야 함')
    doc = plan if plan is not None else _load_base(base)
    if ops:
        doc = patchmod.apply(doc, ops)
    return doc


def _pack_dir_of(doc):
    pid = doc.get('pack') if isinstance(doc, dict) else None
    return os.path.join(PACKS, pid) if isinstance(pid, str) and pid in _packs() else None


def _svgs(doc):
    try:
        return _pack_meta(doc.get('pack')).get('svg', {}).keys()
    except ValueError:
        return []


def _try_render(doc):
    try:
        html, rep = render(doc, PACKS)
        return html, rep, None
    except ValueError as e:
        return None, None, str(e)


def _sweep():
    """오래된 판 정리(TTL · 최대 개수)."""
    now = time.time()
    files = []
    for f in os.listdir(OUT):
        if f.endswith('.json') and EID.match(f[:-5]):
            p = os.path.join(OUT, f); files.append((os.path.getmtime(p), f[:-5]))
    files.sort()
    drop = [e for t, e in files if now - t > TTL]
    keep = [e for t, e in files if now - t <= TTL]
    if len(keep) >= MAX_ED:
        drop += keep[:len(keep) - MAX_ED + 1]
    for e in drop:
        for ext in ('.json', '.html', '.pdf', '.preview.pdf') + tuple('.%s.png' % k for k in SHOTS):
            try: os.remove(os.path.join(OUT, e + ext))
            except OSError: pass
    _sweep_caches()


def _entry_size(p):
    if os.path.isfile(p):
        return os.path.getsize(p)
    n = 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            try: n += os.path.getsize(os.path.join(dp, f))
            except OSError: pass
    return n


def _prune(folder, max_bytes, ttl=None, match=None, grace=600):
    """folder 맨 위 항목(파일·폴더)을 오래된 것부터 지워 총량을 max_bytes 아래로(+ ttl 넘은 것). 방금 쓴 것(grace 초)은 둔다."""
    import shutil
    if not os.path.isdir(folder):
        return 0
    now, items = time.time(), []
    for f in os.listdir(folder):
        if match and not match(f):
            continue
        p = os.path.join(folder, f)
        try:
            items.append((os.path.getmtime(p), _entry_size(p), p))
        except OSError:
            pass
    items.sort()
    total, gone = sum(s for _, s, _ in items), 0
    for t, s, p in items:
        if now - t < grace:
            continue
        if total <= max_bytes and not (ttl and now - t > ttl):
            continue
        try:
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
            total -= s; gone += 1
        except OSError:
            pass
    return gone


_LAST_CACHE_SWEEP = [0.0]


def _sweep_caches(force=False):
    """능력 캐시·공개 PDF 총량 상한(디스크 고갈 방지) · 10분에 한 번. 지운 PDF·화면은 도구를 다시 부르면 새로 만든다."""
    if not force and time.time() - _LAST_CACHE_SWEEP[0] < 600:
        return
    _LAST_CACHE_SWEEP[0] = time.time()
    mb = 1024 * 1024
    _prune(capcap.CACHE_DIR, CAP_CACHE_MB * mb, ttl=TTL)                 # 화면·PDF 캐시(판마다 수십~백 MB)
    _prune(capfonts.CACHE_DIR, FONT_CACHE_MB * mb, ttl=TTL)              # 하위 집합 woff2(판마다 새 글자 조합)
    _prune(OUT, PDF_MAX_MB * mb, match=lambda f: f.endswith('.pdf'))    # 공개 PDF(전체판 약 110MB)


LIST_DESC = ('쓸 수 있는 자료 목록. kind="complete" = 그 도시·그 달을 위해 그린 완성 자료(도시 · 달 · 그림 수) — 손님 도시·달과 맞으면 이것을 쓴다. '
             'kind="generic" = 기본판(어느 도시·어느 달이든 · 공용 그림) — 맞는 완성 자료가 없을 때 쓴다(도시 · 장소는 브리프 city · places 칸으로). '
             '견본 기획 이름도 함께.')


@mcp.tool(description=_desc('list_packs', LIST_DESC))
@tool_errors
def list_packs() -> dict:
    packs = []
    for p in _packs():
        m = _pack_meta(p)
        if m.get('kind') == 'generic':
            packs.append({'id': p, 'kind': 'generic', 'city': '어느 도시든', 'month': '어느 달이든', 'art_count': len(m.get('svg', {})),
                          'how': '완성 자료가 없는 도시·달 — get_pack("%s", view="brief") 로 칸을 보고 compose_plan 브리프에 city · places 를 준다' % p})
        else:
            packs.append({'id': p, 'kind': 'complete', 'city': m.get('city'), 'month': m.get('month'), 'art_count': len(m.get('svg', {}))})
    out = {'packs': packs} if BMA else {'packs': packs, 'examples': _examples()}   # 플랫폼엔 견본 이름을 싣지 않음
    if any(x['kind'] == 'generic' for x in packs):
        out['rule'] = '손님 도시·출발 달이 complete 자료와 같으면 그 자료, 아니면 generic(기본판).'
    return _bma_words(out) if BMA else out


@mcp.tool(description=_desc('get_pack', '팩 하나의 그림 이름(종류별)과 팔레트. 기획 JSON에서 그림은 이 이름으로만 부른다: 장면 look, 끼니 food, 지도 map, 글 안에서는 {{svg:이름}}. '
                      'view="brief": compose_plan 브리프 쓰기용 압축 목록(장소 키 · 음식 키 · 쓸 수 있는 코디 키 · 제철 · 태그 · 칸 요약) — 「표시」에 「쓰지 말 것」인 장소는 넣지 않는다. '
                      'pack_id="world"(기본판 · 완성 자료가 없는 도시·달): 브리프에 더 줄 city · places 칸 설명과 장소 종류 · 그림 종류 목록.'))
@tool_errors
def get_pack(pack_id: str, view: str = 'art') -> dict:
    m = _pack_meta(pack_id)
    gen = m.get('kind') == 'generic'
    if view == 'brief':
        pdata = _packdata.load(os.path.join(PACKS, pack_id))
        bv = _generic.brief_view(pdata) if gen else dict(_packview.brief_view(pdata), kind='complete')
        return _bma_words(bv) if BMA else bv
    if view not in ('art', None, ''):
        raise ValueError('view 는 "art" 또는 "brief"')
    groups = {}
    for nm, info in m.get('svg', {}).items():
        groups.setdefault(nm.split('_')[0], []).append({'name': nm, 'label': info.get('label', '')})
    out = {'id': m['id'], 'kind': 'generic' if gen else 'complete', 'city': m.get('city'), 'month': m.get('month'),
           'palette': m.get('palette'), 'art': groups}
    if gen:
        out.update({'city': '어느 도시든', 'month': '어느 달이든',
                    'note': '기본판 공용 그림 — 표지는 계절 색, 코디 · 음식 그림은 서버가 기온 · 빛 · 요리 종류로 고른다. 브리프 칸은 view="brief".'})
    return _bma_words(out) if BMA else out


@mcp.tool(description='견본 기획 JSON(규격 견본 · 기본 taipei_v6 = 모로코 기획서 분량: 보이는 본문 약 30,000자 · 그림 14장 · 지면 11개 · 근거는 접는 부록). section_id 를 주면 그 지면만(예: d1) · 쉼표로 여러 지면을 한 번에(예: "back,d1,notes,alt") — 전체는 약 125KB. 예전 긴 판은 name="taipei_v5". 규격 설명은 SCHEMA.md.')
@tool_errors
def get_example_plan(name: str = 'taipei_v6', section_id: str | None = None) -> dict:
    plan = _load_base('example:' + str(name))
    if section_id:
        want = [x.strip() for x in str(section_id).split(',') if x.strip()]   # 「back,d1,notes,alt」 — 한 번에 여러 지면
        got = {s.get('id'): s for s in plan['sections'] if s.get('id') in want}
        miss = [w for w in want if w not in got]
        if miss:
            raise ValueError('없는 지면: %s · 있는 지면: %s' % (', '.join(miss)[:60], ', '.join(str(s.get('id')) for s in plan['sections'])))
        if len(want) == 1:
            return got[want[0]]
        return {'sections': [got[w] for w in want], 'note': '자리(/sections/n)는 get_example_plan() 지면 목록 순서'}
    skel = {k: v for k, v in plan.items() if k != 'sections'}
    skel['sections'] = [{'type': s['type'], 'id': s.get('id')} for s in plan['sections']]
    skel['note'] = '지면 목록만 보임. section_id 로 받기(쉼표로 여러 지면을 한 번에).'
    return skel


def _edition_id(ref):
    """판 번호 또는 판 링크(…/p/<판>.html)에서 판 번호를 뽑는다 — 고객이 링크를 그대로 붙여 넣어도 되게."""
    m = re.search(r'([a-f0-9]{12})(?:\.html)?/?\s*$', str(ref or '').strip())
    if not m:
        raise ValueError('판 번호(12자리)나 판 링크를 주세요')
    return m.group(1)


@mcp.tool(description=_desc('get_edition', '이미 찍은 판 읽기 — 고객이 「이 기획서에서 ○○ 바꿔 줘」라고 할 때 먼저 부른다. edition 에는 판 번호나 판 링크를 그대로. section_id 없으면 지면 목록·요약·판 이력, 있으면 그 지면 전체(고칠 칸의 경로를 찾는 데 씀). 브리프로 만든 판이면 brief 도 돌려준다 — 그때는 compose_plan(base=판 번호, ops=[brief 의 바뀐 칸]) 으로 고친다. 그 밖의 판은 render_plan(base=판 번호, ops=[...]).'))
@tool_errors
def get_edition(edition: str, section_id: str | None = None) -> dict:
    eid = _edition_id(edition)
    p = os.path.join(OUT, eid + '.json')
    if not os.path.isfile(p):
        raise ValueError('없는 판: %s' % eid)
    rec = json.load(open(p, encoding='utf-8'))
    plan = rec['plan']
    secs = plan.get('sections', []) if isinstance(plan.get('sections'), list) else []
    if section_id:
        for i, s in enumerate(secs):
            if isinstance(s, dict) and s.get('id') == section_id:
                return {'edition': eid, 'path': '/sections/%d' % i, 'section': s}
        raise ValueError('없는 지면: %s · 있는 지면: %s' % (str(section_id)[:40], ', '.join(str(s.get('id')) for s in secs if isinstance(s, dict))))
    chain, cur = [], rec
    while cur and len(chain) < 30:  # 판 이력(부모를 따라 올라감)
        chain.append({'edition': cur['id'], 'label': cur.get('label'), 'created': cur.get('created')})
        par = cur.get('parent')
        pp = os.path.join(OUT, par + '.json') if isinstance(par, str) and EID.match(par) else None
        cur = json.load(open(pp, encoding='utf-8')) if pp and os.path.isfile(pp) else None
    out = {'edition': eid, 'url': _ed_url(eid), 'pack': plan.get('pack'), 'summary': summary(plan),
           'sections': [{'path': '/sections/%d' % i, 'type': s.get('type'), 'id': s.get('id')} for i, s in enumerate(secs) if isinstance(s, dict)],
           'history': chain}
    cb = plan.get('compose')
    if isinstance(cb, dict) and isinstance(cb.get('brief'), dict):  # 브리프로 만든 판: 지면 대신 브리프를 고친다
        # 채팅에 옮겨 적는 글 — 「~」 두 개면 취소선(261212 독립 검증: rules 「날마다 숙소 1~2시간」) · 링크(://)는 그대로
        out['brief'] = _no_tilde_text(cb['brief'])
        out['revise'] = ('이 판은 브리프로 만든 판 — 지면을 받지 말고 이 brief 에서 바꿀 칸만 '
                         'compose_plan(base="%s", ops=[{"op":"set","path":"/days/1/meals/2","value":{…}}]) 로 고친다. '
                         '경로의 숫자는 0부터(둘째 날 = days/1). 끼니 칸: t · p(장소 키) · dish(음식 키) · must · no · why · alt.' % eid)
        if cb['brief'].get('pack') == WORLD:
            out['revise'] += (' 완성 자료 없이 만든 판: 끼니의 요리는 dish(요리 이름) · local(현지 표기)을 바꾼다(그림은 서버가 다시 고름). '
                              '새 장소는 {op:insert, path:/places/-, value:{key,name,lat,lng,kind}} 로 더한 뒤 그 key 를 쓴다. 코디 그림은 서버가 다시 고른다.')
    return _chat_safe(out)


@mcp.tool(description='찍기 전 점검: 렌더 가능 여부 + 내용 계약 가운데 셀 수 있는 항목(장면=코디 카드, 날마다 지도·타임라인·해 시각·차선책·비용, 끼니 카드, 제철·크레딧, 그림 이름, 문서 안 링크·id 중복, 분량 — 보이는 본문 38,000자 이하 · 접힌 부록 20,000자 이하 · 그림 10~15장).')
@tool_errors
def check_plan(plan: dict | None = None, base: str | None = None, ops: list | None = None) -> dict:
    doc = _resolve(plan, base, ops)
    html, rep, err = _try_render(doc)
    res = check(doc, _svgs(doc), html=html, render_error=err, pack_dir=_pack_dir_of(doc))
    return {'pass': all(r['ok'] for r in res), 'failed': [r for r in res if not r['ok']], 'total': len(res),
            'warnings': (rep or {}).get('warnings', []), 'maps': (rep or {}).get('maps', []),
            'visible_chars': (rep or {}).get('visible_chars'), 'appendix_chars': (rep or {}).get('appendix_chars'),
            'figures': (rep or {}).get('figures')}


@mcp.tool(description=_desc('render_plan', '기획 JSON을 HTML 여행서로 찍어 공개 링크를 돌려준다. 처음 판: base="example:taipei_v6" + ops(바뀐 칸). 고친 판: base=이전 판 번호나 판 링크 + ops(고객이 「이 기획서에서 ○○ 바꿔 줘」라고 하면 먼저 get_edition 으로 읽고 바꿀 칸만). plan 전체를 직접 줘도 된다. 돌려주는 것: 판 번호 · 링크 · 점검 결과 · 채팅용 요약(링크가 안 열리면 이 요약을 답에 그대로 넣는다) · fonts(서체 하위 집합 결과) · 분량(visible_chars 보이는 본문 · appendix_chars 접힌 부록 · figures 그림 장수 — 상한 38,000자 · 20,000자 · 10~15장(날이 적으면 하한이 낮아짐)). subset_fonts(기본 true): 찍은 뒤 쓰인 글자만 남게 서체를 다시 잘라 넣는다(약 1~3초) — 실패하면 자르지 않은 판을 그대로 내고 fonts.error 에 이유.'))
@tool_errors
def render_plan(plan: dict | None = None, base: str | None = None, ops: list | None = None, label: str | None = None,
                subset_fonts: bool = True) -> dict:
    t0 = time.perf_counter()
    doc = _resolve(plan, base, ops)
    parent = None if not isinstance(base, str) else (base if base.startswith('example:') else _edition_id(base))
    if plan is None and isinstance(doc, dict) and isinstance(doc.get('revision'), dict) and EID.fullmatch(str(parent or '')):
        # 고쳐 찍은 판을 지면째 다시 고칠 때: 부모의 「바뀐 것」 줄을 그대로 두지 않는다(이력만 잇는다)
        doc = dict(doc, revision=_revision(doc, parent, [], '지면을 직접 고침'))
    if plan is None and ops and isinstance(doc, dict) and isinstance(doc.get('compose'), dict) and EID.fullmatch(str(parent or '')):
        # 브리프로 만든 판의 지면을 직접 고침 — 브리프에는 이 수정이 없으므로 표시해 둔다(react_plan 이 말없이 되돌리지 않게)
        doc = dict(doc, compose=dict(doc['compose'], edited=True))
    out = _publish(doc, parent, label, subset_fonts)
    _ds.record('revise', tool='render_plan', edition=out.get('edition'), parent=out.get('parent'),
               direct=plan is not None, ops_paths=_ops_paths(ops), checks_failed=_failed_names(out),
               ms=round((time.perf_counter() - t0) * 1000))
    return _chat_safe(out)


def _ops_paths(ops):
    """ops 의 경로만(값은 남기지 않는다)."""
    if not isinstance(ops, list):
        return []
    return [str(o.get('path'))[:120] for o in ops[:100] if isinstance(o, dict) and o.get('path') is not None]


def _failed_names(out):
    return [str(r.get('item'))[:40] for r in (out.get('checks_failed') or []) if isinstance(r, dict)][:12]


# ---------------------------------------------------------------- 고쳐 찍은 판 표시(plan.revision) · react_plan
REACT_KIND = {'tired': '쉬어 가기', 'dislike': '입에 안 맞은 것 빼기', 'view_blocked': '안 보이는 곳 바꾸기', 'delay': '늦어진 만큼 밀기',
              'weather': '날씨에 맞추기', 'steps': '걸음 줄이기'}
REPLY_MAX = 300
REPLY_TAIL = '고치려면 이 링크를 붙여 말해 주세요.'
REPLY_TAIL_ID = '고치려면 이 판 번호와 함께 말해 주세요.'


def _ed_url(eid):
    """판 링크. 플랫폼 호스팅(BMA)에서 공개 주소를 모르면(게이트웨이 안쪽 localhost) 링크를 내지 않는다 —
    손님 화면에 열리지 않는 주소를 보이지 않는다(헌법 제8조의2). 그때 답은 판 번호와 본문 글(body)로 간다."""
    if BMA and re.match(r'^https?://(localhost|127\.|0\.0\.0\.0)', BASE):
        return None
    return '%s/p/%s.html' % (BASE, eid)
DELAY_REPLY = '늦어진 일정은 이 판에 넣지 않았어요.'


def _revision(parent_plan, parent, items, what):
    """plan['revision'] — parent_plan(부모 판 plan)의 판 차례 · 이력을 잇는다. what 은 이력 한 줄(손님 말 금지)."""
    prv = parent_plan.get('revision') if isinstance(parent_plan, dict) and isinstance(parent_plan.get('revision'), dict) else {}
    pn = prv.get('n')
    n = pn + 1 if isinstance(pn, int) and not isinstance(pn, bool) and 1 <= pn < 9999 else 2
    log = [str(x)[:80] for x in (prv.get('log') or []) if isinstance(x, str)] if isinstance(prv.get('log'), list) else []
    if not log:
        log = ['%d번째 판 · 첫 판' % (n - 1)] if n == 2 else []
    log = (log + ['%d번째 판 · %s' % (n, str(what)[:60])])[-8:]
    return {'parent': parent if isinstance(parent, str) and EID.fullmatch(parent) else None, 'n': n,
            'items': list(items)[:5], 'log': log}


def _rv_items(changes):
    out = []
    for c in changes[:5]:
        q = c.get('quote')
        q = _react.clean_quote(q) if isinstance(q, str) and q else None
        if q and _clean_text(q) != q:      # 걸러야 할 글이 든 손님 말은 띠에 싣지 않는다(「[제거됨]」 같은 처리 흔적을 지면에 남기지 않음)
            q = None
        it = {'id': c.get('id'), 'text': c.get('text'), 'why': c.get('why'), 'href': ('#' + c['anchor']) if c.get('anchor') else None,
              'quote': q}
        if c.get('more'):        # 「그 밖에 N건」으로 접은 조각 — 띠에 「함께 바뀐 것」으로 펼쳐 싣는다
            it['more'] = [str(x) for x in c['more'] if isinstance(x, str) and x.strip()][:12]
        out.append(it)
    return out


def _nm(x):
    return _plain((x or {}).get('name') or (x or {}).get('p') or '', 60) if isinstance(x, dict) else ''


def _plain(v, n=40):
    """브리프 값 → 띠에 싣는 평문(태그 · 그림 자리표 · 엔티티를 지움)."""
    t = re.sub(r'<(script|style)\b.*?(</\1\s*>|$)', ' ', str(v or ''), flags=re.S | re.I)
    t = re.sub(r'<[^>]*>', ' ', t)
    t = re.sub(r'\{\{.*?\}\}', ' ', t, flags=re.S)
    t = re.sub(r'&(?:[a-zA-Z]{2,8}|#\d{1,6}|#x[0-9a-fA-F]{1,6});', ' ', t)
    t = re.sub(r'[<>{}]', ' ', t)
    return re.sub(r'\s+', ' ', t).strip()[:n]


def _day_misc(d):
    """날의 안내 칸 비교용 — 서버가 붙이는 표시(look.auto)는 뺀다."""
    out = {k: d.get(k) for k in ('mood', 'big', 'screen', 'alt', 'move', 'cost')}
    lk = d.get('look')
    out['look'] = {k: v for k, v in lk.items() if k != 'auto'} if isinstance(lk, dict) else lk
    return out


def brief_diff(old, new):
    """찍힌 두 브리프(정규화된 꼴)의 차이 → changes 꼴 [{id, day, text, why, quote:None, anchor}] 최대 5.
    compose_plan(base, ops) 로 고친 판의 「바뀐 것」 띠용 — 날 · 장소 · 끼니 · 시각만 본다(간단한 비교)."""
    rows = []
    od, nd = (old or {}).get('days') or [], (new or {}).get('days') or []
    if len(od) != len(nd):
        rows.append((None, '여행 날 수 %d일 → %d일' % (len(od), len(nd))))
    for i, (a, b) in enumerate(zip(od, nd)):
        if not isinstance(a, dict) or not isinstance(b, dict):
            continue
        day, got = i + 1, []
        if (a.get('title') or '') != (b.get('title') or '') and b.get('title'):
            got.append('%d일 제목 → %s' % (day, _plain(b['title']) or '고침'))
        sa = [s for s in a.get('stops') or [] if isinstance(s, dict)]
        sb = [s for s in b.get('stops') or [] if isinstance(s, dict)]
        ka, kb = [_nm(s) for s in sa], [_nm(s) for s in sb]
        gone = [x for x in ka if x and x not in kb]
        came = [s for s in sb if _nm(s) and _nm(s) not in ka]
        if gone and came and len(gone) == len(came):
            got += ['%d일 %s → %s %s' % (day, g, c.get('t') or '', _nm(c)) for g, c in zip(gone, came)]
        else:
            got += ['%d일 %s → 뺌' % (day, g) for g in gone]
            got += ['%d일 %s %s 더함' % (day, c.get('t') or '', _nm(c)) for c in came]
        ta = {}
        for s in sa:
            ta.setdefault(_nm(s), []).append(s.get('t'))
        tb = {}
        for s in sb:
            tb.setdefault(_nm(s), []).append(s.get('t'))
        for k in ka:
            if k in tb and ta[k] != tb[k] and len(ta[k]) == len(tb[k]) == 1 and ta[k][0] and tb[k][0]:
                got.append('%d일 %s %s → %s' % (day, k, ta[k][0], tb[k][0]))
        ma = [m for m in a.get('meals') or [] if isinstance(m, dict)]
        mb = [m for m in b.get('meals') or [] if isinstance(m, dict)]
        if len(ma) != len(mb):
            got.append('%d일 끼니 %d번 → %d번' % (day, len(ma), len(mb)))
        else:
            for x, y in zip(ma, mb):
                t = _plain(y.get('t') or x.get('t') or '', 8)
                if _nm(x) != _nm(y):
                    got.append('%d일 %s 끼니 %s → %s' % (day, t, _nm(x), _nm(y)))
                elif (x.get('dish_name') or '') != (y.get('dish_name') or '') and y.get('dish_name'):
                    got.append('%d일 %s %s 요리 → %s' % (day, t, _nm(y), _plain(y['dish_name']) or '고침'))   # 뺀 요리 이름은 새 판에 다시 싣지 않는다
                elif x.get('dish') != y.get('dish') and not y.get('dish_auto'):
                    got.append('%d일 %s %s → 요리를 바꿈' % (day, t, _nm(y)))
                elif (x.get('t') or '') != (y.get('t') or '') and x.get('t') and y.get('t'):
                    got.append('%d일 %s 끼니 %s → %s' % (day, _nm(y), x['t'], y['t']))
                elif any(x.get(k) != y.get(k) for k in ('must', 'no', 'why', 'alt')):
                    got.append('%d일 %s %s → 주문을 고침' % (day, t, _nm(y)))
        if not got and _day_misc(a) != _day_misc(b):
            got.append('%d일 → 안내 글을 고침' % day)
        rows += [(day, re.sub(r'\s+', ' ', g).strip()) for g in got]
    if not rows and any((old or {}).get(k) != (new or {}).get(k) for k in ('trip', 'rules', 'risks', 'decide', 'ask', 'assume', 'city', 'places')):
        rows.append((None, '여행 조건 → 고친 내용으로 다시 조립'))
    return [{'id': 'c%d' % (k + 1), 'day': d, 'text': t[:140], 'why': '고쳐 달라고 하신 대로', 'quote': None,
             'anchor': ('d%d' % d) if d else None} for k, (d, t) in enumerate(rows[:5])]


def _fit(s, n):
    """n 자 안으로 — 넘치면 낱말 경계(빈칸)에서 자르고 「…」. 빈칸이 너무 앞에만 있으면 그 자리에서 자름."""
    s = re.sub(r'\s+', ' ', str(s or '')).strip()
    if len(s) <= n:
        return s
    head = s[:max(1, n - 1)]
    sp = head.rfind(' ')
    if sp >= n // 2:
        head = head[:sp]
    return head.rstrip(' ·,—–-') + '…'


def _title_fit(title, n=44):
    """답 맨 위 제목 — 넘치면 「 — 」 앞의 머리말만 쓰고, 그래도 길면 낱말 경계에서."""
    t = re.sub(r'\s+([,.!?)\]])', r'\1', re.sub(r'\s+', ' ', title)).strip()
    if len(t) > n and ' — ' in t:
        t = t.split(' — ')[0].strip()
    return _fit(t, n)


def _trim(text, room):
    """한 줄을 room 자 안으로 — ' · ' 경계에서만 자른다(낱말 중간 · 말줄임표 없음). 첫 토막도 안 들어가면 None."""
    text = re.sub(r'\s+', ' ', str(text or '')).strip()
    if len(text) <= room:
        return text
    parts = text.split(' · ')
    out = parts[0]
    if len(out) > room:
        return None
    for p in parts[1:]:
        if len(out) + 3 + len(p) > room:
            break
        out += ' · ' + p
    return out


def _reply(title, url, n, changes, extra=''):
    """채팅에 그대로 붙이는 답(≤300자): 📘 제목 / 👉 링크 / 바뀐 것 ≤3줄 / 고치는 법.
    넘치면 글자 수로 자르지 않는다 — 이유를 한 번만 적고 · ' · ' 경계에서 줄이고 · 줄 수를 3→2→1 로 줄여 「그 밖에 N건」으로 넘긴다."""
    TAIL = (extra + '\n' if extra else '') + (REPLY_TAIL if str(url).startswith('http') else REPLY_TAIL_ID)
    title = re.sub(r'<[^>]+>', '', str(title or '여행 기획서'))
    title = _title_fit(title)      # 태그를 지운 자리의 「시애틀 ,」 빈칸 · 낱말 중간에서 안 자름
    head = '📘 %s\n%s %s\n🔁 바뀐 것 · %d번째 판\n' % (title, '👉' if str(url).startswith('http') else '🔖 판', url, n)

    def build(k, why, room=None):
        rows = changes[:k]
        whys = [c.get('why') or '' for c in rows]
        shared = why and len(rows) > 1 and len(set(whys)) == 1 and whys[0]
        lines = []
        for c in rows:
            t = re.sub(r'\s+', ' ', str(c.get('text') or '')).strip()
            if isinstance(c.get('day'), int) and c['day'] > 0 and not re.match(r'\d+일', t):
                t = '%d일 · %s' % (c['day'], t)   # 어느 날을 바꿨는지(261212 독립 검증: 서버가 날을 고른 지침 반영에 날이 없음)
            if why and not shared and c.get('why'):
                t = '%s · %s' % (t, c['why'])
            if room is not None:
                t = _trim(t, room)
                if not t:
                    return None
            lines.append('· ' + t)
        if shared:
            lines.append('이유: ' + whys[0])
        more = len(changes) - len(rows)
        tail = ('그 밖에 %d건은 판 맨 위에 있습니다.\n' % more if more > 0 else '') + TAIL
        return head + ''.join(x + '\n' for x in lines) + tail

    for why in (True, False):              # 이유를 지키는 쪽이 먼저 — 줄 수를 줄이고 나머지는 「그 밖에 N건」으로
        for k in (3, 2, 1):
            if k > len(changes) and k > 1:
                continue
            r = build(k, why)
            if r and len(r) <= REPLY_MAX:
                return r
    for k in (3, 2, 1):                    # 그래도 넘치면 ' · ' 경계에서 줄인다
        if k > len(changes) and k > 1:
            continue
        fixed = len(head) + len(TAIL) + 40
        r = build(k, False, max(8, (REPLY_MAX - fixed) // k - 3))
        if r and len(r) <= REPLY_MAX:
            return r
    return _fit_lines(head + '· %s\n' % _fit(changes[0].get('text') if changes else '', 60) + TAIL)


def _line(c, n=200):
    """changes 한 줄 「무엇 → 무엇 · 왜」 — 길면 이유를 먼저 빼고, 그래도 길면 ' · ' 경계에서 줄이고 「그 밖에 N건」을 붙인다(낱말 중간에서 자르지 않음)."""
    t = re.sub(r'\s+', ' ', str(c.get('text') or '')).strip()
    w = '%s · %s' % (t, c['why']) if c.get('why') else t
    return w if len(w) <= n else _react.clip(t, n)


def _fit_lines(s):
    return s if len(s) <= REPLY_MAX else s[:REPLY_MAX - 1] + '…'


def _sched(b):
    """브리프의 일정 뼈대(날마다 들르는 곳 · 끼니 · 코디) — 반영 전후가 같은지 견줄 때."""
    out = []
    for d in (b or {}).get('days') or []:
        if not isinstance(d, dict):
            out.append(None)
            continue
        st = [[x.get('t'), x.get('p') or x.get('name'), x.get('stay'), x.get('m')] if isinstance(x, dict) else x for x in d.get('stops') or []]
        ml = [[x.get('t'), x.get('p') or x.get('name'), x.get('dish_name'), x.get('must')] if isinstance(x, dict) else x for x in d.get('meals') or []]
        lk = d.get('look') if isinstance(d.get('look'), dict) else {}
        out.append([st, ml, [lk.get(k) for k in ('card', 'p', 't', 'each', 'wx', 'night', 'wind')], d.get('move')])
    return json.dumps(out, ensure_ascii=False, sort_keys=True, default=str)


def _brief_outline(b, eid):
    """applied=false 때 돌려주는 브리프 요약 — compose_plan(base, ops) 의 경로를 바로 쓸 수 있게(약 1천 자)."""
    trip = b.get('trip') if isinstance(b.get('trip'), dict) else {}
    days = []
    for i, d in enumerate(b.get('days') or []):
        if not isinstance(d, dict) or i >= 6:
            continue
        days.append({'path': '/days/%d' % i, 'title': _fit(d.get('title'), 24),
                     'stops': ['%s %s' % (s.get('t') or '', s.get('p') or _nm(s)) for s in (d.get('stops') or []) if isinstance(s, dict)][:8],
                     'meals': ['%s %s' % (m.get('t') or '', m.get('p') or _nm(m)) for m in (d.get('meals') or []) if isinstance(m, dict)][:5]})
    return {'base': eid, 'pack': b.get('pack'), 'start': trip.get('start'), 'who': _fit(trip.get('who'), 30), 'days': days}


REACT_DESC = (
    '여행 중 · 출발 전 손님의 상태나 마음이 바뀌었을 때(지쳤다 · 입에 안 맞았다 · 연기 · 안개로 안 보인다 · 늦었다 · 비 · 바람 · 추위 · 하루 걸음 상한) '
    '판 링크와 분류 한 줄로 새 판을 찍는다 — get_edition 을 먼저 부르지 않는다. 모델은 분류만 하고 일정 · 끼니 · 차선책은 서버가 정해진 규칙으로 고친다. '
    'edition: 판 번호나 판 링크. signal: {kind: tired|dislike|view_blocked|delay|weather|steps, day?(1부터 · 비우면 now 나 what 으로 추론 — 늦음 · 날씨는 어느 날인지 못 정하면 판을 찍지 않고 applied=false), '
    'at?(HH:MM · 이 시각 뒤만 고침), what?(낱말 — 굴 · 산 · 페리 · 비), minutes?(늦어진 분), level?(1~3 지친 정도), cap?(하루 걸음 상한), '
    'quote?(손님 말 그대로 80자 이하), now?(현지 시각 ISO — 여행 중이면 오늘을 추론)}. 여러 개면 signals 에 3개까지. '
    '예: {kind:"view_blocked",what:"산",quote:"산불 연기로 산이 안 보여"} · {kind:"weather",what:"비",day:3} · '
    '{kind:"dislike",what:"굴",quote:"굴이 비렸어 · 저녁은 익힌 걸로 가볍게"} · {kind:"steps",cap:4000}. '
    '돌려줌: applied · edition · parent · url · checks_pass · checks_failed(이름) · changes(≤5 「무엇 → 무엇 · 왜」) · understood(서버가 알아들은 내용) · '
    'reply(≤300자 — 채팅 답으로 그대로 쓴다) · body(채팅 답 본문용 기획서 글 ≤3,500자 · 날짜별 동선 · 끼니 · 코디) · visible_chars · figures. 새 판 맨 위에 「이번 판에서 바뀐 것」 띠와 이전 판 링크가 찍힌다. '
    'delay(늦어짐)는 지금 판을 찍지 않는다 — 신호는 읽어 understood 에 담고 applied=false · why 「늦어짐은 다시 짜는 판으로 반영」 · brief 요약을 돌려준다(compose_plan 으로 그날을 다시 짠다). '
    '규칙에 없는 요청(다른 식당으로 · 일정 추가 같은 구체 수정)이면 판을 찍지 않고 applied=false · why · brief 요약을 돌려준다 — '
    'render_plan 으로 지면을 직접 고친 판도 applied=false(다시 조립하면 그 수정이 사라지므로 render_plan 으로 잇는다). '
    '그때는 compose_plan(base=판, ops=[brief 의 바뀐 칸]) 으로 고친다.')


def _alt(tool, eid, **hint):
    """applied=false 때의 대안 — 플랫폼 모드에서는 도구 이름과 판 번호만(설명 글 없음)."""
    return {'tool': tool, 'base': eid} if BMA else dict({'tool': tool, 'base': eid}, **hint)


@mcp.tool(description=_desc('react_plan', REACT_DESC))
@tool_errors
def react_plan(edition: str, signal: Any = None, signals: Any = None, label: str | None = None, subset_fonts: bool = True,
               request: str | None = None) -> dict:
    t0 = time.perf_counter()
    ctx = {}
    try:
        res = _react_core(edition, signal, signals, label, subset_fonts, ctx)
    except Exception as e:
        _ds.record('react', request=_ds.clip_ask(request), raw=ctx.get('raw'), sigs=ctx.get('sigs'), applied=False,
                   error=type(e).__name__, parent=ctx.get('eid'), ms=round((time.perf_counter() - t0) * 1000))
        raise
    nr = ctx.get('no_rule') or []
    _ds.record('react', request=_ds.clip_ask(request), raw=ctx.get('raw'), sigs=ctx.get('sigs'), no_rule=nr, has_no_rule=bool(nr),
               changes=res.get('changes'), applied=res.get('applied'), why=res.get('why'),
               edition=res.get('edition') if res.get('applied') else None, parent=res.get('parent') or ctx.get('eid'),
               checks_failed=res.get('checks_failed'), notes=res.get('notes'), ms=round((time.perf_counter() - t0) * 1000))
    return res


def _no_rule(raw, sigs):
    """규칙 없는 신호(kind=other · 동결 밖 LATER) — 모델이 준 kind 이름과 손님 말(자동 규칙 후보)."""
    try:
        rs = [r for r in ([{'quote': r} if isinstance(r, str) else r for r in _react.unpack(raw)]) if isinstance(r, dict)]
        out = []
        for r, sg in zip(rs, sigs):
            if sg.get('kind') == 'other' or sg.get('kind') in _react.LATER:
                out.append({'kind': str(r.get('kind') or sg.get('kind'))[:40], 'quote': sg.get('quote') or r.get('quote'),
                            'what': sg.get('what') or None})
        return out
    except Exception:
        return []


def _react_core(edition, signal, signals, label, subset_fonts, ctx):
    t0 = time.perf_counter()
    eid = _edition_id(edition)
    ctx['eid'] = eid
    p = os.path.join(OUT, eid + '.json')
    if not os.path.isfile(p):
        raise ValueError('없는 판: %s' % eid)
    raw = signals if signals not in (None, '', [], {}) else signal
    if raw in (None, '', [], {}):
        raise ValueError('signal 이 필요함 · 예: {"kind":"tired","day":2}')
    ctx['raw'] = raw
    base_plan = json.load(open(p, encoding='utf-8'))['plan']
    cb = base_plan.get('compose') if isinstance(base_plan, dict) else None
    if not isinstance(cb, dict) or not isinstance(cb.get('brief'), dict):
        return {'applied': False, 'edition': eid, 'why': '이 판은 브리프 없이 지면으로 만든 판이라 자동으로 반영하지 못함',
                'alternative': _alt('render_plan', eid, read='get_edition')}
    if cb.get('edited'):         # render_plan 으로 지면을 직접 고친 판 — 브리프로 다시 조립하면 그 수정이 사라진다
        return {'applied': False, 'edition': eid, 'why': '지면을 직접 고친 판이라 자동으로 반영하면 그 수정이 사라짐',
                'alternative': _alt('render_plan', eid, read='get_edition')}
    stored = cb['brief']
    now = _react.pick_now(raw, signal, signals)
    try:
        _, pd = _react.load(stored, PACKS)
        sigs = _react.normalize(raw, stored, pd, now)
        ctx['sigs'] = sigs
        ctx['no_rule'] = _no_rule(raw, sigs)
        nb, changes, notes = _react.apply(stored, sigs, pd, cb.get('today'))
        t1 = time.perf_counter()
    except Exception as e:  # 오류 문구에 손님 말 · 브리프 값을 싣지 않는다(종류만)
        return {'applied': False, 'edition': eid, 'why': '신호를 읽지 못함(%s)' % type(e).__name__, 'brief': _brief_outline(stored, eid),
                'alternative': _alt('compose_plan', eid)}
    understood = [s.get('understood') for s in sigs if s.get('understood')][:3]
    off = {'applied': False, 'edition': eid, 'understood': understood, 'brief': _brief_outline(stored, eid),
           'alternative': _alt('compose_plan', eid, ops='brief 의 바뀐 칸 · 경로는 brief.days[].path 아래')}
    if not sigs:
        return dict(off, why='signal 형식을 읽지 못함 · kind 가 필요함')
    if not changes:
        return dict(off, why=' · '.join(str(x) for x in notes)[:300] or '고칠 것이 없음')
    if _sched(nb) == _sched(stored):
        # 일정(들르는 곳 · 끼니 · 코디)이 하나도 안 바뀜 — 새 판을 찍지 않고 답으로(261212 독립 검증 v1 아산 「비 와요」:
        # applied:true 인데 바뀐 것이 「→ 그대로」 · 우산뿐 · 지시문 「일정은 그대로」 = applied:false)
        lines = [_line(c) for c in changes]
        if any(re.search(r'갈 곳이 정해지지 않아|찾지 못', x) for x in lines):
            # 비 대안을 풀지 못해 안 바뀐 것 — 「바꿀 곳이 없음(이미 실내 위주)」과 다른 말로(261212 독립 검증 v2 아산 · 인제 · 트빌리시:
            # 바깥 장면뿐인 날을 모델이 「이미 실내 위주」라고 지어낼 길)
            return dict(off, why=('대안 장소를 찾지 못함 — 바깥 일정은 아직 그대로 · 실내 장소 이름을 넣은 brief 로 compose_plan 을 다시 부르세요 — '
                                  + ' · '.join(lines))[:300])
        return dict(off, why=('일정은 그대로 — ' + ' · '.join(lines))[:300])
    try:
        plan, crep = _compose(nb, PACKS, today=cb.get('today'))
    except Exception as e:
        return dict(off, why='고친 일정을 조립하지 못함(%s)' % type(e).__name__)
    kinds = []
    for s in sigs:
        if s.get('kind') == 'delay' and not _react.DELAY_ON:
            continue             # 넣지 않은 늦어짐은 판 이력 · 라벨에도 적지 않는다(답 「늦어진 일정은 이 판에 넣지 않았어요」와 맞게)
        k = REACT_KIND.get(s.get('kind'))
        if k and k not in kinds:
            kinds.append(k)
    plan['revision'] = _revision(base_plan, eid, _rv_items(changes), ' · '.join(kinds) or '반영')
    t2 = time.perf_counter()
    out = _publish(plan, eid, label or ('반영 · ' + ' · '.join(kinds))[:60], subset_fonts, source='react')
    # 운영 추적: 단계별 걸린 시간(숫자만 — 손님 글 없음). 어느 단계가 느린지 실서버에서 보려고
    print('[time] react_plan read+rules=%dms compose=%dms publish=%dms fonts=%s' % (
        (t1 - t0) * 1000, (t2 - t1) * 1000, (time.perf_counter() - t2) * 1000,
        ('%dms' % out['fonts']['ms']) if isinstance(out.get('fonts'), dict) and isinstance(out['fonts'].get('ms'), (int, float)) else '-'), flush=True)
    n = plan['revision']['n']
    lines = [_line(c) for c in changes]
    res = {'applied': True, 'edition': out['edition'], 'parent': eid, 'url': out['url'], 'n': n,
           'checks_pass': out['checks_pass'], 'checks_failed': [str(r.get('item'))[:40] for r in out['checks_failed']][:8],
           'changes': lines, 'understood': understood,
           'reply': _reply((plan.get('meta') or {}).get('title'), out['url'] or out['edition'], n, changes),
           'visible_chars': out['visible_chars'], 'figures': out['figures']}
    if notes:
        res['notes'] = [_fit(x, 100) for x in notes[:2]]
    if any(s.get('kind') == 'delay' for s in sigs) and not _react.DELAY_ON:
        # 함께 온 늦어짐은 이 판에 넣지 않았다 — 답이 그것까지 고친 것처럼 읽히지 않게 한 줄(고객 말)
        res['delay_skipped'] = True
        res['alternative'] = _alt('compose_plan', out['edition'], ops='늦어진 날은 brief 의 그 날 칸을 다시 짜서')
        res['reply'] = _reply((plan.get('meta') or {}).get('title'), out['url'] or out['edition'], n, changes, DELAY_REPLY)
    res['ms'] = round((time.perf_counter() - t0) * 1000)
    return _chat_safe(res)   # 본문 글(body)은 첫 판에만 — 반응 결과는 빠르게 · 짧게(1,700자 안)


def _publish(doc, parent, label, subset_fonts, source=None):
    """렌더 → 서체 하위 집합 → 글자 점검 → check → 저장 → 반환(render_plan · compose_plan 공용)."""
    ban = _banned.scrub(doc) if isinstance(doc, dict) else []   # 금칙어 관문: 손님 화면 글의 만드는 과정 흔적 · 내부 값 줄은 지우고 판은 낸다(261211)
    html, rep, err = _try_render(doc)
    if err:
        raise ValueError('찍지 못함: ' + err)
    html, font_rep = _subset_fonts(html) if subset_fonts else (html, {'applied': False, 'why': 'subset_fonts=false'})
    # 빠진 글자 경고는 최종 판(실제로 실린 서체 면 · 글 줄의 스택) 기준으로 다시 낸다 — 팩 fonts.css 기준 거짓 경보 제거
    try:
        gw, gmap = final_glyph_check(html)
        rep['warnings'] = [w for w in rep.get('warnings', []) if GLYPH_WARN not in w] + gw
        for mp in rep.get('maps', []):
            if mp.get('id') in gmap:
                mp['glyphs_missing'] = gmap[mp['id']]
    except Exception:
        pass   # 점검 실패는 판을 막지 않는다(찍을 때 낸 경고를 그대로 둠)
    rep['warnings'] = ban + list(rep.get('warnings') or [])
    res = check(doc, _svgs(doc), html=html, pack_dir=_pack_dir_of(doc))
    _sweep()
    eid = uuid.uuid4().hex[:12]
    open(os.path.join(OUT, eid + '.html'), 'w', encoding='utf-8').write(html)
    rec = {'id': eid, 'parent': parent, 'label': str(label or '')[:200],
           'created': dt.datetime.now(dt.timezone.utc).isoformat(), 'plan': doc}
    if source:
        rec['source'] = source
    json.dump(rec, open(os.path.join(OUT, eid + '.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    return {'edition': eid, 'parent': parent, 'url': _ed_url(eid),
            'bytes': len(html.encode('utf-8')), 'fonts': font_rep, 'missing_art': rep['missing_art'], 'checks_pass': all(r['ok'] for r in res),
            'checks_failed': [r for r in res if not r['ok']], 'checks_total': len(res),
            'warnings': rep.get('warnings', []), 'maps': rep.get('maps', []),
            'visible_chars': rep.get('visible_chars'), 'appendix_chars': rep.get('appendix_chars'), 'figures': rep.get('figures'),
            'summary': summary(doc), **_art_notice(doc)}


# 공용 그림(기본판)으로 찍은 판에만 답에 붙이는 「그림 안내」 한 줄 — 지시문 v14 의 문장 그대로.
# 서버가 칸으로 알려 줘야 모델이 완성 자료 판에 넣고 「해당하지 않습니다」를 덧붙이지 않는다(261211 영상 시험 타이베이).
ART_NOTICE = ('그림 안내: 표지 · 옷차림 · 음식 그림은 이 도시만을 위해 그린 것이 아니라 여러 여행에 함께 쓰는 그림입니다. '
              '일정 · 지도 · 해 시각은 이 여행에 맞춰 계산했고, 기후 · 제철 · 영업시간은 평년 기준이라 ⏳ 로 표시했습니다.')


def _art_notice(doc):
    """→ {'art_notice': 문장} (공용 그림 판) | {} (완성 자료 판 — 칸 자체를 뺌)."""
    pk = doc.get('pack') if isinstance(doc, dict) else None
    return {'art_notice': ART_NOTICE} if isinstance(pk, str) and pk and _is_generic(pk) else {}


# 빌더 채팅 화면은 마크다운이라 한 답에 「~」가 두 번 나오면 그 사이가 취소선이 된다(261211 영상 시험 「220만~290만 원 … 55만~72만 원」).
# 모델이 그대로 옮기는 글 칸(본문 · 요약 · 경고 · 답 · 바뀐 것 · 점검)에서는 물결표를 범위 표시 「–」로 바꾼다. 판(HTML) 글은 그대로.
CHAT_KEYS = ('body', 'summary', 'warnings', 'guest_warnings', 'reply', 'changes', 'notes', 'checks_failed', 'art_notice')
_TILDE = re.compile(r'\s*~\s*')


def _no_tilde(v):
    if isinstance(v, str):
        return _TILDE.sub('–', v)
    if isinstance(v, list):
        return [_no_tilde(x) for x in v]
    if isinstance(v, dict):
        return {k: _no_tilde(x) for k, x in v.items()}
    return v


def _no_tilde_text(v):
    """_no_tilde 와 같되 링크 글(://)은 그대로."""
    if isinstance(v, str):
        return v if '://' in v else _no_tilde(v)
    if isinstance(v, list):
        return [_no_tilde_text(x) for x in v]
    if isinstance(v, dict):
        return {k: _no_tilde_text(x) for k, x in v.items()}
    return v


def _chat_safe(out):
    """도구 결과의 채팅용 글 칸에서 「~」 → 「–」(칸 순서 · 다른 칸은 그대로)."""
    if not isinstance(out, dict):
        return out
    return {k: (_no_tilde(v) if k in CHAT_KEYS else v) for k, v in out.items()}


# 손님에게 보여도 되는 경고 — 영문 내부 키(look_w09 · mg-d1 · ambig) · 모델에게 하는 지시(「~하세요 · 넣으면」) · 반복 · 코디 · 지도 · 그림
# 점검 글은 거르고 휴무 · 시간 모자람 · 확인 필요 같은 한국어 한 줄만(261211 독립 검증 4차: 「⚠ 남은 경고」로 내부 말이 새어 나갈 수 있음)
_NOT_GUEST = re.compile(r'[A-Za-z_]{2,}|\[|\{|세요|주세요|하세요|넣으|넣어|넣을|고쳐|고치|부르|되돌|반복|코디|지도|그림|브리프|칸|키|좌표|'
                        r'머묾 \d+분 뒤|빔 —|경고|가정한|서버|팩|서체|글자 \d+자|표지|\)로 잡음|'
                        r'노을 시각|결\(|앞 끼니와|노을 장면')   # 기획서가 스스로 틀렸다고 읽히는 점검 문장(261212 독립 검증 v1)   # 서체 · 1분 조정 줄은 손님과 무관(261212)


# 손님 경고 끝에 붙은 「고치는 법」 꼬리(「— 다른 결로 바꾸면 덜 물립니다」 · 「· 장면을 … 옮기거나 … 빼기」)는 떼고 사실만 남김
# (261212 독립 검증: guest_warnings 에 고치는 사람에게 하는 말이 그대로)
_FIX_TAIL = re.compile(r'\s*[—·]\s*[^—·]*(?:바꾸면|옮기거나|빼기|넣으면|고치면|줄이면|당기거나|늦추거나)[^—·]*$')


_SHORT_RX = re.compile(r'시간이 모자람\((?:[^()]|\([^()]*\))*?(\d{1,2}:\d{2}) 도착 · 일정은 (\d{1,2}:\d{2})\)')


def guest_warnings(ws):
    out = []
    for w in ws or []:
        w = _FIX_TAIL.sub('', str(w).strip()).strip()
        # 손님 말로 — 「머묾 210분 그대로면 · 끼니 30분은 줄이지 않음」 같은 내부 셈은 빼고 도착 · 일정 시각만(261212 독립 검증 v2)
        w = _SHORT_RX.sub(lambda m: '시간이 빠듯함(≈%s 도착 · 일정은 %s)' % (m.group(1), m.group(2)), w)
        if w and len(w) <= 120 and not _NOT_GUEST.search(w) and w not in out:
            out.append(w)
    return out[:8]


def _reuse(stored, edited):
    """찍힌 브리프(+ops)를 compose 가 다시 읽는 꼴로. 손님이 숙소를 직접 고쳤으면 「가정한 숙소」 표시는 뗀다."""
    try:
        if isinstance(edited, dict) and isinstance(edited.get('trip'), dict) and isinstance(stored.get('trip'), dict) \
                and edited['trip'].get('stay') != stored['trip'].get('stay'):
            edited = dict(edited, trip={k: v for k, v in edited['trip'].items() if k != 'stay_assumed'})
        if isinstance(edited, dict) and isinstance(edited.get('trip'), dict) and isinstance(stored.get('trip'), dict) \
                and 'total_days' in edited['trip'] and edited['trip'].get('days') != stored['trip'].get('days'):
            # ops 가 /trip/days 를 고침(「하루 더 · 하루 줄여」) — 저장된 total_days 가 그 값을 덮지 않게(261211 독립 검증 4차)
            edited = dict(edited, trip=dict(edited['trip'], total_days=edited['trip']['days']))
        return _react.reusable(edited)
    except Exception:
        return edited


COMPOSE_DESC = (
    '새 여행 기획서의 첫 판은 이 도구를 한 번만 부른다. 브리프(판단만 · 5일 약 4~6천 자)를 주면 서버가 지도 · 해 시각 · 타임라인 · '
    '코디/끼니 카드 · 제철 · 출발 전 노트 · 차선책 · 크레딧을 채워 찍고 판 번호와 링크, 채팅 답 본문용 기획서 글(body · 날짜별 동선 · 끼니 · 코디)을 돌려준다. '
    '장소 · 음식 · 코디는 get_pack(pack_id, view="brief") 의 키로만 쓴다(이름을 주면 키로 바꾸고 경고). '
    '칸: pack · trip{start(YYYY-MM-DD · 팩 달 안), who, rel?, visits?(「둘 다 처음」), days?(전체 날 수), party?, stay?, '
    'flights?{out,back}, budget?[하한,상한], steps?, tags?, headline?, title?, wish?, star?} · '
    'rules[[조건,기준,방법]] · risks[[위험,판단 시각,대안]]×3 · decide?[[시각·날,신호,결정]](현장 결정표 · 없으면 risks 로) · ask? · assume? · '
    'days[{title, mood, big?, screen[장면,판단,예약,옷,비], move?, stops[[시각,장소키,메모,머묾분?,걷는분?]], '
    'meals[{t,p,dish?,must[],no?,why?,alt?}], look{card,p,t,title,mom?,each?[둘 이상이면 일행 전원 한 세트(같은 톤) 차림 1–3줄 · 한 사람씩 나누지 않음]}, alt[[신호,대안]], cost[하한,상한]}]. '
    '그림 하한: 날마다 look 1 + 끼니마다 dish(5일이면 10장 이상) — look 을 빼면 서버가 그날 해 지는 곳의 빛에 맞춰 고르고 경고. '
    '모르는 값은 비워 두면 「⏳ 확인 필요」로 찍힌다(지어내지 않음). 7일보다 길면 앞 7일만 찍고 나머지 날은 제목만. '
    '브리프가 틀리면 경로가 든 짧은 오류 — 그 칸만 고쳐 다시 부른다. '
    '완성 자료가 없는 도시·달(기본판): pack 을 비우거나 "world" 로 두고 city{name,lat,lng,tz,…} · places[{name,lat,lng,kind,…}] 칸을 더 준다 — '
    'stops · meals 의 장소는 places 의 key, meals[].dish 는 실제 요리 이름, look 은 {p,t} 만(그림은 서버가 기온 · 빛 · 요리 종류로 고름 · 칸 설명은 get_pack("world", view="brief")). '
    '기본판은 해 시각 · 방위 · 이동 분 · 지도를 서버가 좌표로 계산하고, 기후 · 제철 · 영업 시각은 「평년 기준 · ⏳ 확인」으로 찍는다. '
    '고쳐 찍기: get_edition(판) 이 brief 를 돌려주면 compose_plan(base=판 번호, ops=[brief 의 바뀐 칸만]) — 지면 JSON 을 고치지 않는다. '
    '돌려줌: render_plan 과 같은 모양 + composed(브리프 글자 수 · 날 수 · 걸음 · 그림 계획 · 지면 경로) + next. '
    '브리프 없이 찍은 예전 판만 render_plan(base=이 판 번호, ops=[바뀐 칸만]) 으로 고친다.')


@mcp.tool(description=_desc('compose_plan', COMPOSE_DESC))
@tool_errors
def compose_plan(brief: Any = None, label: str | None = None, subset_fonts: bool = True, base: str | None = None,
                 ops: list | None = None, request: str | None = None) -> dict:
    t0 = time.perf_counter()
    ctx = {}
    try:
        ctx['request'] = request
        out = _compose_core(brief, label, subset_fonts, base, ops, ctx)
    except Exception as e:   # 실패도 남긴다 — 요청 원문 · 받은 brief(거름) · 어느 칸이 틀렸나(경로만 · 손님 글 없음)
        _ds.record('compose', first=not base, revision=bool(base), request=_ds.clip_ask(request), brief=brief,
                   edition=None, parent=ctx.get('parent'), ops_paths=_ops_paths(ops), error=type(e).__name__,
                   fail_paths=_fail_paths(e), detail=_safe_mask(e, [brief, ops, request])[:1500], ask_id=_ask_id(request),
                   ms=round((time.perf_counter() - t0) * 1000))
        raise
    plan, parent = ctx['plan'], ctx.get('parent')
    _ds.record('compose', first=not parent, revision=bool(parent), request=_ds.clip_ask(request),
               brief=(plan.get('compose') or {}).get('brief'), edition=out['edition'], parent=parent,
               ops_paths=_ops_paths(ops), checks_failed=_failed_names(out), warnings=[str(w)[:200] for w in out['warnings']][:30],
               volume={'visible_chars': out.get('visible_chars'), 'appendix_chars': out.get('appendix_chars'), 'figures': out.get('figures')},
               ask_id=_ask_id(request), ms=round((time.perf_counter() - t0) * 1000))
    if not BMA:
        out['next'] = '고칠 때: get_edition(판) 으로 brief 를 보고 compose_plan(base=이 판 번호, ops=[brief 의 바뀐 칸만 · 경로는 /days/1/meals/2 처럼])'
    return _chat_safe(_with_body(out, plan))


def _with_body(out, plan):
    """채팅 답 본문용 기획서 글(body)을 결과 맨 앞에 — 도구 결과가 글자 수 상한에서 잘려도 본문은 남게(12/9 운영사: 심사는 응답 본문으로)."""
    try:
        text = _chatbody.body(plan)
    except Exception as e:   # 본문 글이 안 나와도 판은 막지 않는다
        print('[warn] chatbody %s' % type(e).__name__, flush=True)
        return out
    head = {'body': text}
    if 'art_notice' in out:   # 그림 안내도 앞쪽에 — 결과가 잘려도 남게
        head['art_notice'] = out['art_notice']
    return dict(head, **{k: v for k, v in out.items() if k not in head})


_BOUNCED, _BOUNCE_LOCK = {}, threading.Lock()


def _raw_trip(brief):
    """모델이 보낸 brief 의 trip 칸 그대로(정규화 전 — 칸을 실제로 줬는지 볼 때)."""
    try:
        b = json.loads(brief) if isinstance(brief, str) else brief
        t = b.get('trip') if isinstance(b, dict) else None
        t = json.loads(t) if isinstance(t, str) else t
        return t if isinstance(t, dict) else {}
    except Exception:
        return {}


def _raw_days(brief):
    """모델이 보낸 brief 의 days 개수(정규화 전) — 목록이 아니면 None."""
    try:
        b = json.loads(brief) if isinstance(brief, str) else brief
        d = b.get('days') if isinstance(b, dict) else None
        d = json.loads(d) if isinstance(d, str) else d
        return len(d) if isinstance(d, list) else None
    except Exception:
        return None


def _int_or_none(v):
    try:
        return int(str(v).strip().rstrip('일')) if v not in (None, '') else None
    except (TypeError, ValueError):
        return None


def _failed_before(key):
    """이 의뢰(key)가 앞서 브리프 오류로 실패했나. 처음이면 표시만 하고 False(다음 실패 때 True)."""
    if not key:
        return False
    now = time.time()
    with _BOUNCE_LOCK:
        k = (key, 'brief_fail')
        seen = k in _BOUNCED and now - _BOUNCED[k] < BOUNCE_TTL
        _BOUNCED[k] = now
        return seen


BOUNCE_TTL = 1800   # 30분 — 한 손님의 연속 시도만 묶는다(261210 독립 검증: 6시간이면 같은 원문을 쓴 다른 손님에게 새어 나감)


def _bounce_once(key, why):
    """같은 의뢰(key)에 같은 까닭(why)으로는 한 번만 돌려보낸다(30분 · 최대 5,000건)."""
    if not key or os.environ.get('BOUNCE_OFF') == '1':
        return False
    now = time.time()
    with _BOUNCE_LOCK:
        if len(_BOUNCED) > 5000:
            for k in sorted(_BOUNCED, key=_BOUNCED.get)[:1000]:
                _BOUNCED.pop(k, None)
        k = (key, why)
        if k in _BOUNCED and now - _BOUNCED[k] < BOUNCE_TTL:
            return False
        _BOUNCED[k] = now
        return True


def _ask_id(request):
    """같은 의뢰 원문의 연속 시도를 묶는 짧은 번호(원문의 해시 앞 10자리 · 원문은 request 칸에 거른 채로 따로)."""
    if not isinstance(request, str) or not request.strip():
        return None
    import hashlib
    return hashlib.sha1(' '.join(request.split()).encode('utf-8')).hexdigest()[:10]


from casablanca_render.compose.text import eun as _eun   # 받침 보고 은 · 는(「그랜드 바자르 은」 · 261211 독립 검증 3차)



def _flow_key(request, brief):

    """되돌림 · lenient 기억 키 — 의뢰 원문 + 동행 · 도시(같은 원문의 다른 손님과 섞이지 않게 · 같은 손님의 고친 브리프는 같은 키)."""
    a = _ask_id(request)
    if not a:
        return None
    b = brief
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except Exception:
            b = {}
    b = b if isinstance(b, dict) else {}
    trip = b.get('trip') if isinstance(b.get('trip'), dict) else {}
    city = b.get('city') if isinstance(b.get('city'), dict) else {}
    import hashlib
    tail = '|'.join(str(x) for x in (trip.get('who'), city.get('name'), b.get('pack')))
    return a + ':' + hashlib.sha1(tail.encode('utf-8')).hexdigest()[:6]


def _fail_paths(e):
    """브리프 오류 문구에서 틀린 칸의 경로만(「- days[1].meals: …」의 앞부분) — 설명 글 · 손님 값은 남기지 않는다."""
    if not isinstance(e, ValueError):
        return []
    out = []
    for ln in str(e).split('\n'):
        m = re.match(r'(?:-\s*)?((?:trip|days|places|city|pack|brief|ops|look|signal|base|label)[\w.\[\]/]{0,79})\s*:', ln.strip())
        if m:
            out.append(m.group(1))
    return out[:20]


_STEP_ASKED = _repeat.step_cap_said   # 숫자로 준 걸음 · 걷는 거리 · 시간 한도(261211 2차 독립 검증: 「박물관만 보면」 · 「2만 보도 괜찮」은 한도 아님)


def _unasked_steps(brief, request):
    """걸음 상한은 손님 컨셉에서만(261210 대표 「상한이 오히려 제약 · 알차게는 3~4만 보」): 의뢰 원문이 있고
    걸음을 말하지 않았고 무릎 · 느긋 컨셉도 아니면 모델이 임의로 넣은 trip.steps 를 지운다. → (brief, 지운 값|None)"""
    if not isinstance(request, str) or not request.strip():
        return brief, None
    b = brief
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except Exception:
            return brief, None
    trip = b.get('trip') if isinstance(b, dict) else None
    if not isinstance(trip, dict) or trip.get('steps') in (None, '', 0):
        return brief, None
    tags = trip.get('tags') or []
    if _STEP_ASKED(request) or _repeat.pace_text(request) == 'slow' or (isinstance(tags, list) and 'knee' in tags):
        return brief, None
    b = dict(b)
    b['trip'] = dict(trip)
    v = b['trip'].pop('steps')
    return b, v


def _compose_core(brief, label, subset_fonts, base, ops, ctx):
    parent, today = None, None
    if base:  # 고쳐 찍기: 이 판의 브리프(get_edition 이 보여 줌)에 ops 를 얹어 다시 조립
        parent = _edition_id(base)
        ctx['parent'] = parent
        cb = _load_base(base).get('compose')
        if not isinstance(cb, dict) or not isinstance(cb.get('brief'), dict):
            raise ValueError('이 판은 브리프로 만든 판이 아님 · render_plan(base=판, ops) 로 고치세요')
        if brief in (None, '', {}):
            brief = cb['brief']
            if ops:
                brief = patchmod.apply(brief, ops)
            brief = _reuse(cb['brief'], brief)
        else:
            if isinstance(brief, str):   # 261210 독립 검증: 문자열 brief + ops 가 「바탕 plan 이 객체가 아님」으로 거부되던 것
                try:
                    brief = json.loads(brief)
                except ValueError:
                    raise ValueError('brief: JSON 으로 읽을 수 없음 — 객체로 주거나 base + ops 만 주세요') from None
            if ops:
                brief = patchmod.apply(brief, ops)
            brief = _reuse(cb['brief'], brief)   # 261211 2차 독립 검증: base + brief 도 저장 꼴을 다시 읽는 꼴로(넘친 날 · 가정 숙소)
        today = cb.get('today')
    elif brief in (None, '', {}):
        raise ValueError('brief 가 필요함(고쳐 찍기면 base=판 번호 + ops)')
    dropped_steps = None
    if not parent:
        brief, dropped_steps = _unasked_steps(brief, ctx.get("request"))
        ctx["dropped_steps"] = dropped_steps   # 데이터: 모델이 임의로 넣은 걸음 상한(지운 값)
    try:
        try:
            plan, crep = _compose(brief, PACKS, today=today)
        except (TypeError, KeyError, AttributeError, IndexError) as ex:   # 칸 모양이 예상 밖 — 처리 중 오류 대신 고칠 수 있는 오류로(결과 없음 금지)
            logging.getLogger('casablanca').warning('compose 모양 오류 %s: %s', type(ex).__name__, ex)
            raise ValueError('brief: 읽을 수 없는 칸 모양이 있음(%s) — 문자열 · 숫자 칸에 객체 · 목록을 넣지 않았는지 확인' % type(ex).__name__) from None
    except ValueError as e0:
        akey0 = _flow_key(ctx.get('request'), brief)
        if parent or not _failed_before(akey0):
            raise
        try:
            plan, crep = _compose(brief, PACKS, today=today, lenient=True)   # 같은 의뢰 두 번째 실패: 되는 칸만으로 찍는다
        except Exception:   # 빼고도 못 찍는 칸(시작일 · 날 모양)이면 처음 오류(고칠 칸 경로)를 그대로 — 처리 중 오류로 바뀌지 않게
            raise e0 from None
        crep.setdefault('warnings', []).insert(0, '앞서 같은 의뢰가 실패해 틀린 칸을 빼고 찍었습니다 — 빠진 칸은 고쳐 찍기로 채우세요')
    if not parent:   # 첫 판 되돌려 보내기(의뢰마다 한 번만 — 같은 의뢰로 다시 오면 그대로 찍고 경고만 · 결과 없이 끝나는 일 없게)
        cb2 = plan.get('compose') or {}
        b2 = cb2.get('brief') or {}
        st, td = str((b2.get('trip') or {}).get('start') or ''), str(cb2.get('today') or '')
        akey = _flow_key(ctx.get('request'), brief)   # 원문이 없으면 되돌리지 않음(고칠 때마다 키가 바뀌어 거듭 되돌릴 수 있음) — 경고로만
        # 되돌릴 까닭은 모두 모아 한 번에 — 까닭마다 따로 되돌리면 지난 날짜 → 날 수 → 반복으로 세 번까지 돌아와
        # 「한 번만 되돌림」 약속이 깨지고 모델이 기획서를 포기할 수 있음(261211 독립 검증 3차)
        bounce = []
        if (os.environ.get('PAST_START_OK') != '1' and re.match(r'^\d{4}-\d{2}-\d{2}$', st) and re.match(r'^\d{4}-\d{2}-\d{2}$', td)
                and st < td):   # 261209 팀 테스트: 12/9에 12/2 · 10/16 출발
            bounce.append('trip.start: %s 은 오늘(%s)보다 앞 — 손님이 날짜를 안 줬거나 달만 줬으면 오늘 이후 가장 알맞은 날'
                          '(날씨 · 요일 · 손님 조건)로 잡고 고른 까닭을 assume 에 한 줄(이미 지난 달이면 다음 해). '
                          '손님이 그 날짜를 직접 줬으면 그대로 다시 부르면 됨(그땐 찍음)' % (st, td))
        if re.match(r'^\d{4}-\d{2}-\d{2}$', st) and re.match(r'^\d{4}-\d{2}-\d{2}$', td) and st < td:
            crep.setdefault('warnings', []).append('trip.start: %s 은 오늘(%s)보다 앞 — 손님이 준 날짜가 아니면 앞으로 날짜로' % (st, td))
        nd, tdays = _raw_days(brief), _int_or_none(_raw_trip(brief).get('days'))
        if nd and tdays and nd < tdays <= 7:   # 261211 독립 검증: 6일 여행에 days 5개 → 「이 판은 앞 5일」
            rest = ('%d일째' % tdays) if nd + 1 == tdays else ('%d–%d일째' % (nd + 1, tdays))
            bounce.append('days: 여행은 %d일(trip.days)인데 days 는 %d개 — 7일까지는 한 판에 모두 그림. 나머지 날(%s)도 days 에 넣어 다시 부르세요'
                          % (tdays, nd, rest))
        rep_issues = _repeat.issues(b2, crep.get('place_kinds')) + list(crep.get('long_rides') or [])
        for w in crep.get('warnings') or []:   # 261210 (엄마 · 무릎 · 6천 보 안쪽)인데 8천 보 · 4천 보 상한에 1만 보 — 손님이 준 상한은 지킨다
            m = re.match(r'^(\d+)일 걸음 ≈([\d,]+)보 — 상한 ([\d,]+)보를 넘음', str(w))
            if m:
                rep_issues.append('%s일: 걸음 ≈%s보가 손님 상한 %s보를 넘음 — 걷는 구간을 택시 · 차로 바꾸거나 장소를 줄일 것' % m.groups())
            m = re.match(r'^(\d+)일 (.+?): (\d{1,2}/\d{1,2}\([월화수목금토일]\))은 휴무일$', str(w))
            if m:   # 261211 독립 검증: 쉬는 날에 넣은 일정을 판에 「⚠ 날을 바꾸세요」로 그대로 찍던 것 — 첫 판은 한 번 되돌림
                d_, nm_, when_ = m.groups()
                rep_issues.append('%s일: %s%s %s 쉬는 날 — 그 곳을 여는 날로 옮기거나 다른 곳으로(손님이 그날을 꼭 원하면 그대로 다시 부름)'
                                  % (d_, nm_, _eun(nm_), when_))
            if str(w).startswith('노을 시각: '):
                rep_issues.append(str(w)[len('노을 시각: '):])   # 노을 장면이 일몰보다 한참 이름(261211 독립 검증 4차)
            m = re.match(r'^(\d+)일 (.+?)→(.+?) 시간이 모자람\((.*)\)$', str(w))
            if m:   # 판에 「⚠ 이동 시간으로는 ≈HH:MM 도착」으로 찍힐 만큼 모자란 구간 — 첫 판에 한 번 되돌림(261212 독립 검증 v1 거제 귀가 · 호이안 미선)
                mm = re.search(r'≈(\d+)분.*?(\d{1,2}):(\d{2}) 도착 · 일정은 (\d{1,2}):(\d{2})', m.group(4))
                if mm:
                    mins = int(mm.group(1))
                    late = (int(mm.group(2)) * 60 + int(mm.group(3))) - (int(mm.group(4)) * 60 + int(mm.group(5)))
                    if late > max(10, 0.15 * mins):
                        rep_issues.append('%s일: %s → %s 시간이 모자람(%s) — 앞 곳 머묾을 줄이거나 뒤 시각을 늦출 것'
                                          % (m.group(1), m.group(2), m.group(3), m.group(4)))
            if str(w).startswith('배 칸 없음: '):
                rep_issues.append(str(w)[len('배 칸 없음: '):])
            if str(w).startswith('코디 사람별: '):
                rep_issues.append(str(w)[len('코디 사람별: '):])
            if str(w).startswith('코디: ') and 'look.each(일행 전원 한 세트)가 없어' in str(w):
                rep_issues.append(str(w)[len('코디: '):])   # 일행 한 세트를 어떤 날만 빠뜨림(261211 독립 검증 3차 이스탄불 6일 · 타이베이)
        tr2 = b2.get('trip') or {}
        raw_trip = _raw_trip(brief)
        dl = [d for d in (b2.get('days') or []) if isinstance(d, dict)]
        told = None
        try:   # 261211 독립 검증: 지시문의 trip 칸에 party 가 없어 이 되돌림이 늘 꺼져 있던 것 — 동행 글에서 확실히 읽히는 인원도 씀
            told = (_brief_mod.party_in_words(str(raw_trip.get('who') or ''))
                    or _brief_mod.party_ko(str(raw_trip.get('who') or '')))
        except Exception:
            told = None
        if ((raw_trip.get('party') not in (None, '') or told) and int(tr2.get('party') or 1) >= 2 and not tr2.get('couple')   # 인원을 손님 · 모델이 적은 때만(기본값 2 로 지어내지 않음)
                and not re.search(r'혼자|나\s?홀로|솔로|solo|(?<!\d)1인', str(raw_trip.get('who') or ''), re.I)
                and any(d.get('look') for d in dl) and not any((d.get('look') or {}).get('each') or d.get('look_text') for d in dl)):   # 그림 없는 날의 글 코디(each)도 셈
            rep_issues.append('코디: 일행 %s명인데 그림은 한 사람 예시뿐 — 코디가 있는 날마다 look.each 에 일행 전원 한 세트 1–3줄'
                              '(예: "모두 카멜 · 크림 톤 울 코트" · 같은 톤 · 한 사람씩 나누지 않음 · 그 지역 사람들이 그 기온에 입는 수준)'
                              % tr2.get('party'))
        rep_issues.sort(key=lambda x: 0 if x.startswith('코디') else 1)   # 코디처럼 고치기 쉬운 까닭이 앞
        if rep_issues:   # 261209 팀 테스트: 하루에 호텔 3~4번 · 숙소 밖 1곳뿐인 날
            bounce.append('일정 반복 · 빈약 %d곳 — 고쳐서 compose_plan 을 다시 부르세요(한 번만 돌려보냄):\n%s'
                          % (len(rep_issues), '\n'.join('- days: ' + x for x in rep_issues)))
        # 고치기 쉬운 까닭(코디 · 날 수)을 앞으로 — 문구가 길어도 앞쪽은 늘 읽히게(261211 독립 검증 4차: 500자에서 코디 지시가 잘림)
        bounce.sort(key=lambda x: 0 if x.startswith('days: 여행은') else 1 if x.startswith('일정 반복') else 2)
        if bounce and _bounce_once(akey, 'first'):
            if len(bounce) == 1:
                raise ValueError(bounce[0])
            raise ValueError('고칠 것 %d가지 — 모두 고쳐서 compose_plan 을 한 번 더 부르세요(한 번만 돌려보냄 · 다음 판은 통과):\n%s'
                             % (len(bounce), '\n'.join('- %s' % x for x in bounce)))


        for x in rep_issues:
            crep.setdefault('warnings', []).append('반복: ' + x)
    if parent:  # 고친 판: 부모 브리프와의 차이를 「이번 판에서 바뀐 것」 띠로
        try:
            base_plan = _load_base(parent)
            plan['revision'] = _revision(base_plan, parent, _rv_items(brief_diff(base_plan['compose']['brief'], plan['compose']['brief'])), '고쳐 찍기')
        except Exception:
            plan.pop('revision', None)   # 띠를 못 만들어도 판은 찍는다
    out = _publish(plan, parent, label or (('고친 판 · ' if parent else '첫 판 · ') + str(crep['who'])[:60]), subset_fonts, source='compose')
    out['warnings'] = crep['warnings'] + out['warnings']
    out['guest_warnings'] = guest_warnings(out['warnings'])
    out['composed'] = {'brief_chars': crep['brief_chars'], 'days': crep['days'], 'days_dropped': crep['dropped'],
                       'steps': crep['steps'], 'figures_plan': crep['figures_plan'], 'residue_ok': crep['residue_ok'],
                       'sections': [{'path': '/sections/%d' % i, 'id': sec.get('id')} for i, sec in enumerate(plan['sections'])]}
    ctx['plan'] = plan
    return out


# ---------------------------------------------------------------- 능력 도구(casablanca_render/caps)
# 빌더가 한 번 호출로 쓰게 묶었다. 값을 지어내지 않는다: 못 구한 칸은 None + status/label(「미확인」·「확인 필요」).
SHOTS = ('first_390', 'first_1280', 'sheet')
DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _subset_fonts(html):
    """찍은 HTML 의 서체를 쓰인 글자만 남게 다시 자른다. 실패하면 원래 HTML + 이유(판은 막지 않는다)."""
    t0 = time.perf_counter()
    try:
        r = capfonts.subset_html_report(html)
    except Exception as e:
        return html, {'applied': False, 'error': '%s: %s' % (type(e).__name__, str(e)[:200]),
                      'ms': round((time.perf_counter() - t0) * 1000)}
    out = r['html'] if isinstance(r.get('html'), str) and r['html'] else html
    removed = ['%s %s' % (f.get('family'), f.get('weight')) for f in (r.get('faces') or [])
               if isinstance(f, dict) and f.get('removed')]
    if removed:  # 면을 빼면 그 글이 시스템 서체로 바뀐다 — 크기 몇 % 때문에 판 모양을 바꾸지 않는다
        return html, {'applied': False, 'error': '하위 집합이 서체 면을 뺌(%s) — 자르지 않은 판을 냄' % ', '.join(removed)[:200],
                      'needs_check': [str(x)[:160] for x in (r.get('needs_check') or [])][:6],
                      'ms': round((time.perf_counter() - t0) * 1000)}
    before, after = len(html.encode('utf-8')), len(out.encode('utf-8'))
    if after >= before:  # 줄지 않으면 원본(이미 하위 집합인 팩 서체)
        out, after = html, before
    cov = r.get('coverage') or {}
    return out, {'applied': out is not html, 'bytes_before': before, 'bytes_after': after,
                 'saved_bytes': before - after, 'saved_pct': round((before - after) * 100.0 / before, 2) if before else 0,
                 'chars_used': cov.get('chars_used'), 'uncovered': cov.get('uncovered'),
                 'needs_check': [str(x)[:160] for x in (r.get('needs_check') or [])][:6],
                 'ms': round((time.perf_counter() - t0) * 1000)}


def _num(v, name, lo, hi):
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise ValueError('%s 는 숫자: %r' % (name, str(v)[:40])) from None
    if not (lo <= f <= hi):
        raise ValueError('%s 범위 밖(%s~%s): %s' % (name, lo, hi, f))
    return f


def _day(v, name='date'):
    s = str(v or '').strip()
    if not DATE.match(s):
        raise ValueError('%s 는 YYYY-MM-DD: %r' % (name, s[:40]))
    try:
        return dt.date.fromisoformat(s)
    except ValueError:
        raise ValueError('%s 가 없는 날짜: %s' % (name, s)) from None


def _tz(v):
    from zoneinfo import ZoneInfo
    s = str(v or '').strip()
    try:
        ZoneInfo(s)
    except Exception:
        raise ValueError('tz 는 IANA 시간대 이름(예: Asia/Taipei): %r' % s[:40]) from None
    return s


def _lng(d):
    return d.get('lng', d.get('lon'))


def _pack_dir(pack_id):
    if pack_id is None:
        return None
    _pack_meta(pack_id)  # 없는 팩이면 ValueError
    return os.path.join(PACKS, pack_id)


def _edition_html(edition):
    eid = _edition_id(edition)
    p = os.path.join(OUT, eid + '.html')
    if not os.path.isfile(p):
        raise ValueError('없는 판: %s' % eid)
    return eid, p


@mcp.tool(description='일출·일몰 한 곳·하루. 언제: 장면의 해 시각·「일몰 −N분 도착」을 쓰기 전. '
          '돌려주는 것: sunrise · sunset · civil_dawn · civil_dusk · golden_start(HH:MM, 현지) · verdict(일치 | 일치(조회 1곳) | 확인 필요 | 미확인) · '
          'backcalc(ok | provisional | forbidden = 일몰 역산 허용 여부) · source · as_of · notes. 계산값(NOAA)과 공개 조회(USNO → sunrise-sunset.org)를 대조한다. '
          '못 구하면: 조회가 안 되면 verdict「미확인」 + backcalc「forbidden」(일몰 역산 금지 — 대체 장면). lookups=2 면 조회 두 곳 대조(2차 게이트).')
@tool_errors
def sun_times(lat: float, lng: float, date: str, tz: str, lookups: int = 1) -> dict:
    lat, lng = _num(lat, 'lat', -90, 90), _num(lng, 'lng', -180, 180)
    if lookups not in (1, 2):
        raise ValueError('lookups 는 1 또는 2')
    r = capsun.sun_times(lat, lng, _day(date).isoformat(), _tz(tz), lookups=lookups)
    r.pop('calc', None)  # 계산 내부값(ISO·분) — 표시 값은 위 칸에 이미 있다
    return r


@mcp.tool(description='빛의 시간표 — 장면 여러 개의 「일몰 기준 도착 시각」을 한 번에. 언제: 날마다 일몰·노을 장면을 배치할 때(장면마다 따로 부르지 말고 묶어서). '
          'scenes: [{lat, lng, date(YYYY-MM-DD), tz, place?, lead?}] (최대 60) · lead 는 [60,80](일몰−80~−60분 도착 창 · 기본) 또는 정수 N. '
          '돌려주는 것: rows(같은 순서) — date · place · sunrise · golden_start · sunset · civil_dusk · arrive_from · arrive_by · verdict · backcalc · label(한 줄 한국어) · source · as_of. '
          '못 구하면: 조회가 안 된 행은 arrive_* 가 null 이고 label 에 「일몰 역산 금지(대체 장면)」. allow_provisional=true 면 계산값으로 잠정 도착 시각 + 「2차 게이트 재조회 필수」.')
@tool_errors
def light_schedule(scenes: list[dict], allow_provisional: bool = False) -> dict:
    if not isinstance(scenes, list) or not scenes:
        raise ValueError('scenes 는 비지 않은 목록')
    if len(scenes) > 60:
        raise ValueError('scenes 는 60개까지(받은 수: %d)' % len(scenes))
    items = []
    for i, it in enumerate(scenes):
        if not isinstance(it, dict):
            raise ValueError('scenes[%d] 는 객체' % i)
        try:
            row = {'lat': _num(it.get('lat'), 'lat', -90, 90), 'lon': _num(_lng(it), 'lng', -180, 180),
                   'date': _day(it.get('date')).isoformat(), 'tz': _tz(it.get('tz')),
                   'place': str(it['place'])[:80] if it.get('place') else None}
        except ValueError as e:
            raise ValueError('scenes[%d]: %s' % (i, e)) from None
        if it.get('lead') is not None:
            row['lead'] = tuple(it['lead']) if isinstance(it['lead'], list) else it['lead']
        items.append(row)
    t0 = time.perf_counter()
    rows = capsun.light_table(items, allow_provisional=bool(allow_provisional))
    return {'rows': rows, 'unconfirmed': sum(1 for r in rows if r['backcalc'] != 'ok'),
            'ms': round((time.perf_counter() - t0) * 1000)}


@mcp.tool(description='동선표 — 장면 순서대로 장소 사이 거리·방위·이동 분, 그리고 숙소 기준 방위·거리. 언제: 하루 동선을 짜거나 지도·타임라인의 이동 칸을 채울 때. '
          'places: 장소 키·이름(팩 places.json 기준 · 예: "mingfu") 또는 {name, ll:[lat,lng], mode?}(최대 30). stay: 숙소 키·이름·[lat,lng](없으면 팩의 숙소). '
          'pack: 팩 id(기본 = 팩이 하나면 그것). mode: walk | taxi | mrt 등(구간별로 places[i].mode). '
          '돌려주는 것: places(좌표 · 출처 · status · from_stay{방위·km}) · legs[{a, b, km, bearing, direction, minutes, label, source}]. 이동 분은 언제나 「추정」. '
          '못 구하면: 좌표를 못 찾은 장소는 ll=null · status「확인 필요」, 그 구간은 분·km 를 내지 않는다(지어내지 않음).')
@tool_errors
def route_table(places: list, stay: str | list | dict | None = None, pack: str | None = None, mode: str = 'taxi',
                city: str | None = None) -> dict:
    if not isinstance(places, list) or len(places) < 1:
        raise ValueError('places 는 비지 않은 목록')
    if len(places) > 30:
        raise ValueError('places 는 30개까지(받은 수: %d)' % len(places))
    for i, p in enumerate(places):
        if not isinstance(p, (str, dict, list)) or (isinstance(p, str) and not p.strip()):
            raise ValueError('places[%d] 는 장소 이름·키, {name, ll} 또는 [lat,lng]' % i)
    for i, p in enumerate(places + [stay]):  # 이름은 지도 검색어가 된다 — 길이 제한
        texts = [p] if isinstance(p, str) else [p.get(k) for k in ('key', 'name', 'zh', 'mode')] if isinstance(p, dict) else []
        if any(isinstance(t, str) and len(t) > 120 for t in texts):
            raise ValueError('%s 의 이름·키는 120자까지' % ('stay' if i == len(places) else 'places[%d]' % i))
    if city is not None and len(str(city)) > 60:
        raise ValueError('city 는 60자까지')
    if pack is None and len(_city_packs()) == 1:
        pack = _city_packs()[0]
    pdir = _pack_dir(pack)
    if city is None and pack:
        city = _pack_meta(pack).get('city')
    # 팩에 없는 이름은 Nominatim(초당 1회 · 한 번 최대 8초)으로 찾는다 — 30곳이면 몇 분이 걸릴 수 있어 조회 시간을 묶는다.
    # 시간을 넘긴 뒤의 장소는 네트워크를 부르지 않고 「확인 필요」(좌표 null)로 둔다.
    return capgeo.legs(places, pack=pdir, stay=stay, mode=str(mode)[:20], city=city, online_budget_s=ROUTE_ONLINE_S)


@mcp.tool(description='환산표 — 현지 통화 금액을 원화(또는 quote)로. 언제: 비용 칸·예산표를 쓰기 전(하루 한 번이면 충분). '
          'base: 통화 코드(예: TWD) · quote 기본 KRW · date: YYYY-MM-DD(미래 날짜면 최신 고시) · amounts: 환산할 금액 목록(없으면 통화별 기본 100·500·1000 등) · '
          'verify=true 면 출처 두 곳 차 ≤ 1% 대조. 돌려주는 것: rate(1 base = quote) · as_of(고시 날짜) · source · rows[{amount_label, value, value_label}] · status. '
          '못 구하면: status「확인 필요」 · 각 행 value=null · value_label「환율 확인 필요」(값을 지어내지 않음).')
@tool_errors
def fx_table(base: str, quote: str = 'KRW', date: str | None = None, amounts: list[float] | None = None,
             verify: bool = False) -> dict:
    if date is not None:
        date = _day(date).isoformat()
    if amounts is not None:
        if not isinstance(amounts, list) or len(amounts) > 20:
            raise ValueError('amounts 는 20개까지의 숫자 목록')
        amounts = [_num(a, 'amounts', 0, 1e12) for a in amounts]
        amounts = [int(a) if a == int(a) else a for a in amounts]
    t0 = time.perf_counter()
    r = capfx.get_rate(base, quote, date, verify=bool(verify))
    t = capfx.conversion_table(base, quote, amounts, rate_result=r)
    t['rate_detail'] = {k: r.get(k) for k in ('status', 'rate', 'as_of', 'source', 'requested_date', 'notes', 'tried', 'error') if k in r}
    t['ms'] = round((time.perf_counter() - t0) * 1000)
    return t


@mcp.tool(description='평년 날씨 — 여행 날짜 범위의 날마다 평균 최고·최저·일교차·강수일 비율 + 옷 겹 수 힌트. 언제: 여행 전 기획서(코디·차선책)를 쓸 때. '
          'lat·lng · start·end(YYYY-MM-DD · 최대 31일) · place(표시용). 자료: Open-Meteo 과거 자료(ECMWF ERA5 재분석 · 최근 10년 · 같은 날짜 ±3일) — 관측소 30년 평년값이 아님을 source 에 적는다. '
          '돌려주는 것: days[{date, tmax_avg, tmin_avg, diurnal_avg, wet_day_ratio, precip_avg_mm, status, layers}] · source. '
          '못 구하면: 그날 값은 null · status·label「평년값 미확인」.')
@tool_errors
def weather_normals(lat: float, lng: float, start: str, end: str | None = None, place: str = '') -> dict:
    lat, lng = _num(lat, 'lat', -90, 90), _num(lng, 'lng', -180, 180)
    d0 = _day(start, 'start'); d1 = _day(end, 'end') if end else d0
    n = (d1 - d0).days + 1
    if n < 1 or n > 31:
        raise ValueError('날짜 범위는 1~31일(받은 범위: %d일)' % n)
    from concurrent.futures import ThreadPoolExecutor
    t0 = time.perf_counter()
    days = [(d0 + dt.timedelta(days=i)).isoformat() for i in range(n)]
    def one(d):
        r = capweather.normals(lat, lng, d, place=str(place)[:80])
        r['layers'] = capweather.layers_hint(r)
        return r
    with ThreadPoolExecutor(min(6, n)) as ex:
        rows = list(ex.map(one, days))
    src = {k: v for k, v in (rows[0].get('source') or {}).items() if k != 'url'}  # 날마다 url 은 행 source 에
    return {'place': place, 'lat': lat, 'lng': lng, 'source': src, 'days': rows,
            'unconfirmed': sum(1 for r in rows if r.get('status') != 'ok'), 'ms': round((time.perf_counter() - t0) * 1000)}


@mcp.tool(description='당일 예보 — 현장판(여행 중) 용. 오늘부터 16일 안의 날짜만. 언제: 여행 중 「내일 비 와?」·당일 코디를 고칠 때. '
          '돌려주는 것: tmax · tmin · diurnal · precip_mm · precip_prob_pct · weather_label · layers(옷 겹 수 힌트) · source · checked_at. '
          '못 구하면(16일 밖·조회 실패): 값 null · status·label「예보 미확인」 — 그때는 weather_normals 를 쓴다.')
@tool_errors
def weather_forecast(lat: float, lng: float, date: str, place: str = '') -> dict:
    lat, lng = _num(lat, 'lat', -90, 90), _num(lng, 'lng', -180, 180)
    r = capweather.forecast(lat, lng, _day(date).isoformat(), place=str(place)[:80])
    r['layers'] = capweather.layers_hint(r)
    return r


_BROWSER = threading.BoundedSemaphore(BROWSER_SLOTS)


def _scrub(v):
    """서버 안 경로(설치 폴더·판 폴더·임시 폴더)를 결과 문구에서 지운다."""
    import tempfile
    if isinstance(v, str):
        for p in (OUT, ROOT, tempfile.gettempdir()):
            v = v.replace(p, '…').replace(p.replace('\\', '/'), '…')
        return v[:300]
    if isinstance(v, list):
        return [_scrub(x) for x in v[:8]]
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    return v


def _busy(eid, pdf=False):
    r = {'edition': eid, 'status': '렌더 미확인', 'label': '렌더 미확인', 'busy': True,
         'note': '다른 화면·PDF 작업이 %d초 넘게 브라우저를 쓰는 중 — 잠시 뒤 다시 부른다' % BROWSER_WAIT_S}
    if pdf:
        r.update(url=None, chat_line=capcap.PDF_CHAT_LINE)
    else:
        r['images'] = {}
    return r


def _thumb(path, width=200):
    """작은 썸네일 base64(JPEG) — 에이전트 맥락을 아끼려고 기본 꺼 둔다."""
    import base64, io
    from PIL import Image
    im = Image.open(path).convert('RGB')
    im.thumbnail((width, width * 3))
    buf = io.BytesIO(); im.save(buf, 'JPEG', quality=60)
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


@mcp.tool(description='판 화면 확인 — 찍은 판의 휴대폰(390px)·데스크톱(1280px) 스크롤 없는 첫 화면 PNG와 한 벌 검사 콘택트 시트(표지·바탕·지도·음식 컷·코디 5종 격자). '
          '언제: render_plan 뒤 「첫 화면이 제대로 나오나·그림 자리가 다 찼나」를 확인할 때(브라우저 한 번 · 같은 판은 캐시). '
          '돌려주는 것: images{first_390, first_1280, sheet: 공개 PNG 주소} · sheet_missing(빠진 그림 종류) · sheet_complete · warnings. thumbs=true 면 작은 JPEG base64(약 5~15KB씩)도. '
          '못 구하면(서버에 브라우저 없음·시간 초과): status「렌더 미확인」 + structure(HTML 구조 점검: 뷰포트·인쇄 규칙·그림 자리 수) · images 는 찍힌 것만.')
@tool_errors
def capture_edition(edition: str, thumbs: bool = False) -> dict:
    import shutil
    eid, path = _edition_html(edition)
    if not _BROWSER.acquire(timeout=BROWSER_WAIT_S):  # 동시 호출마다 브라우저를 띄우면 메모리·CPU 고갈
        return _busy(eid)
    try:
        r = capcap.capture_all(path, include_full=False, pdf=None)
    finally:
        _BROWSER.release()
    _sweep_caches()
    src = {}
    for f in r.get('first_screens') or []:
        src['first_%d' % f['width']] = f.get('file')
    if (r.get('contact_sheet') or {}).get('file'):
        src['sheet'] = r['contact_sheet']['file']
    images, th = {}, {}
    for k, f in src.items():
        if k in SHOTS and f and os.path.isfile(f):
            dst = os.path.join(OUT, '%s.%s.png' % (eid, k))
            shutil.copyfile(f, dst)
            images[k] = '%s/p/%s/%s.png' % (BASE, eid, k)
            if thumbs:
                th[k] = _thumb(dst)
    cs = r.get('contact_sheet') or {}
    out = {'edition': eid, 'status': r.get('status'), 'label': r.get('label'), 'images': images,
           'sheet_complete': cs.get('complete'), 'sheet_missing': cs.get('missing'),
           'warnings': _scrub((r.get('warnings') or [])[:8]), 'failed': _scrub(r.get('failed')), 'source': r.get('source'),
           'as_of': r.get('as_of'), 'cached': r.get('cached'), 'elapsed_ms': r.get('elapsed_ms')}
    if r.get('status') != 'ok':
        out['structure'] = _scrub(r.get('structure')); out['note'] = _scrub(str(r.get('note') or ''))
    if thumbs:
        out['thumbs'] = th
    return out


@mcp.tool(description='판 PDF — 찍은 판을 A4 PDF(배경 인쇄 · 인쇄 규칙 반영)로 만들어 공개 링크 /p/<판>.pdf 를 돌려준다. '
          '언제: 손님이 「PDF로 줘·인쇄할래」라고 할 때만(큰 판은 30초~1분 · 같은 판은 캐시). svg 필터가 많은 판은 필터 생략판(fidelity 에 표시). '
          'full=false 면 첫 3쪽만(수 초 · 확인용 · 주소는 /p/<판>.preview.pdf — 전체판 링크를 덮지 않음). 돌려주는 것: url · pages · bytes · a4 · fidelity · elapsed_ms. '
          '못 구하면(브라우저 없음·시간 초과): status「렌더 미확인」 + chat_line(「문서 맨 위 🖨 인쇄용 PDF로 저장 버튼」 안내 — 답에 그대로 넣는다).')
@tool_errors
def pdf_edition(edition: str, full: bool = True) -> dict:
    eid, path = _edition_html(edition)
    # 전체판과 첫 3쪽판은 다른 파일 — 이미 건넨 전체 PDF 링크가 미리보기로 바뀌지 않게
    name = eid + ('.pdf' if full else '.preview.pdf')
    dst = os.path.join(OUT, name)
    if not _BROWSER.acquire(timeout=BROWSER_WAIT_S):
        return _busy(eid, pdf=True)
    try:
        r = capcap.render_pdf(path, out_path=dst, full=bool(full))
    finally:
        _BROWSER.release()
    _sweep_caches()
    pdf = r.get('pdf') or {}
    if r.get('status') != 'ok':
        return {'edition': eid, 'status': r.get('status'), 'label': r.get('label'), 'url': None,
                'chat_line': r.get('chat_line') or capcap.PDF_CHAT_LINE, 'note': _scrub(str(r.get('note') or '')),
                'elapsed_ms': r.get('elapsed_ms')}
    return {'edition': eid, 'status': 'ok', 'url': '%s/p/%s' % (BASE, name), 'full': pdf.get('full'),
            'pages': pdf.get('pages'), 'bytes': os.path.getsize(dst) if os.path.isfile(dst) else pdf.get('bytes'),
            'a4': pdf.get('a4'), 'fidelity': pdf.get('fidelity'), 'source': r.get('source'),
            'as_of': r.get('as_of'), 'cached': r.get('cached'), 'elapsed_ms': r.get('elapsed_ms')}


MAPS_OUT = os.path.join(OUT, 'maps')
MAP_ID = re.compile(r'^[a-f0-9]{16}$')


@mcp.tool(description='그림 지도 그리기 — 하루 일정(MapSpec)을 팩 지형·화풍으로 그려 보고서와 함께 돌려준다(찍지 않고 지도만 확인). '
          '언제: 새 일정의 지도를 기획 JSON 에 넣기 전 겹침·빠진 글자를 미리 볼 때. 기획 JSON 에서는 daytop 블록의 map_spec 칸에 같은 spec 을 넣으면 render_plan 이 그 자리에서 그린다. '
          'spec: {track, head, relay, date_line, sun:[일출,일몰], places:{키: {lines:[[시각|null, 할 일]], no?, sun?} — 키가 팩 places.json 장소면 좌표·이름·아이콘을 채움(ref 로 다른 키 지정) · '
          '팩에 없는 곳은 ll·name·icon·cat(stay|food|nature|hub|sun) 직접}, segs:[{a, b, label, mode(car|walk|train|boat|plane)}], note?:[줄]}. '
          'pack: 팩 id(기본 = 팩이 하나면 그것). preview=true 면 PNG(브라우저 한 번 · 약 3~10초)도. inline_svg=true 면 SVG 문자열도(약 90KB — 기본 끔). '
          '돌려주는 것: svg_url · png_url? · hard(출판을 막는 겹침 목록 · 비면 깨끗) · glyphs_missing(팩 서체에 없는 글자) · warnings · report(축척 · 라벨 거리) · ms. '
          '못 그리면: 규격 오류를 「어느 칸 · 왜」 한 줄로(ToolError) — 팩에 좌표가 없는 장소는 ll 을 직접 줘야 함(지어내지 않음).')
@tool_errors
def draw_map(spec: dict, pack: str | None = None, preview: bool = False, inline_svg: bool = False) -> dict:
    import hashlib
    from casablanca_render import mapgen, maps as mapsmod
    if pack is None and len(_city_packs()) == 1:
        pack = _city_packs()[0]
    pdir = _pack_dir(pack)
    if not pdir:
        raise ValueError('pack 이 필요합니다(있는 팩: %s)' % ', '.join(_packs()))
    raw = json.dumps(spec, ensure_ascii=False, sort_keys=True, default=str)
    if len(raw) > 200_000:
        raise ValueError('spec 이 너무 큼(%d자 > 200000)' % len(raw))
    key = hashlib.sha256((pack + '|' + raw).encode()).hexdigest()[:16]
    os.makedirs(MAPS_OUT, exist_ok=True)
    _prune(MAPS_OUT, 256 * 1024 * 1024, ttl=TTL)          # 어느 길로 나가든 먼저 정리(예외·브라우저 사용 중에도)
    sp, jp = os.path.join(MAPS_OUT, key + '.svg'), os.path.join(MAPS_OUT, key + '.json')
    out = None
    if os.path.isfile(sp) and os.path.isfile(jp):          # 같은 (팩, spec) = 같은 지도 — 다시 계산하지 않는다
        try:
            out = json.load(open(jp, encoding='utf-8'))
            svg = open(sp, encoding='utf-8').read() if inline_svg else None
            out['cached'] = True
        except (OSError, ValueError):
            out = None
    if out is None:
        r = mapgen.make_map(spec, pdir, 'map-' + key[:8])
        if r['svg'] is None:
            raise ValueError(' / '.join(r['warnings'])[:500] or '지도를 그리지 못함')
        svg = r['svg']
        open(sp, 'w', encoding='utf-8', newline='').write(svg)
        out = {'id': r['id'], 'svg_url': '%s/p/maps/%s.svg' % (BASE, key), 'used': r['used'], 'hard': r['hard'],
               'clean': not r['hard'], 'glyphs_missing': r['glyphs_missing'], 'warnings': r['warnings'],
               'report': {k: r['report'][k] for k in ('p', 'S', 'cost', 'nudged', 'orient', 'label_dist', 'seg_label_dist')},
               'bytes': len(svg.encode()), 'ms': r['ms']}
        json.dump(out, open(jp, 'w', encoding='utf-8'), ensure_ascii=False, default=str)
        out['cached'] = False
    if preview:
        pp = os.path.join(MAPS_OUT, key + '.png')
        if not os.path.isfile(pp):
            if not _BROWSER.acquire(timeout=BROWSER_WAIT_S):
                out['png_url'] = None; out['preview_note'] = '렌더 미확인(브라우저 사용 중)'
                return out
            hp = os.path.join(MAPS_OUT, key + '.html')
            try:
                svg_txt = open(sp, encoding='utf-8').read()
                open(hp, 'w', encoding='utf-8').write('<!DOCTYPE html><html><head><meta charset="utf-8"><style>%s body{margin:0} *{animation:none!important}svg{display:block;width:1000px;height:auto}</style></head><body>%s</body></html>'
                                                      % (open(os.path.join(pdir, 'fonts.css'), encoding='utf-8').read() if os.path.isfile(os.path.join(pdir, 'fonts.css')) else '', svg_txt))
                with capcap.Browser() as b:
                    b.open(hp, 1000, 1320)
                    b.shot(pp)
            except Exception as e:
                out['png_url'] = None; out['preview_note'] = '렌더 미확인(%s)' % type(e).__name__
                return out
            finally:
                _BROWSER.release()
                try: os.remove(hp)
                except OSError: pass
        out['png_url'] = '%s/p/maps/%s.png' % (BASE, key)
    if inline_svg:
        out['svg'] = svg if svg is not None else open(sp, encoding='utf-8').read()
    return out


@mcp.custom_route('/p/maps/{key}.{ext}', methods=['GET'])
async def serve_map(request: Request) -> Response:
    key, ext = request.path_params['key'], request.path_params['ext']
    p = os.path.join(MAPS_OUT, '%s.%s' % (key, ext))
    if not MAP_ID.match(key) or ext not in ('svg', 'png') or not os.path.isfile(p):
        return Response('없는 지도', status_code=404)
    return FileResponse(p, media_type='image/svg+xml' if ext == 'svg' else 'image/png',
                        headers={'Cache-Control': 'public, max-age=300', 'X-Content-Type-Options': 'nosniff',
                                 'Referrer-Policy': 'no-referrer', 'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'"})


PAGE_HEADERS = {'Cache-Control': 'public, max-age=300', 'Content-Security-Policy': CSP,
                'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'}


# ---------------------------------------------------------------- 의견 칸(261209) — 손님이 판을 보다가 바로 남기는 한 줄
# 판 파일(HTML · PDF)은 그대로 두고, 공개 주소로 내보낼 때만 맨 아래에 붙인다. 스크립트 없이 같은 서버로만 보낸다(form-action 'self').
FB_MAX = 1000                 # 의견 한 건 최대 글자
FB_RATE = (20, 3600)          # 한 주소에서 1시간에 20건까지
_FB_SEEN: dict = {}
_FB_LOCK = threading.Lock()
FB_CSP = CSP.replace("form-action 'none'", "form-action 'self'")
FB_HEADERS = dict(PAGE_HEADERS, **{'Content-Security-Policy': FB_CSP})
FB_STYLE = ('<style>.cb-fb,.cb-fb-go{word-break:keep-all;overflow-wrap:break-word;font-family:inherit}'
            '.cb-fb{max-width:760px;margin:40px auto 72px;padding:20px 22px;border:1px solid #d9d4c7;border-radius:14px;background:#fffdf8;color:#2b2a27}'
            '.cb-fb h2{font-size:18px;margin:0 0 6px;text-wrap:balance}.cb-fb p{font-size:14px;line-height:1.6;margin:0 0 10px;text-wrap:pretty;color:#5b574f}'
            '.cb-fb textarea{box-sizing:border-box;width:100%;min-height:96px;padding:10px 12px;font:inherit;font-size:15px;border:1px solid #c9c3b3;border-radius:10px;resize:vertical}'
            '.cb-fb button{margin-top:10px;padding:10px 20px;font:inherit;font-size:15px;border:0;border-radius:999px;background:#2b2a27;color:#fff;cursor:pointer}'
            '.cb-fb .ok{padding:10px 12px;border-radius:10px;background:#eef6ec;color:#24502a;font-size:14px;margin:0 0 12px}'
            '.cb-fb-go{position:fixed;right:16px;bottom:16px;z-index:50;padding:10px 16px;border-radius:999px;background:#2b2a27;color:#fff;'
            'font-size:14px;text-decoration:none;box-shadow:0 2px 10px rgba(0,0,0,.18);white-space:nowrap}'
            '@media print{.cb-fb,.cb-fb-go{display:none!important}}</style>')


def _fb_block(eid, sent=False):
    ok = '<p class="ok">의견을 받았어요. 고맙습니다. 더 있으면 이어서 남겨 주세요.</p>' if sent else ''
    return (FB_STYLE + '<a class="cb-fb-go" href="#cb-fb">💬 의견 보내기</a>'
            '<section class="cb-fb" id="cb-fb" aria-label="의견 보내기"><h2>이 판에서 이상하거나 아쉬운 곳이 있나요?</h2>' + ok +
            '<p>어느 날 · 어느 곳인지 함께 적어 주시면 바로 고칩니다. 남겨 주신 의견은 판 번호와 함께 저장해 개선에 씁니다. 이름 · 연락처는 적지 말아 주세요.</p>'
            + ('<form method="post" action="/p/%s/feedback"><textarea name="text" maxlength="%d" required '
               'placeholder="예) 2일 오후가 너무 빡빡해요 / 엄마는 회를 못 드세요"></textarea>'
               '<button type="submit">보내기</button></form></section>') % (eid, FB_MAX))


def _fb_page(path, eid, sent):
    with open(path, encoding='utf-8') as f:
        html = f.read()
    html = html.replace("form-action &#x27;none&#x27;", "form-action &#x27;self&#x27;").replace(
        "form-action &#39;none&#39;", "form-action &#39;self&#39;").replace("form-action 'none'", "form-action 'self'")
    k = html.rfind('</body>')
    block = _fb_block(eid, sent)
    return html[:k] + block + html[k:] if k >= 0 else html + block


def _fb_ip(request):
    h = request.headers
    return (h.get('fly-client-ip') or (h.get('x-forwarded-for') or '').split(',')[0].strip()
            or (request.client.host if request.client else '') or '-')


FB_ED_DAY = 200               # 한 판에 하루 200건까지(여러 주소에서 몰려도 기록이 끝없이 늘지 않게)
_FB_ED: dict = {}


def _fb_allow(ip, eid=None):
    now = time.time()
    with _FB_LOCK:
        if len(_FB_SEEN) > 5000:          # 다 지우지 않고 오래된 주소부터 덜어 낸다(한꺼번에 풀리지 않게)
            for k in sorted(_FB_SEEN, key=lambda k: (_FB_SEEN[k] or [0])[-1])[:1000]:
                del _FB_SEEN[k]
        q = [t for t in _FB_SEEN.get(ip, []) if now - t < FB_RATE[1]]
        if len(q) >= FB_RATE[0]:
            _FB_SEEN[ip] = q
            return False
        if eid:
            day = time.strftime('%Y%m%d', time.gmtime(now))
            if len(_FB_ED) > 5000:
                _FB_ED.clear()             # 날짜가 지난 판 칸 정리(하루 상한만 느슨해질 뿐)
            if _FB_ED.get((eid, day), 0) >= FB_ED_DAY:
                return False
            _FB_ED[(eid, day)] = _FB_ED.get((eid, day), 0) + 1
        q.append(now)
        _FB_SEEN[ip] = q
        return True


@mcp.custom_route('/p/{eid}.html', methods=['GET'])
async def serve_edition(request: Request) -> Response:
    eid = request.path_params['eid']
    p = os.path.join(OUT, eid + '.html')
    if not EID.match(eid) or not os.path.isfile(p):
        return Response('없는 판', status_code=404)
    try:
        html = _fb_page(p, eid, request.query_params.get('fb') == 'ok')
    except Exception as e:
        print('[feedback] 의견 칸 붙이기 실패(%s) — 판만 보냄' % type(e).__name__, flush=True)
        return FileResponse(p, media_type='text/html; charset=utf-8', headers=PAGE_HEADERS)
    sent = request.query_params.get('fb') == 'ok'
    return Response(html, media_type='text/html; charset=utf-8',
                    headers=dict(FB_HEADERS, **{'Cache-Control': 'no-store'}) if sent else FB_HEADERS)


@mcp.custom_route('/p/{eid}/feedback', methods=['POST'])
async def take_feedback(request: Request) -> Response:
    from urllib.parse import parse_qs
    eid = request.path_params['eid']
    if not EID.match(eid) or not os.path.isfile(os.path.join(OUT, eid + '.html')):
        return Response('없는 판', status_code=404)
    cap = FB_MAX * 24 + 500                # 한글 한 자=%XX 세 개(9바이트) — 두 배 넉넉히 받고 글자 수로 자른다
    try:
        if int(request.headers.get('content-length') or 0) > cap:
            return Response('너무 길어요', status_code=413)
    except ValueError:
        return Response('길이가 이상해요', status_code=400)
    if not _fb_allow(_fb_ip(request), eid):
        return Response('잠시 뒤에 다시 보내 주세요', status_code=429)
    body, n = [], 0
    async for chunk in request.stream():   # 길이를 안 밝혀도 상한을 넘기면 바로 끊는다
        n += len(chunk)
        if n > cap:
            return Response('너무 길어요', status_code=413)
        body.append(chunk)
    body = b''.join(body)
    try:
        text = (parse_qs(body.decode('utf-8', 'replace')).get('text') or [''])[0].strip()[:FB_MAX]
    except Exception:
        text = ''
    if text:
        _ds.record('feedback', edition=eid, feedback=text, chars=len(text))
    return Response(status_code=303, headers={'Location': '/p/%s.html?fb=ok#cb-fb' % eid, 'Cache-Control': 'no-store'})


@mcp.custom_route('/p/{eid}.pdf', methods=['GET'])
async def serve_pdf(request: Request) -> Response:
    eid = request.path_params['eid']  # <판> 또는 <판>.preview
    p = os.path.join(OUT, eid + '.pdf')
    if not PDF_ID.match(eid) or not os.path.isfile(p):
        return Response('없는 PDF', status_code=404)
    return FileResponse(p, media_type='application/pdf', headers={'Cache-Control': 'public, max-age=300',
                        'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'})


@mcp.custom_route('/p/{eid}/{shot}.png', methods=['GET'])
async def serve_shot(request: Request) -> Response:
    eid, shot = request.path_params['eid'], request.path_params['shot']
    p = os.path.join(OUT, '%s.%s.png' % (eid, shot))
    if not EID.match(eid) or shot not in SHOTS or not os.path.isfile(p):
        return Response('없는 화면', status_code=404)
    return FileResponse(p, media_type='image/png', headers={'Cache-Control': 'public, max-age=300',
                        'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'})


@mcp.custom_route('/healthz', methods=['GET'])
async def health(request: Request) -> Response:
    return JSONResponse({'ok': True, 'packs': _packs(), 'auth': bool(TOKEN), 'base': BASE})


if BMA:  # 플랫폼에는 에이전트가 쓰는 6개만(외부 조회 도구 · 브라우저 도구 제외)
    for _t in [t.name for t in mcp._tool_manager.list_tools()]:
        if _t not in BMA_TOOLS:
            mcp.remove_tool(_t)


class Guard:
    """/mcp 접속 키 확인 + 요청 크기 제한(순수 ASGI · 스트리밍 응답을 건드리지 않음)."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] == 'http' and scope['path'].startswith('/mcp'):
            h = {k.decode().lower(): v.decode() for k, v in scope.get('headers', [])}
            if AUTO_BASE:
                host = (h.get('x-forwarded-host') or h.get('host') or '').split(',')[0].strip()
                if re.match(r'^[A-Za-z0-9.\-]+(:\d+)?$', host) and not host.startswith(('localhost', '127.', '0.0.0.0')):
                    proto = (h.get('x-forwarded-proto') or 'https').split(',')[0].strip()
                    global BASE
                    BASE = '%s://%s' % (proto if proto in ('http', 'https') else 'https', host)
            if TOKEN:
                got = h.get('x-api-key') or (h.get('authorization', '')[7:] if h.get('authorization', '').lower().startswith('bearer ') else '')
                if not hmac.compare_digest(got.encode(), TOKEN.encode()):
                    return await JSONResponse({'error': 'unauthorized'}, status_code=401)(scope, receive, send)
            try:
                if int(h.get('content-length', '0')) > MAX_BODY:
                    return await JSONResponse({'error': 'too large'}, status_code=413)(scope, receive, send)
            except ValueError:
                return await JSONResponse({'error': 'bad length'}, status_code=400)(scope, receive, send)
        return await self.app(scope, receive, send)


_inner = mcp.streamable_http_app(stateless_http=True, json_response=True, host='0.0.0.0', max_request_body_size=MAX_BODY)
_inner.add_middleware(GZipMiddleware, minimum_size=1024)
app = Guard(_inner)

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=int(os.environ.get('PORT', '8080')), proxy_headers=True, forwarded_allow_ips='*')
