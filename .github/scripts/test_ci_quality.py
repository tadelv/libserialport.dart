#!/usr/bin/env python3
"""Narrow unit fixtures for .github/scripts/ci_quality.py.

Each test drives the CLI in-process with a fake ``dart`` executable that serves
per-checkout output (as the real tool does), so the ratchets are checked
deterministically without a Dart SDK, network access or the real toolchain:
regressions must fail, improvements must pass, and unusable inputs must fail
closed.
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ci_quality  # noqa: E402

FAKE_DART = '''#!/usr/bin/env python3
import json, os, sys

with open(os.environ["CI_QUALITY_FAKE_CONFIG"]) as handle:
    config = json.load(handle)

tree = os.path.basename(os.getcwd())
if tree not in config:
    sys.stderr.write("fake dart: no fixture configured for %s\\n" % tree)
    sys.exit(70)

spec = config[tree]
argv = sys.argv[1:]
command = argv[0] if argv else ""


def emit(text):
    sys.stdout.write(text.replace("{TREE}", os.getcwd()))


def emit_err(text):
    sys.stderr.write(text.replace("{TREE}", os.getcwd()))


if command == "analyze":
    analyze = spec.get("analyze", {})
    emit(analyze.get("stdout", ""))
    emit_err(analyze.get("stderr", ""))
    sys.exit(analyze.get("rc", 0))

if command == "format":
    if "--output=none" in argv:
        emit(spec.get("format_none", {}).get("stdout", ""))
        sys.exit(spec.get("format_none", {}).get("rc", 0))
    if "--output=json" in argv:
        shown = spec.get("format_json", {})
        if "format_json_raw" in spec:
            emit(spec["format_json_raw"])
            sys.exit(0)
        if argv[-1] not in shown:
            sys.stderr.write("fake dart: no configured output for %s\\n" % argv[-1])
            sys.exit(70)
        emit(json.dumps({"path": argv[-1], "source": shown[argv[-1]]}))
        sys.exit(0)

sys.stderr.write("fake dart: unsupported invocation %r\\n" % (argv,))
sys.exit(70)
'''


def machine(severity, code, path, line, message):
    """One ``dart analyze --format machine`` line (8 pipe-separated fields)."""
    return f"{severity}|STATIC_WARNING|{code}|{path}|{line}|1|1|{message}"


class RatchetTestCase(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self.tmp = Path(self._temporary.name).resolve()
        self.config_path = self.tmp / "fake_dart_config.json"
        self.dart = self.tmp / "fake_dart"
        self.dart.write_text(FAKE_DART)
        self.dart.chmod(0o755)

    # -- helpers ---------------------------------------------------------
    def tree(self, name, files, resolved=True):
        root = self.tmp / name
        (root / "lib").mkdir(parents=True)
        (root / "pubspec.yaml").write_text("name: fixture\n")
        if resolved:
            (root / ".dart_tool").mkdir()
            (root / ".dart_tool" / "package_config.json").write_text('{"configVersion": 2, "packages": []}\n')
        for relative_path, content in files.items():
            target = root / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
        return root

    def run_cli(self, *argv, baseline=None, candidate=None):
        self.config_path.write_text(json.dumps({"baseline": baseline or {}, "candidate": candidate or {}}))
        stdout, stderr = io.StringIO(), io.StringIO()
        environment = {
            "CI_QUALITY_DART": str(self.dart),
            "CI_QUALITY_FAKE_CONFIG": str(self.config_path),
        }
        with mock.patch.dict("os.environ", environment), redirect_stdout(stdout), redirect_stderr(stderr):
            code = ci_quality.main(list(argv))
        return code, stdout.getvalue(), stderr.getvalue()

    @staticmethod
    def analyze_spec(stdout="", rc=3, stderr=""):
        return {"analyze": {"stdout": stdout, "stderr": stderr, "rc": rc}}

    @staticmethod
    def format_spec(changed=(), shown=None, rc=0, total=None):
        paths = list(changed)
        files = max(1, len(paths)) if total is None else total
        # Real `dart format --output=none .` prints one `Changed <path>` record per
        # reformatted file plus a `Formatted N files (M changed) in S seconds.` summary.
        stdout = "".join(f"Changed {path}\n" for path in paths)
        stdout += f"Formatted {files} file{'' if files == 1 else 's'} ({len(paths)} changed) in 0.00 seconds.\n"
        return {
            "format_none": {"stdout": stdout, "rc": rc},
            "format_json": dict(shown or {}),
        }


class AnalyzeRatchetTest(RatchetTestCase):
    def setUp(self):
        super().setUp()
        self.baseline = self.tree("baseline", {"lib/a.dart": "int a = 1;\n"})
        self.candidate = self.tree("candidate", {"lib/a.dart": "int a = 1;\n"})

    @staticmethod
    def finding(severity, code, message, line=2):
        return machine(severity, code, "{TREE}/lib/a.dart", line, message)

    def run_analyze(self, baseline_spec, candidate_spec):
        return self.run_cli(
            "analyze",
            "--baseline",
            str(self.baseline),
            "--candidate",
            str(self.candidate),
            baseline=baseline_spec,
            candidate=candidate_spec,
        )

    def test_identical_findings_pass(self):
        spec = self.analyze_spec(self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect."))
        code, out, _ = self.run_analyze(spec, spec)
        self.assertEqual(code, 0)
        self.assertIn("no new debt", out)

    def test_line_shift_only_passes(self):
        code, _, _ = self.run_analyze(
            self.analyze_spec(self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.", line=2)),
            self.analyze_spec(self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.", line=44)),
        )
        self.assertEqual(code, 0, "a pure line shift must not count as new debt")

    def test_fixed_finding_passes(self):
        code, out, _ = self.run_analyze(
            self.analyze_spec(self.finding("WARNING", "UNUSED_IMPORT", "Unused import: 'dart:io'.")),
            self.analyze_spec("", rc=0),
        )
        self.assertEqual(code, 0)
        self.assertIn("no new debt", out)

    def test_new_finding_fails_with_actionable_output(self):
        code, _, err = self.run_analyze(
            self.analyze_spec(self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.")),
            self.analyze_spec(
                self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.")
                + "\n"
                + machine("ERROR", "UNUSED_IMPORT", "{TREE}/lib/a.dart", 9, "Unused import: 'dart:io'.")
            ),
        )
        self.assertEqual(code, 1)
        self.assertIn("lib/a.dart:9:1", err)
        self.assertIn("UNUSED_IMPORT", err)
        self.assertIn("Unused import: 'dart:io'.", err)

    def test_extra_occurrence_of_known_finding_fails(self):
        code, _, err = self.run_analyze(
            self.analyze_spec(self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.")),
            self.analyze_spec(
                self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.", line=2)
                + "\n"
                + self.finding("WARNING", "UNNECESSARY_NULL_ASSERTION", "The '!' has no effect.", line=7)
            ),
        )
        self.assertEqual(code, 1, "the same finding twice is more debt than once")
        self.assertIn("UNNECESSARY_NULL_ASSERTION", err)

    def test_warning_only_trees_pass(self):
        # Measured on Dart 3.13.7: a tree whose worst finding is a warning makes
        # `dart analyze --format machine .` exit 2, not 3.
        spec = self.analyze_spec(self.finding("WARNING", "UNUSED_IMPORT", "Unused import: 'dart:io'."), rc=2)
        code, out, err = self.run_analyze(spec, spec)
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_removing_the_only_error_passes(self):
        # Exit 3 (error present) downgrading to exit 2 (warnings only) is an
        # improvement, not a tool failure.
        code, out, err = self.run_analyze(
            self.analyze_spec(
                self.finding("ERROR", "INVALID_ASSIGNMENT", "A value of type 'String' can't be assigned.")
                + "\n"
                + self.finding("WARNING", "UNUSED_IMPORT", "Unused import: 'dart:io'.", line=3),
                rc=3,
            ),
            self.analyze_spec(self.finding("WARNING", "UNUSED_IMPORT", "Unused import: 'dart:io'."), rc=2),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_info_only_findings_pass(self):
        # Measured on Dart 3.13.7: infos alone still exit 0.
        spec = self.analyze_spec(
            self.finding("INFO", "UNNECESSARY_STRING_INTERPOLATIONS", "Unnecessary use of string interpolation."),
            rc=0,
        )
        code, out, err = self.run_analyze(spec, spec)
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_tool_error_fails_closed(self):
        code, _, err = self.run_analyze(
            self.analyze_spec("", rc=0),
            {"analyze": {"stdout": "Directory or file doesn't exist", "rc": 64}},
        )
        self.assertEqual(code, 2)
        self.assertIn("failed with exit code 64", err)

    def test_crashed_analyzer_fails_closed(self):
        # Exit codes a completed analysis never produces (1 = unsupported, 255 =
        # crash) are tool failures, whatever they print.
        for rc in (1, 255):
            with self.subTest(rc=rc):
                code, _, err = self.run_analyze(
                    self.analyze_spec("", rc=0),
                    self.analyze_spec("Unhandled exception: boom\n", rc=rc),
                )
                self.assertEqual(code, 2, err)
                self.assertIn("failed with exit code", err)
                self.assertIn("Unhandled exception: boom", err)

    def test_partial_diagnostics_with_crash_on_stderr_fails_closed(self):
        # Regression: a completed `dart analyze` only exits 0, 2 or 3. A crash can
        # still leave one valid warning on stdout and put its stack trace on
        # stderr while exiting 1; reading that as a finished warning-only run made
        # the ratchet report "no new debt" for a candidate it never analysed.
        warning = self.finding("WARNING", "UNUSED_IMPORT", "Unused import: 'dart:io'.")
        code, out, err = self.run_analyze(
            self.analyze_spec(warning, rc=2),
            self.analyze_spec(warning, rc=1, stderr="Unhandled exception:\n#0      main (file:1:1)\n"),
        )
        self.assertEqual(code, 2, err)
        self.assertIn("failed with exit code 1", err)
        self.assertIn(str(self.candidate), err)
        self.assertIn("Unhandled exception:", err)
        self.assertNotIn("no new debt", out)

    def test_unparseable_analyzer_output_fails_closed(self):
        # An accepted exit code does not excuse output that cannot be parsed.
        code, _, err = self.run_analyze(
            self.analyze_spec("", rc=0), self.analyze_spec("Unhandled exception: boom\n", rc=0)
        )
        self.assertEqual(code, 2, err)
        self.assertIn("cannot parse", err)

    def test_warning_exit_without_parseable_output_fails_closed(self):
        # The baseline is a valid clean run, so the candidate is what fails closed.
        code, _, err = self.run_analyze(self.analyze_spec("", rc=0), self.analyze_spec("", rc=2))
        self.assertEqual(code, 2, err)
        self.assertIn("printed none", err)
        self.assertIn(str(self.candidate), err)

    def test_findings_without_parseable_output_fails_closed(self):
        # The baseline is a valid clean run, so the candidate is what fails closed.
        code, _, err = self.run_analyze(self.analyze_spec("", rc=0), self.analyze_spec("", rc=3))
        self.assertEqual(code, 2, err)
        self.assertIn("printed none", err)
        self.assertIn(str(self.candidate), err)

    def test_baseline_without_parseable_output_fails_closed(self):
        # The same unreadable run on the baseline must fail too, naming the
        # checkout that failed instead of blaming the candidate.
        for rc in (2, 3):
            with self.subTest(rc=rc):
                code, _, err = self.run_analyze(self.analyze_spec("", rc=rc), self.analyze_spec("", rc=0))
                self.assertEqual(code, 2, err)
                self.assertIn("printed none", err)
                self.assertIn(str(self.baseline), err)

    def test_missing_baseline_tree_fails_closed(self):
        code, _, err = self.run_cli(
            "analyze",
            "--baseline",
            str(self.tmp / "absent"),
            "--candidate",
            str(self.candidate),
            baseline=self.analyze_spec(),
            candidate=self.analyze_spec(),
        )
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_unresolved_checkout_fails_closed(self):
        unresolved = self.tree("unresolved", {"lib/a.dart": "int a = 1;\n"}, resolved=False)
        code, _, err = self.run_cli(
            "analyze",
            "--baseline",
            str(unresolved),
            "--candidate",
            str(self.candidate),
            baseline=self.analyze_spec(),
            candidate=self.analyze_spec(),
        )
        self.assertEqual(code, 2)
        self.assertIn("no resolved dependencies", err)


class FormatRatchetTest(RatchetTestCase):
    def trees(self, baseline_files, candidate_files):
        return self.tree("baseline", baseline_files), self.tree("candidate", candidate_files)

    def run_trees(self, baseline, candidate, baseline_spec, candidate_spec):
        return self.run_cli(
            "format",
            "--baseline",
            str(baseline),
            "--candidate",
            str(candidate),
            baseline=baseline_spec,
            candidate=candidate_spec,
        )

    def run_format(self, baseline_files, candidate_files, baseline_spec, candidate_spec):
        baseline, candidate = self.trees(baseline_files, candidate_files)
        return self.run_trees(baseline, candidate, baseline_spec, candidate_spec)

    def assert_both_checkouts_fail_closed(self, broken_spec, expected, files=None, healthy_spec=None):
        """A faulty formatter must fail closed on the baseline *and* on the candidate.

        The trees are built once and only the specs change per subTest, so each
        half really runs the comparison with the other half healthy - a script
        that only guarded one side would pass the wrong half of this loop.
        """
        files = files or {"lib/a.dart": "int a = 1;\n"}
        healthy = self.format_spec() if healthy_spec is None else healthy_spec
        baseline, candidate = self.trees(files, files)
        for role, specs in (
            ("baseline", (broken_spec, healthy)),
            ("candidate", (healthy, broken_spec)),
        ):
            with self.subTest(role=role):
                code, out, err = self.run_trees(baseline, candidate, *specs)
                self.assertEqual(code, 2, err)
                self.assertIn(expected, err)
                self.assertNotIn("no new debt", out)

    def test_unchanged_drift_passes(self):
        spec = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\nint b = 2;\n"})
        code, out, _ = self.run_format({"lib/a.dart": "int  a = 1;\nint b = 2;\n"}, {"lib/a.dart": "int  a = 1;\nint b = 2;\n"}, spec, spec)
        self.assertEqual(code, 0)
        self.assertIn("no new debt", out)

    def test_new_drift_in_clean_file_fails(self):
        code, _, err = self.run_format(
            {"lib/a.dart": "int a = 1;\n"},
            {"lib/a.dart": "int a = 1;\n", "lib/b.dart": "int  b = 2;\n"},
            self.format_spec(),
            self.format_spec(["lib/b.dart"], {"lib/b.dart": "int b = 2;\n"}),
        )
        self.assertEqual(code, 1)
        self.assertIn("lib/b.dart", err)
        self.assertIn("int  b = 2;", err)

    def test_worsened_drift_inside_drifted_file_fails(self):
        code, _, err = self.run_format(
            {"lib/a.dart": "int  a = 1;\n"},
            {"lib/a.dart": "int  a = 1;\nint  b = 2;\n"},
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\nint b = 2;\n"}),
        )
        self.assertEqual(code, 1, "already drifted files may not gain more drift")
        self.assertIn("int  b = 2;", err)

    def test_improved_drift_passes(self):
        code, out, _ = self.run_format(
            {"lib/a.dart": "int  a = 1;\n"},
            {"lib/a.dart": "int a = 1;\n"},
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
            self.format_spec(),
        )
        self.assertEqual(code, 0)
        self.assertIn("no new debt", out)

    def test_existing_trailing_whitespace_drift_passes(self):
        # `dart format` strips trailing whitespace, so a file that already carries
        # it must compare as the same drift on both sides, not as a tool error.
        spec = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"})
        code, out, err = self.run_format(
            {"lib/a.dart": "int a = 1;   \n"}, {"lib/a.dart": "int a = 1;   \n"}, spec, spec
        )
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_cleaning_trailing_whitespace_drift_passes(self):
        code, out, err = self.run_format(
            {"lib/a.dart": "int a = 1;   \n"},
            {"lib/a.dart": "int a = 1;\n"},
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
            self.format_spec(),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_new_trailing_whitespace_drift_fails(self):
        code, _, err = self.run_format(
            {"lib/a.dart": "int a = 1;\n"},
            {"lib/a.dart": "int a = 1;   \n"},
            self.format_spec(),
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
        )
        self.assertEqual(code, 1, err)
        self.assertIn("lib/a.dart", err)
        self.assertIn("'int a = 1;   '", err)

    def test_drift_shifted_to_other_lines_passes(self):
        code, out, _ = self.run_format(
            {"lib/a.dart": "int  a = 1;\n"},
            {"lib/a.dart": "// header\n\nint  a = 1;\n"},
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "// header\n\nint a = 1;\n"}),
        )
        self.assertEqual(code, 0, "hunk offsets must be ignored")
        self.assertIn("no new debt", out)

    def test_existing_missing_final_newline_passes(self):
        # The formatter adds the missing final newline, so a file that already
        # lacks it carries the same debt on both sides. Dropping the newline
        # from the comparison instead made the two sides look identical, which
        # turned this pre-existing debt into a tool error (exit 2).
        spec = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"})
        code, out, err = self.run_format(
            {"lib/a.dart": "int a = 1;"}, {"lib/a.dart": "int a = 1;"}, spec, spec
        )
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_fixing_the_missing_final_newline_passes(self):
        code, out, err = self.run_format(
            {"lib/a.dart": "int a = 1;"},
            {"lib/a.dart": "int a = 1;\n"},
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
            self.format_spec(),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("no new debt", out)

    def test_dropping_the_final_newline_fails_as_new_debt(self):
        code, _, err = self.run_format(
            {"lib/a.dart": "int a = 1;\n"},
            {"lib/a.dart": "int a = 1;"},
            self.format_spec(),
            self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"}),
        )
        self.assertEqual(code, 1, err)
        # Exit 1 with the drift report: a tool error would exit 2.
        self.assertNotIn("error:", err)
        self.assertIn("lib/a.dart", err)
        self.assertIn("No newline at end of file", err)

    def test_dropping_the_final_newline_in_drifted_file_fails_as_new_debt(self):
        # The EOF marker has to be part of the compared key, otherwise a file
        # that was already drifted absorbs the extra missing newline into its
        # existing debt and the ratchet stays green.
        spec = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"})
        code, _, err = self.run_format(
            {"lib/a.dart": "int  a = 1;\n"},
            {"lib/a.dart": "int  a = 1;"},
            spec,
            spec,
        )
        self.assertEqual(code, 1, err)
        self.assertNotIn("error:", err)
        self.assertIn("No newline at end of file", err)

    def test_unparseable_source_fails_closed(self):
        spec = self.format_spec(rc=65)
        spec["format_none"]["stdout"] = "Could not format because the source could not be parsed:\n"
        self.assert_both_checkouts_fail_closed(spec, "failed with exit code 65")

    def test_drift_without_actual_change_fails_closed(self):
        spec = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"})
        self.assert_both_checkouts_fail_closed(spec, "identical output")

    def test_malformed_formatter_json_fails_closed(self):
        healthy = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"})
        spec = self.format_spec(["lib/a.dart"], {"lib/a.dart": "int a = 1;\n"})
        spec["format_json_raw"] = "not json\n"
        self.assert_both_checkouts_fail_closed(
            spec, "cannot parse", files={"lib/a.dart": "int  a = 1;\n"}, healthy_spec=healthy
        )

    def test_empty_formatter_output_fails_closed(self):
        # A green formatter exit with no output at all must not be read as "no drift".
        spec = {"format_none": {"stdout": "", "rc": 0}, "format_json": {}}
        self.assert_both_checkouts_fail_closed(spec, "Formatted")

    def test_garbled_formatter_output_fails_closed(self):
        spec = {"format_none": {"stdout": "warning: something went sideways\n", "rc": 0}, "format_json": {}}
        self.assert_both_checkouts_fail_closed(spec, "cannot parse")

    def test_formatter_summary_count_mismatch_fails_closed(self):
        spec = {
            "format_none": {
                "stdout": "Changed lib/a.dart\nFormatted 2 files (2 changed) in 0.00 seconds.\n",
                "rc": 0,
            },
            "format_json": {"lib/a.dart": "int a = 1;\n"},
        }
        self.assert_both_checkouts_fail_closed(spec, "Changed")


class ResolveBaselineTest(RatchetTestCase):
    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    def make_repo(self, commits=2):
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "ci@example.invalid")
        self.git("config", "user.name", "CI")
        shas = []
        for index in range(commits):
            (self.repo / "file.txt").write_text(f"{index}\n")
            self.git("add", "file.txt")
            self.git("commit", "-q", "-m", f"commit {index}")
            shas.append(self.git("rev-parse", "HEAD"))
        return shas

    def resolve(self, event, pr_base_sha="", push_before=""):
        return self.run_cli(
            "resolve-baseline",
            "--event",
            event,
            "--repo",
            str(self.repo),
            "--pr-base-sha",
            pr_base_sha,
            "--push-before",
            push_before,
        )

    def test_pull_request_uses_base_sha(self):
        # Three commits: the base is the first one, which is neither HEAD nor its
        # parent, so a resolver that always returns HEAD^ cannot pass this.
        first, second, third = self.make_repo(commits=3)
        code, out, _ = self.resolve("pull_request", pr_base_sha=first)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), first)
        self.assertNotEqual(out.strip(), second)
        self.assertNotEqual(out.strip(), third)

    def test_push_uses_previous_tip(self):
        # Same shape as the pull request case: the previous tip is the first
        # commit, not HEAD and not HEAD^.
        first, second, third = self.make_repo(commits=3)
        code, out, _ = self.resolve("push", push_before=first)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), first)
        self.assertNotEqual(out.strip(), second)
        self.assertNotEqual(out.strip(), third)

    def test_new_ref_push_falls_back_to_parent(self):
        first, second = self.make_repo()
        code, out, _ = self.resolve("push", push_before=ci_quality.ZERO_SHA)
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), first)
        self.assertNotEqual(out.strip(), second)

    def test_push_without_previous_tip_fails_closed(self):
        self.make_repo()
        for value in ("", "   "):
            with self.subTest(push_before=value):
                code, out, err = self.resolve("push", push_before=value)
                self.assertEqual(code, 2, "a missing push baseline must not be guessed from HEAD")
                self.assertIn("github.event.before", err)
                self.assertEqual(out.strip(), "")

    def test_new_ref_push_on_root_commit_is_impossible(self):
        self.make_repo(commits=1)
        code, _, err = self.resolve("push", push_before=ci_quality.ZERO_SHA)
        self.assertEqual(code, 2)
        self.assertIn("no baseline is possible", err)

    def test_unreachable_push_baseline_fails_closed(self):
        self.make_repo()
        code, _, err = self.resolve("push", push_before="f" * 40)
        self.assertEqual(code, 2)
        self.assertIn("fetch-depth: 0", err)

    def test_unreachable_pull_request_base_fails_closed(self):
        self.make_repo()
        code, _, err = self.resolve("pull_request", pr_base_sha="e" * 40)
        self.assertEqual(code, 2)
        self.assertIn("fetch-depth: 0", err)

    def test_unsupported_event_fails_closed(self):
        self.make_repo()
        code, _, err = self.resolve("workflow_dispatch")
        self.assertEqual(code, 2)
        self.assertIn("unsupported event", err)


if __name__ == "__main__":
    unittest.main()
