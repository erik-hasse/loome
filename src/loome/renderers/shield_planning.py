"""Plan shield rows and remote drain rows before drawing a schematic."""

from __future__ import annotations

from dataclasses import dataclass, field

from .._internal.endpoints import active_connections, component_key_for_pin, connector_key_for_pin, other_endpoint
from .._internal.shields import segment_shield_for_endpoint
from ..layout.engine import LayoutResult, PinGroup, PinRowInfo
from ..model import Pin, ShieldGroup, SpliceNode, WireEndpoint, WireSegment
from .context import RenderContext


def _split_contiguous(rows: list[PinRowInfo]) -> list[list[PinRowInfo]]:
    """Partition rows into vertically-contiguous runs.

    The layout engine inserts GROUP_GAP (14px) between pin groups that target
    different remotes; within a group, adjacent rows abut at 0px. Splitting on
    any gap > 1px keeps same-group rows together and breaks on group boundaries
    so a shield spanning multiple groups draws one oval per run instead of a
    single oval that swallows the rows in between.
    """
    ordered = sorted(rows, key=lambda r: r.rect.y)
    runs: list[list[PinRowInfo]] = []
    for r in ordered:
        if not runs:
            runs.append([r])
            continue
        last = runs[-1][-1]
        gap = r.rect.y - (last.rect.y + last.rect.h)
        # Same shield group → keep in one run regardless of small layout gaps
        # (header room between shield-mates targeting different components).
        same_shield = (
            r.segment is not None
            and last.segment is not None
            and r.segment.shield_group is not None
            and r.segment.shield_group is last.segment.shield_group
        )
        if gap <= 1.0 or (same_shield and gap <= 30.0):
            runs[-1].append(r)
        else:
            runs.append([r])
    return runs


def _drain_run_index(runs: list[list[PinRowInfo]], drain_endpoint: WireEndpoint | None) -> int:
    """Return the index of the run that should carry the drain triangle.

    If the drain is a Pin, place the triangle on the run containing that pin.
    Otherwise (Terminal / GroundSymbol / None), place it on the last run so the
    triangle hangs below the bottom of the shield bundle.
    """
    if isinstance(drain_endpoint, Pin):
        for i, run in enumerate(runs):
            for ri in run:
                if ri.pin is drain_endpoint or ri.class_pin is drain_endpoint:
                    return i
    return len(runs) - 1 if runs else 0


@dataclass
class _ShieldOvalPlan:
    """Rows normalized by shield view before SVG oval drawing.

    ``near`` rows use the shield's natural orientation: ``drain`` at the left
    oval and ``drain_remote`` at the right oval. ``far`` rows mirror that view
    for the other side of a cable.
    """

    near_rows_by_inst: dict[int, list[PinRowInfo]] = field(default_factory=dict)
    far_rows_by_inst: dict[int, list[PinRowInfo]] = field(default_factory=dict)


def _pin_instance_key(pin: Pin) -> int:
    return id(pin._component) if pin._component is not None else id(pin)


def _add_plan_row(rows_by_inst: dict[int, list[PinRowInfo]], row: PinRowInfo | None, key: int | None = None) -> None:
    if row is None:
        return
    bucket = rows_by_inst.setdefault(key if key is not None else _pin_instance_key(row.pin), [])
    if row not in bucket:
        bucket.append(row)


def _rows_for_pin_endpoint(ctx: RenderContext, seg: WireSegment, endpoint: Pin) -> list[PinRowInfo]:
    seg_rows = ctx.rows.rows_for_segment(seg)
    matched = [ri for ri in seg_rows if ri.pin is endpoint or ri.class_pin is endpoint]
    if matched:
        return matched
    return [
        row
        for row in (*ctx.rows.rows_for_class_pin(endpoint), *ctx.rows.rows_for_inst_pin(endpoint))
        if any(connection is seg for connection in row.connections)
    ]


def _upstream_rows_for_splice(ctx: RenderContext, splice: SpliceNode, shielded_seg: WireSegment) -> list[PinRowInfo]:
    rows: list[PinRowInfo] = []
    for other_seg in active_connections(splice, ctx.active_ids):
        if other_seg is shielded_seg:
            continue
        other_ep = other_endpoint(other_seg, splice)
        if not isinstance(other_ep, Pin):
            continue
        up_rows = [ri for ri in ctx.rows.rows_for_inst_pin(other_ep) if ri.segment is other_seg]
        rows.extend(up_rows or ctx.rows.rows_for_inst_pin(other_ep))
    return rows


def _collect_segment_owned_shield_rows(sg: ShieldGroup, ctx: RenderContext, plan: _ShieldOvalPlan) -> None:
    """Adapt ``with Shield(...)`` segment ownership into a normalized oval plan."""

    for seg in sg.segments:
        if ctx.active_ids is not None and id(seg) not in ctx.active_ids:
            continue
        for endpoint, target in ((seg.end_a, plan.near_rows_by_inst), (seg.end_b, plan.far_rows_by_inst)):
            if isinstance(endpoint, Pin):
                for row in _rows_for_pin_endpoint(ctx, seg, endpoint):
                    _add_plan_row(target, row)
            elif isinstance(endpoint, SpliceNode):
                for row in _upstream_rows_for_splice(ctx, endpoint, seg):
                    _add_plan_row(target, row)


def _row_connections(row: PinRowInfo) -> list[WireSegment]:
    if row.segment is not None:
        return [row.segment]
    return row.connections


def _row_covered_by_other_segment_shield(row: PinRowInfo, sg: ShieldGroup) -> bool:
    connections = _row_connections(row)
    return bool(connections) and all(
        seg.shield_group is not None and seg.shield_group is not sg and seg.shield_group.segments for seg in connections
    )


def _row_endpoint_owns_shield(row: PinRowInfo, class_pin: Pin, sg: ShieldGroup) -> bool:
    connections = _row_connections(row)
    use_pin = row.pin if row.pin._connections else class_pin
    return any(segment_shield_for_endpoint(seg, use_pin, row.class_pin) is sg for seg in connections)


def _rows_for_shield_pin(pin: Pin, ctx: RenderContext) -> list[PinRowInfo]:
    rows: list[PinRowInfo] = []
    for row in [*ctx.rows.rows_for_class_pin(pin), *ctx.rows.rows_for_inst_pin(pin)]:
        if row not in rows:
            rows.append(row)
    return rows


def _endpoint_owned_source_rows(sg: ShieldGroup, ctx: RenderContext) -> dict[int, list[PinRowInfo]]:
    """Rows where pins carry ``sg`` directly, filtered to real multi-pin cables."""

    rows_by_inst: dict[int, list[PinRowInfo]] = {}
    for pin in sg.pins:
        for row in _rows_for_shield_pin(pin, ctx):
            if not row.connections:
                continue
            if not _row_endpoint_owns_shield(row, pin, sg):
                continue
            if _row_covered_by_other_segment_shield(row, sg):
                continue
            _add_plan_row(rows_by_inst, row)

    return {inst_key: rows for inst_key, rows in rows_by_inst.items() if len({id(row.class_pin) for row in rows}) >= 2}


def _collect_endpoint_remote_rows(
    sg: ShieldGroup, ctx: RenderContext, source_rows_by_inst: dict[int, list[PinRowInfo]], plan: _ShieldOvalPlan
) -> None:
    included_inst_pins: set[int] = {id(row.pin) for rows in source_rows_by_inst.values() for row in rows}

    def _add_remote_for_source(src_pin: Pin, source_key: int) -> None:
        for seg in active_connections(src_pin, ctx.active_ids):
            if seg.shield_group is not None and seg.shield_group is not sg:
                continue
            remote = other_endpoint(seg, src_pin)
            if not isinstance(remote, Pin):
                continue
            if remote.shield_group is not None:
                continue
            _add_plan_row(plan.far_rows_by_inst, ctx.rows.row_for_pin(remote), source_key)

    for pin in sg.pins:
        if pin._connections:
            _add_remote_for_source(pin, id(sg))
        for row in _rows_for_shield_pin(pin, ctx):
            if id(row.pin) not in included_inst_pins:
                continue
            _add_remote_for_source(row.pin, _pin_instance_key(row.pin))


def _collect_endpoint_owned_shield_rows(sg: ShieldGroup, ctx: RenderContext, plan: _ShieldOvalPlan) -> None:
    """Adapt port/class-body pin ownership into a normalized oval plan."""

    source_rows_by_inst = _endpoint_owned_source_rows(sg, ctx)
    for inst_key, rows in source_rows_by_inst.items():
        for row in rows:
            _add_plan_row(plan.near_rows_by_inst, row, inst_key)
    _collect_endpoint_remote_rows(sg, ctx, source_rows_by_inst, plan)


def _build_shield_oval_plan(sg: ShieldGroup, ctx: RenderContext) -> _ShieldOvalPlan:
    plan = _ShieldOvalPlan()
    _collect_segment_owned_shield_rows(sg, ctx, plan)
    _collect_endpoint_owned_shield_rows(sg, ctx, plan)
    return plan


def _component_keys_for_plan(plan: _ShieldOvalPlan) -> set[int]:
    return {
        component_key_for_pin(row.pin)
        for rows_by_inst in (plan.near_rows_by_inst, plan.far_rows_by_inst)
        for rows in rows_by_inst.values()
        for row in rows
    }


def _target_key_for_pin(pin: Pin) -> tuple:
    return ("component", component_key_for_pin(pin), connector_key_for_pin(pin))


@dataclass
class RemoteBoxPlan:
    group: PinGroup
    drain_pins: list[Pin]


def plan_remote_boxes(
    layout: LayoutResult, shield_plans: list[tuple[ShieldGroup, _ShieldOvalPlan]]
) -> list[RemoteBoxPlan]:
    """Give each remote box only the extra drain rows its local component uses."""
    drains_for_pair: dict[tuple[int, tuple], list[tuple[Pin, ShieldGroup]]] = {}
    for shield, plan in shield_plans:
        local_components = _component_keys_for_plan(plan)
        for drain in (shield.drain, shield.drain_remote):
            if not isinstance(drain, Pin):
                continue
            remote = _target_key_for_pin(drain)
            for local in local_components:
                if local == component_key_for_pin(drain):
                    continue
                drains = drains_for_pair.setdefault((local, remote), [])
                if not any(pin is drain and owner is shield for pin, owner in drains):
                    drains.append((drain, shield))

    boxes = []
    for group in layout.pin_groups:
        if group.target_key[0] != "component" or not group.rows:
            continue
        local_pin = group.rows[0].pin
        local = component_key_for_pin(local_pin) if isinstance(local_pin, Pin) else id(local_pin)
        drains = drains_for_pair.get((local, group.target_key), [])
        boxes.append(RemoteBoxPlan(group, [pin for pin, _ in drains]))
    return boxes
