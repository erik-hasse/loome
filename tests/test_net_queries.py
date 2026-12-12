import pytest

from loome import (
    CanBus,
    CanBusLine,
    Component,
    Connector,
    Disconnect,
    GroundSymbol,
    Harness,
    Pin,
    Shield,
    SpliceNode,
    assign_wire_ids,
)


def test_net_members_and_shortest_path_follow_effective_wiring_across_disconnect():
    class Device(Component):
        class J(Connector):
            signal = Pin(1)
            unused = Pin(2)

    source, load, spare = Device("Source"), Device("Load"), Device("Spare")
    old = SpliceNode("Old")
    tap = SpliceNode("Tap")
    fallback = Device.J.signal.connect(old)
    incoming = source.J.signal.connect(tap)
    outgoing = tap.connect(load.J.signal)
    alternate = source.J.signal.connect(load.J.signal)
    disconnect = Disconnect("Inline")
    [pin] = disconnect.between(tap, load.J.signal)

    harness = Harness("Test")
    harness.autodetect(locals())
    graph = harness.resolve()

    assert outgoing.disconnect_pin is pin
    assert graph.net_members(source.J.signal) == (source.J.signal, tap, load.J.signal)
    assert graph.path_between(source.J.signal, load.J.signal) == (alternate,)
    assert graph.path_between(load.J.signal, source.J.signal, exclude=(alternate,)) == (outgoing, incoming)
    assert graph.path_between(source.J.signal, load.J.signal, exclude=(alternate,), stop_at=(tap,)) is None
    assert graph.net_members(source.J.signal, exclude=(alternate,), stop_at=(tap,)) == (source.J.signal, tap)
    assert graph.path_between(source.J.signal, Device.J.signal) is None
    assert graph.path_between(spare.J.signal, old) == (fallback,)
    assert graph.path_between(spare.J.signal, Device.J.signal) == ()
    assert graph.net_members(Device.J.signal) == (spare.J.signal, old)
    assert graph.net_members(spare.J.unused) == (spare.J.unused,)
    assert graph.net_members(Pin(99)) == ()


def test_stop_nodes_use_instance_and_class_aliases():
    class Device(Component):
        power = Pin(1)

    ground = GroundSymbol("Ground")
    splice = SpliceNode("Tap")
    unit = Device()
    Device.power.connect(ground)
    Device.power.connect(splice)
    graph = Harness("Test").add(unit, ground, splice).resolve()

    assert graph.net_members(splice, stop_at=(unit.power,)) == (splice, unit.power)
    assert graph.path_between(splice, ground, stop_at=(Device.power,)) is None


def test_layout_only_drain_stub_is_excluded():
    class Device(Component):
        signal = Pin(1)
        drain = Pin(2)

    source, load = Device("Source"), Device("Load")
    with Shield(drain=source.drain):
        source.signal.connect(load.signal)

    graph = Harness("Test").add(source, load).resolve()
    [drain_stub] = graph.connections_for(source.drain)
    assert graph.net_members(source.drain) == (source.drain,)
    assert graph.path_between(source.drain, drain_stub.end_b) is None


def test_can_membership_uses_independent_rails_and_bus_instances():
    class Node(Component):
        class J(Connector):
            can = CanBus(1, 2)
            term = Pin(3)

        def can_terminate(self):
            self.J.can.low.connect(self.J.term)

    a, b, c, d, unlisted = (Node(label) for label in "ABCDE")
    first = CanBusLine("First", [a.J, b.J])
    second = CanBusLine("Second", [c.J, d.J])
    disconnect = Disconnect("CAN inline")
    disconnect.between(a.J.can, b.J.can)
    harness = Harness("Test")
    harness.autodetect(locals())
    graph = harness.resolve()

    assert graph.net_members(a.J.can.high) == (a.J.can.high, b.J.can.high)
    assert graph.net_members(a.J.can.low) == (a.J.can.low, a.J.term, b.J.can.low, b.J.term)
    assert graph.path_between(a.J.can.high, b.J.can.high) is not None
    assert graph.path_between(a.J.can.low, b.J.term) is not None
    assert graph.path_between(a.J.can.high, b.J.can.low) is None
    assert graph.path_between(a.J.can.high, c.J.can.high) is None
    assert graph.path_between(a.J.can.high, unlisted.J.can.high) is None
    assert graph.net_members(Node.J.can.high) == ()


def test_class_runs_expand_and_stay_connected_with_partial_override():
    class Device(Component):
        class J(Connector):
            feed = Pin(1)
            a = Pin(2)
            b = Pin(3)

    first, second = Device("First"), Device("Second")
    shared = SpliceNode("Distribution")
    override = SpliceNode("Override")
    feed = shared.connect(Device.J.feed)
    jumper_a = Device.J.feed.connect(Device.J.a)
    jumper_b = Device.J.feed.connect(Device.J.b)
    own = second.J.a.connect(override)
    disconnect = Disconnect("Inline")
    [inline_pin] = disconnect.between(shared, second.J.feed)
    harness = Harness("Test")
    harness.autodetect(locals())

    graph = harness.resolve()
    first_feed, second_feed = graph.connections_for(shared)
    assert first_feed.end_b is first.J.feed
    assert second_feed.end_b is second.J.feed
    assert first_feed is not feed
    assert graph.template_for(first_feed) is feed
    assert second_feed.disconnect_pin is inline_pin
    assert graph.path_between(first.J.a, second.J.b) == (
        graph.connections_for(first.J.a)[0],
        first_feed,
        second_feed,
        graph.connections_for(second.J.b)[0],
    )
    assert graph.template_for(graph.connections_for(first.J.a)[0]) is jumper_a
    assert graph.template_for(graph.connections_for(second.J.b)[0]) is jumper_b
    assert graph.path_between(shared, second.J.a) is None
    assert graph.path_between(shared, second.J.b, exclude=(feed,)) is None
    assert graph.path_between(shared, first.J.b, exclude=(second_feed,)) is not None
    assert graph.path_between(shared, first.J.b, stop_at=(Device.J.feed,)) is None
    assert graph.connections_for(second.J.a) == (own,)
    assert all(binding.effective is binding.pin for binding in graph.pins)
    assert harness.resolve().connections_for(shared)[1] is second_feed

    first.J.feed.connect(override)
    updated = harness.resolve()
    assert updated.connections_for(shared)[0] is second_feed
    assert updated.path_between(shared, first.J.b) is None
    assert updated.path_between(shared, second.J.b) is not None


def test_unrelated_class_pairing_remains_ambiguous():
    class Source(Component):
        pin = Pin(1)

    class Load(Component):
        pin = Pin(1)

    first, second, load = Source("First"), Source("Second"), Load()
    template = Source.pin.connect(Load.pin)
    graph = Harness("Test").add(first, second, load).resolve()

    assert graph.ambiguous_segments == (template,)
    assert graph.path_between(first.pin, load.pin) is None
    assert graph.path_between(second.pin, load.pin) is None


def test_class_local_ground_stubs_stay_independent():
    class Device(Component):
        pin = Pin(1)

    Device.pin.local_ground()
    first, second = Device("First"), Device("Second")
    graph = Harness("Test").add(first, second).resolve()

    _, first_ground = graph.net_members(first.pin)
    _, second_ground = graph.net_members(second.pin)
    assert first_ground is not second_ground
    assert graph.path_between(first.pin, second.pin) is None


def test_failed_authored_label_edit_preserves_prior_assignment_and_projection():
    class Device(Component):
        power = Pin(1)

    first, second = Device("First"), Device("Second")
    supply = SpliceNode("Supply")
    template = Device.power.connect(supply)
    disconnect = Disconnect("Inline")
    [pin] = disconnect.between(first.power, supply)
    harness = Harness("Test").add(first, second, supply, disconnect)
    assignment = assign_wire_ids(harness, None)
    previous = harness.resolve().connections_for(supply)
    previous_labels = tuple(wire.wire_id for wire in previous)
    assert len(set(previous_labels)) == 2

    template.wire_id = "DUPLICATE"
    with pytest.raises(ValueError, match="DUPLICATE"):
        assign_wire_ids(harness, None)

    assert harness._wire_id_assignment is assignment
    assert tuple(wire.wire_id for wire in previous) == previous_labels
    assert previous[0].disconnect_pin is pin
    assert harness.resolve().connections_for(supply)[0] is not previous[0]

    template.wire_id = ""
    template.notes = "Updated"
    assign_wire_ids(harness, None)
    current = harness.resolve().connections_for(supply)
    assert current[0].disconnect_pin is pin
    assert all(wire.notes == "Updated" for wire in current)
    assert all(wire.notes == "" for wire in previous)


def test_class_projection_is_independent_of_wiring_edit_history():
    def make_harness(override):
        class Device(Component):
            pin = Pin(1)

        first, second = Device("First"), Device("Second")
        shared, replacement = SpliceNode("Shared"), SpliceNode("Replacement")
        template = Device.pin.connect(shared)
        if override:
            first.pin.connect(replacement)
        return Harness("Test").add(first, second, shared, replacement), first, replacement, template

    edited, first, replacement, old_template = make_harness(override=False)
    assert len(edited.resolve().segments) == 2
    first.pin.connect(replacement)
    rebuilt, _, _, new_template = make_harness(override=True)

    for harness, template in ((edited, old_template), (rebuilt, new_template)):
        graph = harness.resolve()
        assert any(graph.template_for(segment) is template and segment is not template for segment in graph.segments)
    assert assign_wire_ids(edited, None).entries == assign_wire_ids(rebuilt, None).entries


def test_class_jumper_pairs_pins_on_repeated_connector_slots():
    class SharedConnector(Connector):
        a = Pin(1)
        b = Pin(2)

    class Device(Component):
        first = SharedConnector
        second = SharedConnector

    unit = Device()
    SharedConnector.a.connect(SharedConnector.b)
    graph = Harness("Test").add(unit).resolve()

    assert graph.net_members(unit.first.a) == (unit.first.a, unit.first.b)
    assert graph.net_members(unit.second.a) == (unit.second.a, unit.second.b)
