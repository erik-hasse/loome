"""Physical wires and cables shared by inventory, cut lists and the builder."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from hashlib import sha256
from typing import TYPE_CHECKING

from natsort import natsort_keygen

from ._internal.endpoints import endpoint_label as _endpoint_label
from ._internal.endpoints import endpoint_path, segment_fingerprint
from ._internal.endpoints import is_local_segment as _is_local_segment
from ._internal.shields import (
    bucket_segments_by_component_pair,
    segment_touches_single_oval_shield,
    segments_for_shield,
)
from ._internal.systems import resolve_system as _resolve_system
from .bundles import Route, resolve_route
from .buses import _can_pin_pairs
from .disconnects import DisconnectPin
from .model import (
    Component,
    Pin,
    ShieldGroup,
    WireEndpoint,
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


@dataclass(frozen=True)
class CavityBinding:
    disconnect: str
    pin: int | str
    signal: str
    conductor: str
    half: str = ""
    part_number: str = ""
    contact: str = ""

    @property
    def shield_signal(self) -> str:
        return {"drain": "Shield drain", "shield_return": "Shield return"}.get(self.conductor, "")


@dataclass(frozen=True)
class CanEnd:
    label: str
    destination: str
    rail: str


@dataclass
class FabricationPlan:
    graph: ResolvedGraph
    wires: list[WireRun]
    cables: list[CableRun]
    disconnects: list[DisconnectEntry]
    identities: dict[str, RunIdentity]
    segment_labels: dict[int, tuple[str, ...]]
    _legacy_runs: dict[str, tuple[CableRun, RunIdentity]] = field(default_factory=dict, repr=False)

    _shield_ids: dict[int, str] = field(default_factory=dict, repr=False)
    cavities: dict[str, list[CavityBinding]] = field(default_factory=dict)
    can_ends: dict[int, list[CanEnd]] = field(default_factory=dict)
    routes: dict[str, Route] = field(default_factory=dict)
    return_endpoints: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def disconnect_pins(self, label: str) -> list[dict[str, str]]:
        """Stable physical pinout for revision comparison and builder progress."""
        result = []
        for c in self.cavities.get(label, ()):
            pin = dict(disconnect=c.disconnect, pin=str(c.pin), signal=c.signal, conductor=c.conductor)
            if c.half:
                pin.update(half=c.half, part_number=c.part_number, contact=c.contact)
            result.append(pin)
        return result

    def labels_for_segment(self, segment: WireSegment) -> tuple[str, ...]:
        """Physical IDs in endpoint order. Local and synthetic CAN stubs have no direct run."""
        return self.segment_labels.get(id(segment), ())

    def run_id_at(self, segment: WireSegment, endpoint: WireEndpoint | None) -> str | None:
        """Select the physical run at an endpoint, including class pin aliases."""
        labels = self.labels_for_segment(segment)
        if not labels:
            return None
        at_a = endpoint is segment.end_a or any(pin is endpoint for pin in self.graph.instances_for(segment.end_a))
        return labels[0] if at_a else labels[-1]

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


def _cable_endpoint_owner(endpoint: WireEndpoint) -> object:
    if isinstance(endpoint, Pin):
        return endpoint._component or endpoint._component_class or endpoint
    return endpoint


def _bucket_details(buckets: list[list[WireSegment]]) -> list[tuple[str, str, bool]]:
    """Choose stable suffixes and a physical orientation for each shared shield bucket."""
    owners = [(_cable_endpoint_owner(bucket[0].end_a), _cable_endpoint_owner(bucket[0].end_b)) for bucket in buckets]
    uses = Counter(id(owner) for pair in owners for owner in pair)

    def order(endpoint: WireEndpoint, owner: object) -> tuple[bool, int, str]:
        return (not isinstance(endpoint, Pin), -uses[id(owner)], endpoint_path(endpoint))

    details = []
    for bucket, (left, right) in zip(buckets, owners, strict=True):
        first = bucket[0]
        reverse = order(first.end_a, left) > order(first.end_b, right)
        destination = left if reverse else right
        if not isinstance(destination, Component):
            destination = right if reverse else left
        label = destination.label if isinstance(destination, Component) else ""
        signature = "\n".join(sorted(segment_fingerprint(segment) for segment in bucket))
        suffix = sha256(signature.encode()).hexdigest()[:12]
        details.append((label, suffix, reverse))

    labels = Counter(label for label, _, _ in details)
    resolved = []
    for label, suffix, reverse in details:
        if not label:
            resolved_label = suffix
        elif labels[label] > 1:
            resolved_label = f"{label}-{suffix}"
        else:
            resolved_label = label
        resolved.append((resolved_label, suffix, reverse))
    return resolved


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

    # The shield declaration itself may be shared by several harnesses.
    if shield_ids is None and harness._wire_id_assignment is not None:
        shield_ids = harness._wire_id_assignment.plan._shield_ids

    def shield_id(shield: ShieldGroup) -> str:
        assigned = shield_ids.get(id(shield), "") if shield_ids is not None else getattr(shield, "wire_id", "")
        return assigned or shield.label.strip()

    if can_pair_ids is None:
        can_pair_ids = harness._can_pair_ids
    validate_labels = segment_ids is not None or harness._wire_id_assignment is not None
    identities = {}
    segment_labels = {}
    routes = {}
    return_endpoints = {}

    def measure(label, start, end):
        route = resolve_route(harness, start, end)
        routes[label] = route
        return route.length

    legacy_runs = {}
    cavities = defaultdict(list)
    can_ends = defaultdict(list)
    shield_labels = defaultdict(set)
    wires: list[WireRun] = []

    graph = graph or harness.resolve()
    graph.require_unambiguous()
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
    can_disconnect_hops: dict[tuple[int, int, tuple[int, int]], tuple[str, CableRun, CableRun]] = {}
    for cbl in harness.can_buses:
        gauge = _can_pin_gauge(cbl.devices, all_segments)

        pair_disc = {}
        for disc in harness.disconnects:
            for pin in disc._pins.values():
                if pin._can_bus is cbl and pin._can_pair is not None:
                    if pair_disc.setdefault(pin._can_pair, disc) is not disc:
                        raise ValueError(f"Multiple disconnects on the same CAN hop in {cbl.name!r}")

        for i, (dev_a, dev_b) in enumerate(zip(cbl.devices, cbl.devices[1:]), start=1):
            base_id = can_pair_ids.get((id(cbl), id(dev_a), id(dev_b))) or f"{cbl.name}-{i}"
            pair = (id(dev_a), id(dev_b))
            disc = pair_disc.get(pair)
            from_lbl = _connector_label(dev_a)
            to_lbl = _connector_label(dev_b)
            cable_sys = "CAN"
            for device, suffix, remote in ((dev_a, "A", to_lbl), (dev_b, "B", from_lbl)):
                label = base_id + suffix if disc else base_id
                destination = (disc.label or disc.id) if disc else remote
                for high, low in _can_pin_pairs(device):
                    can_ends[id(high)].append(CanEnd(label, destination, "high"))
                    can_ends[id(low)].append(CanEnd(label, destination, "low"))
            if disc is None:
                shielded_cables.append(
                    CableRun(
                        cable_id=base_id,
                        conductors=2,
                        gauge=gauge,
                        color="W",
                        length=measure(base_id, dev_a, dev_b),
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
                    length=measure(base_id + "A", dev_a, disc),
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
                    length=measure(base_id + "B", disc, dev_b),
                    from_label=disc_label,
                    to_label=to_lbl,
                    has_drain=True,
                    system=cable_sys,
                )
                identities[row_a.cable_id] = RunIdentity(base_id, "-a")
                identities[row_b.cable_id] = RunIdentity(base_id, "-b")
                shielded_cables.extend([row_a, row_b])
                can_disconnect_hops[(id(disc), id(cbl), pair)] = (base_id, row_a, row_b)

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
        # A fan-out cable follows its first conductor to the breakout.
        buckets = [segs] if sg.single_cable else _bucket_by_instance_pair(segs)
        if sg.return_path and len(buckets) != 1:
            raise ValueError("A shield return requires one physical cable")
        rows_for_sg: list[CableRun] = []
        # The wire_id is assigned to the ShieldGroup (and its members) by
        # wire_ids.assign_wire_ids; fall back to the legacy synthetic id only
        # if no assignment ran (e.g. tests that bypass the CLI).
        canonical_id = shield_id(sg)
        details = _bucket_details(buckets) if len(buckets) > 1 else [("", "", False)]
        for index, (bucket, (label_suffix, key_suffix, reverse)) in enumerate(zip(buckets, details, strict=True), 1):
            for seg in bucket:
                shielded_seg_ids.add(id(seg))
            if canonical_id:
                cable_id = f"{canonical_id}@{label_suffix}" if label_suffix else canonical_id
            else:
                sc_counter += 1
                cable_id = f"SC-{sc_counter}"
            identity = RunIdentity(canonical_id or cable_id, f"-c{key_suffix}" if key_suffix else "")
            first = bucket[0]
            start, end = (first.end_b, first.end_a) if reverse else (first.end_a, first.end_b)
            gauges = [s.gauge for s in bucket]
            colors = [s.color for s in bucket]
            row = CableRun(
                cable_id=cable_id,
                conductors=len(bucket),
                gauge=_dominant(gauges),
                color=_dominant(colors) or "W",
                length=None,
                from_label=_endpoint_label(start),
                to_label=_endpoint_label(end),
                has_drain=sg.drain is not None or sg.drain_remote is not None,
                system=_shield_system(bucket, harness),
                marked=sg.marked,
            )
            rows_for_sg.append(row)
            if key_suffix and canonical_id:
                # Older builders identified these runs by declaration order
                # and used the representative conductor's direction.
                legacy_owner = next(
                    (
                        pin._component.label
                        for pin in (first.end_b, first.end_a)
                        if isinstance(pin, Pin) and pin._component is not None
                    ),
                    "",
                )
                legacy_row = replace(
                    row,
                    cable_id=f"{canonical_id}@{legacy_owner}",
                    from_label=_endpoint_label(first.end_a),
                    to_label=_endpoint_label(first.end_b),
                )
                legacy_identity = RunIdentity(canonical_id, f"-c{index}")
            else:
                legacy_row = None
            pins = [seg.disconnect_pin for seg in bucket]
            if not any(pins):
                row.length = measure(cable_id, start, end)
                identities[cable_id] = identity
                shielded_cables.append(row)
                labels = (cable_id,)
                if legacy_row is not None:
                    legacy_runs[cable_id] = (replace(legacy_row, length=row.length), legacy_identity)
            else:
                pin = pins[0]
                if not pin or not pin._disconnect or any(not p or p._disconnect is not pin._disconnect for p in pins):
                    raise ValueError(f"Cable {cable_id!r} has inconsistent disconnect coverage")
                disc = pin._disconnect
                disc_name = disc.label or disc.id
                labels = (cable_id + "A", cable_id + "B")
                lengths = (measure(labels[0], start, disc), measure(labels[1], disc, end))
                for label, length, from_label, to_label in (
                    (labels[0], lengths[0], row.from_label, disc_name),
                    (labels[1], lengths[1], disc_name, row.to_label),
                ):
                    identities[label] = RunIdentity(identity.base_id, identity.suffix + "-" + label[-1].lower())
                    shielded_cables.append(
                        replace(row, cable_id=label, length=length, from_label=from_label, to_label=to_label)
                    )
                    if legacy_row is not None:
                        legacy_side = ("B" if label[-1] == "A" else "A") if reverse else label[-1]
                        legacy_runs[label] = (
                            replace(
                                legacy_row,
                                cable_id=legacy_row.cable_id + legacy_side,
                                length=length,
                                from_label=legacy_row.from_label if legacy_side == "A" else disc_name,
                                to_label=disc_name if legacy_side == "A" else legacy_row.to_label,
                            ),
                            RunIdentity(legacy_identity.base_id, f"{legacy_identity.suffix}-{legacy_side.lower()}"),
                        )
            shield_labels[id(sg)].update(labels)
            start_owner, end_owner = _cable_endpoint_owner(start), _cable_endpoint_owner(end)
            if link := graph.shield_returns.get(id(sg)):
                drain = link.disconnect_pin
                if (len(labels) == 2) != bool(drain) or (drain and drain._disconnect is not pins[0]._disconnect):
                    raise ValueError(f"Cable {cable_id!r} and its shield return must cross the same disconnect")
                # Follow the physical side even if the first core was wired in reverse.
                a, b = link.end_a, link.end_b
                reverse_link = start_owner is not end_owner and _cable_endpoint_owner(a) is end_owner
                link_labels = labels[::-1] if reverse_link else labels
                segment_labels[id(link)] = link_labels
                if drain:
                    return_endpoints[link_labels[0]] = (endpoint_path(a),)
                    return_endpoints[link_labels[1]] = (endpoint_path(b),)
                else:
                    return_endpoints[cable_id] = tuple(sorted((endpoint_path(a), endpoint_path(b))))
            for segment in bucket:
                reversed_pair = start_owner is not end_owner and _cable_endpoint_owner(segment.end_a) is end_owner
                segment_labels[id(segment)] = labels[::-1] if reversed_pair else labels
        sg_to_rows[id(sg)] = rows_for_sg

    for seg in all_segments:
        if id(seg) in shielded_seg_ids:
            continue
        if _is_local_segment(seg):
            continue
        color = graph.color_for(seg)
        wid = segment_id(seg) or f"{seg.gauge}{color or '-'}-?"
        seg_sys = _segment_system(seg, harness)

        if seg.disconnect_pin is not None and seg.disconnect_pin._can_bus is None:
            segment_labels[id(seg)] = (wid + "A", wid + "B")
            disc = seg.disconnect_pin._disconnect
            len_a = measure(wid + "A", seg.end_a, disc)
            len_b = measure(wid + "B", disc, seg.end_b)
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
        length = measure(wid, seg.end_a, seg.end_b)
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
            physical_labels = ()
            conductor = "drain"
            if pin._can_bus is not None:
                hop = (
                    can_disconnect_hops.get((id(disc), id(pin._can_bus), pin._can_pair))
                    if pin._can_pair is not None
                    else None
                )
                if hop is not None:
                    wid, row_a, row_b = hop
                    physical_labels = (row_a.cable_id, row_b.cable_id)
                    conductor = pin._can_rail or "drain"
                    from_label = row_a.from_label
                    to_label = row_b.to_label
                else:
                    from_label = f"CAN bus {pin._can_bus.name!r}"
                    to_label = f"{len(pin._segments)} stub(s)"
                if pin._shield_group is not None:
                    gauge = "drain"
                elif pin._segment is not None:
                    gauge = pin._segment.gauge
                    color = graph.color_for(pin._segment)
            elif pin._shield_group is not None:
                physical_labels = tuple(shield_labels[id(pin._shield_group)])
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
                    if link := graph.shield_returns.get(id(pin._shield_group)):
                        ends = (link.end_a, link.end_b)
                        if identities[segment_labels[id(link)][0]].side == "B":
                            ends = ends[::-1]
                        from_label, to_label = map(_endpoint_label, ends)
                        conductor = "shield_return"
                else:
                    from_label = "(shield foil)"
                    to_label = "(shield foil)"
            else:
                seg = pin._segment
                if seg is not None:
                    wid = segment_id(seg) or (shield_id(seg.shield_group) if seg.shield_group is not None else "")
                    gauge = seg.gauge
                    color = graph.color_for(seg)
                    physical_labels = segment_labels.get(id(seg), ())
                    conductor = segment_fingerprint(seg)
                    from_label = _endpoint_label(seg.end_a)
                    to_label = _endpoint_label(seg.end_b)
            for physical_label in physical_labels:
                binding = CavityBinding(disc.id, pin_num, pin.signal_name, conductor)
                if pair := disc.mating:
                    side = identities[physical_label].side if physical_label in identities else ""
                    first_side = pair.first_sides.get(str(pin_num))
                    if not side or not first_side:
                        raise ValueError(f"{disc.id} cavity {pin_num} needs a split run and an entry in first_sides")
                    face = pair.first if side == first_side else pair.second
                    slot = next(c for c in face.cavities if str(c.number) == str(pin_num))
                    if slot.reserved:
                        raise ValueError(f"{disc.id} cavity {pin_num} is reserved")
                    binding = replace(
                        binding, half=face.name, part_number=face.part_number, contact=slot.contact or face.contact
                    )
                    if any(c.half != binding.half for c in cavities[physical_label] if c.disconnect == disc.id):
                        raise ValueError(f"{disc.id}: first_sides splits a cable across both halves")
                cavities[physical_label].append(binding)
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

    for bindings in cavities.values():
        bindings.sort(key=lambda binding: (binding.disconnect, str(binding.pin)))
    plan = FabricationPlan(
        graph,
        wires,
        shielded_cables,
        disconnects,
        identities,
        segment_labels,
        legacy_runs,
        _shield_ids=shield_ids or {},
        cavities=dict(cavities),
        can_ends=dict(can_ends),
        routes=routes,
        return_endpoints=return_endpoints,
    )
    seen = set()
    for label, run in plan.runs():
        run.length = harness.length_policy.cut_length(run.length, harness.length_unit)
        if label in seen and validate_labels:
            raise ValueError(f"Duplicate physical label {label!r}")
        seen.add(label)
        identities.setdefault(label, RunIdentity(label))
    for row, _ in legacy_runs.values():
        row.length = harness.length_policy.cut_length(row.length, harness.length_unit)
    return plan
