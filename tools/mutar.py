#!/usr/bin/env python3
"""Mutation audit of this package's own tests.

A guard whose removal no test notices is not a guard: it is decoration. Every
row below inverts one documented behaviour of `ordinal_ratchet`; the suite has
to fail for each of them. A row that survives names a behaviour nobody pins,
and that is the finding — not the tool's opinion of itself.

A mutant dies when the suite fails, so the harness is only worth what its
environment is worth. Before it mutates anything it names that environment: an
interpreter with no pytest kills every mutant on import and the sweep reads
`N/N` with nothing tested (measured 29-Nov-2026 on a stock cpython-3.12), and a
baseline that is already red kills them all the same way.

Dev tool, not shipped in the wheel. RC 0 every mutant dies · RC 1 survivors ·
RC 2 the harness itself cannot measure: an anchor is missing or not unique
(`ANCLA`), the target interpreter cannot import pytest (`ENTORNO_SIN_PYTEST`),
or the unmutated suite does not pass (`BASE_EN_ROJO`).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from typing import List, NamedTuple

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _declared_version() -> str:
    """The version the distribution declares, read where it is declared.

    A mutation anchored on a literal version stops measuring the moment the
    version moves: the anchor is found 0 times and the harness reports RC 2.
    """
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    if match is None:
        raise SystemExit("pyproject.toml declares no version")
    if match.group(1) == "0.0.0":
        raise SystemExit("the citation mutation would be a no-op at version 0.0.0")
    return match.group(1)


_DECLARED_VERSION = _declared_version()


class Mutation(NamedTuple):
    path: str
    anchor: str
    replace: str
    label: str


MUTATIONS: List[Mutation] = [
    Mutation(
        "ordinal_ratchet/scanner.py",
        'RE_ORDINAL = re.compile(r"^test_(\\d+)")',
        'RE_ORDINAL = re.compile(r"^test(\\d+)")',
        "ordinal needs the underscore before the digits",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))",
        "isinstance(node, ast.FunctionDef)",
        "async def is read as a definition",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "            yield from _definitions(node.body, nested, path)",
        "            pass",
        "a class body is read",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        'if node.name.startswith("test"):',
        'if node.name.startswith("test_"):',
        "the `test` prefix, not only `test_`",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "if match and not (label and label.search(d.name)):",
        "if match:",
        "the label declaration is honoured in the ordinal pass",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "        if key in first_seen:",
        "        if False and key in first_seen:",
        "same name in one scope is a shadow",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "        if len(by_scope) > 1:",
        "        if len(by_scope) > 99:",
        "one ordinal in two scopes is counted as shared",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "            if len({d.name for d in ds}) < 2:",
        "            if len(ds) < 2:",
        "names are compared, not counts, in one scope",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "RATCHETED = (ORDINAL,)",
        "RATCHETED = (ORDINAL, SHADOW)",
        "a shadow can never be frozen into the baseline",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "        key=lambda d: (d.path, d.line),",
        "        key=lambda d: (d.name,),",
        "every set-aside definition keeps its locus",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "            aside[d.path] = aside.get(d.path, 0) + 1",
        "            aside[d.path] = 1",
        "the set-aside term is counted, not set",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "            unreadable.append(Unreadable(path, error.lineno, error.msg))",
        '            unreadable.append(Unreadable(path, None, "?"))',
        "an unread file names its line and reason",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "    if frozen.label_pattern != label_pattern:",
        "    if False:",
        "a frozen label declaration is checked on read",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "    if frozen.patterns is not None and tuple(sorted(set(patterns))) != frozen.patterns:",
        "    if False:",
        "a frozen glob is checked on read",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        '    if label_pattern:\n        payload["label_pattern"] = label_pattern',
        '    if label_pattern:\n        payload["label_pattern"] = "x"',
        "the baseline writes the label declaration it was frozen with",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "        return tuple(sorted(set(value)))",
        "        return tuple(value)",
        "the frozen globs are compared as a set",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "rc = 1 if (ups or zombies or totals[scanner.SHADOW]) else 0",
        "rc = 1 if (ups or zombies) else 0",
        "a shadow fails the run",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "            elif declared[kind] > now[kind] and path not in blind:",
        "            elif declared[kind] > now[kind]:",
        "an unread file's debt is neither charged nor resolved",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "            if now[kind] > declared[kind]:",
        "            if False:",
        "debt above the baseline is charged",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "if kind in scanner.RATCHETED}",
        "if True}",
        "only ratcheted classes are written to the baseline",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "    if args.strict and (totals[scanner.SHARED] or totals[scanner.EARLY_RUNNER_EXIT]):\n"
        "        rc = 1",
        "    if args.strict and totals[scanner.EARLY_RUNNER_EXIT]:\n        rc = 1",
        "--strict charges a shared ordinal",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "    if args.strict_syntax and unreadable:",
        "    if False:",
        "--strict-syntax refuses an incomplete read",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "        if key in disputed:",
        "        if False:",
        "two homonym roots keep two keys",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "        if not sibling or sibling in seen:",
        "        if True:",
        "the sibling naming convention is counted",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "    if args.write_baseline and unreadable:",
        "    if False:",
        "no baseline is frozen over an incomplete universe",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        '                    "label_files": [',
        '                    "label_file": [',
        "the census is published under its declared key",
    ),
    Mutation(
        "ordinal_ratchet/__init__.py",
        '    __version__ = _installed_version("test-ordinal-ratchet")',
        '    __version__ = "0.1.0"',
        "the version is the installed one, not a literal",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        'parser.add_argument("--version", action="version", version="%(prog)s " + _VERSION)',
        'parser.add_argument("--version", action="version", version="%(prog)s 0.1.0")',
        "the CLI reports the package version, not its own literal",
    ),
    Mutation(
        "CITATION.cff",
        'version: "%s"' % _DECLARED_VERSION,
        'version: "0.0.0"',
        "a citation names the version the distribution declares",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        'RUNNERS_OF_THE_SNAPSHOT = ("unittest.main",)',
        "RUNNERS_OF_THE_SNAPSHOT = ()",
        "only a runner that snapshots the namespace is charged",
    ),
    Mutation(
        "ordinal_ratchet/scanner.py",
        "RATCHETED = (ORDINAL,)",
        "RATCHETED = (ORDINAL, EARLY_RUNNER_EXIT)",
        "tests left behind a runner are never frozen into the baseline",
    ),
    Mutation(
        "ordinal_ratchet/cli.py",
        "if args.strict and (totals[scanner.SHARED] or totals[scanner.EARLY_RUNNER_EXIT]):",
        "if args.strict and totals[scanner.SHARED]:",
        "--strict charges the tests a runner left behind",
    ),
]

# A mutation no test should notice must survive. It measures the harness, not the
# tool: with a partial sandbox every mutant dies for the same wrong reason and the
# audit publishes a green it did not earn. A control that dies is RC 2.
CONTROLS: List[Mutation] = [
    Mutation(
        ".zenodo.json",
        '"keywords": [',
        '"keywords": ["control-never-asserted", ',
        "CONTROL: a keyword no test asserts survives",
    ),
]


def preflight() -> "int | None":
    """Name the environment before mutating: RC 2 when a death would prove nothing.

    Two failures look exactly like a clean sweep, because both make every mutant
    "die": no runner, and a red baseline. Neither is measured by the sweep, and
    the control that catches them afterwards names the wrong cause — so both are
    measured here, before the first mutant, and each keeps its own name.
    """
    done = subprocess.run(
        [sys.executable, "-c", "import pytest"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if done.returncode != 0:
        lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
        print(
            "RC 2: ENTORNO_SIN_PYTEST: %s cannot import pytest (%s); aborting before the "
            "first mutant — without a runner every mutant dies on import and the sweep "
            "would publish a green nobody measured"
            % (sys.executable, lines[-1] if lines else "no output"),
            file=sys.stderr,
        )
        return 2
    base = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests"],
        cwd=str(ROOT),
        env=dict(os.environ, PYTHONPATH=str(ROOT)),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if base.returncode != 0:
        print(
            "RC 2: BASE_EN_ROJO: the unmutated suite fails (RC %d); a mutant that dies "
            "over a red baseline is not evidence about the mutation"
            % base.returncode,
            file=sys.stderr,
        )
        return 2
    return None


def one(mutation: Mutation) -> str:
    """None when the mutant is dead (the suite fails), else why it lived."""
    with tempfile.TemporaryDirectory(prefix="mut-") as tmp:
        sandbox = pathlib.Path(tmp) / "tree"
        shutil.copytree(
            ROOT,
            sandbox,
            ignore=shutil.ignore_patterns(
                "__pycache__", "*.egg-info", "dist", "build", ".git", ".venv", ".venv-*"
            ),
        )
        target = sandbox / mutation.path
        source = target.read_text(encoding="utf-8")
        if source.count(mutation.anchor) != 1:
            return "anchor found %d times" % source.count(mutation.anchor)
        target.write_text(source.replace(mutation.anchor, mutation.replace), encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(sandbox))
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-x", "tests"],
            cwd=str(sandbox),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        return None if done.returncode != 0 else "no test failed"


def main(argv: List[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="machine-readable result")
    args = parser.parse_args(argv)

    corte = preflight()
    if corte is not None:
        return corte

    rows = []
    controls = []
    broken = False
    for mutation in MUTATIONS:
        lived = one(mutation)
        if lived is not None and lived.startswith("anchor"):
            broken = True
        rows.append({"label": mutation.label, "killed": lived is None, "why": lived})

    for control in CONTROLS:
        lived = one(control)
        if lived is None:
            broken = True
            print(
                "RC 2: a control died — the harness measures its own sandbox, not the tool: %s"
                % control.label,
                file=sys.stderr,
            )
        elif lived.startswith("anchor"):
            broken = True
        controls.append({"label": control.label, "survived": lived is not None})

    killed = sum(1 for row in rows if row["killed"])
    if args.json:
        print(
            json.dumps(
                {"mutations": len(rows), "killed": killed, "rows": rows, "controls": controls},
                indent=2,
            )
        )
    else:
        for row in rows:
            verdict = "KILLED  " if row["killed"] else "SURVIVED"
            print("%s %s%s" % (verdict, row["label"], "" if row["killed"] else " — %s" % row["why"]))
        print("%d mutations · %d killed · %d survived" % (len(rows), killed, len(rows) - killed))
        for row in controls:
            print("CONTROL survived %s" % row["label"] if row["survived"] else "CONTROL DIED %s" % row["label"])
    if broken:
        print("RC 2: the harness cannot measure: an anchor is missing or not unique", file=sys.stderr)
        return 2
    return 0 if killed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
