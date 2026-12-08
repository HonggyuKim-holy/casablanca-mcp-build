"""기획 JSON 고쳐 찍기 — 「살아 움직이는 여행기획서」(D39)의 바탕.
여행자 반응(별로·땡김·돌발)에 맞춰 바뀐 칸만 보내면, 이전 판을 바탕으로 새 판을 만든다.
연산(JSON Pointer, RFC 6901 경로):
  {"op":"set","path":"/sections/4/title","value":"..."}      값 바꾸기(객체는 없으면 새로 · 목록은 있는 자리 또는 "-"=끝에 붙이기)
  {"op":"insert","path":"/sections/4/body/3","value":{...}}  목록 그 자리에 끼우기("-" = 끝)
  {"op":"remove","path":"/sections/4/body/7"}               빼기
  {"op":"find_set","find":{"kind":"scene","id":"s13"},"key":"cols","value":[...]}  지면·블록을 조건으로 찾아 칸 바꾸기
"""
import copy, re

MAX_OPS = 400
IDX = re.compile(r'^(0|[1-9]\d*)$')


def _parse(path):
    if not isinstance(path, str):
        raise ValueError('path 는 문자열')
    if path in ('', '/'):
        return []
    if not path.startswith('/'):
        raise ValueError('경로는 /로 시작: %s' % path[:80])
    return [p.replace('~1', '/').replace('~0', '~') for p in path[1:].split('/')]


def _idx(p, n, allow_end):
    if p == '-' and allow_end:
        return n
    if not IDX.match(p):
        raise ValueError('목록 자리는 0 이상 정수: %r' % p)
    i = int(p)
    if not (0 <= i < n or (allow_end and i == n)):
        raise ValueError('목록 자리 %d 가 범위(0~%d) 밖' % (i, n - 1 + (1 if allow_end else 0)))
    return i


def _walk(doc, parts):
    cur = doc
    for p in parts:
        if isinstance(cur, list):
            cur = cur[_idx(p, len(cur), False)]
        elif isinstance(cur, dict):
            if p not in cur:
                raise ValueError('없는 칸: %s' % p)
            cur = cur[p]
        else:
            raise ValueError('경로가 값 안으로 들어감: %s' % p)
    return cur


def _find(doc, cond):
    """sections 와 각 day.body 안에서 cond 를 모두 만족하는 첫 객체."""
    for s in doc.get('sections', []) if isinstance(doc.get('sections'), list) else []:
        if isinstance(s, dict) and all(s.get(k) == v for k, v in cond.items()):
            return s
        body = s.get('body') if isinstance(s, dict) else None
        for b in body if isinstance(body, list) else []:
            if isinstance(b, dict) and all(b.get(k) == v for k, v in cond.items()):
                return b
    raise ValueError('찾지 못함: %s' % str(cond)[:120])


def apply(plan, ops):
    if not isinstance(plan, dict):
        raise ValueError('바탕 plan 이 객체가 아님')
    if not isinstance(ops, list) or len(ops) > MAX_OPS:
        raise ValueError('ops 는 %d개 이하 목록' % MAX_OPS)
    doc = copy.deepcopy(plan)
    for i, op in enumerate(ops):
        try:
            if not isinstance(op, dict):
                raise ValueError('연산은 객체여야 함')
            kind = op.get('op')
            if kind == 'find_set':
                cond = op.get('find')
                if not isinstance(cond, dict) or not cond:
                    raise ValueError('find 는 비어 있지 않은 객체')
                if not isinstance(op.get('key'), str) or 'value' not in op:
                    raise ValueError('key(문자열)·value 필요')
                _find(doc, cond)[op['key']] = op['value']; continue
            parts = _parse(op.get('path'))
            if not parts:
                raise ValueError('문서 전체는 바꿀 수 없음')
            parent = _walk(doc, parts[:-1]); last = parts[-1]
            if kind == 'set':
                if 'value' not in op: raise ValueError('value 필요')
                if isinstance(parent, list):
                    j = _idx(last, len(parent), True)
                    if j == len(parent): parent.append(op['value'])
                    else: parent[j] = op['value']
                elif isinstance(parent, dict):
                    parent[last] = op['value']
                else:
                    raise ValueError('값 안에는 쓸 수 없음')
            elif kind == 'insert':
                if not isinstance(parent, list): raise ValueError('insert 는 목록에만')
                if 'value' not in op: raise ValueError('value 필요')
                parent.insert(_idx(last, len(parent), True), op['value'])
            elif kind == 'remove':
                if isinstance(parent, list): del parent[_idx(last, len(parent), False)]
                elif isinstance(parent, dict):
                    if last not in parent: raise ValueError('없는 칸: %s' % last)
                    del parent[last]
                else: raise ValueError('값 안에서는 뺄 수 없음')
            else:
                raise ValueError('모르는 op: %r (set·insert·remove·find_set)' % str(kind)[:20])
        except (KeyError, IndexError, ValueError, TypeError, AttributeError) as e:
            raise ValueError('ops[%d] 실패: %s' % (i, e))
    return doc
