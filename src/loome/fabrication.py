"""Physical wires and cables shared by inventory, cut lists and the builder."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from natsort import natsort_keygen

from ._internal.endpoints import endpoint_label as _endpoint_label
from ._internal.endpoints import is_local_segment as _is_local_segment
from ._internal.shields import (
    bucket_segments_by_component_pair,
    segment_touches_single_oval_shield,
    segments_for_shield,
)
from ._internal.systems import resolve_system as _resolve_system
from .buses import routed_length
from .disconnects import DisconnectPin
from .model import (
    Pin,
    ShieldGroup,
    WireSegment,
)

if TYPE_CHECKING:
    from .harness import Harness, ResolvedGraph


_natsort_key = natsort_keygen()


@dataclass
class WireRun:
    wire_id: str
    gauge: int | str
    color: str
    length: float | None
    from_label: str
    to_label: str
    system: str = ""


@dataclass
class CableRun:
    cable_id: str
    conductors: int
    gauge: int | str
    color: str
    length: float | None
    from_label: str
    to_label: str
    has_drain: bool
    system: str = ""
    marked: bool = True


@dataclass
class DisconnectPinRow:
    pin: str
    signal_name: str
    wire_id: str
    gauge: int | str
    color: str
    from_label: str
    to_label: str


@dataclass
class DisconnectEntry:
    id: str
    label: str
    part_number: str
    pins: list[DisconnectPinRow]


@dataclass(frozen=True)
class RunIdentity:
    base_id: str
    suffix: str = ""

    @property
    def side(self) -> str:
        return self.suffix[-1].upper() if self.suffix.endswith(("-a", "-b")) else ""


@dataclass
class FabricationPlan:
    graph: ResolvedGraph
    wires: list[WireRun]
    cables: list[CableRun]
    disconnects: list[DisconnectEntry]
    identities: dict[str, RunIdentity]
    segment_labels: dict[int, tuple[str, ...]]

    def labels_for_segment(self, segment: WireSegment) -> tuple[str, ...]:
        """Physical IDs in endpoint order. Local and synthetic CAN stubs have no direct run."""
        return self.segment_labels.get(id(segment), ())

    def runs(self):
        for row in self.wires:
            yield row.wire_id, row
        for row in self.cables:
            yield row.cable_id, row


def _disconnect_pin_label(dpin: DisconnectPin) -> str:
    disc = dpin._disconnect
    base = f"{disc.id}:{dpin.number}" if disc is not None else f"DC?:{dpin.number}"
    return f"{base} ({dpin.signal_name})" if dpin.signal_name else base


def _segments_for_shield(sg: ShieldGroup, all_segments: list[WireSegment]) -> list[WireSegment]:
    return segments_for_shield(sg, all_segments)


def _bucket_by_instance_pair(segments: list[WireSegment]) -> list[list[WireSegment]]:
    """Group segments by (component_a, component_b) so each device-pair is one cable."""
    return bucket_segments_by_component_pair(segments)


def _dominant(values: list, mixed: str = "mixed"):
    nonempty = [v for v in values if v != "" and v is not None]
    if not nonempty:
        return ""
    first = nonempty[0]
    if all(v == first for v in nonempty):
        return first
    return mixed


def _component_label(seg: WireSegment) -> str:
    for ep in (seg.end_b, seg.end_a):
        if isinstance(ep, Pin) and ep._component is not None:
            return ep._component.label
    return ""


def _connector_label(conn) -> str:
    comp = getattr(conn, "_component", None)
    name = getattr(conn, "_connector_name", "")
    if comp is not None:
        return f"{comp.label}.{name}" if name else comp.label
    return name or repr(conn)


def _can_pin_gauge(devices, all_segments: list[WireSegment]) -> int | str:
    """Pick a gauge for a CAN cable from any segment that touches any CAN pin
    on any of the given devices."""
    pin_ids: set[int] = set()
    for dev in devices:
        for pv in vars(dev).values():
            if isinstance(pv, Pin) and pv.shield_group is not None and pv.shield_group.single_oval:
                pin_ids.add(id(pv))
        for c in type(dev).__mro__:
            if isinstance(c, type) and hasattr(c, "__mro__"):
                for pv in vars(c).values():
                    if isinstance(pv, Pin) and pv.shield_group is not None and pv.shield_group.single_oval:
                        pin_ids.add(id(pv))
    for seg in all_segments:
        if (isinstance(seg.end_a, Pin) and id(seg.end_a) in pin_ids) or (
            isinstance(seg.end_b, Pin) and id(seg.end_b) in pin_ids
        ):
            return seg.gauge
    return ""


def _segment_system(seg: WireSegment, harness: "Harness") -> str:
    return _resolve_system(seg, harness.default_system) or ""


def _shield_system(segs: list[WireSegment], harness: "Harness") -> str:
    for s in segs:
        sys = _resolve_system(s, None)
        if sys:
            return sys
    return harness.default_system or ""


def plan_fabrication(
    harness: "Harness",
    *,
    graph: ResolvedGraph | None = None,
    segment_ids: dict[int, str] | None = None,
    shield_ids: dict[int, str] | None = None,
    can_pair_ids: dict[tuple[int, int, int], str] | None = None,
) -> FabricationPlan:
    def segment_id(seg: WireSegment) -> str:
        return segment_ids.get(id(seg), "") if segment_ids is not None else seg.wire_id

    def shield_id(shield: ShieldGroup) -> str:
        assigned = shield_ids.get(id(shield), "") if shield_ids is not None else getattr(shield, "wire_id", "")
        return assigned or shield.label.strip()

    if can_pair_ids is None:
        can_pair_ids = getattr(harness, "_can_pair_ids", {}) or {}
    validate_labels = segment_ids is not None or getattr(harness, "_wire_id_assignment", None) is not None
    identities = {}
    segment_labels = {}
    wires: list[WireRun] = []

    graph = graph or harness.resolve()
    all_segments = list(graph.segments)

    shielded_cables: list[CableRun] = []
    shielded_seg_ids: set[int] = set()
    sg_to_rows: dict[int, list[CableRun]] = {}
    sc_counter = 0

    # Mark every segment touching a CAN-bus pin (shield_group.single_oval=True)
    # as shielded so it disappears from the per-conductor Wires section, whether
    # or not the port appears on a CanBusLine. CAN pins auto-connect to a shared
    # off-page ref; that plumbing isn't a real wire.
    for seg in all_segments:
        if segment_touches_single_oval_shield(seg):
            shielded_seg_ids.add(id(seg))
    can_disc_cables: dict[tuple[int, int], list[CableRun]] = {}
    can_disc_base_ids: dict[tuple[int, int], list[str]] = {}
    for cbl in harness.can_buses:
        gauge = _can_pin_gauge(cbl.devices, all_segments)

        pair_disc = {}
        for disc in harness.disconnects:
            for pin in disc._pins.values():
                if pin._can_bus is cbl and pin._can_pair is not None:
                    if pair_disc.setdefault(pin._can_pair, disc) is not disc:
                        raise ValueError(f"Multiple disconnects on the same CAN hop in {cbl.name!r}")

        for i, (dev_a, dev_b) in enumerate(zip(cbl.devices, cbl.devices[1:]), start=1):
            length = routed_length(harness, dev_a, dev_b)
            base_id = can_pair_ids.get((id(cbl), id(dev_a), id(dev_b))) or f"{cbl.name}-{i}"
            disc = pair_disc.get((id(dev_a), id(dev_b)))
            from_lbl = _connector_label(dev_a)
            to_lbl = _connector_label(dev_b)
            cable_sys = "CAN"
            if disc is None:
                shielded_cables.append(
                    CableRun(
                        cable_id=base_id,
                        conductors=2,
                        gauge=gauge,
                        color="W",
                        length=length,
                        from_label=from_lbl,
                        to_label=to_lbl,
                        has_drain=True,
                        system=cable_sys,
                    )
                )
            else:
                disc_label = disc.label or disc.id
                row_a = CableRun(
                    cable_id=f"{base_id}A",
                    conductors=2,
                    gauge=gauge,
                    color="W",
                    length=routed_length(harness, dev_a, disc),
                    from_label=from_lbl,
                    to_label=disc_label,
                    has_drain=True,
                    system=cable_sys,
                )
                row_b = CableRun(
                    cable_id=f"{base_id}B",
                    conductors=2,
                    gauge=gauge,
                    color="W",
                    length=routed_length(harness, dev_b, disc),
                    from_label=disc_label,
                    to_label=to_lbl,
                    has_drain=True,
                    system=cable_sys,
                )
                identities[row_a.cable_id] = RunIdentity(base_id, "-a")
                identities[row_b.cable_id] = RunIdentity(base_id, "-b")
                shielded_cables.extend([row_a, row_b])
                can_disc_cables.setdefault((id(disc), id(cbl)), []).extend([row_a, row_b])
                can_disc_base_ids.setdefault((id(disc), id(cbl)), []).append(base_id)

    seen_sgs: set[int] = set()
    for sg in harness.shield_groups:
        if id(sg) in seen_sgs:
            continue
        seen_sgs.add(id(sg))
        if sg.single_oval:
            continue
        segs = _segments_for_shield(sg, all_segments)
        if not segs:
            continue
        buckets = _bucket_by_instance_pair(segs)
        rows_for_sg: list[CableRun] = []
        # The wire_id is assigned to the ShieldGroup (and its members) by
        # wire_ids.assign_wire_ids; fall back to the legacy synthetic id only
        # if no assignment ran (e.g. tests that bypass the CLI).
        canonical_id = shield_id(sg)
        for index, bucket in enumerate(buckets, 1):
            for seg in bucket:
                shielded_seg_ids.add(id(seg))
            if canonical_id:
                cable_id = canonical_id
                if len(buckets) > 1:
                    cable_id = f"{canonical_id}@{_component_label(bucket[0])}"
            else:
                sc_counter += 1
                cable_id = f"SC-{sc_counter}"
            identity = RunIdentity(canonical_id or cable_id, f"-c{index}" if len(buckets) > 1 else "")
            gauges = [s.gauge for s in bucket]
            colors = [s.color for s in bucket]
            row = CableRun(
                cable_id=cable_id,
                conductors=len(bucket),
                gauge=_dominant(gauges),
                color=_dominant(colors) or "W",
                length=harness.resolved_length(bucket[0]),
                from_label=_endpoint_label(bucket[0].end_a),
                to_label=_endpoint_label(bucket[0].end_b),
                has_drain=sg.drain is not None or sg.drain_remote is not None,
                system=_shield_system(bucket, harness),
                marked=sg.marked,
            )
            rows_for_sg.append(row)
            pins = [seg.disconnect_pin for seg in bucket]
            if not any(pins):
                identities[cable_id] = identity
                shielded_cables.append(row)
                labels = (cable_id,)
            else:
                pin = pins[0]
                if not pin or not pin._disconnect or any(not p or p._disconnect is not pin._disconnect for p in pins):
                    raise ValueError(f"Cable {cable_id!r} has inconsistent disconnect coverage")
                disc = pin._disconnect
                disc_name = disc.label or disc.id
                lengths = harness.resolved_sides(bucket[0]) or (None, None)
                labels = (cable_id + "A", cable_id + "B")
                for label, length, start, end in (
                    (labels[0], lengths[0], row.from_label, disc_name),
                    (labels[1], lengths[1], disc_name, row.to_label),
                ):
                    identities[label] = RunIdentity(identity.base_id, identity.suffix + "-" + label[-1].lower())
                    shielded_cables.append(replace(row, cable_id=label, length=length, from_label=start, to_label=end))
            for segment in bucket:
                # A cable has one physical orientation even when a return
                # conductor was declared in the opposite direction.
                start = getattr(bucket[0].end_a, "_component", None)
                end = getattr(bucket[0].end_b, "_component", None)
                reversed_pair = start is not end and getattr(segment.end_a, "_component", None) is end
                segment_labels[id(segment)] = labels[::-1] if reversed_pair else labels
        sg_to_rows[id(sg)] = rows_for_sg

    for seg in all_segments:
        if id(seg) in shielded_seg_ids:
            continue
        if _is_local_segment(seg):
            continue
        wid = segment_id(seg) or f"{seg.gauge}{seg.effective_color or '-'}-?"
        color = seg.effective_color
        seg_sys = _segment_system(seg, harness)

        if seg.disconnect_pin is not None and seg.disconnect_pin._can_bus is None:
            segment_labels[id(seg)] = (wid + "A", wid + "B")
            sides = harness.resolved_sides(seg) or (None, None)
            len_a, len_b = sides
            disc_label = _disconnect_pin_label(seg.disconnect_pin)
            row_pairs = [
                (f"{wid}A", len_a, _endpoint_label(seg.end_a), disc_label),
                (f"{wid}B", len_b, disc_label, _endpoint_label(seg.end_b)),
            ]
            for row_wid, length, from_label, to_label in row_pairs:
                identities[row_wid] = RunIdentity(wid, "-" + row_wid[-1].lower())
                wires.append(
                    WireRun(
                        wire_id=row_wid,
                        gauge=seg.gauge,
                        color=color,
                        length=length,
                        from_label=from_label,
                        to_label=to_label,
                        system=seg_sys,
                    )
                )
            continue

        segment_labels[id(seg)] = (wid,)
        length = harness.resolved_length(seg)
        wires.append(
            WireRun(
                wire_id=wid,
                gauge=seg.gauge,
                color=color,
                length=length,
                from_label=_endpoint_label(seg.end_a),
                to_label=_endpoint_label(seg.end_b),
                system=seg_sys,
            )
        )

    disconnects: list[DisconnectEntry] = []
    for disc in harness.disconnects:
        rows: list[DisconnectPinRow] = []
        for pin_num, pin in disc._pins.items():
            wid = ""
            gauge: int | str = ""
            color = ""
            from_label = ""
            to_label = ""
            if pin._can_bus is not None:
                cables = can_disc_cables.get((id(disc), id(pin._can_bus)), [])
                base_ids = can_disc_base_ids.get((id(disc), id(pin._can_bus)), [])
                if cables:
                    wid = ", ".join(base_ids) if base_ids else ", ".join(r.cable_id for r in cables)
                    from_label = cables[0].from_label
                    to_label = cables[-1].to_label
                else:
                    from_label = f"CAN bus {pin._can_bus.name!r}"
                    to_label = f"{len(pin._segments)} stub(s)"
                if pin._segments:
                    gauge = pin._segments[0].gauge
                    color = pin._segments[0].color
            elif pin._shield_group is not None and pin._shield_group.single_oval:
                # CAN-bus shield: look up the cables on this disconnect's bus.
                bus = next(
                    (p._can_bus for p in disc._pins.values() if p._can_bus is not None and p._shield_group is None),
                    None,
                )
                cables = can_disc_cables.get((id(disc), id(bus)), []) if bus is not None else []
                base_ids = can_disc_base_ids.get((id(disc), id(bus)), []) if bus is not None else []
                if cables:
                    wid = ", ".join(base_ids) if base_ids else ", ".join(r.cable_id for r in cables)
                    from_label = cables[0].from_label
                    to_label = cables[-1].to_label
                    gauge = "drain"
                else:
                    from_label = "(shield foil)"
                    to_label = "(shield foil)"
            elif pin._shield_group is not None:
                sc_rows = sg_to_rows.get(id(pin._shield_group), [])
                if sc_rows:
                    canonical = shield_id(pin._shield_group)
                    wid = canonical or ", ".join(r.cable_id for r in sc_rows)
                    seen_from: list[str] = []
                    seen_to: list[str] = []
                    for r in sc_rows:
                        if r.from_label not in seen_from:
                            seen_from.append(r.from_label)
                        if r.to_label not in seen_to:
                            seen_to.append(r.to_label)
                    from_label = ", ".join(seen_from)
                    to_label = ", ".join(seen_to)
                    gauge = "drain"
                else:
                    from_label = "(shield foil)"
                    to_label = "(shield foil)"
            else:
                seg = pin._segment
                if seg is not None:
                    wid = segment_id(seg) or (shield_id(seg.shield_group) if seg.shield_group is not None else "")
                    gauge = seg.gauge
                    color = seg.color
                    from_label = _endpoint_label(seg.end_a)
                    to_label = _endpoint_label(seg.end_b)
            rows.append(
                DisconnectPinRow(
                    pin=str(pin_num),
                    signal_name=pin.signal_name,
                    wire_id=wid,
                    gauge=gauge,
                    color=color,
                    from_label=from_label,
                    to_label=to_label,
                )
            )
        rows.sort(key=lambda r: _natsort_key(r.pin))
        disconnects.append(
            DisconnectEntry(
                id=disc.id,
                label=disc.label,
                part_number=disc.part_number,
                pins=rows,
            )
        )

    plan = FabricationPlan(graph, wires, shielded_cables, disconnects, identities, segment_labels)
    seen = set()
    for label, run in plan.runs():
        run.length = harness.length_policy.cut_length(run.length, harness.length_unit)
        if label in seen and validate_labels:
            raise ValueError(f"Duplicate physical label {label!r}")
        seen.add(label)
        identities.setdefault(label, RunIdentity(label))
    return plan
