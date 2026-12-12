import pytest

from loome import RS232, Bundle, Component, Connector, DifferentialPair, Disconnect, Harness, Pin, Shield, SpliceNode
from loome._internal.shields import segments_for_shield
from loome.layout.engine import PIN_ROW_H, layout
from loome.renderers.context import build_render_context
from loome.renderers.svg import _build_shield_oval_plan, render


def test_overridden_class_wire_is_not_restored_by_the_splice_or_other_pin():
    class A(Component):
        pin = Pin(1)

    class B(Component):
        pin = Pin(1)

    a = A()
    b = B()
    splice = SpliceNode("old")
    old_splice_wire = A.pin.connect(splice)
    A.pin.connect(B.pin)
    replacement = a.pin.connect(b.pin)
    harness = Harness("test")
    harness.autodetect(locals())
    assert harness.segments() == [replacement]

    other = A("Uses class wiring")
    harness.add(other)
    graph = harness.resolve()
    assert {id(graph.template_for(seg)) for seg in graph.segments} == {id(replacement), id(old_splice_wire)}


def test_failed_disconnect_bindings_are_retried_after_missing_wire_is_declared():
    class Device(Component):
        first = Pin(1)
        second = Pin(2)
        third = Pin(3)

    a = Device("A")
    b = Device("B")
    first = a.first.connect(b.first)
    third = a.third.connect(b.third)
    disconnect = Disconnect("D")
    pins = [disconnect.between(getattr(a, name), getattr(b, name))[0] for name in ("first", "second", "third")]
    harness = Harness("test").add(a, b, disconnect)

    for _ in range(2):
        with pytest.raises(ValueError, match="no wire segment found"):
            harness.segments()
        assert first.disconnect_pin is None
        assert third.disconnect_pin is None

    second = a.second.connect(b.second)
    assert harness.segments() == [first, second, third]
    assert all(seg.disconnect_pin is pin for seg, pin in zip((first, second, third), pins, strict=True))


def test_disconnect_cannot_bind_class_wire_overridden_in_effective_harness():
    class Device(Component):
        class J1(Connector):
            pin = Pin(1)

    a = Device("A")
    old = SpliceNode("old")
    new = SpliceNode("new")
    phantom = Device.J1.pin.connect(old)
    a.J1.pin.connect(new)
    disconnect = Disconnect("D")
    disconnect.between(Device.J1.pin, old)
    harness = Harness("test")
    harness.autodetect(locals())

    with pytest.raises(ValueError, match="no wire segment found"):
        harness.segments()
    assert phantom.disconnect_pin is None


def test_disconnect_validation_reports_unattached_endpoint():
    class Device(Component):
        pin = Pin(1)

    a = Device("A")
    b = Device("B")
    a.pin.connect(b.pin)
    disconnect = Disconnect("D")
    disconnect.between(a.pin, b.pin)
    bundle = Bundle("bundle")
    root = bundle.breakout("root")
    root.attach(a, leg_length=1)
    root.attach(disconnect, leg_length=1)
    harness = Harness("test")
    harness.autodetect(locals())
    [warning] = harness.validate_bundles()
    assert "one end unattached" in warning


@pytest.mark.parametrize("late", [False, True])
def test_disconnect_omits_disabled_rs232_ground(late):
    class Serial(Component):
        serial = RS232(1, 2, 3)

    a = Serial("A")
    b = Serial("B")
    disconnect = Disconnect("D")
    if late:
        disconnect.between(a.serial, b.serial)
    (a.serial >> b.serial).ground(False)
    if not late:
        assert len(disconnect.between(a.serial, b.serial)) == 2
    harness = Harness("test").add(a, b, disconnect)

    segments = harness.segments()
    assert len(segments) == 2
    assert all(seg.disconnect_pin is not None for seg in segments)
    assert len(disconnect._pins) == 3
    assert all("GND" not in pin.signal_name for pin in disconnect._pins.values())


def test_each_port_cable_gets_a_drain_on_a_shared_disconnect():
    class Device(Component):
        first = DifferentialPair(1, 2)
        second = DifferentialPair(3, 4)

    a = Device("A")
    b = Device("B")
    disconnect = Disconnect("D")
    a.first.connect(b.first)
    a.second.connect(b.second)
    disconnect.between(a.first, b.first)
    disconnect.between(a.second, b.second)
    harness = Harness("test").add(a, b, disconnect)
    harness.segments()
    harness.segments()

    drains = [pin for pin in disconnect._pins.values() if pin._shield_group is not None]
    assert [pin.number for pin in drains] == [3, 6]
    assert a.first._a.disconnect_pins == [drains[0]]
    assert b.first._a.disconnect_pins == [drains[0]]
    assert a.second._a.disconnect_pins == [drains[1]]
    assert b.second._a.disconnect_pins == [drains[1]]


def test_overridden_shielded_splice_wire_is_absent_from_layout_and_rendering(tmp_path):
    class Source(Component):
        pin = Pin(1)

    class Device(Component):
        pin = Pin(1)

    source = Source("Source")
    left = Device("Left")
    right = Device("Right")
    splice = SpliceNode("splice")
    with Shield(label="PHANTOM-SHIELD") as shield:
        Source.pin.connect(splice, wire_id="PHANTOM-WIRE")
    left.pin.connect(splice, wire_id="EXISTING-LEFT")
    right.pin.connect(splice, wire_id="EXISTING-RIGHT")
    source.pin.connect(right.pin, wire_id="REPLACEMENT")

    harness = Harness("test")
    harness.autodetect(locals())
    drawing = layout(harness)
    assert drawing.pin_rows[id(left.pin)].rect.h == PIN_ROW_H
    assert segments_for_shield(shield.group, harness.segments()) == []

    context = build_render_context(harness, drawing)
    plan = _build_shield_oval_plan(shield.group, context)
    assert not plan.near_rows_by_inst and not plan.far_rows_by_inst
    path = tmp_path / "schematic.svg"
    render(harness, drawing, path)
    svg = path.read_text()
    assert "EXISTING-RIGHT" in svg
    assert "REPLACEMENT" in svg
    assert "PHANTOM" not in svg
