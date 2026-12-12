"""Fit arbitrary cavity coordinates and a column-aligned schedule onto a sheet."""

from dataclasses import dataclass
from itertools import combinations
from math import hypot

from ..faces import FaceSheet


@dataclass(frozen=True)
class FaceLayout:
    sheet: FaceSheet
    radius: float
    centers: tuple[tuple[float, float], ...]
    width: float
    height: float
    columns: tuple[int, ...]


def layout_face(sheet: FaceSheet) -> FaceLayout:
    points = sheet.positions
    left, right = min(p.x for p in points), max(p.x for p in points)
    top, bottom = min(p.y for p in points), max(p.y for p in points)
    pitch = min((hypot(a.x - b.x, a.y - b.y) for a, b in combinations(points, 2)), default=1)
    radius = max(17, 6 + 5 * max(len(p.number) for p in points))
    scale = (2 * radius + 17) / pitch
    centers = tuple((((p.x - left) - (right - p.x)) * scale / 2, (p.y - top) * scale) for p in points)
    columns = (
        max(100, int(2 * radius + 28)),
        max(185, 9 * max(len(p.signal) for p in points) + 30),
        max(175, 9 * max(len(p.display_marking) for p in points) + 30),
        max(176, 9 * max(len(p.contact) for p in points) + 30),
    )
    width = max(
        776,
        sum(columns) + 48,
        2 * ((right - left) * scale + 2 * radius + 98) + 48,
        (len(sheet.connector) + len(sheet.half) + len(sheet.part_number)) * 14 + 160,
    )
    return FaceLayout(sheet, radius, centers, width, (bottom - top) * scale + 2 * radius + 140, columns)
