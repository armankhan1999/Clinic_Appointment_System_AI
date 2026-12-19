"""The `regex` module, typed, for tenant identifier patterns (P6-S03).

Presidio 2.2.366 compiles its patterns with `regex`, whose matching takes a timeout that stops a runaway match
inside the thread that runs it; the standard `re` module has none. `regex` ships no type information, so it is
loaded here once and given the narrow interface this package uses.
"""

import importlib
from collections.abc import Callable, Iterator
from typing import Final, Protocol


class Match(Protocol):
    def span(self) -> tuple[int, int]: ...


class CompiledPattern(Protocol):
    def finditer(self, string: str, *, timeout: float | None = None) -> Iterator[Match]: ...


_regex = importlib.import_module("regex")
# Presidio's global flags for its own patterns (pattern_recognizer.py): the same matching for tenant patterns.
FLAGS: Final[int] = _regex.DOTALL | _regex.MULTILINE | _regex.IGNORECASE
_compile: Final[Callable[[str, int], CompiledPattern]] = _regex.compile
PatternError: Final[type[Exception]] = _regex.error


def compile_pattern(pattern: str) -> CompiledPattern:
    """Raises PatternError for a pattern that does not compile."""
    return _compile(pattern, FLAGS)
