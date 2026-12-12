"""Draw both views of each connector half with a common top reference."""

import drawsvg as draw

from ..faces import FaceSheet
from ..layout.faces import layout_face

_INK = "#122c41"
_TEAL = "#006862"
_MUTED = "#465f72"


def render_faces_svg(sheets: list[FaceSheet]) -> str:
    layouts = [layout_face(sheet) for sheet in sheets]
    width = max(layout.width for layout in layouts)
    heights = [layout.height + 82 + 27 * len(layout.sheet.positions) for layout in layouts]
    canvas = draw.Drawing(width, sum(heights), style="max-width:100%;height:auto")
    canvas.append(draw.Rectangle(0, 0, width, sum(heights), fill="#ffffff"))

    def text(value, x, y, size=13, color=_INK, *, bold=False, anchor="start", mono=False):
        canvas.append(
            draw.Text(
                value,
                size,
                x,
                y,
                fill=color,
                text_anchor=anchor,
                font_family="monospace" if mono else "sans-serif",
                font_weight="bold" if bold else "normal",
            )
        )

    y = 0
    for layout, height in zip(layouts, heights, strict=True):
        sheet = layout.sheet
        canvas.append(draw.Rectangle(0, y, width, 59, fill=_INK))
        text(f"{sheet.connector}   /   {sheet.half}", 24, y + 26, 19, "white", bold=True)
        text("KEY UP   ·   SCHEMATIC   ·   NOT TO SCALE", 24, y + 45, 10, "#b5d8de", bold=True)
        if sheet.part_number:
            text(sheet.part_number, width - 24, y + 34, 15, "white", anchor="end", mono=True)
        offset = 0 if layout.second_row else width / 4
        for direction, title, dy_view in ((1, "Mating face", 0), (-1, "Wire entry", layout.second_row)):
            cx = width / 2 - direction * offset
            text(title, cx, y + dy_view + 88, 16, anchor="middle", bold=True)
            box_w = 2 * (max(abs(x) for x, _ in layout.centers) + layout.radius + 28)
            box_h = layout.box_height
            top = y + dy_view + 115
            canvas.append(draw.Rectangle(cx - 17, top - 11, 34, 13, rx=3, fill=_INK))
            canvas.append(
                draw.Rectangle(cx - box_w / 2, top, box_w, box_h, rx=16, stroke=_INK, stroke_width=2, fill="#f4f8fa")
            )
            for pin, (dx, dy) in zip(sheet.positions, layout.centers, strict=True):
                x = cx + direction * dx
                cy = top + 20 + layout.radius + dy
                fill, stroke, ink = {
                    "wired": (_TEAL, _TEAL, "white"),
                    "unused": ("white", "#8396a4", _MUTED),
                    "reserved": ("#fff3d5", "#a76207", "#834600"),
                }[pin.status]
                canvas.append(draw.Circle(x, cy, layout.radius, fill=fill, stroke=stroke, stroke_width=1.6))
                text(pin.number, x, cy + 5, 14, ink, anchor="middle", mono=True, bold=True)
        table = y + layout.height + 33
        xs = [34 + sum(layout.columns[:i]) for i in range(4)]
        canvas.append(draw.Rectangle(24, table, width - 48, 26, fill="#dae7ec"))
        for x, heading in zip(xs, ("CAVITY", "SIGNAL", "MARKING / STATUS", "CONTACT TYPE"), strict=True):
            text(heading, x, table + 18, 11, bold=True)
        for i, pin in enumerate(sheet.positions):
            row = table + 26 + i * 27
            if i % 2 == 0:
                canvas.append(draw.Rectangle(24, row, width - 48, 27, fill="#f3f7f9"))
            color = {"wired": _TEAL, "unused": _MUTED, "reserved": "#834600"}[pin.status]
            values = (
                pin.number,
                pin.signal or "—",
                pin.display_marking,
                pin.contact or "—",
            )
            for j, (x, value) in enumerate(zip(xs, values, strict=True)):
                text(value, x, row + 18, 13, color if j in (0, 2) else _INK, mono=j != 1, bold=j == 0)
        y += height
    return canvas.as_svg()
