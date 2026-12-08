# -*- coding: utf-8 -*-
"""팩 재료 한 묶음(장소 · 이동 힌트 · 카탈로그 · compose.json · 지형) — 파일 mtime 으로 캐시."""
import functools, json, os, re

from ..cards import catalog


class PackData:
    def __init__(self, pack_dir, pack_id, meta, places, travel, cat, cfg, geo):
        self.dir, self.id, self.meta = pack_dir, pack_id, meta
        self.places, self.travel, self.cat, self.cfg, self.geo = places, travel, cat, cfg, geo
        self.looks = cat.get('looks', {}) if cat else {}
        self.foods = cat.get('foods', {}) if cat else {}
        self.usable_looks = sorted(k for k, v in self.looks.items() if (v.get('figure_only') or {}).get('usable'))
        # 이름 · 한자 → 키(브리프가 키 대신 이름을 줄 때)
        self.by_name = {}
        for k, p in places.items():
            for n in (p.get('name'), p.get('zh')):
                if isinstance(n, str) and n.strip():
                    self.by_name.setdefault(_fold(n), k)
                    base = re.sub(r'\(.*?\)', '', n).strip()
                    if base:
                        self.by_name.setdefault(_fold(base), k)
        self.food_by = {}
        for k, f in self.foods.items():
            d = f.get('dish') or {}
            self.food_by[k] = k
            self.food_by[k.replace('food_', '')] = k
            for n in (d.get('zh'), d.get('ko')):
                if isinstance(n, str) and n.strip():
                    self.food_by.setdefault(_fold(n), k)
                    for t in re.split(r'\s*·\s*', n):
                        if len(t) >= 2:
                            self.food_by.setdefault(_fold(t), k)

    def hint(self, a, b):
        for t in self.travel:
            if (t.get('a'), t.get('b')) in ((a, b), (b, a)):
                yield t


def _fold(s):
    return re.sub(r'[\s·\-_()（）「」]', '', str(s)).lower()


@functools.lru_cache(maxsize=4)
def _load(pack_dir, stamp):
    rd = lambda f: json.load(open(os.path.join(pack_dir, f), encoding='utf-8'))
    meta = rd('pack.json')
    pl = rd('places.json')
    places = {p['key']: p for p in pl.get('places', []) if isinstance(p, dict) and p.get('key')}
    cfg = rd('compose.json')
    geo = rd('geo.json') if os.path.isfile(os.path.join(pack_dir, 'geo.json')) else {}
    return PackData(pack_dir, meta.get('id'), meta, places, pl.get('travel', []), catalog(pack_dir) or {}, cfg, geo)


def load(pack_dir):
    files = ('pack.json', 'places.json', 'compose.json', 'catalog.json', 'geo.json')
    stamp = tuple(os.path.getmtime(os.path.join(pack_dir, f)) if os.path.isfile(os.path.join(pack_dir, f)) else 0 for f in files)
    if not os.path.isfile(os.path.join(pack_dir, 'compose.json')):
        raise ValueError('이 도시·달은 짧은 기획 펼치기를 아직 지원하지 않음(compose.json 없음)')
    return _load(pack_dir, stamp)


fold = _fold
