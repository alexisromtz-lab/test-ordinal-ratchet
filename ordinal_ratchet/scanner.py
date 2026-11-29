"""Collisions between test names: silent shadowing and reused ordinals.

Two different defects share one cause: a test's name is an identifier, and
identifiers get reused when branches merge.

  shadow  two definitions of the SAME name in the SAME scope. Python keeps the
          last binding and the first one never runs: the test disappears while
          git reports no conflict, because the text never collides.
  ordinal two DIFFERENT names sharing a numeric prefix (`test_36_a`,
          `test_36_b`). Both run, but any reference to "test_36" stops being
          injective: `-k test_36` and the reports cannot tell them apart.
  shared  the same ordinal in different classes of one file. Legal: separate
          scopes, both run. Counted and published, never charged by default.
  early_runner_exit
          a `test*` definition placed BELOW `if __name__ == "__main__":
          unittest.main()`. The file runs, prints OK, and leaves those tests
          unregistered: the namespace `unittest.main()` collects from is a
          snapshot taken before they exist. Published always, charged by
          `--strict`.

Read with `ast`, not with regular expressions: a name inside a docstring or a
comment is not a definition.

A number glued to a word is not a sequence ordinal (`test_1d_margins`,
`test_20news`, `test_20643_comment` are a dimension, a dataset and an issue
number). No lexical rule separates those from `test_08b_case`, which IS the
sub-case *b* of ordinal 8, so the label space is declared by the repository
(`--label-pattern`) and never guessed here.
"""

from __future__ import annotations

import ast
import dataclasses
import re
from typing import Dict, Iterable, Iterator, List, Optional, Pattern, Sequence, Tuple

RE_ORDINAL = re.compile(r"^test_(\d+)")

SHADOW = "shadow"
ORDINAL = "ordinal"
SHARED = "shared"
EARLY_RUNNER_EXIT = "early_runner_exit"

#: Only these can be frozen into the baseline. `shared` is counted and published
#: but never fails by default: two classes of one file may reuse an ordinal
#: without a single test stopping to run. `shadow` and `early_runner_exit` are
#: never here: both are tests that no longer run, so a baseline that could hold
#: them would turn the guard into decoration on the first `--write-baseline`.
RATCHETED = (ORDINAL,)
CLASSES = (SHADOW, ORDINAL, SHARED, EARLY_RUNNER_EXIT)

#: Runners that read the module's globals AT THE INSTANT they execute.
#: `unittest.main()` collects from the `__main__` namespace, so a definition
#: placed below it is never registered: the file prints `OK` while carrying
#: tests nobody ran. `pytest.main([__file__])` is deliberately NOT here: it
#: re-reads the file from disk, and measured against a real case (a guard at
#: :1307 with 9 tests behind it) it collected 67 of 67 -- charging it would be a
#: false positive on a legal file.
RUNNERS_OF_THE_SNAPSHOT = ("unittest.main",)


@dataclasses.dataclass(frozen=True)
class Definition:
    path: str
    scope: str
    name: str
    line: int


@dataclasses.dataclass(frozen=True)
class Collision:
    kind: str
    path: str
    scope: str
    name: str
    line: int
    first: int

    def report_line(self) -> str:
        if self.kind == SHADOW:
            return "%s:%d %s.%s overwrites the definition at :%d (that test never runs)" % (
                self.path,
                self.line,
                self.scope,
                self.name,
                self.first,
            )
        if self.kind == EARLY_RUNNER_EXIT:
            return (
                "%s:%d %s.%s sits below the `__main__` runner at :%d"
                " (running the file directly collects the namespace before it exists)"
                % (self.path, self.line, self.scope, self.name, self.first)
            )
        if self.kind == SHARED:
            return "%s:%d %s since :%d (legal: no test stops running)" % (
                self.path,
                self.line,
                self.name,
                self.first,
            )
        return "%s:%d %s.%s reuses the ordinal of the definition at :%d" % (
            self.path,
            self.line,
            self.scope,
            self.name,
            self.first,
        )


def _definitions(body: List[ast.stmt], scope: str, path: str) -> Iterator[Definition]:
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test"):
                yield Definition(path, scope, node.name, node.lineno)
        elif isinstance(node, ast.ClassDef):
            nested = node.name if scope == "module" else scope + "." + node.name
            yield from _definitions(node.body, nested, path)


def definitions(source: str, path: str) -> List[Definition]:
    """`test*` definitions of one source, with their scope. `ast` or nothing."""
    tree = ast.parse(source)
    return list(_definitions(tree.body, "module", path))


def _calls(node: ast.AST, target: str) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Call) and ast.unparse(sub.func) == target:
            return True
    return False


def early_exits_of(source: str, path: str) -> List[Collision]:
    """Tests defined BELOW a `__main__` runner that reads the namespace too early.

    The guard is not the defect: at the end of a module it is the canonical
    idiom, and the scan is silent there. The defect is the order. Measured on a
    real file of the corpus this was found in
    (`tests/test_preparar_manifiesto_evidencia.py`, guard at :265, one class
    behind it): running the file printed `Ran 17 tests ... OK` with RC 0, and a
    collector that reads the file printed 27 -- ten tests were absent from every
    direct run, and nothing said so.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []  # already unreadable elsewhere: one verdict per file, not two
    body = tree.body
    found: List[Collision] = []
    seen = set()
    for index, node in enumerate(body):
        if not isinstance(node, ast.If) or "__main__" not in ast.unparse(node.test):
            continue
        if not any(_calls(node, runner) for runner in RUNNERS_OF_THE_SNAPSHOT):
            continue
        for d in _definitions(body[index + 1 :], "module", path):
            key = (d.scope, d.name, d.line)
            if key in seen:
                continue
            seen.add(key)
            found.append(
                Collision(EARLY_RUNNER_EXIT, path, d.scope, d.name, d.line, node.lineno)
            )
    return found


def early_exits(sources: Dict[str, str]) -> List[Collision]:
    """Every `early_runner_exit` of the universe, path by path."""
    every: List[Collision] = []
    for path in sorted(sources):
        every.extend(early_exits_of(sources[path], path))
    return every


def collisions(
    defs: Sequence[Definition], label: Optional[Pattern[str]] = None
) -> List[Collision]:
    """Shadow always; ordinal inside one scope; `shared` only counted.

    `label` names tests whose number is a label rather than a sequence ordinal.
    It never reaches the shadow pass: two identical names are two identical
    names, whatever the pattern says.
    """
    found: List[Collision] = []

    first_seen: Dict[Tuple[str, str, str], int] = {}
    for d in defs:
        key = (d.path, d.scope, d.name)
        if key in first_seen:
            found.append(Collision(SHADOW, d.path, d.scope, d.name, d.line, first_seen[key]))
        else:
            first_seen[key] = d.line

    groups: Dict[Tuple[str, int], List[Definition]] = {}
    for d in defs:
        match = RE_ORDINAL.match(d.name)
        if match and not (label and label.search(d.name)):
            groups.setdefault((d.path, int(match.group(1))), []).append(d)

    for (path, number), group in sorted(groups.items()):
        by_scope: Dict[str, List[Definition]] = {}
        for d in group:
            by_scope.setdefault(d.scope, []).append(d)
        if len(by_scope) > 1:
            first = min(d.line for d in group)
            found.append(
                Collision(
                    SHARED,
                    path,
                    "*",
                    "ordinal %d in %d scopes" % (number, len(by_scope)),
                    first,
                    first,
                )
            )
        for scope, ds in by_scope.items():
            if len({d.name for d in ds}) < 2:
                continue
            ordered = sorted(ds, key=lambda d: d.line)
            for d in ordered[1:]:
                found.append(Collision(ORDINAL, path, scope, d.name, d.line, ordered[0].line))
    return found


def count(cols: Iterable[Collision]) -> Dict[str, int]:
    return {kind: sum(1 for c in cols if c.kind == kind) for kind in CLASSES}


def labels_set_aside(
    defs: Sequence[Definition], label: Optional[Pattern[str]]
) -> List[Definition]:
    """The DEFINITIONS the declaration kept out of the ordinal pass, so none is silent.

    Definitions, not distinct names: one label name used in three files is three
    tests set aside, and collapsing them loses both the count and the locus.
    """
    if label is None:
        return []
    return sorted(
        (d for d in defs if RE_ORDINAL.match(d.name) and label.search(d.name)),
        key=lambda d: (d.path, d.line),
    )


@dataclasses.dataclass(frozen=True)
class FileLabel:
    """One file's ordinal space, split into the part read and the part set aside.

    `ordinal_space = read + set_aside`, a disjoint union counted term by term:
    neither summand is obtained by subtracting the other from a total.
    """

    path: str
    set_aside: int
    read: int

    def report_line(self) -> str:
        return "%s: %d set aside, %d read" % (self.path, self.set_aside, self.read)


def label_census(
    defs: Sequence[Definition], label: Optional[Pattern[str]]
) -> List[FileLabel]:
    """Per file with at least one set-aside name: the two terms of its ordinal space.

    A scalar says how much was set aside but not where, and a count without a
    locus is not a measurement: the file whose ordinal space is half-read is the
    one a reader has to be able to find.
    """
    if label is None:
        return []
    aside: Dict[str, int] = {}
    read: Dict[str, int] = {}
    for d in defs:
        if not RE_ORDINAL.match(d.name):
            continue
        if label.search(d.name):
            aside[d.path] = aside.get(d.path, 0) + 1
        else:
            read[d.path] = read.get(d.path, 0) + 1
    return [FileLabel(path, aside[path], read.get(path, 0)) for path in sorted(aside)]


@dataclasses.dataclass(frozen=True)
class Unreadable:
    """A file that was not read: the loss is named, line and reason included."""

    path: str
    lineno: Optional[int]
    reason: str

    def report_line(self) -> str:
        if self.lineno is None:
            return "%s (%s)" % (self.path, self.reason)
        return "%s (line %d: %s)" % (self.path, self.lineno, self.reason)


def scan(
    sources: Dict[str, str], label: Optional[Pattern[str]] = None
) -> Tuple[List[Collision], List[Unreadable], List[Definition], List[FileLabel]]:
    """Return (collisions, unreadable, set_aside, census), one parse per file.

    A source that does not parse is not guessed, and it joins no census: an
    unread file has no measured ordinal space, not an empty one.
    """
    every: List[Collision] = []
    unreadable: List[Unreadable] = []
    aside: List[Definition] = []
    seen: List[Definition] = []
    for path in sorted(sources):
        try:
            found = definitions(sources[path], path)
        except SyntaxError as error:
            unreadable.append(Unreadable(path, error.lineno, error.msg))
            continue
        seen.extend(found)
        every.extend(collisions(found, label))
        aside.extend(labels_set_aside(found, label))
    return every, unreadable, aside, label_census(seen, label)
