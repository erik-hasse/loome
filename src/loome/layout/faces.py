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
    box_height: float
    second_row: float


def layout_face(sheet: FaceSheet) -> FaceLayout:
    points = sheet.positions
    left, right = min(p.x for p in points), max(p.x for p in points)
    top, bottom = min(p.y for p in points), max(p.y for p in points)
    pitch = min((hypot(a.x - b.x, a.y - b.y) for a, b in combinations(points, 2)), default=1)
    radius = max(14, 4 + 5 * max(len(p.number) for p in points))
    scale = (2 * radius + 10) / pitch
    centers = tuple((((p.x - left) - (right - p.x)) * scale / 2, (p.y - top) * scale) for p in points)
    columns = (
        max(84, int(2 * radius + 28)),
        max(175, 8 * max(len(p.signal) for p in points) + 30),
        max(175, 9 * max(len(p.display_marking) for p in points) + 30),
        max(149, 9 * max(len(p.contact) for p in points) + 30),
    )
    # A dense insert gets a full row per view without widening every other sheet.
    box_width = (right - left) * scale + 2 * radius + 56
    box_height = (bottom - top) * scale + 2 * radius + 40
    stacked = 2 * (box_width + 40) > 920
    second_row = box_height + 64 if stacked else 0
    width = max(
        776,
        sum(columns) + 48,
        box_width + 48 if stacked else 2 * (box_width + 40),
        (len(sheet.connector) + len(sheet.half) + len(sheet.part_number)) * 12 + 100,
    )
    return FaceLayout(sheet, radius, centers, width, box_height + 100 + second_row, columns, box_height, second_row)
