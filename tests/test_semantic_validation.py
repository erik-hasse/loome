import pytest

from loome import Bundle, CanBus, CanBusLine, Component, Connector, Disconnect, Harness, Pin
from loome.validation import validate


class AdapterNode(Component):
    class J1(Connector):
        network = CanBus(1, 2)

    def can_terminate(self):
        self.J1.network.terminate()


class StrapNode(Component):
    class J1(Connector):
        network = CanBus(1, 2)
        term_a = Pin(3)
        term_b = Pin(4)

    def can_terminate(self):
        self.J1.term_a >> self.J1.term_b


def test_can_checks_adapter_and_strap_with_resolved_wiring():
    first, middle, last = AdapterNode("first"), AdapterNode("middle"), StrapNode("last")
    bus = CanBusLine("CAN", [first.J1, middle.J1, last.J1])
    bundle = Bundle("Main")
    root = bundle.breakout("root")
    for device in bus.devices:
        root.attach(device, leg_length=1)
    harness = Harness("test")
    harness.autodetect(locals())

    assert validate(harness) == []

    middle.J1.network.terminate()
    assert {d.code for d in validate(harness)} == {"can-termination-count", "can-termination-position"}


def test_can_checks_each_bus_membership_and_endpoint_termination():
    class BareNode(Component):
        class J1(Connector):
            can = CanBus(1, 2)

    first, other = AdapterNode("first"), BareNode("other")
    one = CanBusLine("one", [first.J1, other.J1])
    two = CanBusLine("two", [first.J1, first.J1])
    harness = Harness("test")
    harness.autodetect(locals())

    diagnostics = validate(harness)
    assert {d.code for d in diagnostics} >= {
        "can-bus-size",
        "can-duplicate-device",
        "can-termination-count",
        "can-termination-position",
    }
    assert any("other.J1" in d.message for d in diagnostics if d.code == "can-termination-position")


def test_can_acknowledgment_is_scoped_to_connector_and_bus():
    first, last, omitted, other = (AdapterNode(label) for label in ("first", "last", "omitted", "other"))
    bus = CanBusLine("CAN", [first.J1, last.J1])
    harness = Harness("test")
    harness.autodetect(locals())

    with pytest.raises(ValueError, match="requires a reason"):
        harness.acknowledge_can_topology(omitted.J1, reason="  ")
    harness.acknowledge_can_topology(first.J1, bus=bus, reason="Routing is pending.")
    harness.acknowledge_can_topology(omitted.J1, reason="Connector is reserved.")

    diagnostics = validate(harness)
    assert [d.code for d in diagnostics] == ["can-unattached-device", "can-unlisted-connector"]
    assert "last.J1" in diagnostics[0].message
    assert "other.J1" in diagnostics[1].message

    # Neither topology acknowledgment can hide termination faults.
    first.J1.network.high._can_terminated = False
    assert "can-termination-count" in {d.code for d in validate(harness)}


def test_validation_reports_the_unsupported_color_on_the_active_wire():
    class Device(Component):
        pin = Pin(1)

    first, last = Device("first"), Device("last")
    seg = first.pin.connect(last.pin)
    harness = Harness("test")
    harness.autodetect(locals())

    assert validate(harness) == []
    seg.color = "invisible"
    [diagnostic] = validate(harness)
    assert diagnostic.code == "unsupported-wire-color"
    assert "invisible" in diagnostic.message
    assert "first" in diagnostic.message


def test_can_route_across_bundles_must_pass_through_the_disconnect():
    first, last = AdapterNode("first"), AdapterNode("last")
    bus = CanBusLine("CAN", [first.J1, last.J1])
    left, right = Bundle("left"), Bundle("right")
    mate = Disconnect("DC1")
    mate.between(first.J1.network, last.J1.network)
    left_root, right_root = left.breakout("root"), right.breakout("root")
    left_root.attach(first.J1, leg_length=1)
    right_root.attach(last.J1, leg_length=1)
    left_root.attach(mate, leg_length=1)
    harness = Harness("test")
    harness.autodetect(locals())

    [diagnostic] = validate(harness)
    assert diagnostic.code == "can-route-disconnected"

    connected = Bundle("connected")
    root = connected.breakout("root")
    root.attach(last.J1, leg_length=1)
    root.attach(mate, leg_length=1)
    connected.freeze()
    harness.bundles = [left, connected]
    assert validate(harness) == []
