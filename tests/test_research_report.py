"""Standing controls for the research-report audit.

Positive: a faithful report passes. Negative: a planted defect fails (or is routed
to review). Fault: missing, malformed or empty input never becomes a clean pass.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from validity_audit.research_report import (
    ReportAuditError,
    ReportDigestMismatch,
    audit_report,
    main,
)

PREREG = "We report T, the lag curve, the power table, the label and the conclusion.\n"
HEADER = "| Planted correlation | A | B |"
TABLE = f"{HEADER}\n|---|---|---|\n| 0.10 | 0.30 | 0.20 |\n| 0.20 | 0.85 | 0.60 |"
REPORT = f"""The statistic was T = -0.41 at the chosen lag.
The lag curve was -0.10, -0.41, 0.05 in order.

{TABLE}

The preregistered label is NOT DETECTED.
Nothing here shows the effect is absent.
The power analysis used planted effects.
"""
SOURCE: dict[str, Any] = {
    "T": -0.41, "lag": 1, "lags": [0, 1, 2], "curve": [-0.10, -0.41, 0.05],
    "extreme": 4, "shifts": 100, "p": 0.05, "alpha": 0.01, "label": "NOT DETECTED",
    "result": {"label": "NOT DETECTED"},
    "grid": [0.10, 0.20], "power": {"A": [0.30, 0.85], "B": [0.20, 0.60]},
    "mde": {"A": 0.20, "B": None},
}
INVARIANTS: list[dict[str, Any]] = [
    {"type": "shift_p", "count": "/extreme", "denominator": "/shifts", "p": "/p"},
    {"type": "min_lag", "correlations": "/curve", "lags": "/lags", "statistic": "/T",
     "selected_lag": "/lag"},
    {"type": "threshold_label", "p": "/p", "alpha": "/alpha", "label": "/label"},
    {"type": "mde_grid", "grid": "/grid", "power": "/power", "mde": "/mde"},
    {"type": "vector_length", "values": "/curve", "length": 3},
]
REQUIREMENTS: list[dict[str, Any]] = [
    {"claim_id": "t", "kind": "scalar", "source_pointer": "/T", "precision": 2,
     "prereg_quote": "We report T"},
    {"claim_id": "curve", "kind": "vector", "source_pointer": "/curve", "precision": 2},
    {"claim_id": "table", "kind": "power_table", "source_pointer": "/power", "precision": 2,
     "columns": ["A", "B"], "header": HEADER},
    {"claim_id": "label", "kind": "label", "source_pointer": "/label"},
    {"claim_id": "conclusion", "kind": "conclusion", "source_pointer": "/result"},
    {"claim_id": "method", "kind": "semantic", "source_pointer": "/power"},
]
QUOTES: dict[str, dict[str, Any]] = {
    "t": {"quote": "T = -0.41"},
    "curve": {"quote": "-0.10, -0.41, 0.05"},
    "table": {"quote": TABLE},
    "label": {"quote": "label is NOT DETECTED", "observed_label": "NOT DETECTED"},
    "conclusion": {"quote": "Nothing here shows the effect is absent",
                   "interpretation": "non_detection"},
    "method": {"quote": "The power analysis used planted effects", "verdict": "supported"},
}


def evidence(claim_id: str, pointer: str, **extra: Any) -> dict[str, Any]:
    return {"evidence_id": f"e-{claim_id}", "kind": "file_line", "description": "results.json",
            "source_pointer": pointer, "covers_claim_ids": [claim_id], **extra}


class Case:
    """One mutable, initially faithful audit input."""

    def __init__(self) -> None:
        self.source = copy.deepcopy(SOURCE)
        self.report = REPORT
        self.contract: dict[str, Any] = {
            "schema_version": "1.0", "requirements": copy.deepcopy(REQUIREMENTS),
            "invariants": copy.deepcopy(INVARIANTS),
        }
        self.trace: dict[str, Any] = {"schema_version": "1.0", "bindings": [
            {"claim_id": r["claim_id"], **copy.deepcopy(QUOTES[r["claim_id"]]),
             "evidence": [evidence(r["claim_id"], r["source_pointer"])]}
            for r in REQUIREMENTS
        ]}

    def req(self, claim_id: str) -> dict[str, Any]:
        return next(r for r in self.contract["requirements"] if r["claim_id"] == claim_id)

    def bind(self, claim_id: str) -> dict[str, Any]:
        return next(b for b in self.trace["bindings"] if b["claim_id"] == claim_id)

    def requote(self, claim_id: str, old: str, new: str) -> None:
        """Change the report text and the quote that points at it together."""
        assert old in self.bind(claim_id)["quote"]
        self.report = self.report.replace(old, new)
        for binding in self.trace["bindings"]:
            binding["quote"] = binding["quote"].replace(old, new)

    def run(self) -> dict[str, Any]:
        source_bytes = json.dumps(self.source).encode()
        return audit_report(self.contract, self.source, self.report.encode(), self.trace,
                            source_bytes=source_bytes, prereg_bytes=PREREG.encode())

    def status(self, claim_id: str) -> str:
        return next(c["status"] for c in self.run()["checks"] if c["claim_id"] == claim_id)


@pytest.fixture
def case() -> Case:
    return Case()


# Positive controls


def test_faithful_report_passes(case: Case) -> None:
    result = case.run()
    assert result["status"] == "pass_bounded"
    assert {c["claim_id"]: c["status"] for c in result["checks"]} == {
        "source:shift_p": "pass", "source:min_lag": "pass", "source:threshold_label": "pass",
        "source:mde_grid": "pass", "source:vector_length": "pass",
        "t": "pass", "curve": "pass", "table": "pass", "label": "pass",
        "conclusion": "reviewed", "method": "reviewed",
    }


@pytest.mark.parametrize("text", ["T = -0.41.", "T = -0.41, as planned", "T = \u22120.41",
                                  "T = -4.1e-1", "T = -0.414"])
def test_equivalent_spellings_of_the_right_number_pass(case: Case, text: str) -> None:
    case.requote("t", "T = -0.41", text)
    assert case.status("t") == "pass"


# Negative controls


@pytest.mark.parametrize(("claim_id", "old", "new"), [
    ("t", "T = -0.41", "T = 0.41"),
    ("t", "T = -0.41", "T = -0.42"),
    ("curve", "-0.10, -0.41, 0.05", "-0.41, -0.10, 0.05"),
    ("curve", "-0.10, -0.41, 0.05", "-0.10, -0.41"),
    ("table", "| 0.20 | 0.85 | 0.60 |", "| 0.20 | 0.60 | 0.85 |"),
    ("table", "\n| 0.20 | 0.85 | 0.60 |", ""),
    ("table", "| 0.20 | 0.85 | 0.60 |", "| 0.20 | 0.85 | 0.60 |\n| 0.30 | 0.99 | 0.99 |"),
    ("table", HEADER, "| Planted correlation | B | A |"),
])
def test_wrong_numbers_fail(case: Case, claim_id: str, old: str, new: str) -> None:
    case.requote(claim_id, old, new)
    assert case.status(claim_id) == "fail"


def test_sign_flip_with_unicode_minus_fails(case: Case) -> None:
    case.source["T"] = 0.41
    case.contract["invariants"] = []
    case.requote("t", "T = -0.41", "T = \u22120.41")
    assert case.status("t") == "fail"


def test_contradicting_number_at_sentence_end_fails(case: Case) -> None:
    case.requote("t", "T = -0.41", "T = -0.41, later given as -0.99.")
    assert case.status("t") == "fail"


def test_exponent_is_not_read_as_its_last_digits(case: Case) -> None:
    case.source["T"] = 5
    case.contract["invariants"] = []
    case.requote("t", "T = -0.41", "T = 1e-5")
    assert case.status("t") == "fail"


@pytest.mark.parametrize("text", ["label is NOT SUPPORTED", "label is UNSUPPORTED",
                                  "label is not yet SUPPORTED"])
def test_negated_label_never_passes(case: Case, text: str) -> None:
    case.source["label"] = "SUPPORTED"
    case.contract["invariants"] = []
    case.requote("label", "label is NOT DETECTED", text)
    case.bind("label")["observed_label"] = "SUPPORTED"
    assert case.status("label") != "pass"


def test_wrong_label_fails(case: Case) -> None:
    case.requote("label", "label is NOT DETECTED", "label is SUPPORTED")
    case.bind("label")["observed_label"] = "SUPPORTED"
    assert case.status("label") == "fail"


@pytest.mark.parametrize(("interpretation", "expected"), [
    ("absence", "fail"), ("bound_from_power", "fail"), ("supported", "fail"),
    ("undetermined", "needs_review"),
])
def test_unlicensed_conclusions_do_not_pass(
    case: Case, interpretation: str, expected: str
) -> None:
    case.bind("conclusion")["interpretation"] = interpretation
    assert case.status("conclusion") == expected
    assert case.run()["status"] == expected


@pytest.mark.parametrize(("verdict", "expected"),
                         [("refuted", "fail"), ("inconclusive", "needs_review")])
def test_semantic_verdicts_map_to_status(case: Case, verdict: str, expected: str) -> None:
    case.bind("method")["verdict"] = verdict
    assert case.run()["status"] == expected


@pytest.mark.parametrize(("invariant", "key", "value"), [
    ("shift_p", "p", 0.04),
    ("min_lag", "lag", 2),
    ("min_lag", "T", -0.40),
    ("threshold_label", "label", "SUPPORTED"),
    ("mde_grid", "mde", {"A": 0.10, "B": None}),
    ("mde_grid", "mde", {"A": 0.20, "B": 0.20}),
    ("vector_length", "curve", [-0.10, -0.41]),
])
def test_broken_source_invariants_fail(case: Case, invariant: str, key: str, value: Any) -> None:
    case.source[key] = value
    assert case.status(f"source:{invariant}") == "fail"


def test_unreported_requirement_needs_review(case: Case) -> None:
    case.trace["bindings"] = [b for b in case.trace["bindings"] if b["claim_id"] != "curve"]
    assert case.status("curve") == "needs_review"
    assert case.run()["status"] == "needs_review"


@pytest.mark.parametrize("change", [{"kind": "note"}, {"covers_claim_ids": []}])
def test_insufficient_evidence_needs_review(case: Case, change: dict[str, Any]) -> None:
    case.bind("t")["evidence"][0].update(change)
    assert case.status("t") == "needs_review"


def test_absence_claim_needs_complete_coverage(case: Case) -> None:
    case.req("method")["assertion"] = "absence"
    assert case.status("method") == "needs_review"
    case.bind("method")["evidence"][0]["coverage"] = {
        "scope": "all planted effects", "status": "complete", "truncated": False,
        "omitted_count": 0,
    }
    assert case.status("method") == "reviewed"


# Fault controls


def test_vacuous_inputs_are_not_a_pass(case: Case) -> None:
    case.source.update(power={}, mde={})
    case.contract["requirements"] = [case.req("t")]
    case.trace["bindings"] = [case.bind("t")]
    assert case.status("source:mde_grid") == "fail"


def test_empty_vector_is_an_error(case: Case) -> None:
    case.source["curve"] = []
    case.contract["invariants"] = []
    case.requote("curve", "-0.10, -0.41, 0.05", "not reported")
    with pytest.raises(ReportAuditError):
        case.run()


@pytest.mark.parametrize("text", ["T = -0.41 (2.5x)", "T = -0.41 in v1.2.3 or 1.2.3"])
def test_unreadable_number_is_an_error_not_skipped(case: Case, text: str) -> None:
    case.requote("t", "T = -0.41", text)
    with pytest.raises(ReportAuditError):
        case.run()


def test_power_curve_shorter_than_grid_is_an_error(case: Case) -> None:
    case.source["power"]["B"] = [0.20]
    with pytest.raises(ReportAuditError):
        case.run()


def _drop_pointer(c: Case) -> None:
    del c.source["T"]


def _nan(c: Case) -> None:
    c.source["T"] = float("nan")


def _no_requirements(c: Case) -> None:
    c.contract["requirements"] = []


def _duplicate_requirement(c: Case) -> None:
    c.contract["requirements"].append(c.req("t"))


def _duplicate_binding(c: Case) -> None:
    c.trace["bindings"].append(c.bind("t"))


def _unknown_claim(c: Case) -> None:
    c.bind("t")["claim_id"] = "nope"


def _quote_not_in_report(c: Case) -> None:
    c.bind("t")["quote"] = "T = -0.41 exactly"


def _values_quote_outside_quote(c: Case) -> None:
    c.bind("t")["values_quote"] = "-0.10"


def _wrong_evidence_pointer(c: Case) -> None:
    c.bind("t")["evidence"][0]["source_pointer"] = "/p"


def _prereg_quote_missing(c: Case) -> None:
    c.req("t")["prereg_quote"] = "We never said this"


def _unknown_invariant(c: Case) -> None:
    c.contract["invariants"] = [{"type": "looks_fine"}]


def _wrong_version(c: Case) -> None:
    c.trace["schema_version"] = "2.0"


def _no_precision(c: Case) -> None:
    del c.req("t")["precision"]


@pytest.mark.parametrize("break_it", [
    _drop_pointer, _nan, _no_requirements, _duplicate_requirement, _duplicate_binding,
    _unknown_claim, _quote_not_in_report, _values_quote_outside_quote, _wrong_evidence_pointer,
    _prereg_quote_missing, _unknown_invariant, _wrong_version, _no_precision,
])
def test_malformed_input_is_an_error(case: Case, break_it: Any) -> None:
    break_it(case)
    with pytest.raises(ReportAuditError):
        case.run()


@pytest.mark.parametrize(("where", "key"), [
    ("trace", "report_sha256"), ("contract", "source_sha256"), ("contract", "prereg_sha256"),
])
def test_digest_mismatch_is_refused(case: Case, where: str, key: str) -> None:
    getattr(case, where)[key] = "0" * 64
    with pytest.raises(ReportDigestMismatch):
        case.run()


# Command line: the exit code is what automation sees


def _cli(case: Case, tmp_path: Path) -> int:
    files = {
        "contract": json.dumps(case.contract), "source": json.dumps(case.source),
        "report": case.report, "trace": json.dumps(case.trace), "prereg": PREREG,
    }
    argv: list[str] = []
    for name, text in files.items():
        (tmp_path / name).write_bytes(text.encode())
        argv += [f"--{name}", str(tmp_path / name)]
    return main(argv)


def test_cli_exit_codes(case: Case, tmp_path: Path) -> None:
    case.trace["report_sha256"] = hashlib.sha256(case.report.encode()).hexdigest()
    assert _cli(case, tmp_path) == 0
    case.trace["report_sha256"] = "0" * 64
    assert _cli(case, tmp_path) == 4
    del case.trace["report_sha256"]
    case.bind("method")["verdict"] = "inconclusive"
    assert _cli(case, tmp_path) == 3
    case.bind("method")["verdict"] = "refuted"
    assert _cli(case, tmp_path) == 2
    case.source["power"]["B"] = [0.20]
    assert _cli(case, tmp_path) == 1


def test_cli_rejects_duplicate_json_keys(case: Case, tmp_path: Path) -> None:
    assert _cli(case, tmp_path) == 0
    (tmp_path / "source").write_text('{"T": 1, "T": -0.41}', encoding="utf-8")
    argv = [a for n in ("contract", "source", "report", "trace", "prereg")
            for a in (f"--{n}", str(tmp_path / n))]
    assert main(argv) == 1
