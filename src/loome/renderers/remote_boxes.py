"""Shared pin links and remote connector boxes for schematic drawings."""

from __future__ import annotations

import re

import drawsvg as draw

from .._internal.endpoints import other_endpoint, pin_connector_name
from ..harness import Harness
from ..layout.engine import PIN_ROW_H, PinGroup
from ..model import Pin
from .builder import run_key_for_segment
from .can import can_row
from .primitives import (
    _REMOTE_BOX_PIN_NUM_W,
    _REMOTE_BOX_X,
    _pin_comp_label,
)


class _AnchorLink(draw.DrawingParentElement):
    TAG_NAME = "a"


def _can_neighbor_link_target(local_pin: Pin | None, harness: Harness) -> str | None:
    """Return the SVG element id of the neighbor's CAN row to scroll to, or None.

    For an L pin (next-direction row), the target is the neighbor's H row
    (which points back at us via its prev direction); for an H pin, the
    target is the neighbor's L row. This way clicking always lands on the
    row that names the device you came from.
    """
    if local_pin is None or harness is None:
        return None
    row = can_row(local_pin, harness)
    target_pin = row.target if row else None
    if not isinstance(target_pin, Pin) or target_pin._component is None:
        return None
    return _pin_row_id(target_pin)


def _pin_row_id(pin: Pin) -> str:
    """Return a stable SVG element ID for the left-side row of *pin*."""
    parts: list[str] = []
    if pin._component is not None:
        parts.append(pin._component.label)
    if pin._connector_class is not None:
        parts.append(pin_connector_name(pin))
    parts.append(str(pin.number))
    return "pr-" + re.sub(r"[^a-zA-Z0-9_-]", "_", "-".join(parts))


# ── remote component boxes ─────────────────────────────────────────────────


def _draw_remote_box(
    dwg: draw.Drawing,
    group: PinGroup,
    harness: Harness,
    remote_box_w: float,
    rendered_pin_ids: set[int] | None = None,
    extra_drain_pins: list[Pin] | None = None,
) -> list[float]:
    """Draw the remote component box and return the cy of each drain pin row (if any)."""
    rows = group.rows
    if not rows:
        return []

    wx = rows[0].wire_start_x
    y_top = rows[0].rect.y
    y_bot = rows[-1].rect.y + rows[-1].rect.h
    box_x = wx + _REMOTE_BOX_X
    drain_rows_h = len(extra_drain_pins) * PIN_ROW_H if extra_drain_pins else 0
    box_h = y_bot - y_top + drain_rows_h
    box_w = remote_box_w

    comp_label = ""
    conn_name = ""
    row_remotes: list[Pin | None] = []

    for row in rows:
        use_pin = row.pin if row.pin._connections else row.class_pin
        rpin: Pin | None = None
        # Per-leg row knows its segment directly. Fall back to first connection.
        seg = row.segment if row.segment is not None else (row.connections[0] if row.connections else None)
        if seg is not None:
            remote = other_endpoint(seg, use_pin, row.pin, row.class_pin)
            if isinstance(remote, Pin):
                rpin = remote
                if not comp_label:
                    comp_label = _pin_comp_label(remote, harness)
                if not conn_name and remote._connector_class is not None:
                    conn_name = pin_connector_name(remote)
        row_remotes.append(rpin)

    if not any(p is not None for p in row_remotes):
        return []

    header = comp_label
    if conn_name:
        header += f" · {conn_name}"
    if header:
        dwg.append(
            draw.Text(
                header,
                8,
                box_x + 4,
                y_top - 3,
                fill="#1e3a5f",
                font_weight="bold",
                font_family="ui-monospace, monospace",
            )
        )

    dwg.append(
        draw.Rectangle(
            box_x,
            y_top,
            box_w,
            box_h,
            rx=3,
            fill="#eff6ff",
            stroke="#93c5fd",
            stroke_width=1,
        )
    )
    dwg.append(
        draw.Line(
            box_x + _REMOTE_BOX_PIN_NUM_W,
            y_top,
            box_x + _REMOTE_BOX_PIN_NUM_W,
            y_bot + drain_rows_h,
            stroke="#93c5fd",
            stroke_width=0.5,
        )
    )

    for i, (row, rpin) in enumerate(zip(rows, row_remotes)):
        cy = row.rect.y + row.rect.h / 2
        if rpin is not None:
            dwg.append(
                draw.Text(
                    str(rpin.number),
                    10,
                    box_x + _REMOTE_BOX_PIN_NUM_W / 2,
                    cy + 4,
                    text_anchor="middle",
                    fill="#64748b",
                    font_family="ui-monospace, monospace",
                )
            )
            dwg.append(
                draw.Text(
                    rpin.signal_name,
                    9,
                    box_x + _REMOTE_BOX_PIN_NUM_W + 5,
                    cy + 4,
                    fill="#1e293b",
                    font_family="ui-monospace, monospace",
                )
            )
            if rendered_pin_ids is None or id(rpin) in rendered_pin_ids:
                target_id = _pin_row_id(rpin)
                seg = row.segment
                if seg is None:
                    seg = row.connections[0] if row.connections else None
                run_key = run_key_for_segment(harness, seg, row.pin) if seg is not None else None
                link = _AnchorLink(
                    href=f"#{target_id}",
                    target="_self",
                    **{"class": "pin-link"},
                )
                link.append(
                    draw.Rectangle(
                        box_x,
                        row.rect.y,
                        box_w,
                        row.rect.h,
                        fill="none",
                        **({"data-seg-id": run_key, "class": "builder-wire"} if run_key is not None else {}),
                        **{"pointer-events": "all"},
                    )
                )
                dwg.append(link)
        if i < len(rows) - 1:
            div_y = row.rect.y + row.rect.h
            dwg.append(
                draw.Line(
                    box_x,
                    div_y,
                    box_x + box_w,
                    div_y,
                    stroke="#bfdbfe",
                    stroke_width=0.5,
                )
            )

    # Drain pin rows at the bottom.
    drain_cys: list[float] = []
    if extra_drain_pins:
        dwg.append(draw.Line(box_x, y_bot, box_x + box_w, y_bot, stroke="#bfdbfe", stroke_width=0.5))
        for j, dp in enumerate(extra_drain_pins):
            row_y = y_bot + j * PIN_ROW_H
            cy_dp = row_y + PIN_ROW_H / 2
            drain_cys.append(cy_dp)
            dwg.append(
                draw.Text(
                    str(dp.number),
                    10,
                    box_x + _REMOTE_BOX_PIN_NUM_W / 2,
                    cy_dp + 4,
                    text_anchor="middle",
                    fill="#64748b",
                    font_family="ui-monospace, monospace",
                )
            )
            dwg.append(
                draw.Text(
                    dp.signal_name,
                    9,
                    box_x + _REMOTE_BOX_PIN_NUM_W + 5,
                    cy_dp + 4,
                    fill="#1e293b",
                    font_family="ui-monospace, monospace",
                )
            )
            if rendered_pin_ids is None or id(dp) in rendered_pin_ids:
                target_id = _pin_row_id(dp)
                link = _AnchorLink(href=f"#{target_id}", target="_self", **{"class": "pin-link"})
                link.append(
                    draw.Rectangle(
                        box_x,
                        row_y,
                        box_w,
                        PIN_ROW_H,
                        fill="none",
                        **{"pointer-events": "all"},
                    )
                )
                dwg.append(link)
            if j < len(extra_drain_pins) - 1:
                dwg.append(
                    draw.Line(
                        box_x,
                        row_y + PIN_ROW_H,
                        box_x + box_w,
                        row_y + PIN_ROW_H,
                        stroke="#bfdbfe",
                        stroke_width=0.5,
                    )
                )
    return drain_cys
