"""Electrical topology for resolved wire queries."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from typing import TYPE_CHECKING

from ..buses import CanBusLine, _can_pin_pairs
from ..model import Connector, Pin, ShieldDrainTerminal, WireEndpoint, WireSegment
from ..ports import CanBus

if TYPE_CHECKING:
    from ..harness import PinBinding


class NetIndex:
    def __init__(
        self,
        segments: tuple[WireSegment, ...],
        pins: tuple[PinBinding, ...],
        extra_endpoints: Iterable[WireEndpoint],
        buses: Iterable[CanBusLine],
        instances: Mapping[int, tuple[Pin, ...]],
    ) -> None:
        self.instances = instances
        connectors: dict[int, Connector] = {}
        for binding in pins:
            connector = binding.pin._connector
            if connector is not None:
                connectors[id(connector)] = connector
        can_pairs = {key: _can_pin_pairs(connector) for key, connector in connectors.items()}

        self.aliases: dict[int, int] = {}
        self.members: dict[int, list[WireEndpoint]] = defaultdict(list)
        fallbacks: dict[int, list[Pin]] = defaultdict(list)
        for binding in pins:
            pin, effective = binding.pin, binding.effective
            self.members[id(pin)].append(pin)
            if pin is not effective:
                fallbacks[id(effective)].append(pin)
        for key, instances in fallbacks.items():
            if len(instances) == 1:
                self.aliases[key] = id(instances[0])

        # The shared CAN display reference is not a junction. Each registered
        # bus gets independent H/L junctions. CAN ports without an unambiguous
        # connector-to-bus mapping have no automatic electrical connections.
        bus_nodes: dict[int, list[tuple[int, WireSegment]]] = defaultdict(list)
        reference = CanBus._bus_ref
        for index, bus in enumerate(buses):
            for connector in {id(device): device for device in bus.devices}.values():
                pairs = can_pairs.get(id(connector), ())
                if len(pairs) != 1:
                    continue
                for rail, pin in enumerate(pairs[0]):
                    class_pin = getattr(type(connector), pin._attr_name)
                    # An instance termination strap can replace the class
                    # display stub without removing the registered bus rail.
                    for segment in (*pin._connections, *class_pin._connections):
                        if reference is not None and (segment.end_a is reference or segment.end_b is reference):
                            bus_nodes[id(pin)].append((-(2 * index + rail + 1), segment))
                            break

        self.edges: dict[int, list[tuple[int, WireSegment]]] = defaultdict(list)

        def register(endpoint: WireEndpoint) -> int:
            node = self.node_for(endpoint)
            self.members.setdefault(node, [endpoint])
            return node

        def add_edge(a: int, b: int, segment: WireSegment) -> None:
            self.edges[a].append((b, segment))
            if a != b:
                self.edges[b].append((a, segment))

        for endpoint in extra_endpoints:
            if not isinstance(endpoint, ShieldDrainTerminal):
                register(endpoint)
        for segment in segments:
            a, b = segment.end_a, segment.end_b
            if isinstance(a, ShieldDrainTerminal) or isinstance(b, ShieldDrainTerminal):
                continue
            if reference is not None and (a is reference or b is reference):
                continue
            add_edge(register(a), register(b), segment)
        for pin, hubs in bus_nodes.items():
            if len(hubs) == 1:
                hub, segment = hubs[0]
                add_edge(pin, hub, segment)

    def node_for(self, endpoint: WireEndpoint) -> int:
        return self.aliases.get(id(endpoint), id(endpoint))

    def walk(
        self,
        start: WireEndpoint,
        exclude: Iterable[WireSegment],
        stop_at: Iterable[WireEndpoint],
        target: int | None = None,
    ) -> dict[int, tuple[int, WireSegment] | None]:
        start_node = self.node_for(start)
        if start_node not in self.members:
            return {}
        excluded = {id(segment) for segment in exclude}
        stopped = set()
        for endpoint in stop_at:
            stopped.add(self.node_for(endpoint))
            stopped.update(self.node_for(pin) for pin in self.instances.get(id(endpoint), ()))
        visited: dict[int, tuple[int, WireSegment] | None] = {start_node: None}
        queue = deque([start_node])
        while queue:
            node = queue.popleft()
            if node == target:
                break
            if node in stopped and node != start_node:
                continue
            for neighbor, segment in self.edges.get(node, ()):
                if neighbor in visited or id(segment) in excluded or id(segment._projected_from) in excluded:
                    continue
                visited[neighbor] = (node, segment)
                queue.append(neighbor)
        return visited
