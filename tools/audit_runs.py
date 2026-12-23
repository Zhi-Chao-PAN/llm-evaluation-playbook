#!/usr/bin/env python3
"""Audit two answer-only runs against a fixed judge manifest."""

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import tolerance_check as scoring


def read_manifest(path):
    definitions, errors = scoring.load_tolerance_specs(path)
    if errors:
        raise ValueError(errors[0])
    if not definitions:
        raise ValueError(f"{path}: empty judge manifest")
    rules = {}
    for i, row in enumerate(definitions, 1):
        sid = row.get("id")
        where = f"{path}: rule {i}"
        if not scoring.valid_id(sid):
            raise ValueError(f"{where}: supply a non-empty string or integer id")
        if sid in rules:
            raise ValueError(f"{where}: duplicate id {json.dumps(sid)}")
        if row.get("answer") is not None:
            raise ValueError(f"{where}: keep answers separate from the judge manifest")
        group = row.get("group", "default")
        if not isinstance(group, str) or not group.strip():
            raise ValueError(f"{where}: group must be a non-empty string")
        try:
            scoring.validate_rule(row.get("expected"), row.get("spec"))
        except ValueError as e:
            raise ValueError(f"{where}: {e}") from e
        spec = row["spec"]
        if spec["type"] == "set" and any(isinstance(v, str) for v in spec["values"]):
            raise ValueError(f"{where}: this audit supports numeric set members only")
        rules[sid] = row
    return rules


def read_rows(path, allowed, fields):
    """Read a strict JSONL table, preserving integer and string ID namespaces."""
    seen = set()
    with path.open(encoding="utf-8") as lines:
        for line_number, raw in enumerate(lines, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            where = f"{path}:{line_number}"
            try:
                row = scoring.load_numeric_json(line)
            except ValueError as e:
                raise ValueError(f"{where}: {e}") from e
            if not isinstance(row, dict) or set(row) != fields:
                raise ValueError(f"{where}: require exactly {', '.join(sorted(fields))}")
            sid = row["id"]
            if not scoring.valid_id(sid) or sid not in allowed:
                raise ValueError(f"{where}: unknown or invalid id")
            if sid in seen:
                raise ValueError(f"{where}: duplicate id {json.dumps(sid)}")
            seen.add(sid)
            yield where, sid, row


def score_run(path, rules):
    scores = {}
    for where, sid, row in read_rows(path, rules, {"id", "answer"}):
        answer = row["answer"]
        if answer is None:
            continue
        rule = rules[sid]
        try:
            result = scoring.check_one(rule["expected"], rule["spec"], answer)
        except ValueError as e:
            raise ValueError(f"{where}: {e}") from e
        scores[sid] = {"answer": str(answer), "status": "PASS" if result["pass"] else "FAIL",
                       "band": result["band"]}
    return scores


TRANSITIONS = {
    ("PASS", "PASS"): "both_pass",
    ("FAIL", "FAIL"): "both_fail",
    ("PASS", "FAIL"): "regression",
    ("FAIL", "PASS"): "improvement",
}
MISSING = {"answer": None, "status": "MISSING", "band": None}


def summarize(cases):
    counts = Counter(case["outcome"] for case in cases)
    return {
        "total": len(cases),
        "paired": len(cases) - counts["incomplete"],
        "baseline_missing": sum(c["baseline"]["status"] == "MISSING" for c in cases),
        "candidate_missing": sum(c["candidate"]["status"] == "MISSING" for c in cases),
        "baseline_paired_pass": counts["both_pass"] + counts["regression"],
        "candidate_paired_pass": counts["both_pass"] + counts["improvement"],
        **{name: counts[name] for name in (*TRANSITIONS.values(), "incomplete")},
    }


def rank(seed, purpose, sid):
    # Separate streams for control selection, display order and A/B rotation.
    key = json.dumps([seed, purpose, sid], separators=(",", ":"))
    return hashlib.sha256(key.encode("ascii")).digest()


def batch_id(rules, cases, seed, spot_check):
    """Bind reviews to the same definitions, answers and sampling settings."""
    identity = [1, seed, spot_check, [rules[c["id"]] for c in cases], cases]
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"),
                         default=lambda d: {"decimal": str(d)})
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def review_queue(cases, seed, spot_check, batch):
    """Include all exceptions and a fixed-size control sample per group."""
    controls = defaultdict(list)
    for case in cases:
        if case["outcome"] == "both_pass":
            controls[case["group"]].append(case)
    selected = set()
    for group in controls.values():
        group.sort(key=lambda c: rank(seed, "sample", c["id"]))
        selected.update(c["id"] for c in group[:spot_check])

    queue = {}
    for case in sorted(cases, key=lambda c: rank(seed, "order", c["id"])):
        sid = case["id"]
        if case["outcome"] == "both_pass" and sid not in selected:
            continue
        first, second = "baseline", "candidate"
        if rank(seed, "position", sid)[0] & 1:
            first, second = second, first
        case["review"] = {"A": first, "B": second}
        # Keep this allowlist separate from the private judge report.
        queue[sid] = {"batch": batch, "id": sid,
                      "A": case[first]["answer"], "B": case[second]["answer"],
                      "choice": None, "note": ""}
    return queue


def apply_reviews(path, cases, queue):
    by_id = {c["id"]: c for c in cases}
    counts = Counter()
    for where, sid, row in read_rows(path, queue, {"id", "batch", "A", "B", "choice", "note"}):
        if row["batch"] != queue[sid]["batch"]:
            raise ValueError(f"{where}: review belongs to a different batch")
        if any(row[key] != queue[sid][key] for key in ("A", "B")):
            raise ValueError(f"{where}: answers changed since review export")
        choice = row["choice"]
        if choice not in ("A", "B", "tie", "unclear"):
            raise ValueError(f"{where}: choice must be A, B, tie or unclear")
        if not isinstance(row["note"], str) or not row["note"].strip():
            raise ValueError(f"{where}: supply an evidence note")
        case = by_id[sid]
        review = case["review"]
        preferred = review.get(choice, choice)
        winner = {"regression": "baseline", "improvement": "candidate"}.get(case["outcome"])
        follow_up = choice == "unclear" or (winner is not None and preferred != winner)
        review.update(preferred=preferred, note=row["note"], follow_up=follow_up)
        counts[preferred] += 1
        counts["follow_up"] += int(follow_up)
    if any("preferred" not in by_id[sid]["review"] for sid in queue):
        raise ValueError(f"{path}: missing reviews for one or more queued IDs")
    return {key: counts[key] for key in ("baseline", "candidate", "tie", "unclear", "follow_up")}


def audit(args):
    rules = read_manifest(args.rules)
    left = score_run(args.baseline, rules)
    right = score_run(args.candidate, rules)
    cases, groups = [], defaultdict(list)
    for sid in sorted(rules, key=lambda key: (isinstance(key, str), key)):
        baseline, candidate = left.get(sid, MISSING), right.get(sid, MISSING)
        group = rules[sid].get("group", "default")
        outcome = TRANSITIONS.get((baseline["status"], candidate["status"]), "incomplete")
        case = {"id": sid, "group": group, "outcome": outcome,
                "baseline": baseline, "candidate": candidate}
        cases.append(case)
        groups[group].append(case)

    batch = batch_id(rules, cases, args.seed, args.spot_check)
    queue = review_queue(cases, args.seed, args.spot_check, batch)
    summary = summarize(cases)
    report = {
        "schema_version": 1,
        "batch": batch,
        "gate_passed": not (summary["incomplete"] or summary["regression"]),
        "summary": summary,
        "groups": {name: summarize(rows) for name, rows in sorted(groups.items())},
        "sampling": {"seed": args.seed, "spot_check_per_group": args.spot_check,
                     "queued": len(queue)},
        "cases": cases,
    }
    if args.reviews:
        report["reviews"] = apply_reviews(args.reviews, cases, queue)
    return report, queue


def print_summary(label, counts):
    paired = counts["paired"]
    rates = "no paired scores"
    if paired:
        rates = (f'baseline {counts["baseline_paired_pass"]}/{paired}, '
                 f'candidate {counts["candidate_paired_pass"]}/{paired}')
    print(f'{label}  paired {paired}/{counts["total"]}  {rates}')
    print(f'  regressions {counts["regression"]}, improvements {counts["improvement"]}, '
          f'both fail {counts["both_fail"]}, incomplete {counts["incomplete"]}')


def print_report(report):
    print("Batch", report["batch"])
    print_summary("Overall", report["summary"])
    if len(report["groups"]) > 1:
        for name, counts in report["groups"].items():
            print_summary(f"Group {json.dumps(name)}", counts)
    print(f'Review queue ({report["sampling"]["queued"]})')
    for case in report["cases"]:
        if "review" not in case:
            continue
        review = case["review"]
        flag = " FOLLOW UP" if review.get("follow_up") else ""
        print(f'  {json.dumps(case["id"])}  {case["outcome"]}{flag}')
        for side in ("baseline", "candidate"):
            score = case[side]
            print(f'    {side} {score["status"]}  {score["band"] or ""}'.rstrip())
        if "preferred" in review:
            print(f'    review {review["preferred"]}  {json.dumps(review["note"])}')
    if "reviews" in report:
        print("Reviews  " + json.dumps(report["reviews"]))
    print("Coverage and regression gate  " + ("PASS" if report["gate_passed"] else "FAIL"))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="Reports exit 1 for any missing answer or pass-to-fail regression. "
               "Valid review exports exit 0. Invalid inputs exit 2.")
    parser.add_argument("rules", type=Path, help="judge tolerance definitions (JSON or JSONL)")
    parser.add_argument("baseline", type=Path, help="baseline JSONL with id and answer only")
    parser.add_argument("candidate", type=Path, help="candidate JSONL with id and answer only")
    parser.add_argument("--format", choices=("text", "json", "review"), default="text",
                        help="private report as text or JSON, or a blind JSONL review queue")
    parser.add_argument("--spot-check", type=int, default=1, metavar="N",
                        help="sample up to N double passes per group (default 1)")
    parser.add_argument("--seed", default="0", help="stable seed for sampling and A/B order")
    parser.add_argument("--reviews", type=Path, help="completed review JSONL for this queue")
    args = parser.parse_args(argv)
    if args.spot_check < 0:
        parser.error("--spot-check must be non-negative")
    if args.format == "review" and args.reviews:
        parser.error("use --reviews with a text or JSON report")
    try:
        report, queue = audit(args)
    except (ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.format == "review":
        for record in queue.values():
            print(json.dumps(record))
        return 0
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0 if report["gate_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
