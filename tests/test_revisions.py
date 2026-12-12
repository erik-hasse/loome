from __future__ import annotations

import json

from loome import Bundle, BusBar, Disconnect, Fuse, Harness
from loome.revisions import render_diff


def _revision(*, branch: str, wire_id: str, pin: int, leg: int, gauge: int, color: str, system: str) -> Harness:
    power = BusBar("Bus")
    fuse = Fuse("Fuse", amps=3)
    load = BusBar(branch)
    pin_a = Disconnect("D1")
    power.connect(fuse, wire_id=wire_id)
    fuse.connect(load, wire_id="LOAD", gauge=gauge, color=color, system=system)
    pin_a.between(fuse, load, pins=[pin])
    trunk = Bundle("Trunk")
    root = trunk.breakout("root")
    tip = trunk.breakout("tip", after=root, length=10)
    root.attach(fuse, 1)
    root.attach(pin_a, 2)
    tip.attach(load, leg)
    harness = Harness("Harness")
    harness.autodetect(locals())
    return harness


def test_diff_compares_active_physical_runs_and_disconnect_pins():
    before = _revision(branch="Old Load", wire_id="REMOVED", pin=1, leg=3, gauge=22, color="R", system="EL")
    after = _revision(branch="New Load", wire_id="ADDED", pin=2, leg=5, gauge=20, color="W", system="AV")

    result = json.loads(render_diff(before, after))

    assert result["version"] == 1
    assert [run["id"] for run in result["added"]] == ["ADDED"]
    assert [run["id"] for run in result["removed"]] == ["REMOVED"]
    fields = {run["id"]: run["fields"] for run in result["changed"]}
    assert set(fields) == {"LOADA", "LOADB"}
    assert fields["LOADA"]["gauge"] == {"before": 22, "after": 20}
    assert fields["LOADA"]["color"] == {"before": "R", "after": "W"}
    assert fields["LOADA"]["system"] == {"before": "EL", "after": "AV"}
    assert fields["LOADA"]["disconnect_pins"]["before"][0]["pin"] == "1"
    assert fields["LOADA"]["disconnect_pins"]["after"][0]["pin"] == "2"
    assert fields["LOADB"]["length"] == {"before": 15, "after": 17}
    assert "Old Load" in fields["LOADB"]["endpoints"]["before"]
    assert "New Load" in fields["LOADB"]["endpoints"]["after"]
    assert "Old Load" in fields["LOADB"]["fingerprint"]["before"]
    assert "New Load" in fields["LOADB"]["fingerprint"]["after"]


def test_diff_ignores_unsplit_wire_endpoint_direction():
    def new_harness(reverse: bool) -> Harness:
        source = BusBar("Source")
        fuse = Fuse("Fuse", amps=5)
        a, b = (fuse, source) if reverse else (source, fuse)
        a.connect(b, wire_id="FEED")
        harness = Harness("Same")
        harness.autodetect({"source": source, "fuse": fuse})
        return harness

    result = json.loads(render_diff(new_harness(False), new_harness(True)))

    assert result["added"] == result["removed"] == result["changed"] == []
