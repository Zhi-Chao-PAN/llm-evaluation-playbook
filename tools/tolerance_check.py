#!/usr/bin/env python3
"""tolerance_check.py — validate a numeric answer against a tolerance spec.

Implements the band types described in docs/02-numeric-tolerances.md:

    absolute   |expected - answer| <= value
    relative   |expected - answer| <= value * |expected|
    points     |expected - answer| <= value      (percentage POINTS, not %)
    interval   low <= answer <= high
    set        answer is an exact member of values

Spec-validation mode checks a definition without scoring an answer. Omit
--answer for a single check. In batch mode, omit the answer field or set it
to null. The batch score counts only answers reported as PASS or FAIL.

Single and batch checks exit 0 if all checks pass, 1 if an answer fails, and
2 for invalid input or an empty batch. Input errors take precedence.
Use --compare LEFT RIGHT to report outcomes for the same IDs in two JSONL
files. A valid comparison exits 0. Invalid input or no shared scores exits 2.

Usage:
    python tools/tolerance_check.py \
        --expected 12.4 --spec '{"type":"points","value":0.5}' --answer 12.8

    # spec definition only (no answer yet)
    python tools/tolerance_check.py \
        --expected 12.4 --spec '{"type":"points","value":0.5}'

    # batch mode: one JSON object per line on stdin
    echo '{"id":"Q1","expected":1250,"spec":{"type":"relative","value":0.02},"answer":1280}' \
        | python tools/tolerance_check.py --batch
"""

import argparse
import json
import math
import sys
from collections import Counter
from decimal import (MAX_EMAX, MAX_PREC, MIN_EMIN, ROUND_FLOOR, ROUND_UP,
                     Context, Decimal, InvalidOperation, Underflow)
from pathlib import Path
from typing import NamedTuple

VALID_TYPES = {"absolute", "relative", "points", "interval", "set"}
REQUIRED_KEYS = {
    "absolute": ("value",),
    "relative": ("value",),
    "points": ("value",),
    "interval": ("low", "high"),
    "set": ("values",),
}


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def _invalid_constant(token):
    raise ValueError(f"{token} is not a JSON number")


def load_numeric_json(text):
    """Keep the decimal digits of JSON fractions and scientific notation."""
    try:
        return json.loads(text, parse_float=Decimal, object_pairs_hook=_unique_object,
                          parse_constant=_invalid_constant)
    except RecursionError as e:
        raise ValueError("JSON nesting is too deep") from e
    except InvalidOperation as e:
        raise ValueError("decimal exponent is out of range") from e


def load_tolerance_specs(path: Path):
    """Tolerances may be a JSON array or JSON-lines; return (specs, errors)."""
    text = path.read_text(encoding="utf-8")
    errors, items = [], []
    try:
        data = load_numeric_json(text)
        items = data if isinstance(data, list) else [data]
    except ValueError as error:
        if text.lstrip().startswith("["):
            return [], [f"{path.name}: invalid JSON array ({error})"]
        for lineno, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            # JSON-lines files may carry `#` comment lines.
            if not line or line.startswith("#"):
                continue
            try:
                items.append(load_numeric_json(line))
            except ValueError as e:
                errors.append(f"{path.name}:{lineno}: invalid JSON ({e})")
    specs = []
    for i, item in enumerate(items):
        if isinstance(item, dict):
            specs.append(item)
        else:
            errors.append(f"{path.name}: spec #{i} is not an object")
    return specs, errors


def valid_id(sid):
    return type(sid) is int or (isinstance(sid, str) and bool(sid.strip()))


def _decimal(value):
    # Direct Python callers may already have floats. Use their decimal spelling.
    return Decimal(str(value)) if isinstance(value, float) else Decimal(value)


def _finite_number(value) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return False
    number = _decimal(value)
    # Preserve the CLI's existing finite float range check for overflow.
    return number.is_finite() and math.isfinite(number)


def spec_problems(spec) -> list:
    """Validate the values as well as the shape of a tolerance spec."""
    if not isinstance(spec, dict):
        return [f"spec must be an object, got {type(spec).__name__}"]
    t = spec.get("type")
    if not isinstance(t, str) or t not in VALID_TYPES:
        return [f"unknown tolerance type: {t!r}"]
    missing = [k for k in REQUIRED_KEYS[t] if k not in spec]
    if missing:
        return [f"spec type '{t}' requires '{k}'" for k in missing]
    if t in {"absolute", "relative", "points"}:
        if not _finite_number(spec["value"]) or spec["value"] < 0:
            return ["value must be a finite, non-negative number"]
    elif t == "interval":
        if not all(_finite_number(spec[k]) for k in ("low", "high")):
            return ["interval bounds must be finite numbers"]
        if _decimal(spec["low"]) > _decimal(spec["high"]):
            return ["interval low must not exceed high"]
    elif t == "set":
        values = spec["values"]
        if not isinstance(values, list) or not values:
            return ["values must be a non-empty list"]
        if any(not isinstance(v, str) and not _finite_number(v) for v in values):
            return ["set members must be strings or finite numbers"]
    return []


def _shift_exponent(value, places):
    sign, digits, exponent = value.as_tuple()
    return Decimal((sign, digits, exponent + places))


def _distance(left, right, bound=Decimal(0)):
    # The bound fits this precision. Rounding |left - right| away from zero
    # therefore preserves <= bound, even across a huge gap in exponents.
    # Keep enough additional digits for the public float-valued diff.
    precision = max(len(bound.as_tuple().digits), sys.float_info.dig + 3)
    ctx = Context(prec=precision, rounding=ROUND_UP, Emin=MIN_EMIN, Emax=MAX_EMAX)
    if not left or not right:
        return (left or right).copy_abs()
    distance = ctx.subtract(left, right).copy_abs()
    if ctx.flags[Underflow]:
        # Near Decimal's minimum exponent, move both operands into the normal
        # range before subtracting. Shifting the exponent keeps every digit.
        shift = -max(left.adjusted(), right.adjusted())
        distance = ctx.subtract(_shift_exponent(left, shift),
                                _shift_exponent(right, shift)).copy_abs()
        return _shift_exponent(distance, -shift)
    return distance


def validate_rule(expected, spec):
    """Check a rule even without answers. Return normalized gold and relative limit."""
    problems = spec_problems(spec)
    if problems:
        raise ValueError("; ".join(problems))
    expected = _parse_number(expected, "expected")
    limit = None
    if spec["type"] == "relative":
        # At Decimal's smallest quantum all possible differences are
        # multiples of that quantum, so round the inclusive bound down.
        ctx = Context(prec=MAX_PREC, Emin=MIN_EMIN, Emax=MAX_EMAX, rounding=ROUND_FLOOR)
        limit = ctx.multiply(_decimal(spec["value"]), expected.copy_abs())
        if not math.isfinite(limit):
            raise ValueError("relative tolerance produces an out-of-range bound")
    return expected, limit


def check_one(expected, spec: dict, answer) -> dict:
    """Return the verdict, an approximate float distance and the band description."""
    expected, relative_limit = validate_rule(expected, spec)
    answer = _parse_number(answer, "answer")
    t = spec.get("type")
    if t in {"absolute", "relative", "points"}:
        limit = _decimal(spec["value"])
        band = f"|{expected} - {answer}| <= {limit}"
        if t == "relative":
            limit = relative_limit
            band += f"*|{expected}| ({limit})"
        elif t == "points":
            band += " pp"
        diff = _distance(expected, answer, limit)
        ok = diff <= limit
    elif t == "interval":
        low, high = _decimal(spec["low"]), _decimal(spec["high"])
        ok = low <= answer <= high
        diff = _distance(answer, min(max(answer, low), high))
        band = f"{low} <= {answer} <= {high}"
    elif t == "set":
        values = spec["values"]
        ok = any(answer == _decimal(v) for v in values if not isinstance(v, str))
        diff = 0.0
        members = ", ".join(repr(v) if isinstance(v, str) else str(v) for v in values)
        band = f"{answer} in [{members}]"
    else:
        raise ValueError(f"unknown tolerance type: {t!r}")
    return {"pass": ok, "diff": float(diff), "band": band}


def _parse_number(value, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric, not boolean")
    try:
        # float() enforces the existing operand syntax and overflow check.
        # Construct the scoring value from the original token.
        if math.isfinite(float(value)):
            return _decimal(value)
    except (TypeError, ValueError, InvalidOperation, OverflowError):
        raise ValueError(f"{name} must be a finite number, got: {value!r}")
    raise ValueError(f"{name} must be finite, got: {value!r}")


def _score_row(item):
    expected = _parse_number(item["expected"], "expected")
    spec = item.get("spec")
    if item.get("answer") is None:
        try:
            validate_rule(expected, spec)
        except ValueError as e:
            return "BAD-SPEC", str(e)
        return "SPEC-OK", f"type={spec['type']} (definition only, no answer)"
    problems = spec_problems(spec)
    if problems:
        return "BAD-SPEC", "; ".join(problems)
    result = check_one(expected, spec, item["answer"])
    return ("PASS" if result["pass"] else "FAIL"), result["band"]


def _batch_rows(lines):
    for line_number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        item = None
        try:
            record = load_numeric_json(line)
            if not isinstance(record, dict):
                raise ValueError("each row must be a JSON object")
            item = record
            status, detail = _score_row(item)
        except (KeyError, ValueError) as e:
            status, detail = "ERROR", str(e)
        yield line_number, item, status, detail


class _ScoredSample(NamedTuple):
    status: str
    rule: tuple


def _comparison_rule(item):
    """Compare the fields used to score this ID, ignoring unrelated metadata."""
    spec = item["spec"]
    kind = spec["type"]
    if kind == "interval":
        return kind, spec["low"], spec["high"]
    if kind == "set":
        return kind, frozenset(spec["values"])
    return kind, _parse_number(item["expected"], "expected"), spec["value"]


def _read_comparison_file(path):
    samples = {}
    with open(path, encoding="utf-8") as lines:
        for line_number, item, status, detail in _batch_rows(lines):
            location = f"{path}:{line_number}"
            if status in {"BAD-SPEC", "ERROR"}:
                raise ValueError(f"{location}: {status}: {detail}")
            sid = item.get("id")
            if not valid_id(sid):
                raise ValueError(f"{location}: supply a non-empty string or integer id")
            if sid in samples:
                raise ValueError(f"{location}: duplicate id {json.dumps(sid)}. "
                                 "Keep one row per sample in each file.")
            samples[sid] = (None if status == "SPEC-OK" else
                            _ScoredSample(status, _comparison_rule(item)))
    return samples


def _compare(left_path, right_path):
    left = _read_comparison_file(left_path)
    right = _read_comparison_file(right_path)
    ids = sorted(left.keys() | right.keys(), key=lambda sid: (isinstance(sid, str), sid))
    common = [sid for sid in ids if left.get(sid) is not None and right.get(sid) is not None]
    for sid in common:
        if left[sid].rule != right[sid].rule:
            raise ValueError(f"conflicting scoring rules for id {json.dumps(sid)}. "
                             "Use the same scoring conditions for that sample in both files.")

    print(f"Paired scores ({len(common)})")
    for sid in common:
        print(f"  {json.dumps(sid)}: left={left[sid].status} right={right[sid].status}")
    for label, samples in (("Left", left), ("Right", right)):
        missing = [sid for sid in ids if samples.get(sid) is None]
        print(f"{label} missing scores ({len(missing)}): {json.dumps(missing)}")
    if not common:
        raise ValueError("no IDs scored in both files. Supply an answer for at least "
                         "one matching id on each side.")
    for label, samples in (("Left", left), ("Right", right)):
        passed = sum(samples[sid].status == "PASS" for sid in common)
        print(f"{label} paired: {passed}/{len(common)} passed")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        epilog="Batch scores count PASS and FAIL answers. Single and batch checks exit 0 "
               "for successful checks, 1 for failed answers, or 2 for invalid input or an empty batch.")
    parser.add_argument("--expected", help="expected (gold) numeric value")
    parser.add_argument("--spec", help='tolerance spec JSON, e.g. {"type":"points","value":0.5}')
    parser.add_argument("--answer", help="the numeric answer under test")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--batch", action="store_true",
                      help="read JSON lines {id, expected, spec, answer} from stdin. "
                           "Omit answer or use null for definition checks. Blank "
                           "lines and full-line # comments are ignored.")
    mode.add_argument("--compare", nargs=2, metavar=("LEFT", "RIGHT"),
                      help="compare two JSONL files on IDs scored in both. A valid "
                           "paired report exits 0. Invalid input or no overlap exits 2.")
    args = parser.parse_args(argv)

    if args.compare:
        if any(arg is not None for arg in (args.expected, args.spec, args.answer)):
            parser.error("--compare takes its expected values, rules and answers from the two files")
        try:
            _compare(*args.compare)
        except (OSError, ValueError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0

    if args.batch:
        counts = Counter()
        for line_number, item, status, detail in _batch_rows(sys.stdin):
            sid = item.get("id", "?") if item is not None else f"line {line_number}"
            print(f"{status}  {sid}: {detail}")
            counts[status] += 1
        passed = counts["PASS"]
        scored = passed + counts["FAIL"]
        definitions = counts["SPEC-OK"]
        errors = counts["ERROR"] + counts["BAD-SPEC"]
        print()
        if definitions or errors:
            print(f"Definition-only checks passed: {definitions}")
            print(f"Invalid records: {errors}")
        print(f"{passed}/{scored} passed" if scored else "No answers scored")
        if not (scored or definitions or errors):
            print("error: batch contains no records", file=sys.stderr)
            return 2
        if errors:
            return 2
        return 1 if passed < scored else 0

    if not (args.expected and args.spec):
        parser.print_help()
        return 2

    try:
        expected = _parse_number(args.expected, "--expected")
        spec = load_numeric_json(args.spec)
        validate_rule(expected, spec)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    # Spec-validation mode: no answer given, structure check only.
    if args.answer is None:
        print(f"SPEC-OK  type={spec['type']} (definition only, no answer)")
        return 0

    try:
        answer = _parse_number(args.answer, "--answer")
        result = check_one(expected, spec, answer)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    print(f"{'PASS' if result['pass'] else 'FAIL'}  {result['band']}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
