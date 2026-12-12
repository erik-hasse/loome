from pathlib import Path

import pytest
import yaml

from loome import Component, Disconnect, Harness, Pin, Shield
from loome.wire_ids import assign_wire_ids, harness_builder_key


class _Device(Component):
    first = Pin(1, "First")
    second = Pin(2, "Second")


def test_explicit_id_is_reserved_before_automatic_allocation():
    source, target = _Device("Source"), _Device("Target")
    automatic = source.first.connect(target.first)
    explicit = source.second.connect(target.second, wire_id="GEN22W01")
    harness = Harness("Example", components=[source, target])

    assign_wire_ids(harness, None)

    assert automatic.wire_id == "GEN22W02"
    assert explicit.wire_id == "GEN22W01"


def test_duplicate_live_fingerprints_leave_existing_sidecar_and_ids_unchanged(tmp_path):
    source, target = _Device("Source"), _Device("Target")
    original = source.first.connect(target.first)
    harness = Harness("Example", components=[source, target])
    spec = tmp_path / "spec.py"
    sidecar = spec.with_suffix(".wires.yaml")
    assign_wire_ids(harness, spec)
    before = sidecar.read_bytes()
    parallel = target.first.connect(source.first)

    with pytest.raises(ValueError, match="Duplicate wire fingerprint"):
        assign_wire_ids(harness, spec)

    assert sidecar.read_bytes() == before
    assert original.wire_id == "GEN22W01"
    assert parallel.wire_id == ""


def test_duplicate_explicit_shield_and_wire_ids_are_rejected(tmp_path):
    source, target = _Device("Source"), _Device("Target")
    ordinary = source.first.connect(target.first, wire_id="CUSTOM")
    with Shield(label="CUSTOM"):
        shielded = source.second.connect(target.second)
    harness = Harness("Example")
    harness.autodetect({"source": source, "target": target})
    spec = tmp_path / "spec.py"

    with pytest.raises(ValueError, match="Duplicate wire ID 'CUSTOM'"):
        assign_wire_ids(harness, spec)

    assert ordinary.wire_id == "CUSTOM"
    assert shielded.wire_id == ""
    assert not spec.with_suffix(".wires.yaml").exists()


def test_split_wire_label_collision_is_rejected_before_persisting(tmp_path):
    source, target = _Device("Source"), _Device("Target")
    split = source.first.connect(target.first)
    source.second.connect(target.second, wire_id="GEN22W01A")
    disconnect = Disconnect("D")
    disconnect.between(source.first, target.first)
    harness = Harness("Example", components=[source, target], disconnects=[disconnect])
    spec = tmp_path / "spec.py"

    with pytest.raises(ValueError, match="Duplicate physical label 'GEN22W01A'"):
        assign_wire_ids(harness, spec)

    assert split.wire_id == ""
    assert not spec.with_suffix(".wires.yaml").exists()


@pytest.mark.parametrize(
    ("field", "message"), [("id", "Duplicate wire ID"), ("fingerprint", "Duplicate wire fingerprint")]
)
def test_duplicate_sidecar_records_are_rejected(tmp_path, field, message):
    spec = tmp_path / "spec.py"
    sidecar = spec.with_suffix(".wires.yaml")
    active = {"id": "GEN22W01", "fingerprint": "First", "system": "GEN"}
    orphan = {"id": "GEN22W02", "fingerprint": "Second", "system": "GEN"}
    orphan[field] = active[field]
    before = yaml.safe_dump({"version": 1, "wires": [active], "orphans": [orphan]})
    sidecar.write_text(before)

    with pytest.raises(ValueError, match=message):
        assign_wire_ids(Harness("Example"), spec)

    assert sidecar.read_text() == before


def test_reassign_harness_preserves_unchanged_preview_and_recomputes_changed_prefix():
    source, target = _Device("Source"), _Device("Target")
    original = source.second.connect(target.second)
    harness = Harness("Example", components=[source, target])
    assign_wire_ids(harness, None)
    added = source.first.connect(target.first)

    assign_wire_ids(harness, None)

    assert original.wire_id == "GEN22W01"
    assert added.wire_id == "GEN22W02"

    original.system = "PWR"
    assign_wire_ids(harness, None)

    assert original.wire_id == "PWR22W01"
    assert added.wire_id == "GEN22W02"


def test_failed_atomic_replacement_leaves_sidecar_and_ids_unchanged(tmp_path, monkeypatch):
    source, target = _Device("Source"), _Device("Target")
    source.first.connect(target.first)
    harness = Harness("Example", components=[source, target])
    spec = tmp_path / "spec.py"
    sidecar = spec.with_suffix(".wires.yaml")
    assign_wire_ids(harness, spec)
    before = sidecar.read_bytes()
    added = source.second.connect(target.second)

    def fail_replace(self, target):
        assert self.parent == target.parent
        assert self.read_bytes() != before
        raise OSError("replacement failed")

    monkeypatch.setattr(Path, "replace", fail_replace)

    with pytest.raises(OSError, match="replacement failed"):
        assign_wire_ids(harness, spec)

    assert list(tmp_path.iterdir()) == [sidecar]
    assert sidecar.read_bytes() == before
    assert added.wire_id == ""


def test_builder_key_changes_with_physical_runs():
    harness = Harness("Example")
    runs = [{"run_key": "run"}, {"run_key": "other"}]
    split = [{"run_key": "run/A", "side": "A"}, {"run_key": "run/B", "side": "B"}, runs[1]]

    assert harness_builder_key(harness, [], runs) == harness_builder_key(harness, [], list(reversed(runs)))
    assert harness_builder_key(harness, [], runs) != harness_builder_key(harness, [], split)


@pytest.mark.parametrize("bad", ["version: 9\nwires: []", "wires: [", "wires: [{}]", "entries: []"])
def test_invalid_sidecars_are_never_replaced(tmp_path, bad):
    spec = tmp_path / "spec.py"
    sidecar = spec.with_suffix(".wires.yaml")
    sidecar.write_text(bad)
    with pytest.raises(ValueError, match="registry|entry"):
        assign_wire_ids(Harness("example"), spec, persist=True)
    assert sidecar.read_text() == bad
