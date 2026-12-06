"""Геометрия на эллипсоиде WGS84. Координаты — [lon, lat], как в GeoJSON.

Для поиска ближайшей точки используется локальная равнопромежуточная проекция:
на масштабах района (единицы километров) её погрешность пренебрежимо мала.
"""
from __future__ import annotations

import math

from pyproj import Geod
from shapely.geometry import LineString, Point

GEOD = Geod(ellps="WGS84")
R = 6371008.8


def length_m(coords: list[list[float]]) -> float:
    if len(coords) < 2:
        return 0.0
    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    return float(GEOD.line_length(lons, lats))


def dist_m(a: list[float], b: list[float]) -> float:
    return float(GEOD.inv(a[0], a[1], b[0], b[1])[2])


class _Local:
    """Перевод lon/lat ⇄ метры вокруг опорной точки."""

    def __init__(self, ref: list[float]):
        self.lon0, self.lat0 = ref
        self.kx = math.cos(math.radians(self.lat0)) * R * math.pi / 180
        self.ky = R * math.pi / 180

    def fwd(self, c: list[float]) -> tuple[float, float]:
        return ((c[0] - self.lon0) * self.kx, (c[1] - self.lat0) * self.ky)

    def inv(self, x: float, y: float) -> list[float]:
        return [self.lon0 + x / self.kx, self.lat0 + y / self.ky]


def project(coords: list[list[float]], pt: list[float]) -> tuple[float, float, list[float]]:
    """Ближайшая к pt точка линии: (расстояние до линии м, положение вдоль линии м, точка [lon, lat])."""
    loc = _Local(coords[0])
    line = LineString([loc.fwd(c) for c in coords])
    p = Point(loc.fwd(pt))
    along = line.project(p)
    q = line.interpolate(along)
    return p.distance(q), along, loc.inv(q.x, q.y)


def along_m(coords: list[list[float]], pt: list[float]) -> float:
    return project(coords, pt)[1]


def split_at(coords: list[list[float]], pt: list[float]) -> tuple[list[list[float]], list[list[float]]]:
    """Делит линию в ближайшей к pt точке. Обе части содержат точку деления."""
    loc = _Local(coords[0])
    xy = [loc.fwd(c) for c in coords]
    line = LineString(xy)
    along = line.project(Point(loc.fwd(pt)))
    if along <= 0.01 or along >= line.length - 0.01:
        raise ValueError("Точка деления совпадает с концом участка")
    q = line.interpolate(along)
    split = loc.inv(q.x, q.y)
    acc = 0.0
    for i in range(len(xy) - 1):
        seg_len = math.dist(xy[i], xy[i + 1])
        if acc + seg_len >= along - 1e-9:
            first = [list(c) for c in coords[: i + 1]]
            second = [list(c) for c in coords[i + 1:]]
            # не дублируем вершину, если делим ровно в ней
            if dist_m(first[-1], split) > 0.05:
                first.append(split)
            if dist_m(second[0], split) > 0.05:
                second.insert(0, split)
            else:
                second[0] = split
            first[-1] = split
            return first, second
        acc += seg_len
    raise ValueError("Не удалось разделить линию")


def insert_vertex(coords: list[list[float]], pt: list[float]) -> list[list[float]]:
    """Вставляет pt вершиной линии в ближайшем месте (опора становится точкой излома)."""
    loc = _Local(coords[0])
    xy = [loc.fwd(c) for c in coords]
    p = loc.fwd(pt)
    best, best_i = math.inf, 0
    for i in range(len(xy) - 1):
        d = LineString([xy[i], xy[i + 1]]).distance(Point(p))
        if d < best:
            best, best_i = d, i
    out = [list(c) for c in coords]
    out.insert(best_i + 1, list(pt))
    return out
