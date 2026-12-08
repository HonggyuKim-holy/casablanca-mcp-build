# -*- coding: utf-8 -*-
"""코디 카드 SVG의 층 나누기 — 렌더러 카드 조립(cards.py) · build_catalog.py · out/catalog_check/make_variant.py 가 같이 쓴다.

카드 구조(looks_a/lib.py · looks_b/base.py · svg_v5/common.py):
  <svg> <title/> <desc/> <defs/> <style/>
    <g id="{p}-record">   레코드 원판 + 팔레트 링 + 플랫레이 + 라벨 글자
    (일부 카드: record 밖 최상위에 플랫레이 조각 — C1·C2·C5·C8a 라벨 글자, C16 스니커즈·캐리어 그림과 글자)
    <g id="{p}-sleeve">
      <g clip-path>  종이 rect · 배경 · [세로 제목·무드 글자 — 카드에 따라 인물 앞 또는 뒤]
                     <g id="{p}-figure">  인물
                     [인물 앞에 그린 것] · 글자 · 띠(g.band 또는 맨 path 3개 + 글자) · 인쇄 결 rect · 테두리 path
"""
import re

from bs4 import BeautifulSoup

META = ('title', 'desc', 'defs', 'style', 'metadata')
BAND_FILL = '#efe6d6'


def parts(root):
    """root(svg Tag) → dict(rec, sl, fig, inner, kids, fi, stray). 카드 구조가 아니면 None."""
    rec = root.find('g', id=re.compile(r'-record$'))
    sl = root.find('g', id=re.compile(r'-sleeve$'))
    fig = sl.find('g', id=re.compile(r'-figure$')) if sl else None
    if rec is None or sl is None or fig is None:
        return None
    inner = sl.find('g', attrs={'clip-path': True}) or sl
    kids = inner.find_all(recursive=False)
    fi = next(i for i, k in enumerate(kids) if k is fig)
    stray = [k for k in root.find_all(recursive=False)
             if k.name not in META and k is not rec and k is not sl]
    return dict(rec=rec, sl=sl, fig=fig, inner=inner, kids=kids, fi=fi, stray=stray)


def _is_band_start(after, j):
    k = after[j]
    if k.name == 'g' and 'band' in (k.get('class') or []):
        return True
    if k.name == 'path' and (k.get('fill') or '').lower() == BAND_FILL and not k.get('stroke'):
        nxt = after[j + 1:j + 3]
        return len(nxt) == 2 and all(n.name == 'path' and (n.get('fill') or '') == 'none' and n.get('stroke') for n in nxt)
    return False


def split_after_figure(p):
    """인물 뒤 형제들을 (앞에 그린 것, 그 사이 글자, 띠 묶음, 끝 2개[인쇄 결·테두리])로 나눈다."""
    after = p['kids'][p['fi'] + 1:]
    body, tail = after[:-2], after[-2:]
    bs = next((j for j in range(len(body)) if _is_band_start(body, j)), len(body))
    pre, band = body[:bs], body[bs:]
    fg = [k for k in pre if k.name != 'text']
    txt = [k for k in pre if k.name == 'text']
    kind = 'none' if not band else ('g.band' if band[0].name == 'g' else 'bare_paths')
    return fg, txt, band, kind, tail


def figure_only(root):
    """root 를 제자리에서 '인물만' 판으로 바꾼다. (접두사, 남은 <text> 수) 반환.
    지우는 것: record · record 밖 최상위 조각 · 슬리브 안 종이·인물·인쇄 결·테두리·defs 를 뺀 전부."""
    p = parts(root)
    pref = p['fig']['id'][:-len('-figure')]
    kids = p['kids']
    keep = {id(kids[0]), id(p['fig']), id(kids[-1]), id(kids[-2])}
    keep |= {id(k) for k in kids if k.name in ('defs', 'clipPath')}
    for k in kids:
        if id(k) not in keep:
            k.decompose()
    for k in p['stray']:
        k.decompose()
    p['rec'].decompose()
    return pref, len(root.find_all('text'))


def figure_only_text_left(raw):
    root = BeautifulSoup(raw, 'xml').find('svg')
    if parts(root) is None:
        return None
    return figure_only(root)[1]
