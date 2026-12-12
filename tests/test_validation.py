from loome import Bundle, Component, Connector, Fuse, FuseBlock, GroundSymbol, Harness, Pin
from loome.validation import validate


def test_validate_reports_duplicate_labels_and_active_pin_numbers():
    class Device(Component):
        class J1(Connector):
            first = Pin(1)
            second = Pin("1")
            unused_alias = Pin(1)

    a = Device("device")
    b = Device("device")
    gnd = GroundSymbol("GND")
    a.J1.first.connect(gnd)
    a.J1.second.connect(gnd)
    harness = Harness("test")
    harness.autodetect(locals())

    diagnostics = validate(harness)
    assert {d.code for d in diagnostics} == {"duplicate-component-label", "duplicate-pin-number"}
    assert all(d.severity == "error" for d in diagnostics)
    duplicate_pin = next(d for d in diagnostics if d.code == "duplicate-pin-number")
    assert "Unused Alias" not in duplicate_pin.message


def test_validate_scopes_protective_device_ids_and_flags_unconnected_terminals():
    left = FuseBlock("left")
    right = FuseBlock("right")
    left.place(1, Fuse("main"))
    right.place(1, Fuse("main"))
    ground = GroundSymbol("GND")
    harness = Harness("test").add(left, right, ground)

    [diagnostic] = validate(harness)
    assert diagnostic.code == "disconnected-terminal"
    assert diagnostic.severity == "warning"

    left.place(2, Fuse("main"))
    assert {d.code for d in validate(harness)} == {"disconnected-terminal", "duplicate-terminal-id"}


def test_validate_preserves_bundle_warning_text():
    class Device(Component):
        pin = Pin(1)

    a = Device("A")
    b = Device("B")
    a.pin.connect(b.pin)
    bundle = Bundle("bundle")
    bundle.breakout("root").attach(a, leg_length=1)
    harness = Harness("test")
    harness.autodetect(locals())

    [diagnostic] = validate(harness)
    assert diagnostic.code == "bundle-topology"
    assert diagnostic.severity == "warning"
    assert [diagnostic.message] == harness.validate_bundles()
