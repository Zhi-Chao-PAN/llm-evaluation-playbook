# LLM Evaluation Playbook

[![CI](https://github.com/Zhi-Chao-PAN/llm-evaluation-playbook/actions/workflows/ci.yml/badge.svg)](https://github.com/Zhi-Chao-PAN/llm-evaluation-playbook/actions/workflows/ci.yml)

A field-tested playbook for designing LLM evaluation tasks — three-tier rubrics, machine-checkable tolerances, contamination control, and large-scale feedback quality management.

Distilled from ~6 months of hands-on freelance work designing evaluation tasks for frontier LLM / agent products (30+ evaluation batches; 23k+ valid human-feedback items produced in a peak month at 99.1% validity). All examples in this repo are **synthetic** — no client data, prompts, or rubrics are reproduced here.

## Why this exists

Most evaluation tasks fail for boring, preventable reasons:

| Failure | Symptom | Root cause |
|---|---|---|
| Vague rubric | Two reviewers score the same answer 3 and 8 | "Reasonably accurate" is not a criterion |
| Numeric chaos | Correct answer marked wrong | Single expected value, no tolerance band, unit confusion |
| Contamination | Model "aces" tasks it should fail | Reference answers leaked into the agent context |
| Multi-turn drift | Turn-3 scores are noise | Prior-turn outputs never frozen, so later turns have no stable baseline |
| Feedback soup | 20k feedback items, 60% unusable | No validity taxonomy, no spot-check process |

Each chapter in [`docs/`](docs/) attacks one of these with concrete patterns, and [`tools/`](tools/) turns these patterns into runnable checks.

## Core principles

1. **Verifiable > vibes.** If a criterion cannot be checked by a script or a second reviewer without arguing, it is not a criterion yet.
2. **Machine-checkable first.** Numeric and set-membership criteria get automated bands; prose judgment is the fallback, not the default.
3. **Isolation by default.** Reference answers and rubrics live in the judge namespace. The agent sees only what a real user would see.
4. **Define zero before defining excellence.** A rubric that cannot say what a worthless answer looks like will inflate scores.
5. **Freeze the past.** In multi-turn tasks, later turns are scored against frozen canonical prior outputs — not against whatever the model happened to say earlier.

## Repo map

```
docs/
  01-rubric-design.md          Three-tier constraint rubrics + zero-score criteria
  02-numeric-tolerances.md     Machine-checkable scoring bands (absolute / pp / interval)
  03-contamination-control.md  Reference-answer isolation & attachment visibility
  04-multi-turn-design.md      Canonical prior outputs, curveball turns, re-baselining
  05-feedback-quality.md       Validity taxonomy + process for 10k+ item/month feedback
  06-long-horizon-agents.md    Checkpoint rubrics for long-running agent tasks
  07-llm-as-judge.md           Tiered arbitration, judge failure modes, calibration
  08-run-audit.md              Frozen judge rules, regression gate and blind review
templates/
  task-spec-template.md        Fillable task specification
  rubric-template.md           Fillable three-tier rubric
  submission-checklist.md      Pre-submission QA checklist (the one I actually use)
tools/
  playbook_check.py            One-shot validator for a whole task package
  rubric_lint.py               Flags vague, unscoreable language in rubrics
  tolerance_check.py           Validates numeric answers against tolerance specs
  audit_runs.py                Audit answer-only runs and replay human reviews
  test_tools.py                Regression tests for the tools and shipped example
examples/
  synthetic-saas-analysis/     A fictional end-to-end package: spec, rubric,
                               reference answer, data CSVs, tolerance specs,
                               and demo answers (passes playbook_check)
```

## How the pieces fit

```mermaid
flowchart LR
    A["Task spec<br/>scenario + inputs + namespaces"] --> B["Rubric draft<br/>zero-score first (docs/01)"]
    B --> C{"rubric_lint.py"}
    C -->|findings| B
    C -->|clean| D["Tolerance specs<br/>+ one PASS and one FAIL case (docs/02)"]
    D --> E["Contamination check<br/>agent vs judge namespace (docs/03)"]
    E --> F{"playbook_check.py<br/>whole package"}
    F -->|errors| B
    F -->|clean| G["Ship / submit<br/>(docs/05, 06, 07 at scale)"]
```

## Quickstart

Run these commands from the repository root with Python 3.8 or later. The
tools and tests use only the standard library.

```bash
# One-shot validation of a complete task package
python3 tools/playbook_check.py examples/synthetic-saas-analysis

# Lint the example rubric (one warning, exit 0)
python3 tools/rubric_lint.py examples/synthetic-saas-analysis/rubric_judge.md

# Check a numeric answer against a tolerance spec
python3 tools/tolerance_check.py --expected 4817500 \
  --spec '{"type":"relative","value":0.02}' --answer 4890000

# Validate the two rule definitions (No answers scored, exit 0)
python3 tools/tolerance_check.py --batch < examples/synthetic-saas-analysis/tolerances_judge.json

# Run the CI regression suite, including the example batches and their expected exit codes
python3 tools/test_tools.py
```

The last answer in the demo deliberately exceeds the 2% MRR tolerance. Run
the demo on its own to see `FAIL  T1-next-quarter-mrr-recheck`, followed by
`2/3 passed` and exit status `1`.

```bash
python3 tools/tolerance_check.py --batch < examples/synthetic-saas-analysis/answers_demo.jsonl
```

Tolerance specifications require finite numeric bounds, non-negative tolerances,
and ordered intervals (`low <= high`). Booleans, NaN and infinity are rejected.

`--batch` reads one JSON object per line, skipping blank lines and full-line
`#` comments. The final `N/M passed` line counts passing answers (`PASS`) out
of all scored answers (`PASS` + `FAIL`). A missing or null `answer` requests
a definition check (`SPEC-OK` if valid). A malformed row, invalid operand or
invalid rule produces `ERROR` or `BAD-SPEC`, and processing continues. If any
definitions pass or any records are invalid, the summary also reports
`Definition-only checks passed: N` and `Invalid records: N`. When no answers
were scored, the final line reads `No answers scored`.

| Single or batch exit status | Meaning |
|---|---|
| `0` | All records are valid and every scored answer passes. A batch containing only valid definitions also succeeds. |
| `1` | All records are valid and at least one scored answer fails. |
| `2` | Invalid usage, input or rule, even if other answers pass or fail. A batch with zero records also exits `2`. |

### Compare two runs on the same questions

`--compare LEFT RIGHT` reads two UTF-8 JSONL files. Each row needs an `id`
unique within its file. Use a nonempty string or a JSON integer (`1` and
`"1"` are distinct). Rows scored on both sides must agree on the scoring
conditions. The denominator for each paired pass rate is the number of IDs
with a scored answer on both sides.

```bash
example_dir=$(mktemp -d)
cat > "$example_dir/left.jsonl" <<'JSONL'
{"id":"Q1","expected":1,"spec":{"type":"absolute","value":0},"answer":1}
{"id":"Q2","expected":1,"spec":{"type":"absolute","value":0},"answer":0}
{"id":"Q3","expected":1,"spec":{"type":"absolute","value":0},"answer":null}
JSONL
cat > "$example_dir/right.jsonl" <<'JSONL'
{"id":"Q1","expected":1,"spec":{"type":"absolute","value":0},"answer":0}
{"id":"Q3","expected":1,"spec":{"type":"absolute","value":0},"answer":1}
JSONL
python3 tools/tolerance_check.py --compare "$example_dir/left.jsonl" "$example_dir/right.jsonl"
```

Each run passes 1/2 when scored separately. Only Q1 has two scored answers,
so the paired results are 1/1 on the left and 0/1 on the right. To find
missing answers, the checker considers every ID seen in either file. Q2 has
no row on the right, and Q3 has a null answer on the left. Omitting `answer`
also counts as missing. An observed ID with no scored answer on either side
appears in both lists.

A valid comparison exits `0` even when answers fail. Duplicate IDs, invalid
input, conflicting scoring conditions, or zero paired IDs yield exit `2`
without paired rates.

### Catch regressions and missing questions

For release checks, freeze one judge manifest and collect two files with
only `id` and `answer`. The manifest includes questions omitted from both
runs. This example has identical 1/2 pass rates and one regression, so the
command exits **1**.

```bash
example=examples/synthetic-saas-analysis
python3 tools/audit_runs.py "$example/tolerances_judge.json" \
  "$example/baseline_judge.jsonl" "$example/candidate_judge.jsonl" --seed qa
```

Add `--format json` for a report by group and ID, or `--format review` to
export a blind A/B queue. Follow the [audit walkthrough](docs/08-run-audit.md)
to replay a completed review, inspect disagreements and use the gate in CI.

## Lessons learned (short version)

- The rubric is the product. Reviewers argue less when hard constraints are binary and soft constraints carry explicit weights.
- "Percentage points" and "percent" destroy more score sheets than any model error. Always write `pp` explicitly.
- A model will satisfy the letter of a rubric if the letter is weaker than the spirit. Paraphrase-attack your own criteria before shipping them.
- Long-horizon agents fail at checkpoints, not at the end. Score the checkpoints.
- Feedback validity is a process metric: track it daily, per module, and keep the rejected samples — they are the training set for your own judgment.

## License

[MIT](LICENSE)
