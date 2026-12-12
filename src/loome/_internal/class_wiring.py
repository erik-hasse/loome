"""Project shared class wiring onto known component instances."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING

from ..model import GroundSymbol, Pin, WireEndpoint, WireSegment
from ..ports import CanBus
from .shields import segment_shield_groups

if TYPE_CHECKING:
    from ..harness import PinBinding


class ClassWiring:
    def __init__(self) -> None:
        self._clones: dict[tuple[int, int, int], tuple[tuple, WireSegment]] = {}

    def expand(
        self,
        segments: list[WireSegment],
        bindings: tuple[PinBinding, ...],
        concrete_disconnects: set[frozenset[int]],
    ) -> tuple[list[WireSegment], tuple[WireSegment, ...]]:
        instances: dict[int, dict[tuple[int, str | None], Pin]] = defaultdict(dict)
        owners: dict[int, set[tuple[int, str | None]]] = defaultdict(set)
        for binding in bindings:
            pin = binding.pin
            owner = binding.component if binding.connector is None else binding.component._connectors[binding.connector]
            class_pin = getattr(type(owner), pin._attr_name)
            slot = (id(binding.component), binding.connector)
            owners[id(class_pin)].add(slot)
            if pin is not binding.effective:
                instances[id(binding.effective)][slot] = pin

        # If one leg must be projected, project every class leg sharing that
        # pin. Otherwise one pin has two identities and a row can lose a leg.
        concrete = {key for key, targets in instances.items() if len(targets) > 1}
        neighbors: dict[int, set[int]] = defaultdict(set)
        for segment in segments:
            ends = (segment.end_a, segment.end_b)
            keys = {id(end) for end in ends if id(end) in instances}
            for key in keys:
                neighbors[key].update(keys)
            if keys and concrete_disconnects:
                pair = frozenset(id(next(iter(instances.get(id(end), {}).values()), end)) for end in ends)
                if pair in concrete_disconnects:
                    concrete.update(keys)
        pending = list(concrete)
        while pending:
            linked = neighbors[pending.pop()] - concrete
            concrete.update(linked)
            pending.extend(linked)

        wires = []
        ambiguous = []
        used = set()
        reference = CanBus._bus_ref
        for segment in segments:
            a, b = segment.end_a, segment.end_b
            if reference is not None and (a is reference or b is reference):
                wires.append(segment)
                continue
            left, right = instances.get(id(a), {}), instances.get(id(b), {})
            owners_a, owners_b = owners.get(id(a), ()), owners.get(id(b), ())
            common_components = {component for component, _ in owners_a} & {component for component, _ in owners_b}
            if common_components and left and right:
                if set(owners_a).intersection(owners_b):
                    pairs = [(left[key], right[key]) for key in left if key in right]
                else:
                    pairs = self._pairs_by_component(left, right)
                    if pairs is None:
                        wires.append(segment)
                        ambiguous.append(segment)
                        continue
            elif len(left) <= 1 and len(right) <= 1:
                pairs = [(next(iter(left.values()), a), next(iter(right.values()), b))]
            elif (left and right) or any(
                isinstance(endpoint, Pin) and endpoint._component is None and endpoint._component_class is not None
                for endpoint, concrete in ((a, left), (b, right))
                if not concrete
            ):
                wires.append(segment)
                ambiguous.append(segment)
                continue
            else:
                pairs = [
                    (pin_a, pin_b)
                    for pin_a in (left.values() if left else (a,))
                    for pin_b in (right.values() if right else (b,))
                ]
            if len(pairs) == 1 and id(a) not in concrete and id(b) not in concrete:
                # Keep legacy singleton endpoint paths, but never publish an
                # assigned ID or disconnect onto the class template.
                if left or right:
                    key = self._key(segment, a, b)
                    used.add(key)
                    wires.append(self._clone(key, segment, a, b))
                else:
                    wires.append(segment)
                continue
            if pairs and (segment.shielded or segment_shield_groups(segment)):
                wires.append(segment)
                ambiguous.append(segment)
                continue
            if segment.disconnect_pin is not None:
                raise ValueError("Bind an inline disconnect to the concrete endpoints of shared class wiring")
            for pin_a, pin_b in pairs:
                key = self._key(segment, pin_a, pin_b)
                used.add(key)
                wire = self._clone(key, segment, pin_a, pin_b)
                wires.append(wire)
        self._clones = {key: pair for key, pair in self._clones.items() if key in used}
        return wires, tuple(ambiguous)

    @staticmethod
    def _pairs_by_component(
        left: dict[tuple[int, str | None], Pin], right: dict[tuple[int, str | None], Pin]
    ) -> list[tuple[WireEndpoint, WireEndpoint]] | None:
        from_by_owner: dict[int, list[Pin]] = defaultdict(list)
        to_by_owner: dict[int, list[Pin]] = defaultdict(list)
        for (component, _), pin in left.items():
            from_by_owner[component].append(pin)
        for (component, _), pin in right.items():
            to_by_owner[component].append(pin)
        pairs: list[tuple[WireEndpoint, WireEndpoint]] = []
        for component, left_pins in from_by_owner.items():
            right_pins = to_by_owner.get(component, [])
            if right_pins:
                if len(left_pins) != 1 or len(right_pins) != 1:
                    return None
                pairs.append((left_pins[0], right_pins[0]))
        return pairs

    @staticmethod
    def _key(source: WireSegment, a: WireEndpoint, b: WireEndpoint) -> tuple[int, int, int]:
        return id(source), id(a), id(b)

    def _clone(self, key: tuple[int, int, int], source: WireSegment, a: WireEndpoint, b: WireEndpoint) -> WireSegment:
        assigned, original = source._assigned_wire_id
        authored_id = original if source.wire_id == assigned else source.wire_id
        authored = (
            authored_id,
            source.gauge,
            source.color,
            source.shielded,
            source.notes,
            source.system,
            source.port_order,
            source.conductor_id,
        )
        if cached := self._clones.get(key):
            previous, wire = cached
            if previous == authored:
                return wire
            a, b = wire.end_a, wire.end_b
        else:
            # Each class-defined local ground denotes a separate connector-
            # local termination on each installed instance.
            if isinstance(a, GroundSymbol) and a.local:
                a = replace(a)
            if isinstance(b, GroundSymbol) and b.local:
                b = replace(b)
        wire = replace(source, wire_id=authored_id, end_a=a, end_b=b)
        wire._projected_from = source
        self._clones[key] = authored, wire
        return wire
