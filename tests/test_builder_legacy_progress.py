import json
import shutil
import subprocess
from pathlib import Path

import pytest

from loome import Component, Disconnect, Harness, Pin, Shield, assign_wire_ids, load_spec
from loome._internal.cli_builder import _builder_shell
from loome.renderers.assets import asset_text
from loome.renderers.builder import builder_entries_for_script, builder_legacy_progress
from loome.wire_ids import harness_builder_key


@pytest.mark.parametrize(
    ("variant", "archived_plan", "elt_plan", "changed_runs"),
    [
        ("n14ev_axis", "cc072eb7ad24cb73", "68b980703ad050f3", 0),
        ("n14ev_g3x", "078c753680323dc3", "f5b55b6050648490", 6),
    ],
)
def test_builder_rejects_pre_elt_n14ev_plans(variant, archived_plan, elt_plan, changed_runs):
    # Full builder hashes from the unmodified plans at b55df64.
    root = Path(__file__).resolve().parents[1]
    spec = root / "examples" / variant / "avionics_harness.py"
    harness = load_spec(spec)
    assign_wire_ids(harness, spec, persist=False, check=True)
    entries = builder_entries_for_script(harness)
    legacy = builder_legacy_progress(harness, entries)
    # The Axis ELT circuit changed and both variants have corrected DIN signal names.
    # Never certify the old bench records against the revised physical entries.
    assert archived_plan not in (legacy["plan"], legacy["previous"])
    assert legacy["plan"] == elt_plan
    assert set(legacy["keys"].values()) == {entry["run_key"] for entry in entries}
    assert sum(old != new for old, new in legacy["keys"].items()) == changed_runs


def test_builder_maps_old_split_sides_and_requires_the_entire_plan():
    class Device(Component):
        signal = Pin(1)
        feed = Pin(2)

    a, b, hub = (Device(name) for name in ("A", "B", "Hub"))
    a.feed.connect(b.feed, wire_id="FEED")
    disconnect = Disconnect("D")
    with Shield(label="DATA"):
        a.signal.connect(hub.signal)
        hub.signal.connect(b.signal)
    disconnect.between(a.signal, hub.signal)
    disconnect.between(hub.signal, b.signal)
    harness = Harness("Network")
    harness.autodetect(locals())
    assigned = assign_wire_ids(harness, None)
    entries = builder_entries_for_script(harness)
    keys_by_label = {entry["label"]: entry["run_key"] for entry in entries}
    entry = next(e for e in assigned.entries if e.id == "DATA")
    legacy = builder_legacy_progress(harness, entries)
    old_key = f"{entry.run_key}-c1-a"
    assert legacy["keys"][old_key] == keys_by_label["DATA@AB"]
    current_key = harness_builder_key(harness, assigned.entries, entries)
    assert legacy["plan"] != current_key
    shell = _builder_shell(
        builder_key=current_key, pages=[], harness=harness, pin_index={}, progress_name="network.json"
    )
    assert f"const BUILDER_LEGACY_PROGRESS = {json.dumps(legacy)};" in shell

    node = shutil.which("node")
    if node is None:
        return
    js = asset_text("builder.js").partition("let done = loadState();")[0]
    subprocess.run(
        [
            node,
            "-e",
            f"""
const assert = require('node:assert/strict');
const BUILDER_KEY = {json.dumps(current_key)};
const BUILDER_ENTRIES = {json.dumps(entries)};
const BUILDER_LEGACY_PROGRESS = {json.dumps(legacy)};
const document = {{
  querySelector: () => null,
  getElementById: () => null,
  querySelectorAll: () => [],
}};
const storage = new Map();
const localStorage = {{getItem: key => storage.get(key) ?? null}};
{js}
const legacyDone = {json.dumps(old_key)};
const currentDone = {json.dumps(keys_by_label["DATA@AB"])};
const progress = (plan, key) => JSON.stringify({{version: 1, plan, done: [key]}});
const feed = {json.dumps(keys_by_label["FEED"])};
const saved = JSON.stringify({{version: 1, plan: BUILDER_LEGACY_PROGRESS.plan, done: [legacyDone, feed]}});
assert.deepEqual([...readProgress(saved)], [feed]);
assert.equal(needsReview, true);
assert.deepEqual([...readProgress(progress(BUILDER_LEGACY_PROGRESS.previous, currentDone))], []);
assert.deepEqual([...readProgress(progress(BUILDER_KEY, currentDone))], [currentDone]);
assert.throws(() => readProgress(progress('other-legacy-plan', legacyDone)), /different wiring plan/);
assert.throws(() => readProgress(progress(BUILDER_LEGACY_PROGRESS.plan, 'missing')), /different wiring plan/);
storage.set(storagePrefix + BUILDER_LEGACY_PROGRESS.plan, saved);
assert.deepEqual(JSON.parse(progressJSON(loadState())), {{version: 1, plan: BUILDER_KEY, done: [feed]}});
storage.set(storageKey, JSON.stringify({{version: 1, plan: BUILDER_KEY, done: []}}));
assert.equal(loadState().size, 0);
""",
        ],
        check=True,
    )
