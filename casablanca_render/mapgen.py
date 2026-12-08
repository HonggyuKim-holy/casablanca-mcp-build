# -*- coding: utf-8 -*-
"""기획 JSON 의 지도 칸(map_spec) → 그 자리에서 그림 지도 SVG (maps.build 연결).

day.body 의 daytop 블록:
  "map": "map_d1"                  팩에 미리 그린 지도(이름)
  "map_spec": {MapSpec}            일정에서 바로 그리는 지도 — 이 칸이 있으면 이것이 먼저
  둘 다 있으면 map 은 「손값 판(대체)」: 자동 배치가 출판을 막는 겹침(hard)을 못 풀면 그 팩 지도를 쓴다.

MapSpec 은 maps.py 머리말 규격 그대로이고, 장소는 팩 places.json 키로 줄여 쓸 수 있다.
  "places": {"mandarin": {"lines": [["16:10", "체크인"]]},          키가 팩 장소 → ll · name · zh · icon · cat 를 채움
             "hotel": {"ref": "mandarin", "name": "★ 숙소 · 만다린"},  다른 키로 부르기(ref) · 준 칸이 이긴다
             "npm": {"ll": [25.1024, 121.5485], "name": "고궁박물원", "icon": "museum", "cat": "nature", "lines": []}}
  id 가 없으면 "map-<날 id>". lines 가 없으면 빈 목록. places.json 의 cat「landmark」는 지도 분류에 없어 nature 로.

값을 지어내지 않는다: 팩에 좌표가 없는 장소(ll=null)는 오류로 알리고(어느 칸 · 왜), 그 지도는 그리지 않는다.
결과 warnings(한국어 한 줄씩): 겹침(hard) · 규격 오류 · 팩 서체에 없는 글자(check_glyphs) · 대체 판 사용.
"""
import copy, functools, json, os, threading, time

from . import maps
from .glyphs import check_glyphs

PLACE_FIELDS = ('ll', 'name', 'zh', 'icon', 'cat')
MAP_SLOTS = int(os.environ.get('MAP_SLOTS', '2'))     # 동시에 자동 배치하는 지도 수(CPU · GIL 묶임 방지)
MAP_WAIT_S = float(os.environ.get('MAP_WAIT_S', '60'))
_SLOTS = threading.BoundedSemaphore(MAP_SLOTS)


@functools.lru_cache(maxsize=8)
def _places(path, _mtime):
    d = json.load(open(path, encoding='utf-8'))
    return {p['key']: p for p in d.get('places', []) if isinstance(p, dict) and p.get('key')}


def pack_places(pack_dir):
    p = os.path.join(pack_dir, 'places.json')
    return _places(p, os.path.getmtime(p)) if os.path.isfile(p) else {}


@functools.lru_cache(maxsize=8)
def _geo(path, _mtime):
    return maps.load_geo(path)


def pack_geo(pack_dir):
    p = os.path.join(pack_dir, 'geo.json')
    if not os.path.isfile(p):
        raise maps.SpecError('팩에 geo.json(지형)이 없어 지도를 그릴 수 없습니다')
    return _geo(p, os.path.getmtime(p))


def resolve_spec(spec, pack_dir, default_id='map-x'):
    """팩 장소 키를 풀어 maps.validate_spec 이 받는 MapSpec 으로. 틀리면 SpecError(어느 칸 · 왜)."""
    if not isinstance(spec, dict):
        raise maps.SpecError('map_spec: 객체여야 합니다')
    s = copy.deepcopy(spec)
    if not isinstance(s.get('id'), str) or not maps._ID.match(s.get('id') or ''):
        s['id'] = default_id
    idx = pack_places(pack_dir)
    places = s.get('places')
    if isinstance(places, list):                      # ["mandarin", "mingfu"] 처럼 키만 줘도 된다
        places = {k: {} for k in places if isinstance(k, str)}
    if not isinstance(places, dict) or not places:
        raise maps.SpecError('map_spec.places: 장소가 하나 이상 있는 객체여야 합니다')
    out = {}
    for k, v in places.items():
        v = {'ref': v} if isinstance(v, str) else dict(v or {}) if isinstance(v, dict) else None
        if v is None:
            raise maps.SpecError('map_spec.places.%s: 객체나 팩 장소 키(글자)여야 합니다' % k)
        ref = v.pop('ref', None) or k
        if not isinstance(ref, str):
            raise maps.SpecError('map_spec.places.%s.ref: 글자(팩 장소 키)여야 합니다' % k)
        src = idx.get(ref)
        if src is None and (ref != k or any(f not in v for f in ('ll', 'name', 'icon', 'cat'))):
            raise maps.SpecError('map_spec.places.%s: 팩 places.json 에 없는 장소 키(%s) — ll · name · icon · cat 를 직접 주세요' % (k, ref))
        if src is not None:
            for f in PLACE_FIELDS:
                if v.get(f) is None and src.get(f) is not None:
                    v[f] = src[f]
            if v.get('ll') is None:
                raise maps.SpecError('map_spec.places.%s: 팩 장소 %s 의 좌표가 없습니다(places.json ll=null · 확인 필요) — ll 을 직접 주세요' % (k, ref))
        if v.get('cat') not in maps.CATS:
            v['cat'] = 'nature'                        # landmark 등 지도 분류 밖
        v.setdefault('lines', [])
        out[k] = v
    s['places'] = out
    s.setdefault('segs', [])
    maps.validate_spec(s)
    return s


def make_map(spec, pack_dir, default_id='map-x', fallback=None):
    """MapSpec → dict(svg, used, report, hard, glyphs_missing, warnings, ms).
    used: generated(자동 · 깨끗) | generated_hard(자동 · 겹침 남음, 대체 없음) | fallback(손값 팩 지도 이름) | none(못 그림).
    fallback: 겹침이 남거나 규격이 틀릴 때 대신 쓸 팩 지도 이름(없으면 None)."""
    t0 = time.perf_counter()
    warns = []
    try:
        s = resolve_spec(spec, pack_dir, default_id)
        if not _SLOTS.acquire(timeout=MAP_WAIT_S):
            raise maps.SpecError('지도를 그리는 요청이 밀려 있습니다(%d초 대기) — 잠시 뒤 다시' % MAP_WAIT_S)
        try:
            svg, lay = maps.build(s, pack_geo(pack_dir), return_layout=True)
        finally:
            _SLOTS.release()
    except maps.SpecError as e:
        warns.append('지도 %s: 규격 오류 — %s' % (default_id, str(e)[:240]))
        if fallback:
            warns.append('지도 %s: 팩 지도 %s 로 대신함' % (default_id, fallback))
        return {'svg': None, 'used': 'fallback' if fallback else 'none', 'fallback': fallback, 'report': None,
                'hard': None, 'glyphs_missing': [], 'warnings': warns, 'ms': round((time.perf_counter() - t0) * 1000)}
    hard = maps.hard_collisions(lay)
    rep = maps.report(lay)
    used = 'generated'
    if lay.get('timed_out'):
        warns.append('지도 %s: 자동 배치 시간 예산(%g초)을 넘어 그때까지 가장 나은 판을 씀' % (s['id'], maps.LAYOUT_BUDGET_S))
    if hard:
        kinds = sorted({c[0] for c in hard})
        warns.append('지도 %s: 자동 배치 겹침 %d곳(%s) — %s' % (s['id'], len(hard), ', '.join(kinds),
                     '손값 팩 지도 %s 로 대신함' % fallback if fallback else '가장 덜 겹치는 자동판을 씀(눈 검수 필요)'))
        used = 'fallback' if fallback else 'generated_hard'
    fonts = os.path.join(pack_dir, 'fonts.css')
    miss = check_glyphs(svg, fonts) if used != 'fallback' and os.path.isfile(fonts) else []
    if miss:
        warns.append('지도 %s: 팩 서체에 없는 글자 %d자(%s) — 시스템 서체로 그려짐' % (s['id'], len(miss), ''.join(miss[:20])))
    return {'svg': svg if used != 'fallback' else None, 'used': used, 'fallback': fallback if used == 'fallback' else None,
            'id': s['id'], 'report': rep, 'hard': [list(c) for c in hard], 'glyphs_missing': miss, 'warnings': warns,
            'ms': round((time.perf_counter() - t0) * 1000)}
