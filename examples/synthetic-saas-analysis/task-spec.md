# Example Task Spec — SYNTH-SaaS-001

> Fully fictional scenario and numbers, written to demonstrate the templates.
> Not derived from any real task, client, or dataset.

## Scenario

A junior analyst at a (fictional) SaaS company asks for help building next quarter's revenue bridge: given this quarter's MRR by cohort and a churn/expansion table, produce the bridge from current MRR to next-quarter MRR, flag the two cohorts driving most of the churn, and state the assumption about expansion timing.

## Inputs (agent namespace)

| Asset | Format | Notes |
|---|---|---|
| mrr_by_cohort.csv | CSV | 8 cohorts, columns: cohort, seats, mrr_usd |
| churn_expansion.csv | CSV | columns: cohort, churn_rate, expansion_rate |

## Judge assets (judge namespace)

| Asset | Notes |
|---|---|
| reference_answer_judge.md | gold bridge + method chain |
| rubric_judge.md | three-tier rubric (this folder) |
| tolerances_judge.json | numeric bands |
| baseline_judge.jsonl | synthetic answers from the baseline |
| candidate_judge.jsonl | synthetic answers with one regression and one improvement |
| reviews_judge.jsonl | completed synthetic review for the audit demo with seed `qa` |

## Turn plan

Single-turn for the base task. (A curveball extension: "churn for the two largest cohorts doubles — does the worst cohort change?" — would make it multi-turn per docs/04.)

## Expected difficulty

Predicted failure modes:

1. Applying expansion before churn (order-of-operations) — caught by H2 + T1
2. Mixing currency units with percentage points — caught by H3 + T2 (`pp` band)
3. Flagging the largest cohort instead of the largest churn driver — caught by S2

## Packaging checklist

- [x] Judge assets carry `_judge` suffix; packaging excludes `*_judge*`
- [x] Gold values (4,817,500 / 5.97 pp) grepped across agent bundle — absent
- [x] `answers_demo.jsonl` demonstrates a pass for both T1 and T2. Its third
  answer, 5,100,000 USD, fails T1 because it exceeds the reference by 5.9%,
  outside the 2% band. To exercise T2 outside its band, run
  `python3 tools/tolerance_check.py --expected 5.97 --spec '{"type":"points","value":0.5}' --answer 6.48`
  from the repository root (expected exit status `1`).
- [x] Whole package validated from the repository root with
  `python3 tools/playbook_check.py examples/synthetic-saas-analysis`
