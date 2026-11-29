"""CLI for `test-ordinal-ratchet`.

Output contract:

  RC 0  nothing increased over the declared baseline (which may be zero)
  RC 1  a NEW collision, a counter above the baseline, or declared debt that no
        longer exists (zombie debt: it was resolved, remove it)
  RC 2  invalid usage, no test file at all (absence of subject is not zero),
        nothing at all could be parsed, or a file does not parse under
        --strict-syntax

A file that does not parse is NOT a veto over the rest of the repository. It is
reported as not measured: it cannot hide a collision (it is never counted as
zero) and it cannot free declared debt (it is never reported as a zombie). An
older interpreter then still audits the 99% of a modern suite it can read.

The same rule governs labels. `test_1d_margins` carries a dimension and
`test_08b_case` carries the sub-case b of ordinal 8; the two are
syntactically identical, so which numbers are labels is DECLARED by the
repository (`--label-pattern`) and never guessed. Rows kept out this way are
counted and printable, and `shadow` is exempt: two identical names are two
identical names whatever the pattern claims.

The baseline is a JSON file holding the INHERITED debt. The ratchet turns one
way: the declared count may go down, never up.

By default only the rows that justify the RC are printed; the totals travel in
the header. `--detail` lists every row, `--json` emits all of them.
"""

from __future__ import annotations

import argparse
import collections
import dataclasses
import json
import pathlib
import re
import sys
from typing import Dict, List, Optional, Sequence, Tuple, Union

from . import __version__ as _VERSION
from . import scanner

DEFAULT_BASELINE = ".ordinal-ratchet.json"
BASELINE_VERSION = 1

Counts = Dict[str, int]
ByFile = Dict[str, Counts]


SIBLING = {"test_*.py": "*_test.py", "*_test.py": "test_*.py"}


def _collect(
    paths: Sequence[str], patterns: Sequence[str]
) -> Tuple[List[Tuple[str, pathlib.Path]], List[str]]:
    """Return (key, file) pairs. The key is relative to the argument that found it.

    An absolute key would tie the baseline to the machine where it was frozen,
    and the inherited debt would stop being readable after a clone.

    One file reached twice is one file, and it is deduplicated by its resolved
    path. Two DIFFERENT files that merely share a relative key (`a/tests/
    test_x.py` and `b/tests/test_x.py`, reached through two arguments) are two
    files, and both are measured: the key of each is prefixed with the argument
    it came from, so the baseline stays portable and no file is dropped in
    silence. Keying by the relative path alone made the second file invisible,
    collisions included.
    """
    found: List[Tuple[str, str, pathlib.Path]] = []
    missing: List[str] = []
    for raw in paths:
        entry = pathlib.Path(raw)
        if entry.is_dir():
            for pattern in patterns:
                for path in sorted(entry.rglob(pattern)):
                    found.append((raw, path.relative_to(entry).as_posix(), path))
        elif entry.is_file():
            found.append((raw, entry.name, entry))
        else:
            missing.append(raw)

    unique: Dict[pathlib.Path, Tuple[str, str, pathlib.Path]] = {}
    for row in found:
        unique.setdefault(row[2].resolve(), row)
    rows = list(unique.values())

    counts = collections.Counter(key for _, key, _ in rows)
    disputed = {key for key, times in counts.items() if times > 1}
    files: List[Tuple[str, pathlib.Path]] = []
    for argument, key, path in rows:
        if key in disputed:
            key = pathlib.Path(argument).as_posix().rstrip("/") + "/" + key
        files.append((key, path))
    return sorted(files), missing


def _other_convention(
    paths: Sequence[str], patterns: Sequence[str], files: Sequence[Tuple[str, pathlib.Path]]
) -> Dict[str, List[str]]:
    """Files a sibling naming convention reaches and the chosen patterns do not.

    `test_*.py` and `*_test.py` are the same convention spelled two ways, and a
    repository uses one of them: measured on pytest, the default pattern leaves
    `testing/acceptance_test.py` and four more unread. A zero over a universe
    declared by a single glob is not a zero until the sibling glob is counted.
    """
    read = {path.resolve() for _, path in files}
    seen = set(patterns)
    out: Dict[str, List[str]] = {}
    for pattern in patterns:
        sibling = SIBLING.get(pattern)
        if not sibling or sibling in seen:
            continue
        seen.add(sibling)
        hits: List[str] = []
        for raw in paths:
            entry = pathlib.Path(raw)
            if entry.is_dir():
                for path in sorted(entry.rglob(sibling)):
                    if path.resolve() not in read:
                        hits.append(path.relative_to(entry).as_posix())
        if hits:
            out[sibling] = hits
    return out


def _declare_other(other: Dict[str, List[str]], outside: bool) -> None:
    """Name, on stderr, the files a single glob left out of the universe."""
    for pattern, hits in sorted(other.items()):
        verb = "matches" if len(hits) == 1 else "match"
        if outside:
            print(
                "  %s %s `%s` (e.g. %s): add --pattern '%s'"
                % (_files(len(hits)), verb, pattern, hits[0], pattern),
                file=sys.stderr,
            )
        else:
            print(
                "note: %s %s `%s` and were not read (add --pattern '%s', e.g. %s)"
                % (_files(len(hits)), verb, pattern, pattern, hits[0]),
                file=sys.stderr,
            )


def _read(files: Sequence[Tuple[str, pathlib.Path]]) -> Dict[str, str]:
    sources: Dict[str, str] = {}
    for key, path in files:
        try:
            sources[key] = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            sources[key] = ""
    return sources


def _as_patterns(value: object) -> Optional[Tuple[str, ...]]:
    """A baseline's `pattern` as a comparable tuple; None when it declares nothing."""
    if isinstance(value, str):
        return (value,)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return tuple(sorted(set(value)))
    return None


@dataclasses.dataclass(frozen=True)
class Baseline:
    """Inherited debt plus the universe it was frozen over.

    The two are one object: a count is a count *over* a keyspace, and comparing a
    baseline against a different universe reports a change of subject as debt.
    """

    debt: "ByFile"
    patterns: Optional[Tuple[str, ...]] = None
    label_pattern: Optional[str] = None


def _universe_mismatch(
    frozen: Baseline, patterns: Sequence[str], label_pattern: Optional[str]
) -> Optional[str]:
    """Why this run is not comparable to the baseline, or None when it is."""
    if frozen.patterns is not None and tuple(sorted(set(patterns))) != frozen.patterns:
        return "the baseline was frozen over `%s`; this run measures `%s`" % (
            "`, `".join(frozen.patterns),
            "`, `".join(patterns),
        )
    if frozen.label_pattern != label_pattern:
        if frozen.label_pattern is None:
            return "the baseline was frozen with no --label-pattern; this run sets aside `%s`" % (
                label_pattern,
            )
        if label_pattern is None:
            return "the baseline was frozen with --label-pattern `%s`; this run declares none" % (
                frozen.label_pattern,
            )
        return "the baseline was frozen with --label-pattern `%s`; this run declares `%s`" % (
            frozen.label_pattern,
            label_pattern,
        )
    return None


def _load_baseline(path: pathlib.Path) -> Tuple[Baseline, Optional[str]]:
    if not path.is_file():
        return Baseline({}), None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return Baseline({}), "unreadable baseline: %s" % error
    debt = data.get("debt")
    if not isinstance(debt, dict):
        return Baseline({}), "baseline without a `debt` object"
    clean: ByFile = {}
    for name, counts in debt.items():
        if not isinstance(counts, dict):
            return Baseline({}), "baseline entry that is not an object: %s" % name
        clean[str(name)] = {kind: int(counts.get(kind, 0) or 0) for kind in scanner.CLASSES}
    label = data.get("label_pattern")
    return (
        Baseline(clean, _as_patterns(data.get("pattern")), label if isinstance(label, str) else None),
        None,
    )


def _measured_by_file(cols: Sequence[scanner.Collision]) -> ByFile:
    out: ByFile = {}
    for c in cols:
        out.setdefault(c.path, {kind: 0 for kind in scanner.CLASSES})[c.kind] += 1
    return out


def _compare(
    measured: ByFile, baseline: ByFile, unreadable: Sequence[str] = ()
) -> Tuple[ByFile, ByFile]:
    """Charged increases and resolved debt. A file that would not parse is neither.

    Its declared debt cannot be called resolved: it was never looked at.
    """
    blind = set(unreadable)
    ups: ByFile = {}
    zombies: ByFile = {}
    for path in sorted(set(measured) | set(baseline)):
        now = measured.get(path, {kind: 0 for kind in scanner.CLASSES})
        declared = baseline.get(path, {kind: 0 for kind in scanner.CLASSES})
        for kind in scanner.RATCHETED:
            if now[kind] > declared[kind]:
                ups.setdefault(path, {})[kind] = now[kind] - declared[kind]
            elif declared[kind] > now[kind] and path not in blind:
                zombies.setdefault(path, {})[kind] = declared[kind] - now[kind]
    return ups, zombies


def _debt_of(measured: ByFile) -> ByFile:
    return {
        path: {kind: value for kind, value in counts.items() if kind in scanner.RATCHETED}
        for path, counts in measured.items()
        if any(counts.get(kind) for kind in scanner.RATCHETED)
    }


def _write_baseline(
    path: pathlib.Path,
    pattern: Union[str, List[str]],
    measured: ByFile,
    label_pattern: Optional[str] = None,
) -> None:
    payload = {"version": BASELINE_VERSION, "pattern": pattern, "debt": _debt_of(measured)}
    if label_pattern:
        payload["label_pattern"] = label_pattern
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _summary(measured: ByFile) -> Counts:
    return {kind: sum(c.get(kind, 0) for c in measured.values()) for kind in scanner.CLASSES}


def _files(n: int) -> str:
    return "1 file" if n == 1 else "%d files" % n


def _definitions(n: int) -> str:
    return "1 test definition" if n == 1 else "%d test definitions" % n


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="test-ordinal-ratchet",
        description="Detect test names that overwrite each other or reuse an ordinal, "
        "with a one-way ratchet over inherited debt.",
    )
    parser.add_argument("--version", action="version", version="%(prog)s " + _VERSION)
    parser.add_argument("paths", nargs="*", default=["."], help="directories or files")
    parser.add_argument(
        "--pattern",
        action="append",
        default=None,
        help="file glob inside directories, repeatable (default test_*.py; "
        "add --pattern '*_test.py' where the suite spells it that way)",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="debt baseline (default %s next to the working directory)" % DEFAULT_BASELINE,
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="freeze the current counts as inherited debt",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--detail",
        action="store_true",
        help="also list the rows that are not charged (inherited and shared)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="also fail when two scopes of one file reuse an ordinal, or when a"
        " `test*` definition sits below a `__main__` runner",
    )
    parser.add_argument(
        "--strict-syntax",
        action="store_true",
        help="fail with RC 2 when any file does not parse (default: report it and read the rest)",
    )
    parser.add_argument(
        "--label-pattern",
        default=None,
        metavar="REGEX",
        help="tests whose NAME matches are not read as sequence ordinals (a dimension, a "
        "dataset or an issue number: `^test_\\d+[a-zA-Z]`, `^test_[1-5]\\d\\d_`). Never affects shadow",
    )
    args = parser.parse_args(argv)

    label = None
    if args.label_pattern:
        try:
            label = re.compile(args.label_pattern)
        except re.error as error:
            print(
                "RC 2: --label-pattern is not a regex (%s): %s" % (args.label_pattern, error),
                file=sys.stderr,
            )
            return 2

    baseline_path = (
        pathlib.Path(args.baseline) if args.baseline else pathlib.Path(DEFAULT_BASELINE)
    )

    patterns = args.pattern or ["test_*.py"]
    roots = args.paths or ["."]
    files, missing = _collect(roots, patterns)
    if missing:
        print("RC 2: path does not exist: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    other = _other_convention(roots, patterns, files)
    if not files:
        print(
            "RC 2: no file matches `%s` under %s (no subject, no zero)"
            % ("`, `".join(patterns), ", ".join(roots)),
            file=sys.stderr,
        )
        _declare_other(other, outside=True)
        return 2

    sources = _read(files)
    cols, unreadable, set_aside, census = scanner.scan(sources, label)
    cols = cols + scanner.early_exits(sources)
    parsed = len(files) - len(unreadable)
    if not parsed:
        for u in unreadable:
            print("RC 2: cannot parse %s" % u.report_line(), file=sys.stderr)
        print("RC 2: none of the %d files parses: no subject, no zero" % len(files), file=sys.stderr)
        return 2
    if args.strict_syntax and unreadable:
        for u in unreadable:
            print("RC 2: cannot parse %s" % u.report_line(), file=sys.stderr)
        print(
            "RC 2: --strict-syntax: %d of %d files unparsed" % (len(unreadable), len(files)),
            file=sys.stderr,
        )
        return 2

    measured = _measured_by_file(cols)
    totals = _summary(measured)

    if args.write_baseline and unreadable:
        print(
            "RC 2: not freezing a baseline over an incomplete universe: %d of %d files"
            " do not parse, so their debt would be undeclarable (%s)"
            % (
                len(unreadable),
                len(files),
                ", ".join(u.path for u in unreadable),
            ),
            file=sys.stderr,
        )
        return 2

    if args.write_baseline:
        _write_baseline(
            baseline_path,
            patterns[0] if len(patterns) == 1 else list(patterns),
            measured,
            args.label_pattern,
        )
        shadows = totals[scanner.SHADOW]
        if args.json:
            print(
                json.dumps(
                    {
                        "baseline": baseline_path.as_posix(),
                        "debt": _debt_of(measured),
                        "total": totals,
                        "rc": 1 if shadows else 0,
                    },
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(
                "baseline written to %s: %d files · shadow %d · ordinal %d"
                % (
                    baseline_path.as_posix(),
                    len(_debt_of(measured)),
                    shadows,
                    totals[scanner.ORDINAL],
                )
            )
            if set_aside:
                print(
                    "  (%s were not read as ordinals: --label-pattern `%s`)"
                    % (_definitions(len(set_aside)), args.label_pattern)
                )
        if shadows:
            print(
                "RC 1: %d shadows left out of the baseline (a shadow is overwritten code,"
                " not debt to ratchet)" % shadows
            )
            return 1
        return 0

    baseline_present = baseline_path.is_file()
    baseline, error = _load_baseline(baseline_path)
    if error:
        print("RC 2: %s" % error, file=sys.stderr)
        return 2
    if baseline_present:
        mismatch = _universe_mismatch(baseline, patterns, args.label_pattern)
        if mismatch:
            print(
                "RC 2: not comparable: %s. The baseline records the universe it was frozen"
                " over, and comparing across two universes reports a change of subject as"
                " debt; re-freeze with --write-baseline, or run the declared universe"
                % mismatch,
                file=sys.stderr,
            )
            return 2

    ups, zombies = _compare(measured, baseline.debt, [u.path for u in unreadable])
    rc = 1 if (ups or zombies or totals[scanner.SHADOW]) else 0
    if args.strict and (totals[scanner.SHARED] or totals[scanner.EARLY_RUNNER_EXIT]):
        rc = 1

    if other and not args.json:
        _declare_other(other, outside=False)

    if args.json:
        print(
            json.dumps(
                {
                    "files": len(files),
                    "parsed": parsed,
                    "unparsed": [
                        {"path": u.path, "lineno": u.lineno, "reason": u.reason}
                        for u in unreadable
                    ],
                    "patterns": list(patterns),
                    "other_patterns": other,
                    "label_pattern": args.label_pattern,
                    "labels_set_aside": [
                        {
                            "path": d.path,
                            "lineno": d.line,
                            "scope": d.scope,
                            "name": d.name,
                        }
                        for d in set_aside
                    ],
                    "label_files": [
                        {
                            "path": f.path,
                            "set_aside": f.set_aside,
                            "read": f.read,
                        }
                        for f in census
                    ],
                    "total": totals,
                    "collisions": [
                        {
                            "kind": c.kind,
                            "path": c.path,
                            "scope": c.scope,
                            "name": c.name,
                            "line": c.line,
                            "first": c.first,
                        }
                        for c in cols
                    ],
                    "ups": ups,
                    "zombies": zombies,
                    "baseline": baseline_path.as_posix(),
                    "baseline_present": baseline_present,
                    "rc": rc,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
        return rc

    print(
        "test-ordinal-ratchet: %s · shadow %d · ordinal %d · shared %d · early-exit %d"
        % (
            _files(len(files)) if not unreadable else "%d of %s" % (parsed, _files(len(files))),
            totals[scanner.SHADOW],
            totals[scanner.ORDINAL],
            totals[scanner.SHARED],
            totals[scanner.EARLY_RUNNER_EXIT],
        )
    )
    if unreadable:
        if args.detail:
            for u in unreadable:
                print("  NOT MEASURED %s" % u.report_line())
        else:
            print(
                "  (%d of %d files did not parse: not measured, not counted as zero,"
                " their declared debt is frozen in place; --detail lists them,"
                " --strict-syntax refuses)" % (len(unreadable), len(files))
            )
    if set_aside:
        if args.detail:
            for d in set_aside:
                print(
                    "  LABEL %s:%d %s (the number is a label, not a sequence ordinal)"
                    % (d.path, d.line, d.name)
                )
            for f in census:
                if f.set_aside and f.read:
                    print("  HALF READ %s" % f.report_line())
        else:
            print(
                "  (%s set aside by --label-pattern `%s`: their number is a label,"
                " not a sequence ordinal; --detail names the file and line of each)"
                % (_definitions(len(set_aside)), args.label_pattern)
            )
    hidden_ordinal = 0
    hidden_shared = 0
    for c in cols:
        if c.kind == scanner.SHARED:
            if not (args.strict or args.detail):
                hidden_shared += 1
                continue
        elif c.kind == scanner.ORDINAL and not args.detail and c.path not in ups:
            hidden_ordinal += 1
            continue
        print("  " + c.report_line())
    if hidden_ordinal:
        print(
            "  (%d ordinal entries inherited inside their baseline: not charged; --detail lists them)"
            % hidden_ordinal
        )
    if hidden_shared:
        print(
            "  (%d shared ordinals across scopes: legal, no test is lost;"
            " --detail lists them, --strict charges them)" % hidden_shared
        )
    if totals[scanner.EARLY_RUNNER_EXIT] and not args.strict:
        print(
            "  (%d test definitions sit below a `__main__` runner: the file runs green"
            " without them; --strict charges them)"
            % totals[scanner.EARLY_RUNNER_EXIT]
        )
    if ups and not baseline_present:
        print(
            "  (no baseline at %s: nothing is ratcheted yet, so all measured debt is charged;"
            " freeze it with --write-baseline)" % baseline_path.as_posix()
        )
    for path, counts in sorted(ups.items()):
        print("  UP %s: %s" % (path, ", ".join("%s +%d" % pair for pair in sorted(counts.items()))))
    for path, counts in sorted(zombies.items()):
        print(
            "  ZOMBIE %s: %s (the debt no longer exists: remove it from the baseline)"
            % (path, ", ".join("%s -%d" % pair for pair in sorted(counts.items())))
        )
    if rc:
        causes = []
        if totals[scanner.SHADOW]:
            causes.append(
                "%d shadows (a test that never runs: no baseline can absorb them)"
                % totals[scanner.SHADOW]
            )
        if ups and not baseline_present:
            causes.append("no baseline to ratchet against")
        elif ups:
            causes.append("%d files go up" % len(ups))
        if zombies:
            causes.append("%d declare resolved debt" % len(zombies))
        if args.strict and totals[scanner.SHARED]:
            causes.append("%d shared ordinals charged by --strict" % totals[scanner.SHARED])
        if args.strict and totals[scanner.EARLY_RUNNER_EXIT]:
            causes.append(
                "%d test definitions hidden behind a `__main__` runner, charged by --strict"
                % totals[scanner.EARLY_RUNNER_EXIT]
            )
        print("RC 1: " + " · ".join(causes))
    else:
        print(
            "RC 0: no new collisions over %s, on %d of %s read"
            % (baseline_path.as_posix(), parsed, _files(len(files)))
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
