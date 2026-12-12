import sys
from pathlib import Path
from types import ModuleType

import pytest

from loome.spec import SpecLoadError, load_spec
from loome.wire_ids import assign_wire_ids


def _write_spec(path: Path, import_line: str) -> None:
    path.write_text(
        "from loome import Harness\n"
        f"{import_line}\n"
        "source.signal.connect(target.signal)\n"
        "harness = Harness(source.label)\n"
    )


def _write_devices(path: Path, label: str) -> None:
    path.write_text(
        "from loome import Component, Pin\n"
        "class Device(Component):\n"
        "    signal = Pin(1, 'Signal')\n"
        f"source = Device({label!r})\n"
        "target = Device('Target')\n"
    )


def test_repeated_sibling_imports_get_fresh_instances_and_restore_cached_module(tmp_path, monkeypatch):
    saved_path = sys.path
    saved_path_entries = sys.path.copy()
    ambient = ModuleType("loome_spec_devices")
    monkeypatch.setitem(sys.modules, "loome_spec_devices", ambient)
    specs = []
    for label in ("First", "Second"):
        folder = tmp_path / label
        folder.mkdir()
        spec = folder / "harness.py"
        _write_spec(spec, "from loome_spec_devices import source, target")
        _write_devices(folder / "loome_spec_devices.py", label)
        specs.append(spec)

    first, second, first_again = (load_spec(spec) for spec in [*specs, specs[0]])

    assert [harness.name for harness in (first, second, first_again)] == ["First", "Second", "First"]
    assert [len(harness.segments()) for harness in (first, second, first_again)] == [1, 1, 1]
    assert first.components[0] is not first_again.components[0]
    assert sys.modules["loome_spec_devices"] is ambient
    assert sys.path is saved_path
    assert sys.path == saved_path_entries


def test_package_qualified_import_reloads_from_spec_project(tmp_path):
    for label in ("First", "Second"):
        project = tmp_path / label
        package = project / "loome_spec_airframe" / "wiring"
        package.mkdir(parents=True)
        (project / "pyproject.toml").touch()
        _write_spec(package / "harness.py", "from loome_spec_airframe.wiring.devices import source, target")
        _write_devices(package / "devices.py", label)

    for label in ("First", "Second", "First"):
        path = tmp_path / label / "loome_spec_airframe" / "wiring" / "harness.py"
        harness = load_spec(path)
        assert harness.name == label
        assert len(harness.segments()) == 1
        assert not path.with_suffix(".wires.yaml").exists()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("harness = 42", "must assign a 'harness' variable"),
        ("raise RuntimeError('broken')", "broken"),
        ("raise SystemExit('aborted')", "aborted"),
    ],
)
def test_spec_failures_are_library_errors(tmp_path, content, message):
    spec = tmp_path / "spec.py"
    spec.write_text(content)
    saved_path = sys.path

    with pytest.raises(SpecLoadError, match=message) as error:
        load_spec(spec)

    assert str(spec) in str(error.value)
    assert sys.path is saved_path


def test_repeated_example_loads_preserve_assignments():
    examples = Path(__file__).resolve().parents[1] / "examples"
    for name in ("n14ev_axis", "n14ev_g3x"):
        spec = examples / name / "avionics_harness.py"
        first = assign_wire_ids(load_spec(spec), spec, persist=False)
        second = assign_wire_ids(load_spec(spec), spec, persist=False)
        assert first.entries == second.entries
        assert len(first.entries) > 100
