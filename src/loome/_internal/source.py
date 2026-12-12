"""Source locations for diagnostics raised while describing a harness."""

from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class SourceLocation:
    path: str
    line: int | None = None

    def __str__(self) -> str:
        return self.path if self.line is None else f"{self.path}:{self.line}"


class LocatedError(ValueError):
    def __init__(self, *args: object, source: SourceLocation | None = None) -> None:
        super().__init__(*args)
        self.source = source


_INTERNAL_MODULES = sys.stdlib_module_names | {"loome"}


def _is_spec_frame(path: str, module: str) -> bool:
    return not path.startswith("<") and module.partition(".")[0] not in _INTERNAL_MODULES


def connection_source() -> SourceLocation | None:
    frame = sys._getframe(1)
    while frame is not None:
        name = frame.f_globals.get("__name__", "")
        path = frame.f_code.co_filename
        if _is_spec_frame(path, name):
            return SourceLocation(path, frame.f_lineno)
        frame = frame.f_back
    return None


def exception_source(exc: BaseException) -> SourceLocation | None:
    if isinstance(exc, SyntaxError) and exc.filename is not None:
        return SourceLocation(exc.filename, exc.lineno)
    source = None
    trace = exc.__traceback__
    while trace is not None:
        frame = trace.tb_frame
        name = frame.f_globals.get("__name__", "")
        path = frame.f_code.co_filename
        if _is_spec_frame(path, name):
            source = SourceLocation(path, trace.tb_lineno)
        trace = trace.tb_next
    return source
