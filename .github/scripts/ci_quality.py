#!/usr/bin/env python3
"""No-new-debt quality ratchets for the libserialport CI lane.

This repository carries pre-existing analyzer findings and formatter drift in
files that are outside the scope of CI maintenance. Hiding that debt
(``continue-on-error``) would be dishonest, and gating on it absolutely would
leave the lane permanently red. Instead the lane compares a *candidate*
checkout against a *baseline* checkout and fails only when the candidate adds
debt:

* ``analyze`` - key findings on file + severity + code + message, so pure line
  shifts (and fixes, and removals) pass while a new finding or an extra
  occurrence of an existing finding fails.
* ``format`` - compare formatter drift as normalised content (hunk offsets and
  line numbers are ignored but trailing whitespace and a missing final newline
  are kept, because the formatter strips the one and adds the other), so an
  already drifted file may be fixed or shifted but may not gain new or worse
  drift. A file that is clean in the baseline may never drift. The formatter's
  own output is validated (summary line plus one ``Changed`` record per
  reported file) instead of being trusted when empty.

Both commands fail closed: if a checkout is missing/unreadable, or if the Dart
tool cannot be run, exits with a status a completed run never produces, crashes,
or emits output that cannot be parsed, the command exits non-zero instead of
concluding "no new debt".

Usage:
    ci_quality.py analyze --baseline DIR --candidate DIR
    ci_quality.py format  --baseline DIR --candidate DIR
    ci_quality.py resolve-baseline --event EVENT --pr-base-sha SHA --push-before SHA

Set ``CI_QUALITY_DART`` to override the Dart executable (used by the unit tests).
"""

from __future__ import annotations

import argparse
import collections
import difflib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable, NamedTuple

ZERO_SHA = "0" * 40
# Exit codes of a *completed* `dart analyze` run. Measured with Dart 3.13.7:
# 0 = clean (infos are not fatal), 2 = warnings, 3 = errors. All three completed
# codes can legitimately appear on either side of a comparison - an improvement
# that removes the last error downgrades 3 to 2, and removing the last warning
# downgrades 2 to 0 - so treating only (0, 3) as success would reject exactly the
# fixes this ratchet is supposed to accept. 1 was never observed for a completed
# analysis, so it is a tool failure like 64 (usage error) and 255/signals
# (crash): accepting it would read a crashed run whose stdout happens to hold a
# valid diagnostic as a finished warning-only analysis, i.e. as green.
ANALYZE_RETURNCODES = (0, 2, 3)
# Real `dart format --output=none .` output: one `Changed <path>` record per
# reformatted file plus `Formatted N files (M changed) in S seconds.`
_FORMAT_SUMMARY = re.compile(r"^Formatted (\d+) files? \((\d+) (?:changed|changes)\)")
# Mirrors the marker diff(1) prints. A missing final newline is drift like any
# other (`dart format` adds it), so it has to be part of the compared line.
NO_EOL_MARKER = "\\ No newline at end of file"
REPORT_LIMIT = 40


class QualityError(RuntimeError):
    """The ratchet could not run, so it refuses to report success."""


class BaselineError(QualityError):
    """A trustworthy baseline commit or checkout could not be determined."""


class AnalyzeKey(NamedTuple):
    file: str
    severity: str
    code: str
    message: str


class FormatKey(NamedTuple):
    file: str
    sign: str  # "-" original line, "+" formatted line
    text: str
    ending: str  # "" for a newline-terminated line, NO_EOL_MARKER otherwise


def _dart() -> str:
    return os.environ.get("CI_QUALITY_DART", "dart")


def _run(argv: list[str], cwd: Path, allow_returncodes: Iterable[int]) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True)
    except OSError as exc:
        raise QualityError(f"could not run {argv[0]!r}: {exc}") from exc
    if proc.returncode not in tuple(allow_returncodes):
        raise QualityError(
            f"`{' '.join(argv)}` failed with exit code {proc.returncode} in {cwd}:\n"
            f"{_tail(proc.stdout + proc.stderr)}"
        )
    return proc


def _tail(text: str, limit: int = 25) -> str:
    lines = [line for line in text.strip().splitlines() if line.strip()]
    return "\n".join(lines[-limit:]) or "(no output)"


def _require_tree(path: str, role: str) -> Path:
    tree = Path(path).resolve()
    if not tree.is_dir():
        raise BaselineError(
            f"{role} checkout {tree} does not exist; materialise it before running the ratchet"
        )
    if not (tree / "pubspec.yaml").is_file():
        raise BaselineError(
            f"{role} checkout {tree} is not a Dart package (no pubspec.yaml); refusing to compare"
        )
    # Without a package config the analyzer cannot resolve `include:` options and
    # the formatter falls back to the SDK's own language version, which would
    # compare two checkouts under different settings and report nonsense.
    if not (tree / ".dart_tool" / "package_config.json").is_file():
        raise QualityError(
            f"{role} checkout {tree} has no resolved dependencies "
            "(.dart_tool/package_config.json); run `flutter pub get` in it first"
        )
    return tree


def _relative(raw_path: str, tree: Path) -> str:
    candidate = Path(raw_path)
    try:
        return candidate.resolve().relative_to(tree).as_posix()
    except (ValueError, OSError):
        return candidate.as_posix()


def analyze_findings(tree: Path) -> tuple[collections.Counter, dict]:
    """Return ``Counter[AnalyzeKey]`` plus ``{key: "file:line:column"}`` for reporting."""
    proc = _run(
        [_dart(), "analyze", "--format", "machine", "."],
        cwd=tree,
        allow_returncodes=ANALYZE_RETURNCODES,
    )
    counts: collections.Counter = collections.Counter()
    locations: dict = {}
    for raw_line in proc.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("|", 7)
        if len(parts) != 8:
            raise QualityError(f"cannot parse `dart analyze --format machine` output in {tree}: {line!r}")
        severity, _kind, code, path, lineno, column, _length, message = parts
        key = AnalyzeKey(_relative(path, tree), severity.upper(), code.upper(), message.strip())
        counts[key] += 1
        locations.setdefault(key, f"{key.file}:{lineno}:{column}")
    if proc.returncode != 0 and not counts:
        raise QualityError(
            f"`dart analyze` in {tree} exited with code {proc.returncode} but printed none of its "
            "machine diagnostics; refusing to treat a failed analysis as clean"
        )
    return counts, locations


def _split_lines(text: str) -> list[str]:
    """Split on LF while keeping each line's terminator.

    ``str.splitlines()`` hides whether the last line ended with a newline, so a
    file whose only drift is a missing final newline compared equal to its
    formatted output: the comparison produced no entries and the ratchet failed
    closed with a bogus "formatter changed nothing" tool error instead of
    reporting the real drift (or, in an already drifted file, silently absorbed
    the extra newline into existing debt).
    """
    parts = text.split("\n")
    tail = parts.pop()
    lines = [f"{part}\n" for part in parts]
    if tail:
        lines.append(tail)
    return lines


def _line_fields(line: str) -> tuple[str, str]:
    """Split one compared line into the ``(text, ending marker)`` report key."""
    if line.endswith("\n"):
        return line[:-1], ""
    return line, NO_EOL_MARKER


def _drift_entries(original: str, formatted: str) -> list[tuple[str, str, int, str]]:
    """Content-level (offset independent) drift between the two versions.

    Trailing whitespace is kept: `dart format` strips it, so a line that only
    lost its trailing spaces *is* real drift and must not collapse into "the
    formatter changed nothing", which would turn a comparison into a tool error.
    The final newline is kept for the same reason: `dart format` adds it.
    """
    left = _split_lines(original)
    right = _split_lines(formatted)
    entries: list[tuple[str, str, int, str]] = []
    matcher = difflib.SequenceMatcher(a=left, b=right, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        for offset, line in enumerate(left[i1:i2]):
            text, ending = _line_fields(line)
            entries.append(("-", text, i1 + offset + 1, ending))
        for line in right[j1:j2]:
            text, ending = _line_fields(line)
            entries.append(("+", text, i1 + 1, ending))
    return entries


def _formatted_source(raw_output: str, relative_path: str) -> str:
    """Extract the formatted source from ``dart format --output=json`` output."""
    for line in [line for line in raw_output.splitlines() if line.strip()][::-1]:
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as error:
            raise QualityError(
                f"cannot parse `dart format --output=json` output for {relative_path!r}: {error}"
            ) from error
        if not isinstance(payload, dict) or not isinstance(payload.get("source"), str):
            raise QualityError(
                f"`dart format --output=json` did not report a formatted source for {relative_path!r}"
            )
        return payload["source"]
    raise QualityError(f"`dart format --output=json` printed nothing for {relative_path!r}")


def _changed_paths(stdout: str) -> list[str]:
    """Parse `dart format --output=none` stdout, refusing to trust anything odd."""
    summaries: list[tuple[int, int]] = []
    changed: list[str] = []
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        summary = _FORMAT_SUMMARY.match(line)
        if summary:
            summaries.append((int(summary.group(1)), int(summary.group(2))))
            continue
        if line.startswith("Changed "):
            relative_path = line[len("Changed ") :].strip()
            if not relative_path:
                raise QualityError(
                    f"`dart format --output=none` printed a 'Changed' record without a path: {line!r}"
                )
            changed.append(relative_path)
            continue
        raise QualityError(f"cannot parse `dart format --output=none` output: {line!r}")
    if len(summaries) != 1:
        raise QualityError(
            "`dart format --output=none` printed "
            f"{len(summaries)} 'Formatted N files (M changed)' summary line(s), expected exactly one; "
            f"refusing to report success from unparseable tool output:\n{_tail(stdout)}"
        )
    _total, reported_changed = summaries[0]
    if reported_changed != len(changed):
        raise QualityError(
            f"`dart format --output=none` summary reports {reported_changed} changed file(s) but "
            f"{len(changed)} 'Changed' record(s) were printed; refusing to trust the output"
        )
    return sorted(set(changed))


def format_drift(tree: Path) -> tuple[collections.Counter, dict]:
    """Return ``Counter[FormatKey]`` plus ``{key: "file:line"}`` for reporting."""
    proc = _run([_dart(), "format", "--output=none", "."], cwd=tree, allow_returncodes=(0,))
    drifted = _changed_paths(proc.stdout)
    counts: collections.Counter = collections.Counter()
    locations: dict = {}
    for relative_path in drifted:
        source = tree / relative_path
        if not source.is_file():
            raise QualityError(f"formatter reported drift for {relative_path!r}, which is not a file")
        formatted = _formatted_source(
            _run(
                [_dart(), "format", "--output=json", relative_path],
                cwd=tree,
                allow_returncodes=(0,),
            ).stdout,
            relative_path,
        )
        entries = _drift_entries(source.read_text(), formatted)
        if not entries:
            raise QualityError(
                f"formatter reported drift for {relative_path!r} but produced identical output; refusing to pass"
            )
        for sign, text, lineno, ending in entries:
            key = FormatKey(relative_path, sign, text, ending)
            counts[key] += 1
            locations.setdefault(key, f"{relative_path}:{lineno}")
    return counts, locations


def _describe(key) -> str:
    if isinstance(key, AnalyzeKey):
        return f"{key.severity} {key.code}: {key.message}"
    marker = f" {key.ending}" if key.ending else ""
    return f"formatter drift line {key.sign} {key.text!r}{marker}"


def _report(command: str, excess: collections.Counter, locations: dict) -> int:
    print(
        f"{command}: refused - the candidate adds {len(excess)} new or worsened item(s) "
        f"that the baseline does not have:",
        file=sys.stderr,
    )
    for index, (key, extra) in enumerate(sorted(excess.items(), key=lambda item: locations.get(item[0], ""))):
        if index == REPORT_LIMIT:
            print(f"  ... and {len(excess) - REPORT_LIMIT} more", file=sys.stderr)
            break
        suffix = f" (x{extra})" if extra > 1 else ""
        print(f"  {locations.get(key, '?')}: {_describe(key)}{suffix}", file=sys.stderr)
    print(
        "Fix the new findings/drift, or (only if the debt is pre-existing and intentional) "
        "land it together with a baseline update - never by weakening this job.",
        file=sys.stderr,
    )
    return 1


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    except OSError as exc:
        raise BaselineError(f"could not run git: {exc}") from exc


def _resolve_commit(repo: Path, sha: str) -> str | None:
    if not sha or sha.strip() == ZERO_SHA:
        return None
    proc = _git(repo, "rev-parse", "--verify", "--quiet", f"{sha.strip()}^{{commit}}")
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def resolve_baseline(repo: Path, event: str, pr_base_sha: str = "", push_before: str = "") -> str:
    """Return the commit the ratchets compare against, or raise ``BaselineError``."""
    if event in {"pull_request", "pull_request_target"}:
        commit = _resolve_commit(repo, pr_base_sha)
        if commit is None:
            raise BaselineError(
                f"pull request base commit {pr_base_sha!r} is not available in this checkout; "
                "fetch the full history (actions/checkout with fetch-depth: 0)"
            )
        return commit
    if event == "push":
        before = push_before.strip()
        if not before:
            raise BaselineError(
                "the push event supplied no previous tip (`github.event.before` was empty); "
                "only an all-zero SHA explicitly means 'new ref', so refusing to guess a "
                "baseline commit"
            )
        if before != ZERO_SHA:
            commit = _resolve_commit(repo, before)
            if commit is None:
                raise BaselineError(
                    f"push baseline {before} is not available in this checkout; "
                    "fetch the full history (actions/checkout with fetch-depth: 0)"
                )
            return commit
        # All-zero `before` is GitHub's explicit "this ref is new" signal: the
        # event carries no previous tip, so the parent of the pushed commit is the
        # only meaningful baseline.
        parent = _git(repo, "rev-parse", "--verify", "--quiet", "HEAD^^{commit}")
        if parent.returncode == 0 and parent.stdout.strip():
            return parent.stdout.strip()
        raise BaselineError(
            "no baseline is possible for the first push of a ref that has no parent commit "
            "(repository root); run the ratchet with an explicit baseline instead"
        )
    raise BaselineError(f"unsupported event {event!r}: expected pull_request/pull_request_target or push")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fail when a candidate checkout adds analyzer findings or formatter drift.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, title in (("analyze", "analyzer findings"), ("format", "formatter drift")):
        command = subparsers.add_parser(name, help=f"refuse new {title}")
        command.add_argument("--baseline", required=True, help="baseline checkout (must contain pubspec.yaml)")
        command.add_argument("--candidate", required=True, help="candidate checkout (must contain pubspec.yaml)")
    resolve = subparsers.add_parser("resolve-baseline", help="print the commit the ratchets compare against")
    resolve.add_argument("--event", required=True, help="GITHUB_EVENT_NAME")
    resolve.add_argument("--pr-base-sha", default="", help="github.event.pull_request.base.sha")
    resolve.add_argument("--push-before", default="", help="github.event.before")
    resolve.add_argument("--repo", default=".", help="repository to resolve the commit in")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "resolve-baseline":
            print(resolve_baseline(Path(args.repo), args.event, args.pr_base_sha, args.push_before))
            return 0
        baseline = _require_tree(args.baseline, "baseline")
        candidate = _require_tree(args.candidate, "candidate")
        collect = analyze_findings if args.command == "analyze" else format_drift
        baseline_counts, _ = collect(baseline)
        candidate_counts, locations = collect(candidate)
        excess = candidate_counts - baseline_counts
        if excess:
            return _report(args.command, excess, locations)
        print(
            f"{args.command}: no new debt "
            f"({sum(candidate_counts.values())} candidate vs {sum(baseline_counts.values())} baseline item(s))"
        )
        return 0
    except QualityError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
