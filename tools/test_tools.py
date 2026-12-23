#!/usr/bin/env python3
"""Regression tests for the Playbook tools and the shipped example.

Run with:  python3 tools/test_tools.py
No third-party dependencies; uses unittest from the standard library.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from decimal import MIN_EMIN
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
EXAMPLE_PACKAGE = TOOLS.parent / "examples" / "synthetic-saas-analysis"
REVERSED_DECIMAL_INTERVAL = '{"type":"interval","low":1.0000000000000000000000000000001,"high":1}'
REVERSED_INTERVAL_ROW = '{"id":"T1","expected":1,"spec":' + REVERSED_DECIMAL_INTERVAL + '}'


def run_tool(script: str, *args: str, stdin: str = None):
    return subprocess.run(
        [sys.executable, str(TOOLS / script), *args],
        capture_output=True, text=True, encoding="utf-8", input=stdin,
    )


class ToleranceCheckTests(unittest.TestCase):
    def _check(self, expected, spec, answer):
        r = run_tool("tolerance_check.py",
                     "--expected", str(expected),
                     "--spec", json.dumps(spec),
                     "--answer", str(answer))
        return r

    def test_absolute_pass_and_fail(self):
        spec = {"type": "absolute", "value": 50}
        self.assertEqual(self._check(1250, spec, 1290).returncode, 0)
        self.assertEqual(self._check(1250, spec, 1310).returncode, 1)

    def test_relative(self):
        spec = {"type": "relative", "value": 0.02}
        self.assertEqual(self._check(1250, spec, 1270).returncode, 0)   # 1.6% off
        self.assertEqual(self._check(1250, spec, 1290).returncode, 1)   # 3.2% off

    def test_points_boundary(self):
        spec = {"type": "points", "value": 0.5}
        self.assertEqual(self._check(12.4, spec, 12.9).returncode, 0)    # exactly 0.5
        self.assertEqual(self._check(12.4, spec, 12.91).returncode, 1)  # just outside

    def test_decimal_boundaries_single_cli(self):
        # Keep the original decimal tokens for both the CLI operands and the JSON spec.
        above_tenth = "0.1000000000000000000000000000001"
        tiny = MIN_EMIN - 31
        cases = [
            ("0.3", '{"type":"points","value":0.1}', "0.4", 0),
            ("3e-1", '{"type":"absolute","value":1e-1}', "4e-1", 0),
            ("-0.3", '{"type":"relative","value":0.1}', "-0.33", 0),
            ("10", '{"type":"points","value":0.1}', "10.5", 1),
            ("10", '{"type":"relative","value":0.1}', "10.5", 0),
            ("0", '{"type":"relative","value":0.1}', "1e-30", 1),
            ("1", '{"type":"absolute","value":1}', "1e-1000000", 0),
            ("1", '{"type":"absolute","value":1}', "-1e-1000000", 1),
            (f"3e{tiny}", '{"type":"absolute","value":1e' + str(tiny) + '}', f"2e{tiny}", 0),
            ("0", '{"type":"absolute","value":0.1}', above_tenth, 1),
            ("3", '{"type":"relative","value":0.3333333333333333333333333333333}', "4", 1),
            ("0", '{"type":"interval","low":' + above_tenth + ',"high":0.2}', "0.1", 1),
        ]
        for expected, spec, answer, code in cases:
            with self.subTest(expected=expected, spec=spec, answer=answer):
                result = run_tool("tolerance_check.py", "--expected", expected,
                                  "--spec", spec, "--answer=" + answer)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def test_decimal_tokens_in_batch(self):
        rows = [
            '{"id":"definition","expected":0,"spec":{"type":"points","value":0.1}}',
            '{"id":"edge","expected":0.3,"spec":{"type":"points","value":0.1},"answer":0.4}',
            '{"id":"outside","expected":0,"spec":{"type":"absolute","value":0.1},'
            '"answer":0.1000000000000000000000000000001}',
            '{"id":"distinct","expected":9007199254740993,"spec":{"type":"absolute","value":0},'
            '"answer":9007199254740992}',
        ]
        result = run_tool("tolerance_check.py", "--batch", stdin="\n".join(rows))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("PASS  edge:", result.stdout)
        self.assertIn("FAIL  outside:", result.stdout)
        self.assertIn("FAIL  distinct:", result.stdout)
        self.assertIn("Definition-only checks passed: 1", result.stdout.splitlines())
        self.assertEqual(result.stdout.splitlines()[-1], "1/3 passed")

    def test_decimal_boundary_direct_call(self):
        from tolerance_check import check_one
        result = check_one(0.3, {"type": "points", "value": 0.1}, 0.4)
        self.assertTrue(result["pass"])
        self.assertIsInstance(result["diff"], float)
        self.assertAlmostEqual(result["diff"], 0.1)
        self.assertIn("pp", result["band"])

    def test_decimal_parser_preserves_operand_validation(self):
        spec = {"type": "absolute", "value": 0}
        self.assertEqual(self._check(12, spec, "1__2").returncode, 2)
        row = {"expected": 1, "spec": spec, "answer": [0, [1], 0]}
        result = run_tool("tolerance_check.py", "--batch", stdin=json.dumps(row))
        self.assertEqual(result.returncode, 2)
        self.assertIn("Invalid records: 1", result.stdout.splitlines())

    def test_reversed_decimal_interval_definition(self):
        single = run_tool("tolerance_check.py", "--expected", "1", "--spec", REVERSED_DECIMAL_INTERVAL)
        batch = run_tool("tolerance_check.py", "--batch", stdin=REVERSED_INTERVAL_ROW)
        for result in (single, batch):
            with self.subTest(args=result.args):
                self.assertEqual(result.returncode, 2)
                self.assertIn("low must not exceed high", result.stdout + result.stderr)

    def test_interval(self):
        spec = {"type": "interval", "low": 118, "high": 126}
        self.assertEqual(self._check(122, spec, 125.5).returncode, 0)
        self.assertEqual(self._check(122, spec, 118).returncode, 0)
        self.assertEqual(self._check(122, spec, 126).returncode, 0)
        self.assertEqual(self._check(122, spec, 126.5).returncode, 1)
        point = {"type": "interval", "low": 0, "high": 0}
        self.assertEqual(self._check(0, point, 0).returncode, 0)

    def test_set(self):
        # Numeric answer against a string set: no crash, just a clean FAIL.
        spec = {"type": "set", "values": ["A", "C"]}
        self.assertEqual(self._check(0, spec, 0).returncode, 1)
        # numeric set
        spec2 = {"type": "set", "values": [1, 2, 3]}
        self.assertEqual(self._check(0, spec2, 2).returncode, 0)
        self.assertEqual(self._check(0, spec2, 5).returncode, 1)
        decimals = {"type": "set", "values": [1.1, "1.2"]}
        self.assertEqual(self._check(0, decimals, "1.1").returncode, 0)
        self.assertEqual(self._check(0, decimals, "1.10000000000000001").returncode, 1)
        self.assertEqual(self._check(0, decimals, "1.2").returncode, 1)

    def test_batch_mode(self):
        lines = "\n".join([
            json.dumps({"id": "Q1", "expected": 1250, "spec": {"type": "relative", "value": 0.02}, "answer": 1270}),
            json.dumps({"id": "Q2", "expected": 12.4, "spec": {"type": "points", "value": 0.5}, "answer": 13.0}),
        ])
        r = run_tool("tolerance_check.py", "--batch", stdin=lines)
        self.assertEqual(r.returncode, 1)  # Q2 fails
        self.assertIn("PASS  Q1", r.stdout)
        self.assertIn("FAIL  Q2", r.stdout)
        self.assertEqual(r.stdout.splitlines()[-1], "1/2 passed")

    def test_example_tolerance_batches(self):
        answers = (EXAMPLE_PACKAGE / "answers_demo.jsonl").read_text(encoding="utf-8")
        definitions = (EXAMPLE_PACKAGE / "tolerances_judge.json").read_text(encoding="utf-8")
        definition_counts = ("Definition-only checks passed: 2", "Invalid records: 0")
        cases = [
            ("answers", answers, 1, "2/3 passed", ()),
            ("definitions", definitions, 0, "No answers scored", definition_counts),
            ("mixed", definitions + "\n" + answers, 1, "2/3 passed", definition_counts),
        ]
        for name, rows, code, score, counts in cases:
            with self.subTest(batch=name):
                result = run_tool("tolerance_check.py", "--batch", stdin=rows)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual(lines[-1], score)
                for count in counts:
                    self.assertIn(count, lines)
                if code == 1:
                    self.assertIn("FAIL  T1-next-quarter-mrr-recheck:", result.stdout)

    def test_bad_spec_errors(self):
        r = self._check(100, {"type": "nope", "value": 1}, 100)
        self.assertEqual(r.returncode, 2)

    def test_invalid_spec_values_are_rejected_without_tracebacks(self):
        invalid = [
            {"type": "relative", "value": -0.1},
            {"type": "absolute", "value": "invalid"},
            {"type": "points", "value": True},
            {"type": "absolute", "value": float("inf")},
            {"type": "interval", "low": 10, "high": 1},
            {"type": "interval", "low": float("nan"), "high": 1},
            {"type": "set", "values": []},
            {"type": "set", "values": "123"},
            {"type": "set", "values": [True]},
            {"type": "set", "values": [[1]]},
            {"type": []},
        ]
        for spec in invalid:
            with self.subTest(spec=spec):
                result = self._check(100, spec, 100)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_non_finite_operands_and_overflow_are_rejected(self):
        for value in ("NaN", "Infinity", "-Infinity", "1e999"):
            with self.subTest(value=value):
                result = self._check(100, {"type": "absolute", "value": 1}, value)
                self.assertEqual(result.returncode, 2)
                result = self._check(value, {"type": "absolute", "value": 1}, 100)
                self.assertEqual(result.returncode, 2)
        result = self._check(1e308, {"type": "relative", "value": 10}, 100)
        self.assertEqual(result.returncode, 2)

    def test_batch_recovers_after_invalid_rows(self):
        good = {"id": "valid", "expected": 10,
                "spec": {"type": "absolute", "value": 0}, "answer": 10}
        result = run_tool("tolerance_check.py", "--batch", stdin="\n".join([
            "{broken", "[]", "null",
            json.dumps(dict(good, id="bad-gold", expected=True)),
            json.dumps(dict(good, id="bad-answer", answer=False)),
            json.dumps(dict(good, id="definition", answer=None)),
            json.dumps(dict(good, id="miss", answer=11)),
            json.dumps(good),
        ]))
        self.assertEqual(result.returncode, 2)
        self.assertIn("ERROR  line 1", result.stdout)
        self.assertIn("ERROR  bad-answer", result.stdout)
        self.assertIn("FAIL  miss", result.stdout)
        self.assertIn("PASS  valid", result.stdout)
        self.assertIn("Definition-only checks passed: 1", result.stdout.splitlines())
        self.assertIn("Invalid records: 5", result.stdout.splitlines())
        self.assertEqual(result.stdout.splitlines()[-1], "1/2 passed")
        self.assertNotIn("Traceback", result.stderr)

    def test_empty_batch_is_not_a_successful_evaluation(self):
        for lines in ("\n ", "  # heading\n\n# another comment"):
            with self.subTest(lines=lines):
                result = run_tool("tolerance_check.py", "--batch", stdin=lines)
                self.assertEqual(result.returncode, 2)
                self.assertIn("no records", result.stderr)
                self.assertEqual(result.stdout.splitlines()[-1], "No answers scored")

    def test_direct_calls_validate_specs(self):
        from tolerance_check import check_one
        with self.assertRaises(ValueError):
            check_one(100, {"type": "relative", "value": -0.1}, 100)

    def test_spec_validation_mode_single(self):
        # No --answer: structure check only.
        r = run_tool("tolerance_check.py",
                     "--expected", "4817500",
                     "--spec", '{"type":"relative","value":0.02}')
        self.assertEqual(r.returncode, 0)
        self.assertIn("SPEC-OK", r.stdout)
        # Structurally invalid spec fails even without an answer.
        r2 = run_tool("tolerance_check.py",
                      "--expected", "100",
                      "--spec", '{"type":"interval","low":1}')
        self.assertEqual(r2.returncode, 2)

    def test_spec_validation_mode_batch(self):
        lines = "\n".join([
            json.dumps({"id": "T1", "expected": 100, "spec": {"type": "absolute", "value": 5}, "answer": None}),
            json.dumps({"id": "T2", "expected": 100, "spec": {"type": "set", "values": [1, 2]}, "answer": 2}),
        ])
        r = run_tool("tolerance_check.py", "--batch", stdin=lines)
        self.assertEqual(r.returncode, 0)
        self.assertIn("SPEC-OK  T1", r.stdout)
        self.assertIn("PASS  T2", r.stdout)
        self.assertIn("Definition-only checks passed: 1", r.stdout.splitlines())
        self.assertEqual(r.stdout.splitlines()[-1], "1/1 passed")

    def test_definition_only_batch_has_no_answer_score(self):
        rule = {"id": "omitted", "expected": 1, "spec": {"type": "absolute", "value": 0}}
        lines = "\n".join(["  # definitions", "", json.dumps(rule),
                           json.dumps(dict(rule, id="explicit-null", answer=None))])
        result = run_tool("tolerance_check.py", "--batch", stdin=lines)
        self.assertEqual(result.returncode, 0)
        self.assertIn("SPEC-OK  omitted", result.stdout)
        self.assertIn("SPEC-OK  explicit-null", result.stdout)
        self.assertIn("Definition-only checks passed: 2", result.stdout.splitlines())
        self.assertIn("Invalid records: 0", result.stdout.splitlines())
        self.assertEqual(result.stdout.splitlines()[-1], "No answers scored")

    def test_invalid_definitions_in_single_and_batch_modes(self):
        for definition in (
            '{"id":"T1","expected":1e308,"spec":{"type":"relative","value":10}}',
            '{"id":"T1","expected":true,"spec":{"type":"absolute","value":0}}',
            '{"id":"T1","expected":1,"spec":{"type":"points","value":-1,"value":0}}',
        ):
            with self.subTest(definition=definition):
                result = run_tool("tolerance_check.py", "--batch", stdin=definition)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Invalid records: 1", result.stdout)
        result = run_tool("tolerance_check.py", "--expected", "1e308",
                          "--spec", '{"type":"relative","value":10}')
        self.assertEqual(result.returncode, 2)
        self.assertIn("out-of-range", result.stderr)

    def test_invalid_definitions_have_no_answer_score(self):
        specs = {
            "negative": {"type": "relative", "value": -1},
            "reversed": {"type": "interval", "low": 5, "high": 4},
            "boolean": {"type": "points", "value": True},
        }
        lines = "\n".join(json.dumps({"id": sid, "expected": 1, "spec": spec})
                          for sid, spec in specs.items())
        result = run_tool("tolerance_check.py", "--batch", stdin=lines)
        self.assertEqual(result.returncode, 2)
        for sid in specs:
            self.assertIn(f"BAD-SPEC  {sid}:", result.stdout)
        self.assertIn("Definition-only checks passed: 0", result.stdout.splitlines())
        self.assertIn("Invalid records: 3", result.stdout.splitlines())
        self.assertEqual(result.stdout.splitlines()[-1], "No answers scored")


class ToleranceCompareTests(unittest.TestCase):
    @staticmethod
    def _row(sid, answer):
        return json.dumps({"id": sid, "expected": 1, "spec": {"type": "absolute", "value": 0},
                           "answer": answer})

    def _compare(self, left, right):
        with tempfile.TemporaryDirectory() as td:
            paths = [Path(td) / name for name in ("left.jsonl", "right.jsonl")]
            for path, rows in zip(paths, (left, right)):
                path.write_text("\n".join(rows), encoding="utf-8")
            return run_tool("tolerance_check.py", "--compare", *(str(p) for p in paths))

    def test_scores_only_shared_answers(self):
        left = [self._row("Q1", 1), self._row("Q2", 0), self._row("Q3", None)]
        right = [self._row("Q3", 1), self._row("Q1", 0)]
        for rows in (left, right):
            batch = run_tool("tolerance_check.py", "--batch", stdin="\n".join(rows))
            self.assertEqual(batch.returncode, 1)
            self.assertEqual(batch.stdout.splitlines()[-1], "1/2 passed")

        result = self._compare(left, right)
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in ('Paired scores (1)', '  "Q1": left=PASS right=FAIL',
                     'Left missing scores (1): ["Q3"]', 'Right missing scores (1): ["Q2"]',
                     'Left paired: 1/1 passed', 'Right paired: 0/1 passed'):
            self.assertIn(line, result.stdout.splitlines())
        reordered = self._compare(left[::-1], right[::-1])
        self.assertEqual(reordered.returncode, 0, reordered.stderr)
        self.assertEqual(reordered.stdout, result.stdout)

    def test_typed_ids_and_definitions_without_scores(self):
        omitted = json.loads(self._row("unscored", None))
        del omitted["answer"]
        left = [self._row(1, 1), self._row("1", 0), json.dumps(omitted)]
        right = [self._row("1", 1), self._row(1, 0), self._row("unscored", None)]
        result = self._compare(left, right)
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in ('Paired scores (2)', '  1: left=PASS right=FAIL',
                     '  "1": left=FAIL right=PASS', 'Left missing scores (1): ["unscored"]',
                     'Right missing scores (1): ["unscored"]'):
            self.assertIn(line, result.stdout.splitlines())
        reordered = self._compare(left[::-1], right)
        self.assertEqual(reordered.returncode, 0, reordered.stderr)
        self.assertEqual(reordered.stdout, result.stdout)

    def test_comparison_uses_the_decimal_scoring_rule(self):
        left = ['{"id":"edge","expected":"0.3","spec":{"type":"points","value":0.1},"answer":0.4}']
        right = ['{"id":"edge","expected":3e-1,"spec":{"type":"points","value":1e-1},'
                 '"answer":0.40000000000000001}']
        result = self._compare(left, right)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('  "edge": left=PASS right=FAIL', result.stdout.splitlines())

    def test_rejects_ambiguous_or_unusable_rows(self):
        paired = self._row("Q1", 1)
        no_id = json.loads(paired)
        del no_id["id"]
        for extra, reason in [(self._row("Q1", None), "duplicate"), (json.dumps(no_id), r"\bid\b"),
                              (self._row("", 1), r"\bid\b"), (self._row(True, 1), r"\bid\b"),
                              ("{broken", "expecting")]:
            with self.subTest(extra=extra):
                result = self._compare([paired], [paired, extra])
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("unrecognized arguments", result.stderr)
                self.assertRegex((result.stdout + result.stderr).lower(), reason)
                self.assertNotRegex(result.stdout, r"\d+/\d+ passed")

        # The original one-run format permits optional and repeated IDs.
        batch = run_tool("tolerance_check.py", "--batch",
                         stdin="\n".join([json.dumps(no_id), paired, paired]))
        self.assertEqual(batch.returncode, 0, batch.stderr)
        self.assertEqual(batch.stdout.splitlines()[-1], "3/3 passed")

    def test_requires_shared_scores_and_matching_rules(self):
        left = [self._row("Q1", 1)]
        right_rule = json.loads(left[0])
        for right, reason in [
            ([self._row("Q2", 1)], "no .*scor|no .*pair|no .*common|no .*overlap"),
            ([self._row("Q1", None)], "no .*scor|no .*pair|no .*common|no .*overlap"),
            ([json.dumps(dict(right_rule, expected=0))], "expected|rule|conflict"),
            ([json.dumps(dict(right_rule, spec={"type": "points", "value": 1}))],
             "spec|rule|conflict"),
        ]:
            with self.subTest(right=right):
                result = self._compare(left, right)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("unrecognized arguments", result.stderr)
                self.assertRegex((result.stdout + result.stderr).lower(), reason)
                self.assertNotRegex(result.stdout, r"\d+/\d+ passed")


class AuditRunsTests(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.paths = [Path(td.name) / n for n in ("rules.json", "left.jsonl", "right.jsonl")]
        self.rules, self.left, self.right = self.paths
        self.reviews = Path(td.name) / "reviews.jsonl"

    @staticmethod
    def write(path, rows):
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    @staticmethod
    def rule(sid, group="default"):
        return {"id": sid, "expected": 1, "spec": {"type": "absolute", "value": 0},
                "group": group}

    def audit(self, *opts, code=0, fmt="json"):
        result = run_tool("audit_runs.py", *map(str, self.paths), "--format", fmt, *opts)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        if code == 2:
            self.assertEqual(result.stdout, "")
            return result.stderr
        if fmt == "review":
            return [json.loads(line) for line in result.stdout.splitlines()]
        return json.loads(result.stdout) if fmt == "json" else result.stdout

    def example(self):
        self.paths = [EXAMPLE_PACKAGE / n for n in
                      ("tolerances_judge.json", "baseline_judge.jsonl", "candidate_judge.jsonl")]

    def test_example_equal_rates_still_fail_regression_gate(self):
        self.example()
        result = self.audit("--seed", "qa", code=1)
        summary = result["summary"]
        self.assertEqual(summary["baseline_paired_pass"], summary["candidate_paired_pass"])
        self.assertEqual((summary["improvement"], summary["regression"]), (1, 1))
        self.assertFalse(result["gate_passed"])
        self.assertIn("96350.00", result["cases"][0]["candidate"]["band"])
        reviewed = self.audit("--seed", "qa", "--reviews",
                              str(EXAMPLE_PACKAGE / "reviews_judge.jsonl"), code=1)
        self.assertEqual(result["summary"], reviewed["summary"])
        self.assertEqual(reviewed["reviews"], {"baseline": 1, "candidate": 0, "tie": 0,
                                             "unclear": 1, "follow_up": 1})
        self.assertIn("regressions 1", self.audit(code=1, fmt="text"))

    def test_missing_from_both_and_unpaired_groups(self):
        self.write(self.rules, [self.rule(1), self.rule("1"), self.rule("gap", "empty")])
        self.write(self.left, [{"id": 1, "answer": 1}, {"id": "1", "answer": 1}])
        self.write(self.right, [{"id": 1, "answer": None}, {"id": "1", "answer": 1}])
        report = self.audit("--spot-check", "0", code=1)
        counts = report["summary"]
        self.assertEqual((counts["paired"], counts["incomplete"], counts["total"]), (1, 2, 3))
        self.assertEqual((counts["baseline_missing"], counts["candidate_missing"]), (1, 2))
        self.assertEqual(report["groups"]["empty"]["paired"], 0)
        queue = self.audit("--spot-check", "0", fmt="review")
        self.assertEqual({row["id"] for row in queue}, {1, "gap"})
        self.right.write_bytes(b"")
        text = self.audit(code=1, fmt="text")
        self.assertIn("no paired scores", text)
        self.assertNotIn("0/0", text)

    def test_stable_controls_per_group_and_no_gold_in_review_export(self):
        rules = [self.rule(i, "even" if i % 2 == 0 else "odd") for i in range(10)]
        answers = [{"id": i, "answer": 1 if i else 2} for i in range(10)]
        self.write(self.rules, rules)
        self.write(self.left, answers)
        self.write(self.right, answers)
        report = self.audit()
        self.assertTrue(report["gate_passed"])
        self.assertEqual(report["summary"]["both_fail"], 1)
        queue = self.audit(fmt="review")
        self.assertEqual(len(queue), 3)
        self.assertIn(0, [r["id"] for r in queue])
        self.assertEqual({r["id"] % 2 for r in queue if r["id"]}, {0, 1})
        for row in queue:
            self.assertEqual(set(row), {"batch", "id", "A", "B", "choice", "note"})
            self.assertEqual(row["batch"], report["batch"])
            self.assertIsNone(row["choice"])
        self.rules.write_text(json.dumps(rules[::-1]), encoding="utf-8")
        self.write(self.right, answers[::-1])
        self.assertEqual(queue, self.audit(fmt="review"))
        self.assertEqual(report, self.audit())
        self.assertEqual(len(self.audit("--spot-check", "100", fmt="review")), 10)

    def test_review_disagreement_and_stale_inputs(self):
        self.example()
        queue = self.audit(fmt="review")
        completed = [dict(row, choice="tie", note="Recompute cohort totals.") for row in queue]
        opts = ("--reviews", str(self.reviews))
        self.write(self.reviews, completed[::-1])
        report = self.audit(*opts, code=1)
        self.assertEqual(report["reviews"]["follow_up"], 2)
        self.assertIn("FOLLOW UP", self.audit(*opts, code=1, fmt="text"))
        self.assertIn("different batch", self.audit(*opts, "--seed", "changed", code=2))
        for invalid in (completed[:1], completed * 2, queue,
                        [dict(completed[0], id="unknown")]):
            self.write(self.reviews, invalid)
            self.audit(*opts, code=2)
        for change in ({"note": " "}, {"choice": "pass"}, {"A": "9"}, {"batch": "stale"}):
            self.write(self.reviews, [dict(completed[0], **change), completed[1]])
            self.audit(*opts, code=2)

    def test_frozen_rules_reject_answer_overrides_and_invalid_rows(self):
        self.write(self.rules, [self.rule("q")])
        self.write(self.left, [{"id": "q", "answer": 1}])
        valid = '{"id":"q","answer":1}'
        for line in ('{"id":"q","answer":1,"expected":2}', '{"id":"q","answer":1,"spec":{}}',
                     '{"id":"q","answer":false}', '{"id":"q","answer":1,"answer":2}',
                     '{"id":"q","answer":NaN}', '{"id":"unknown","answer":1}',
                     '{"id":"q"}', "null", valid + "\n" + valid, "{broken"):
            with self.subTest(line=line):
                self.right.write_text("# header\n" + line, encoding="utf-8")
                self.assertIn("right.jsonl:", self.audit(code=2, fmt="review"))
        self.right.write_bytes(b"\xff")
        self.audit(code=2)
        self.audit(code=2, fmt="review")
        self.audit("--spot-check", "-1", code=2)

    def test_invalid_rules_even_when_neither_run_answers(self):
        self.left.write_bytes(b"")
        self.right.write_bytes(b"")
        rule = self.rule("q")
        for invalid in ([], [rule, rule], [self.rule(True)], [self.rule("")], [self.rule("q", "")],
                        [dict(rule, answer=2)], [dict(rule, expected=None)],
                        [dict(rule, spec={"type": "set", "values": ["A"]})],
                        [dict(rule, expected=1e308, spec={"type": "relative", "value": 10})]):
            self.write(self.rules, invalid)
            self.audit(code=2)

    def test_review_preserves_precision_and_detects_rule_change(self):
        self.rules.write_text('{"id":"q","expected":0.3,"spec":{"type":"points","value":0.1}}')
        self.left.write_text('{"id":"q","answer":0.40000000000000001}')
        self.right.write_text('{"id":"q","answer":0.4}')
        row, = self.audit(fmt="review")
        self.assertEqual({row["A"], row["B"]}, {"0.40000000000000001", "0.4"})
        self.assertEqual(self.audit()["summary"]["improvement"], 1)
        self.write(self.reviews, [dict(row, choice="B", note="Rechecked the boundary.")])
        self.rules.write_text('{"id":"q","expected":0.3,"spec":{"type":"absolute","value":0.1}}')
        self.assertIn("different batch", self.audit("--reviews", str(self.reviews), code=2))


class PlaybookCheckTests(unittest.TestCase):
    def test_reversed_decimal_interval_in_package(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / "task-spec.md").write_text("# Synthetic task\n", encoding="utf-8")
            (pkg / "rubric.md").write_text("# Rubric\n\nCheck T1.\n", encoding="utf-8")
            for content in ("[" + REVERSED_INTERVAL_ROW + "]",
                            "# synthetic definitions\n" + REVERSED_INTERVAL_ROW):
                with self.subTest(content=content):
                    (pkg / "tolerances.json").write_text(content, encoding="utf-8")
                    result = run_tool("playbook_check.py", str(pkg))
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("tolerances.json:T1: interval low must not exceed high", result.stdout)

    def test_rejects_empty_or_unusable_rule_manifests(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / "task-spec.md").write_text("# Task\n", encoding="utf-8")
            (pkg / "rubric.md").write_text("# Rubric\n", encoding="utf-8")
            rule = {"id": "T1", "expected": 1, "spec": {"type": "points", "value": 1}}
            for rows in ([], [dict(rule, id=[])], [dict(rule, expected=False)],
                         [dict(rule, expected=1e308, spec={"type": "relative", "value": 10})]):
                with self.subTest(rows=rows):
                    (pkg / "tolerances.json").write_text(json.dumps(rows), encoding="utf-8")
                    result = run_tool("playbook_check.py", str(pkg))
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("ERROR", result.stdout)
                    self.assertNotIn("Traceback", result.stderr)

    def test_example_package_valid(self):
        r = run_tool("playbook_check.py", str(EXAMPLE_PACKAGE))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("Package clean", r.stdout)

    def test_example_package_strict_fails_on_warning(self):
        r = run_tool("playbook_check.py", str(EXAMPLE_PACKAGE), "--strict")
        # The example rubric intentionally quotes a vague phrase in its
        # anti-gaming section, which lints as a warning.
        self.assertEqual(r.returncode, 1)

    def test_broken_package_fails(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / "task-spec.md").write_text(
                "# Task Spec — TEST\n\n"
                "## Inputs (agent namespace)\n\n"
                "| Asset | Format | Notes |\n|---|---|---|\n| data.csv | CSV | test |\n\n"
                "## Judge assets (judge namespace — never ship to agent)\n\n"
                "| Asset | Notes |\n|---|---|\n"
                "| rubric_judge.md | test |\n| tolerances_judge.json | test |\n",
                encoding="utf-8")
            # Weights sum to 55 but declare 100; references T1 with no spec.
            (pkg / "rubric_judge.md").write_text(
                "# Rubric\n\n"
                "## Tier 2 — Soft constraints (weights sum to 100)\n\n"
                "| ID | Dimension | Weight | 0 anchor | 0.5 anchor | 1.0 anchor |\n"
                "|---|---|---|---|---|---|\n"
                "| S1 | Chain | 30 | numbers appear without derivation | "
                "steps shown | every number traceable |\n"
                "| S2 | Assumption | 25 | none stated | stated | "
                "applied and sensitivity noted |\n\n"
                "## Tolerance specs\n\n"
                "| ID | Quantity | Expected | Band |\n|---|---|---|---|\n"
                "| T1 | Total | 100 | relative 2% |\n",
                encoding="utf-8")
            (pkg / "tolerances_judge.json").write_text(
                '{"id": "T9-total", "expected": 100, "spec": {"type": "relative", "value": 0.02}}',
                encoding="utf-8")
            r = run_tool("playbook_check.py", str(pkg))
            self.assertEqual(r.returncode, 1)
            self.assertIn("weights sum to 55", r.stdout)
            self.assertIn("T1", r.stdout)

    def test_contamination_detected(self):
        with tempfile.TemporaryDirectory() as td:
            pkg = Path(td)
            (pkg / "task-spec.md").write_text(
                "# Task Spec — TEST\n\n"
                "## Inputs (agent namespace)\n\n"
                "| Asset | Format | Notes |\n|---|---|---|\n"
                "| reference_answer_judge.md | MD | oops |\n\n"
                "## Judge assets (judge namespace)\n\n"
                "| Asset | Notes |\n|---|---|\n"
                "| rubric_judge.md | test |\n",
                encoding="utf-8")
            (pkg / "rubric_judge.md").write_text(
                "# Rubric\n\n## Tier 2 — Soft constraints (weights sum to 100)\n\n"
                "| ID | Dimension | Weight | 0 anchor | 1.0 anchor |\n|---|---|---|---|---|\n"
                "| S1 | Chain | 100 | numbers appear without derivation | every number traceable |\n",
                encoding="utf-8")
            (pkg / "tolerances_judge.json").write_text(
                '{"id": "T9", "expected": 1, "spec": {"type": "absolute", "value": 1}}',
                encoding="utf-8")
            r = run_tool("playbook_check.py", str(pkg))
            self.assertEqual(r.returncode, 1)
            self.assertIn("contamination", r.stdout)


class RubricLintTests(unittest.TestCase):
    def _lint(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
            f.write(text)
            path = f.name
        self.addCleanup(Path(path).unlink)
        return run_tool("rubric_lint.py", path)

    def test_vague_terms_flagged(self):
        r = self._lint("# Rubric\n\n- The answer must be reasonable and clearly accurate.\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("reasonable", r.stdout)
        self.assertIn("clearly", r.stdout)
        self.assertIn("accurate", r.stdout)

    def test_clean_rubric_passes(self):
        text = (
            "# Rubric\n\n"
            "## Tier 1\n\n"
            "| ID | Dimension | Weight | 0 anchor | 1.0 anchor |\n"
            "|---|---|---|---|---|\n"
            "| S1 | Chain transparency | 30 | numbers appear without derivation | "
            "every number traceable to input or a prior step |\n"
        )
        r = self._lint(text)
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_adjective_only_anchor_flagged(self):
        text = (
            "| ID | Dimension | Weight | 0 anchor | 1.0 anchor |\n"
            "|---|---|---|---|---|\n"
            "| S1 | Structure | 20 | messy | very nice |\n"
        )
        r = self._lint(text)
        self.assertEqual(r.returncode, 1)
        self.assertIn("anchor cell", r.stdout)

    def test_missing_file_is_usage_error(self):
        r = run_tool("rubric_lint.py", "does_not_exist.md")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
