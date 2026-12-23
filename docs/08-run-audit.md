# 08 · Audit a candidate against a frozen baseline

Both runs pass half the checks. Should the candidate replace the baseline?
In the synthetic SaaS example, the candidate fixes churn impact and breaks
the revenue bridge. A paired average hides that trade-off. The audit surfaces
both changes and leaves the release decision to the evaluator.

## Run the example

From the repository root, keep the definitions in the judge namespace.
Only the two answer files come from the runs. This example uses Python 3.8+
and writes its outputs to a fresh temporary directory.

```bash
example=examples/synthetic-saas-analysis
out=$(mktemp -d)
audit_demo() {
  python3 tools/audit_runs.py "$example/tolerances_judge.json" \
    "$example/baseline_judge.jsonl" "$example/candidate_judge.jsonl" \
    --seed qa "$@"
}

# View the regression and save the machine-readable report. Both exit 1.
audit_demo || test "$?" -eq 1
audit_demo --format json > "$out/report.json" || test "$?" -eq 1

# Export the queue. In a real review, edit choice and note in a separate copy.
audit_demo --format review > "$out/queue.jsonl"
cat "$out/queue.jsonl"

# Replay the completed synthetic review. The original regression still exits 1.
audit_demo --reviews "$example/reviews_judge.jsonl" || test "$?" -eq 1
```

Expected results include two paired checks, one regression, one improvement
and one follow-up after review. T1 allows an absolute deviation of 96,350 USD.
The candidate's 5,100,000 USD exceeds the upper bound of 4,913,850 USD.
The T2 review asks for another look at the denominator.

## Prepare a real batch

Freeze the judge definitions **before** either run. The manifest determines
the denominator even if a question disappears from both answer files. Use a
JSON array, a single object or one JSON object per line. Each ID must be a
unique integer or nonblank string. Integer `1` and string `"1"` are distinct.
An optional nonblank `group` partitions the report and control sample.
Omitted groups go into `default`. Omit `answer` or set it to null.

```json
{"id":"T1","group":"revenue","expected":4817500,"spec":{"type":"relative","value":0.02}}
```

Give each run a separate UTF-8 JSONL file. Include exactly `id` and `answer`
in each row. Use a finite number or its decimal string. The checker covers
[numeric bands](02-numeric-tolerances.md) and numeric set membership.
An explicit null or an absent row means missing. Unknown IDs, duplicate IDs,
duplicate JSON keys, invalid values and extra fields abort the audit.
Blank lines and full-line `#` comments are allowed in JSONL.

```json
{"id":"T1","answer":4830000}
```

## Interpret the report

The private JSON report contains a `summary`, the same counters by `groups`,
a `cases` array with each side's answer, verdict and scoring expression,
and the `sampling` settings. Answer values use decimal strings to preserve
precision. `paired` counts only IDs scored on both sides. Divide
`baseline_paired_pass` and `candidate_paired_pass` by `paired` only when it
is positive. Both missing counts include IDs absent from both runs.

| Baseline | Candidate | Outcome | Review |
|---|---|---|---|
| PASS | FAIL | `regression` | Always |
| FAIL | PASS | `improvement` | Always |
| FAIL | FAIL | `both_fail` | Always |
| PASS | PASS | `both_pass` | Up to `--spot-check N` per group, default 1 |
| Missing on either or both sides | | `incomplete` | Always |

Text and JSON reports exit **1** for any regression or incomplete ID.
They exit **0** on complete coverage with no regressions. Persistent failures
still need attention even when this gate passes. Review export exits **0**
on valid inputs. Invalid input or usage exits **2** in every mode, with
diagnostics on stderr. In CI, run the report command directly to preserve
the exit status.

## Collect independent judgments

1. Preserve the manifest, answer files, seed and control count. The same
   inputs produce the same queue even after rows are reordered. The tool
   ranks typed IDs separately for sampling, row order and A/B placement.
   Set `--spot-check 0` to skip double-pass controls.
2. Give the reviewer the queue, original task and permitted evidence. Keep
   the private report, run names and seed separate. The queue hides scores
   and swaps positions independently per question. Use neutral IDs and a
   private seed for real reviews. The public demo seed is predictable.
3. Edit only `choice` and `note` on every line. Choose `A`, `B`, `tie` or
   `unclear`. Record a concrete observation or evidence reference. Use
   `unclear` when evidence is insufficient, including two missing answers.
4. Pass the completed file with `--reviews FILE`. The tool checks the batch
   fingerprint, queue membership, unchanged answers and a nonblank note.
   A fingerprint helps detect stale files. It provides no reviewer authentication.
   The private report maps A and B back to their runs. An unclear judgment
   or disagreement with a unique paired winner triggers `follow_up`.
   [Human judgments](07-llm-as-judge.md) leave numeric scores and gate status intact.

The queue deliberately oversamples exceptions. Its preference counts describe
the reviewed rows only. Keep the queue, notes and reports with the judge assets.
