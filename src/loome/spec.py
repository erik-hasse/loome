"""Load trusted Python harness specifications."""

from __future__ import annotations

import sys
from pathlib import Path
from threading import RLock
from types import ModuleType

from ._internal.source import LocatedError, SourceLocation, exception_source
from .harness import Harness


class SpecLoadError(LocatedError):
    """A harness specification could not be read or evaluated."""


_import_lock = RLock()


def _import_roots(path: Path) -> list[Path]:
    roots = [path.parent]
    package_root = path.parent
    while (package_root / "__init__.py").is_file():
        package_root = package_root.parent
    roots.append(package_root)
    project_root = next((parent for parent in path.parents if (parent / "pyproject.toml").is_file()), None)
    if project_root is not None:
        roots.append(project_root)
    roots.append(Path.cwd().resolve())
    return list(dict.fromkeys(roots))


def _local_module_names(path: Path, roots: list[Path]) -> set[str]:
    names = set()
    for root in roots:
        if path.parent.is_relative_to(root) and path.parent != root:
            names.add(path.parent.relative_to(root).parts[0])
        for child in root.iterdir():
            if child.suffix == ".py" and child.is_file():
                names.add(child.stem)
            elif child.is_dir() and (root == path.parent or (child / "__init__.py").is_file()):
                names.add(child.name)
    names.discard("loome")
    return {name for name in names if name.isidentifier() and name not in sys.stdlib_module_names}


def load_spec(path: Path) -> Harness:
    """Execute a trusted Python spec and autodetect objects for its module-level harness."""
    try:
        path = path.resolve()
        code = compile(path.read_bytes(), str(path), "exec")
        with _import_lock:
            return _evaluate(path, code)
    except SpecLoadError:
        raise
    except (Exception, SystemExit) as exc:
        raise SpecLoadError(f"{path}: {exc}", source=exception_source(exc) or SourceLocation(str(path))) from exc


def _evaluate(path: Path, code) -> Harness:
    roots = _import_roots(path)
    local_names = _local_module_names(path, roots)
    saved_path = sys.path
    import_paths = [str(root) for root in roots]
    saved_modules = {
        name: module
        for name, module in sys.modules.copy().items()
        if name == "__main__" or name.partition(".")[0] in local_names
    }
    for name in saved_modules:
        del sys.modules[name]

    module = ModuleType("__main__")
    module.__file__ = str(path)
    sys.modules["__main__"] = module
    sys.path = import_paths + [entry for entry in saved_path if entry not in import_paths]
    try:
        namespace = vars(module)
        exec(code, namespace)
        harness = namespace.get("harness")
        if not isinstance(harness, Harness):
            raise SpecLoadError(
                f"{path}: spec must assign a 'harness' variable containing a Harness", source=SourceLocation(str(path))
            )
        harness.autodetect(namespace)
        return harness
    finally:
        sys.path = saved_path
        for name in tuple(sys.modules):
            if name == "__main__" or name.partition(".")[0] in local_names:
                del sys.modules[name]
        sys.modules.update(saved_modules)
