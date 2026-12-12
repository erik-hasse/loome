from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import drawsvg as draw

from .._internal.endpoints import (
    ActiveWiring,
    active_connections,
    other_endpoint,
)
from ..harness import Harness
from ..layout.engine import MARGIN, LayoutResult, PinRowInfo
from ..model import (
    CircuitBreaker,
    Component,
    Fuse,
    GroundSymbol,
    Pin,
    ShieldDrainTerminal,
    ShieldGroup,
    Terminal,
    WireEndpoint,
)
from .assets import asset_text
from .builder import builder_context
from .colors import _wire_attrs, render_colors
from .context import build_render_context
from .primitives import (
    _CAN_TERM_BOX_CX,
    _CAN_TERM_SHIELD_SHIFT,
    _MONO_CHAR_W,
    _REMOTE_BOX_X,
    _SHIELD_LEFT_CX,
    _SHIELD_RIGHT_CX,
    _TERM_SYMBOL_W,
    _draw_bullet,
    _draw_can_term_box,
    _draw_connector_header,
    _draw_section_bg,
    _draw_shield_ovals,
    _draw_terminal,
    _remote_label,
)
from .remote_boxes import _draw_remote_box
from .shield_planning import (
    _build_shield_oval_plan,
    _drain_run_index,
    _ShieldOvalPlan,
    _split_contiguous,
    _target_key_for_pin,
    plan_remote_boxes,
)
from .terminal_wiring import draw_terminal_wiring, plan_terminal_wiring
from .wires import _DRAIN_PIN_COLOR, _draw_bullet_and_drop, _draw_pin_row


@dataclass
class _SharedTerminalPlan:
    terminal: Fuse | CircuitBreaker | GroundSymbol
    rows: list[PinRowInfo]


def _shared_terminal_plans(layout: LayoutResult, components: list[Component]) -> list[_SharedTerminalPlan]:
    """Collect direct legs that share one terminal within a contiguous layout group."""
    visible_component_ids = {id(component) for component in components}
    plans: list[_SharedTerminalPlan] = []
    for group in layout.pin_groups:
        grouped: dict[int, tuple[Fuse | CircuitBreaker | GroundSymbol, list[PinRowInfo]]] = {}
        for row in group.rows:
            if row.rect.h == 0 or row.segment is None or row.pin._component is None:
                continue
            if id(row.pin._component) not in visible_component_ids:
                continue
            remote = other_endpoint(row.segment, row.pin, row.class_pin)
            if not isinstance(remote, (Fuse, CircuitBreaker, GroundSymbol)) or (
                isinstance(remote, GroundSymbol) and (remote.local or remote.style == "open")
            ):
                continue
            if id(remote) not in grouped:
                grouped[id(remote)] = (remote, [])
            grouped[id(remote)][1].append(row)
        plans.extend(
            _SharedTerminalPlan(terminal, sorted(rows, key=lambda row: row.rect.y))
            for terminal, rows in grouped.values()
            if len(rows) > 1
        )
    return plans


def _draw_shared_terminal(
    dwg: draw.Drawing,
    plan: _SharedTerminalPlan,
    harness: Harness,
    min_term_cx: float,
    colored: bool,
    pin_shield_palette: dict,
) -> None:
    """Join several terminal legs and draw their terminal symbol and label once."""
    first = plan.rows[0]
    last = plan.rows[-1]
    top_cy = first.rect.y + first.rect.h / 2
    bottom_cy = last.rect.y + last.rect.h / 2
    symbol_cy = top_cy
    label = _remote_label(plan.terminal, first.class_pin, harness, local_pin=first.pin)
    term_cx = min_term_cx
    if term_cx <= 0:
        term_cx = first.wire_end_x - 4 - len(label) * _MONO_CHAR_W - _TERM_SYMBOL_W
    term_cx = max(term_cx, first.wire_start_x + 20)
    junction_x = term_cx - 20
    tail_end_x = term_cx if isinstance(plan.terminal, GroundSymbol) else term_cx - 12
    attrs = _wire_attrs(first.segment, pin_shield_palette, colored)

    dwg.append(draw.Line(junction_x, top_cy, junction_x, bottom_cy, **attrs))
    dwg.append(draw.Line(junction_x, symbol_cy, tail_end_x, symbol_cy, **attrs))
    _draw_terminal(dwg, plan.terminal, term_cx, symbol_cy)
    dwg.append(
        draw.Text(
            label,
            9,
            term_cx + 12,
            symbol_cy + 4,
            fill="#1e293b",
            font_family="ui-monospace, monospace",
        )
    )


def _compute_min_term_cx(layout: LayoutResult, harness: Harness) -> float:
    """Return the smallest terminal-symbol cx across all terminal connections.

    Scans both direct pin→terminal connections and pin→splice→terminal paths
    so all symbols align to the same column regardless of how they're reached.
    """
    min_cx = float("inf")

    def _check(label_text: str, wire_end_x: float) -> None:
        nonlocal min_cx
        cx = wire_end_x - 4 - len(label_text) * _MONO_CHAR_W - _TERM_SYMBOL_W
        min_cx = min(min_cx, cx)

    for group in layout.pin_groups:
        if group.target_key[0] != "terminal":
            continue
        for row in group.rows:
            use_pin = row.pin if row.pin._connections else row.class_pin
            if not row.connections:
                continue
            seg = row.connections[0]
            remote = other_endpoint(seg, use_pin, row.pin, row.class_pin)
            if not isinstance(remote, Terminal) or isinstance(remote, ShieldDrainTerminal):
                continue
            _check(_remote_label(remote, row.class_pin, harness), row.wire_end_x)

    if layout.pin_rows:
        wire_end_x = next(iter(layout.pin_rows.values())).wire_end_x
        for splice in harness.splice_nodes:
            for seg in active_connections(splice, layout.active_ids):
                remote = other_endpoint(seg, splice)
                if isinstance(remote, Terminal):
                    _check(remote.display_name(), wire_end_x)

    return min_cx if min_cx != float("inf") else 0


def _queue_pin_drain_connection(
    ctx,
    rows: list[PinRowInfo],
    run: list[PinRowInfo],
    endpoint: WireEndpoint | None,
    oval_x_offset: float,
    oval_bottom: float,
    pending_drain_src: list[tuple[float, float, float]],
    pending_drain_rem: list[tuple[float, float, tuple, Pin]],
    *,
    remote: bool,
) -> None:
    if not isinstance(endpoint, Pin):
        return
    wx_run = run[0].wire_start_x
    oval_x = wx_run + oval_x_offset
    if remote:
        pending_drain_rem.append((oval_x, oval_bottom, _target_key_for_pin(endpoint), endpoint))
        return
    drain_row = ctx.rows.primary_inst_row(endpoint)
    if drain_row is None:
        drain_row = next((row for row in rows if row.pin is endpoint or row.class_pin is endpoint), None)
    if drain_row is None:
        return
    pending_drain_src.append((oval_x, oval_bottom, drain_row.rect.y + drain_row.rect.h / 2))


def _draw_shield_plan_side(
    dwg,
    ctx,
    sg: ShieldGroup,
    rows: list[PinRowInfo],
    pending_drain_src: list[tuple[float, float, float]],
    pending_drain_rem: list[tuple[float, float, tuple, Pin]],
    *,
    mirrored: bool,
) -> None:
    runs = _split_contiguous(rows)
    left_endpoint = sg.drain_remote if mirrored else sg.drain
    right_endpoint = sg.drain if mirrored else sg.drain_remote
    left_run = _drain_run_index(runs, left_endpoint)
    right_run = _drain_run_index(runs, right_endpoint)
    term_shift = _CAN_TERM_SHIELD_SHIFT if any(row.pin._can_terminated for row in rows) else 0

    for i, run in enumerate(runs):
        _draw_shield_ovals(
            dwg,
            run,
            sg.label,
            drain=left_endpoint if i == left_run else None,
            drain_remote=right_endpoint if i == right_run else None,
            single_oval=sg.single_oval,
            x_offset=term_shift,
        )
        y_bot_run = max(row.rect.y + row.rect.h for row in run)
        oval_bottom = y_bot_run + 2
        if i == left_run:
            _queue_pin_drain_connection(
                ctx,
                rows,
                run,
                left_endpoint,
                _SHIELD_LEFT_CX + term_shift,
                oval_bottom,
                pending_drain_src,
                pending_drain_rem,
                remote=False,
            )
        if i == right_run:
            _queue_pin_drain_connection(
                ctx,
                rows,
                run,
                right_endpoint,
                _SHIELD_RIGHT_CX,
                oval_bottom,
                pending_drain_src,
                pending_drain_rem,
                remote=True,
            )


def _draw_shield_oval_plan(
    dwg,
    ctx,
    sg: ShieldGroup,
    plan: _ShieldOvalPlan,
    pending_drain_src: list[tuple[float, float, float]],
    pending_drain_rem: list[tuple[float, float, tuple, Pin]],
) -> None:
    for rows in plan.near_rows_by_inst.values():
        _draw_shield_plan_side(dwg, ctx, sg, rows, pending_drain_src, pending_drain_rem, mirrored=False)
    for rows in plan.far_rows_by_inst.values():
        _draw_shield_plan_side(dwg, ctx, sg, rows, pending_drain_src, pending_drain_rem, mirrored=True)


def _inject_scripts(
    output_path: str | Path,
    *,
    sticky: bool,
) -> None:
    p = Path(output_path)
    text = p.read_text(encoding="utf-8")
    tags: list[str] = []
    if sticky:
        tags.append('<script type="text/ecmascript"><![CDATA[\n' + asset_text("svg_sticky.js") + "]]></script>")
    if tags:
        p.write_text(text.replace("</svg>", "".join(tags) + "</svg>", 1), encoding="utf-8")


def render(
    harness: Harness,
    layout: LayoutResult,
    output_path: str | Path,
    colored: bool = True,
    component: Component | None = None,
    builder: bool = False,
) -> None:
    """Render the harness schematic to an SVG file.

    When *component* is provided only that component's section is drawn and the
    SVG canvas is sized to fit it — useful for per-component output.
    """
    graph = layout.active_ids.graph if isinstance(layout.active_ids, ActiveWiring) else harness.resolve()
    with builder_context(harness, builder), render_colors(graph):
        _draw_schematic(harness, layout, output_path, colored, component, builder)


def _draw_schematic(harness, layout, output_path, colored, component, builder):
    ctx = build_render_context(harness, layout)

    min_term_cx = _compute_min_term_cx(layout, harness)

    terminal_wiring = plan_terminal_wiring(harness, layout, colored) if component is None else None
    if component is not None:
        sect_rect = layout.section_rects[id(component)]
        vb_y = sect_rect.y - MARGIN
        vb_h = sect_rect.h + 2 * MARGIN
        dwg = draw.Drawing(layout.canvas_width, vb_h, origin=(0, vb_y))
        components_to_render = [component]
        bg = draw.Rectangle(0, vb_y, layout.canvas_width, vb_h, fill="white")
    else:
        canvas_width = terminal_wiring.canvas_width if terminal_wiring else layout.canvas_width
        canvas_height = terminal_wiring.canvas_height if terminal_wiring else layout.canvas_height
        dwg = draw.Drawing(canvas_width, canvas_height)
        components_to_render = [c for c in harness.components if c.render]
        bg = draw.Rectangle(0, 0, canvas_width, canvas_height, fill="white")

    shared_terminal_plans = _shared_terminal_plans(layout, components_to_render)
    shared_terminal_segment_ids = {
        id(row.segment) for plan in shared_terminal_plans for row in plan.rows if row.segment is not None
    }

    builder_css = " .wire--done { opacity: 0.22; } .builder-wire:hover { opacity: 0.65; }" if builder else ""
    dwg.append(draw.Raw(f"<style>{asset_text('schematic.css').strip()}{builder_css}</style>"))

    dwg.append(bg)

    jumper_stubs: dict[int, list] = {}  # id(seg) -> [seg, wire_x, bar_x, [cy, ...]]
    deferred_bullets: list[tuple[float, float]] = []  # (cx, cy) drawn after jumper bars

    for comp in components_to_render:
        sect_rect = layout.section_rects[id(comp)]
        _draw_section_bg(dwg, sect_rect, comp.label)

        def _draw_row_and_continuations(primary):
            sh = ctx.shield_for_row(primary)
            _draw_pin_row(
                dwg,
                primary,
                harness,
                sh,
                min_term_cx,
                colored,
                ctx.pin_shield_palette,
                jumper_stubs,
                shared_terminal_segment_ids,
            )
            for cont in primary.continuation_rows:
                csh = ctx.shield_for_row(cont)
                _draw_pin_row(
                    dwg,
                    cont,
                    harness,
                    csh,
                    min_term_cx,
                    colored,
                    ctx.pin_shield_palette,
                    jumper_stubs,
                    shared_terminal_segment_ids,
                )
            # Drop lines drawn now; bullet glyph deferred until after jumper bars.
            pos = _draw_bullet_and_drop(dwg, primary, colored=colored, pin_shield_palette=ctx.pin_shield_palette)
            if pos is not None:
                deferred_bullets.append(pos)

        for attr_name, inst_pin in comp._direct_pins.items():
            row_info = layout.pin_rows.get(id(inst_pin))
            if row_info is None:
                continue
            _draw_row_and_continuations(row_info)

        for conn_name, conn in comp._connectors.items():
            conn_rect = layout.connector_rects.get(id(conn))
            if conn_rect is None:
                continue
            _draw_connector_header(dwg, conn_rect, conn_name)

            for attr_name, inst_pin in vars(conn).items():
                if not isinstance(inst_pin, Pin):
                    continue
                row_info = layout.pin_rows.get(id(inst_pin))
                if row_info is None:
                    continue
                _draw_row_and_continuations(row_info)

        dwg.append(
            draw.Rectangle(
                sect_rect.x,
                sect_rect.y,
                sect_rect.w,
                sect_rect.h,
                rx=6,
                fill="none",
                stroke="#334155",
                stroke_width=2,
            )
        )

    shield_plans = [(sg, _build_shield_oval_plan(sg, ctx)) for sg in harness.shield_groups if not sg.cable_only]

    # Pending vertical connections drawn after remote boxes:
    #   source-side: (oval_x, oval_bottom, drain_pin_cy)
    #   remote-side: (oval_x, oval_bottom, target_key, drain_pin)
    pending_drain_src: list[tuple[float, float, float]] = []
    pending_drain_rem: list[tuple[float, float, tuple, Pin]] = []

    # ── shield ovals ────────────────────────────────────────────────────────
    for sg, plan in shield_plans:
        _draw_shield_oval_plan(dwg, ctx, sg, plan, pending_drain_src, pending_drain_rem)

    # ── jumper vertical bars ─────────────────────────────────────────────────
    for entry in jumper_stubs.values():
        seg, wx, bar_x, cys = entry
        if len(cys) == 2:
            attrs = _wire_attrs(seg, ctx.pin_shield_palette, colored)
            dwg.append(draw.Line(bar_x, min(cys), bar_x, max(cys), **attrs))

    # ── shared fuse / circuit-breaker junctions ─────────────────────────────
    for plan in shared_terminal_plans:
        _draw_shared_terminal(dwg, plan, harness, min_term_cx, colored, ctx.pin_shield_palette)

    # ── bullets (on top of jumper bars) ──────────────────────────────────────
    for bullet_cx, bullet_cy in deferred_bullets:
        _draw_bullet(dwg, bullet_cx, bullet_cy)

    # ── remote component boxes ───────────────────────────────────────────────
    rendered_pin_ids = ctx.rows.rendered_pin_ids
    for remote in plan_remote_boxes(layout, shield_plans):
        group = remote.group
        drain_cys = _draw_remote_box(
            dwg,
            group,
            harness,
            layout.remote_box_w,
            rendered_pin_ids,
            extra_drain_pins=remote.drain_pins or None,
        )
        # Draw the remote-side drain L-connections for this box.
        if drain_cys:
            box_x = group.rows[0].wire_start_x + _REMOTE_BOX_X
            for oval_x, oval_bottom, tkey, drain_pin in pending_drain_rem:
                if tkey != group.target_key:
                    continue
                idx = next((i for i, pin in enumerate(remote.drain_pins) if pin is drain_pin), None)
                if idx is not None and idx < len(drain_cys):
                    drain_cy = drain_cys[idx]
                    dwg.append(
                        draw.Line(oval_x, oval_bottom, oval_x, drain_cy, stroke=_DRAIN_PIN_COLOR, stroke_width=1.5)
                    )
                    dwg.append(draw.Line(oval_x, drain_cy, box_x, drain_cy, stroke=_DRAIN_PIN_COLOR, stroke_width=1.5))

    # ── source-side drain connections ────────────────────────────────────────
    for oval_x, oval_bottom, drain_cy in pending_drain_src:
        dwg.append(draw.Line(oval_x, oval_bottom, oval_x, drain_cy, stroke=_DRAIN_PIN_COLOR, stroke_width=1.5))

    # ── CAN TERM boxes ───────────────────────────────────────────────────────
    for comp in components_to_render:
        for conn in comp._connectors.values():
            term_rows = []
            for inst_pin in vars(conn).values():
                if isinstance(inst_pin, Pin) and inst_pin._can_terminated:
                    row = ctx.rows.primary_inst_row(inst_pin)
                    if row is not None:
                        term_rows.append(row)
            if len(term_rows) >= 2:
                wx = term_rows[0].wire_start_x
                y_top = min(r.rect.y for r in term_rows)
                y_bot = max(r.rect.y + r.rect.h for r in term_rows)
                _draw_can_term_box(dwg, wx + _CAN_TERM_BOX_CX, y_top, y_bot)

    if terminal_wiring is not None:
        draw_terminal_wiring(dwg, terminal_wiring, colored)

    dwg.save_svg(str(output_path))

    _inject_scripts(
        output_path,
        sticky=component is None and not builder,
    )
