"""Bounded bidirectional research-report audit; additive and experimental.

Preregistered obligations -> report (coverage) and report -> source (consistency).
Numbers and source invariants are deterministic. Meaning, paraphrases, and
conclusion types require explicit reviewer annotations. No autonomous NLP.
Existing Validity Audit schemas and policy are not changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from validity_audit.evidence import (
    EvidenceDisciplineError,
    check_evidence_consistency,
    gate_claim_result,
)

# Take every digit-led token whole, then require it to be a number. Matching only
# well-formed numbers would silently skip the rest ("0.99." at a sentence end) or
# read a fragment of them (the 5 in "1e-5").
NUMERIC_TOKEN = re.compile(r"(?<![\w.])[-+]?\.?\d[\w.]*(?:(?<=[eE])[-+]\d+)?")
NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
# A negation up to two words before a label, within the same clause.
NEGATED = re.compile(
    r"\b(?:not|no|never|neither|nor|without|cannot|\w+n['\u2019]t)"
    r"(?:[^\w.;:!?]+\w+){0,2}[^\w.;:!?]*$",
    re.IGNORECASE,
)
KINDS = {"scalar", "vector", "power_table", "label", "semantic", "conclusion"}


class ReportAuditError(ValueError):
    """Invalid audit input, never a clean pass."""


class ReportDigestMismatch(ReportAuditError):
    """Source or report snapshot differs from declared digest."""


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ReportAuditError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def _json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)
    if not isinstance(data, dict):
        raise ReportAuditError(f"expected JSON object in {path}")
    return data


def _pointer(obj: Any, pointer: str) -> Any:
    if pointer == "":
        return obj
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ReportAuditError(f"invalid JSON pointer: {pointer!r}")
    current = obj
    for raw in pointer[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        try:
            if isinstance(current, list):
                if not key.isascii() or not key.isdigit() or (
                    len(key) > 1 and key[0] == "0"
                ):
                    raise KeyError(key)
                current = current[int(key)]
            elif isinstance(current, dict):
                current = current[key]
            else:
                raise KeyError(key)
        except (KeyError, IndexError) as exc:
            raise ReportAuditError(f"missing JSON pointer {pointer!r}") from exc
    return current


def _number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ReportAuditError(f"{label} must be a finite number")
    return float(value)


def _same(a: float, b: float, precision: int) -> bool:
    return abs(a - b) <= (0.5 + 1e-8) * 10 ** (-precision)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _invariant(item: dict[str, Any], source: dict[str, Any]) -> tuple[bool, str]:
    t = item["type"]
    if t == "shift_p":
        count = _number(_pointer(source, item["count"]), "shift count")
        denom = _number(_pointer(source, item["denominator"]), "denominator")
        actual = _number(_pointer(source, item["p"]), "p")
        ok = count.is_integer() and denom.is_integer() and denom > 1 and 0 <= count < denom
        ok = ok and math.isclose((1 + count) / denom, actual, abs_tol=1e-12)
        return ok, "p = (1 + extreme shifts) / (number of shifts + 1)"
    if t == "min_lag":
        vals = _pointer(source, item["correlations"])
        lags = _pointer(source, item["lags"])
        if (not isinstance(vals, list) or not vals or not isinstance(lags, list)
                or len(lags) != len(vals)):
            return False, "lags and correlations require equal nonzero lengths"
        nums = [_number(v, "correlation") for v in vals]
        ix = min(range(len(nums)), key=nums.__getitem__)
        T = _number(_pointer(source, item["statistic"]), "T")
        ok = math.isclose(min(nums), T, abs_tol=1e-12)
        ok = ok and lags[ix] == _pointer(source, item["selected_lag"])
        return ok, "T and chosen lag must equal minimum correlation"
    if t == "threshold_label":
        p = _number(_pointer(source, item["p"]), "p")
        alpha = _number(_pointer(source, item["alpha"]), "alpha")
        expected = "SUPPORTED" if p < alpha else "NOT DETECTED"
        ok = 0 < alpha < 1 and 0 <= p <= 1
        return ok and _pointer(source, item["label"]) == expected, "label must match p < alpha"
    if t == "mde_grid":
        grid = _pointer(source, item["grid"])
        powers = _pointer(source, item["power"])
        mdes = _pointer(source, item["mde"])
        if (not isinstance(grid, list) or not grid or not isinstance(powers, dict)
                or not powers or not isinstance(mdes, dict)):
            return False, "power grid and MDE mapping are required"
        g = [_number(x, "grid") for x in grid]
        threshold = _number(item.get("threshold", 0.8), "threshold")
        if not 0 < threshold <= 1 or g != sorted(set(g)) or set(powers) != set(mdes):
            return False, "power keys, sorted grid and threshold must agree"
        for k, curve in powers.items():
            if not isinstance(curve, list) or len(curve) != len(grid):
                return False, f"{k} missing grid entries"
            values = [_number(x, "power") for x in curve]
            if any(not 0 <= v <= 1 for v in values):
                return False, f"{k} invalid power"
            expected = next((x for x, v in zip(g, values) if v >= threshold), None)
            given = mdes[k]
            if expected is None:
                if given is not None:
                    return False, f"{k} MDE must be null"
            elif not math.isclose(expected, _number(given, "MDE"), abs_tol=1e-12):
                return False, f"{k} MDE differs from first crossing"
        return True, "all MDEs derived from power curves"
    if t == "vector_length":
        values = _pointer(source, item["values"])
        ok = isinstance(values, list) and len(values) == item["length"]
        return ok, "preregistered vector length"
    raise ReportAuditError(f"unknown invariant type {t!r}")


def _numbers(binding: dict[str, Any], quote: str) -> list[float]:
    excerpt = binding.get("values_quote", quote)
    if not isinstance(excerpt, str) or not excerpt.strip() or excerpt not in quote:
        raise ReportAuditError("values_quote must be a nonempty exact part of report quote")
    numbers = []
    for raw in NUMERIC_TOKEN.findall(excerpt.replace("\u2212", "-")):
        token = raw.rstrip(".")
        if not NUMBER.fullmatch(token):
            raise ReportAuditError(
                f"cannot read {raw!r} as a number; narrow values_quote to exclude it"
            )
        numbers.append(float(token))
    return numbers


def _check_label(label: str, actual: str, quote: str) -> tuple[str, str]:
    if not label.strip():
        raise ReportAuditError("observed_label must not be blank")
    found = list(re.finditer(rf"(?<!\w){re.escape(label)}(?!\w)", quote, re.IGNORECASE))
    if not found or label.casefold() != actual.casefold():
        return "fail", f"report label {label!r} differs from {actual!r}"
    if any(NEGATED.search(quote[:match.start()]) for match in found):
        return "needs_review", f"report label {label!r} may be negated in the quote"
    return "pass", "exact report quote and bound evidence present"


def audit_report(
    contract: dict[str, Any], source: dict[str, Any], report_bytes: bytes,
    trace: dict[str, Any], *, source_bytes: bytes | None = None,
    prereg_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Apply bounded checks; reviewer classification is not independently verified."""
    if contract.get("schema_version") != "1.0" or trace.get("schema_version") != "1.0":
        raise ReportAuditError("contract and trace schema_version must be 1.0")
    report = report_bytes.decode("utf-8")
    report_sha = _digest(report_bytes)
    if "report_sha256" in trace and trace["report_sha256"] != report_sha:
        raise ReportDigestMismatch("report SHA-256 differs from trace")
    if "source_sha256" in contract:
        if source_bytes is None or contract["source_sha256"] != _digest(source_bytes):
            raise ReportDigestMismatch("source SHA-256 differs from contract")
    if "prereg_sha256" in contract:
        if prereg_bytes is None or contract["prereg_sha256"] != _digest(prereg_bytes):
            raise ReportDigestMismatch("preregistration SHA-256 differs from contract")

    requirements = contract.get("requirements")
    bindings = trace.get("bindings")
    if not isinstance(requirements, list) or not requirements or not isinstance(bindings, list):
        raise ReportAuditError("nonempty requirements and a bindings list are required")
    reqs: dict[str, dict[str, Any]] = {}
    for r in requirements:
        if not isinstance(r, dict) or not isinstance(r.get("claim_id"), str) or not r["claim_id"]:
            raise ReportAuditError("requirement must have a claim_id")
        cid = r["claim_id"]
        if cid in reqs or r.get("kind") not in KINDS:
            raise ReportAuditError(f"duplicate claim or unknown kind: {cid}")
        if not isinstance(r.get("source_pointer"), str):
            raise ReportAuditError("every requirement needs source_pointer")
        _pointer(source, r["source_pointer"])
        if "prereg_quote" in r:
            if (prereg_bytes is None or not isinstance(r["prereg_quote"], str)
                    or not r["prereg_quote"].strip()):
                raise ReportAuditError(f"preregistration quote unavailable for {cid}")
            if r["prereg_quote"] not in prereg_bytes.decode("utf-8"):
                raise ReportAuditError(f"preregistration quote not found for {cid}")
        reqs[cid] = r

    bound: dict[str, dict[str, Any]] = {}
    pseudo_review: dict[str, Any] = {"claim_results": [], "findings": []}
    for b in bindings:
        if not isinstance(b, dict) or b.get("claim_id") not in reqs:
            raise ReportAuditError("unknown or malformed binding claim_id")
        cid = b["claim_id"]
        if cid in bound:
            raise ReportAuditError(f"duplicate binding for {cid}")
        bound[cid] = b
        quote = b.get("quote")
        if not isinstance(quote, str) or not quote.strip() or quote not in report:
            raise ReportAuditError(f"report quote is not present for {cid}")
        items = b.get("evidence", [])
        if not isinstance(items, list):
            raise ReportAuditError("evidence must be a list")
        for item in items:
            if (not isinstance(item, dict)
                    or item.get("source_pointer") != reqs[cid]["source_pointer"]):
                raise ReportAuditError(f"evidence source_pointer mismatch for {cid}")
            if not isinstance(item.get("covers_claim_ids"), list):
                raise ReportAuditError("every evidence item needs covers_claim_ids")
        pseudo_review["claim_results"].append({"claim_id": cid, "evidence": items})
    try:
        check_evidence_consistency(
            {"claims": [{"claim_id": cid} for cid in reqs]}, pseudo_review
        )
    except (EvidenceDisciplineError, KeyError, TypeError) as exc:
        raise ReportAuditError(f"evidence binding invalid: {exc}") from exc

    checks: list[dict[str, Any]] = []
    for inv in contract.get("invariants", []):
        if not isinstance(inv, dict) or "type" not in inv:
            raise ReportAuditError("malformed source invariant")
        ok, detail = _invariant(inv, source)
        checks.append({"claim_id": f"source:{inv['type']}", "direction": "source_integrity",
                       "status": "pass" if ok else "fail", "detail": detail})

    for cid, r in reqs.items():
        b = bound.get(cid)
        if b is None:
            checks.append({"claim_id": cid, "direction": "evidence_to_report",
                           "status": "needs_review", "detail": "unbound; presence not established"})
            continue
        quote = b["quote"]
        gated = gate_claim_result(
            {"claim_id": cid,
             "required_evidence_kind": r.get("required_evidence_kind", "file_line"),
             **({"assertion": r["assertion"]} if "assertion" in r else {})},
            {"claim_id": cid, "outcome": "supported", "evidence": b.get("evidence", [])},
            enforce_binding=True,
        )
        if gated["outcome"] == "inconclusive":
            checks.append({
                "claim_id": cid, "direction": "report_to_evidence", "status": "needs_review",
                "detail": "claim-bound evidence insufficient: " + ", ".join(
                    x["code"] for x in gated["evidence_gate"]["reasons"]
                ),
            })
            continue

        kind = r["kind"]
        actual = _pointer(source, r["source_pointer"])
        status, detail = "pass", "exact report quote and bound evidence present"
        if kind in {"scalar", "vector"}:
            digits = r.get("precision")
            if type(digits) is not int or not 0 <= digits <= 9:
                raise ReportAuditError(f"invalid decimal precision for {cid}")
            nums = _numbers(b, quote)
            expected = actual if kind == "vector" else [actual]
            if not isinstance(expected, list) or not expected:
                raise ReportAuditError(f"{cid} expected a nonempty JSON list")
            values = [_number(v, cid) for v in expected]
            ok = len(nums) == len(values) and all(
                _same(n, v, digits) for n, v in zip(nums, values)
            )
            status = "pass" if ok else "fail"
            detail = f"reported {nums!r}; expected {len(values)} at {digits} decimals"
        elif kind == "power_table":
            digits = r.get("precision")
            grid = _pointer(source, r.get("grid_pointer", "/grid"))
            columns = r.get("columns")
            if (type(digits) is not int or not 0 <= digits <= 9
                    or not isinstance(grid, list) or not grid
                    or not isinstance(columns, list) or not columns
                    or len(columns) != len(set(columns))
                    or not isinstance(actual, dict)
                    or any(not isinstance(actual.get(key), list)
                           or len(actual[key]) != len(grid) for key in columns)):
                raise ReportAuditError(f"invalid power table contract for {cid}")
            header = r.get("header")
            if not isinstance(header, str) or header not in quote:
                status, detail = "fail", "power table header absent or changed"
            else:
                rows = []
                for line in quote.splitlines():
                    stripped = line.strip()
                    if not (stripped.startswith("|") and stripped.endswith("|")):
                        continue
                    cells = [cell.strip() for cell in stripped.strip("|").split("|")]
                    if cells[0].lower().startswith("planted correlation"):
                        continue
                    if all(set(cell) <= {"-", ":", " "} for cell in cells):
                        continue
                    try:
                        rows.append([float(cell) for cell in cells])
                    except ValueError as exc:
                        raise ReportAuditError(f"non-numeric power table row in {cid}") from exc
                ok = len(rows) == len(grid)
                for i, g in enumerate(grid):
                    if i >= len(rows):
                        break
                    expected = [_number(g, "grid")] + [
                        _number(actual[key][i], key) for key in columns
                    ]
                    if len(rows[i]) != len(expected):
                        ok = False
                        break
                    ok = ok and all(
                        _same(observed, want, digits)
                        for observed, want in zip(rows[i], expected)
                    )
                status = "pass" if ok else "fail"
                detail = f"checked {len(rows)} of {len(grid)} grid rows with {len(columns)} curves"
        elif kind == "label":
            label = b.get("observed_label")
            if not isinstance(actual, str) or not isinstance(label, str):
                raise ReportAuditError("label source and observed_label must be strings")
            status, detail = _check_label(label, actual, quote)
        elif kind == "semantic":
            verdict = b.get("verdict", "inconclusive")
            if verdict not in {"supported", "refuted", "inconclusive"}:
                raise ReportAuditError("unknown semantic verdict")
            if verdict == "refuted":
                status, detail = "fail", "reviewer-declared semantic contradiction"
            elif verdict == "supported":
                status, detail = "reviewed", "reviewer-declared support, not machine proof"
            else:
                status, detail = "needs_review", "semantic question not adjudicated"
        elif kind == "conclusion":
            interpretation = b.get("interpretation", "undetermined")
            if interpretation not in {"non_detection", "absence", "bound_from_power",
                                      "supported", "undetermined"}:
                raise ReportAuditError("unknown typed interpretation")
            label = actual.get("label") if isinstance(actual, dict) else None
            if label not in {"NOT DETECTED", "SUPPORTED"}:
                raise ReportAuditError("conclusion source must contain test label")
            if interpretation in {"absence", "bound_from_power"}:
                status, detail = "fail", "typed inference not licensed by detection/power alone"
            elif interpretation == "non_detection" and label == "NOT DETECTED":
                status, detail = "reviewed", "non-detection type agrees; reviewer-supplied"
            elif interpretation == "supported" and label == "SUPPORTED":
                status, detail = (
                    "reviewed",
                    "support label agrees; broader claim still needs review",
                )
            elif interpretation == "undetermined":
                status, detail = "needs_review", "conclusion has not been semantically classified"
            else:
                status, detail = "fail", f"typed interpretation contradicts {label}"
        checks.append({"claim_id": cid, "direction": "report_to_evidence",
                       "status": status, "detail": detail})

    statuses = [c["status"] for c in checks]
    overall = ("fail" if "fail" in statuses else
               "needs_review" if "needs_review" in statuses else "pass_bounded")
    return {
        "status": overall, "report_sha256": report_sha,
        "source_sha256": _digest(source_bytes) if source_bytes is not None else None,
        "prereg_sha256": _digest(prereg_bytes) if prereg_bytes is not None else None,
        "checked": len(checks), "checks": checks,
        "limitations": [
            "Report excerpts and semantic types are supplied, not extracted independently.",
            "A reviewed verdict is a declaration, not proof of reviewer independence.",
            "Passing bounded checks does not validate the scientific conclusion.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--prereg", type=Path)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--json-output", type=Path)
    args = parser.parse_args(argv)
    try:
        source_bytes = args.source.read_bytes()
        output = audit_report(
            _json(args.contract), _json(args.source), args.report.read_bytes(),
            _json(args.trace), source_bytes=source_bytes,
            prereg_bytes=args.prereg.read_bytes() if args.prereg else None,
        )
    except ReportDigestMismatch as exc:
        print(f"PROVENANCE MISMATCH: {exc}", file=sys.stderr)
        return 4
    except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
        print(f"AUDIT INPUT ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if args.json_output is not None:
        args.json_output.write_text(
            json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return {"pass_bounded": 0, "fail": 2, "needs_review": 3}[output["status"]]


if __name__ == "__main__":
    sys.exit(main())
