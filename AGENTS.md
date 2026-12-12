# Working on Loome

Loome describes aircraft wiring harnesses in Python. Read [README.md](README.md) for the public DSL,
[BACKLOG.md](BACKLOG.md) for planned work and `uv run loome --help` for current commands.
Use `examples/minimal.py` for a small spec and the N14EV examples for integration checks.

For ongoing backlog work, resume from `BACKLOG.md` and update its checklist with completed work and remaining scope.

## Protect the installed N14EV wings

Preserve wing endpoints, disconnect pin assignments, A/B orientation and installed markings in both
`examples/n14ev_axis/` and `examples/n14ev_g3x/`.

| Connection | Installed marking |
|---|---|
| Left Wing Root pin 5 to pitot signal, wing side | `AD22W18B` |
| Left light ground | `LGHT14B18` |
| Right light ground | `LGHT14B19` |
| OAT cable | Unmarked. `AD22SH20` is for tracking only. |

Run `uv run pytest tests/test_as_built.py` after changes to wiring, identity, disconnects or reports.
The wing fixtures independently record installed hardware. Verify any proposed fixture change against
the actual build. Never regenerate these fixtures from a changed spec to make tests pass.

## Workflow and side effects

- Use `uv sync` to install dependencies, `uv run pytest` for the suite and `uv run pre-commit run -a` for checks.
- Only load trusted specs. They execute Python code. Autodetection freezes bundles and collecting segments
  resolves pending disconnects. Resolve and assign again after editing the wiring.
- Check registry drift with `uv run loome bom <spec.py> --check-wire-ids`. Review registry changes before
  persisting with `--write-wire-ids`. The Python API writes by default when given a path. Use
  `assign_wire_ids(harness, path, persist=False)` to preview or `assign_wire_ids(harness, None)` for isolated tests.
- Keep reference PDFs in `manuals/` out of Git. Commit generated output only for intentional fixtures or docs.

## Engineering principles

- Follow existing DSL conventions. Preserve per-instance pin ownership and binding. Instance wiring overrides
  class defaults even when the same wire is reachable through a splice or the opposite endpoint.
- Use the resolved graph for connectivity and the fabrication plan for physical runs. Share endpoint, shield,
  system and color rules across outputs. Keep reports independent of SVG rendering.
- Keep wire identities unique and stable across reloads. Preserve orphaned IDs and keep builder progress
  separate from the registry. Distinguish tracking IDs from printable labels.
- Disconnects split physical runs while preserving the electrical connection. Treat adjacent CAN devices as
  cable pairs. Exclude local grounds and layout-only drain stubs from fabrication. Keep unknown lengths distinct
  from zero.
- Keep pin and leg ordering in layout. Renderers should consume shared layout and rendering data.
- Document public behavior changes in the README. Export new public concepts from `src/loome/__init__.py`
  and `__all__`. Test DSL changes with a realistic spec using `Harness.autodetect()`.

## Regression checks

- For wire IDs and reports, test registry round trips and agreement across affected outputs.
- For bundle and length changes, cover unresolved routes and validation diagnostics.
- For rendering, run focused layout and renderer tests before `tests/test_schematic_golden.py`.
  Update `tests/fixtures/schematic_golden.svg` only for intentional visual changes. Inspect the SVG and diff.
