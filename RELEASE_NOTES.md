# Validity Audit v0.7.0

Validity Audit v0.7.0 asks a stricter question about the reviewer's evidence:

> Does this evidence name the claim it supports, and is it strong enough for that claim?

Before this release a short reviewer note could mark any claim `supported`, one "the whole suite is green" item could be pasted under every claim, and "nothing like X exists" needed no proof that the search was complete.

The assurance model is unchanged: one task run, one contract, one digest-bound artifact set, and one unsigned validity attestation.

## What changed

### 1. Evidence discipline (schema 0.7.0)

- **Claim binding:** evidence counts toward a claim only when it names that claim.
- **Required evidence kind:** a contract claim may demand `command`, `file_line` or `digest` evidence.
- **Absence coverage:** a conclusion that something does not exist needs proof that the search was complete.

An unmet requirement moves the result toward review, never toward `pass`. The attestation keeps the reviewer's original outcome and records why it was downgraded.

### 2. New policy identifier

These checks can change verdicts, so new attestations carry `validity-audit-default-v0.7.0`. Attestations already issued keep their original identifiers and meaning.

### 3. Research-report audit (experimental)

`python -m validity_audit.research_report` compares a report with its preregistration and results file in both directions. It does not change existing schemas, policy or attestations.

Writing its positive, negative and fault controls exposed fail-open paths in our own first draft. A report saying "NOT SUPPORTED" matched the label `SUPPORTED`, and a contradicting number at the end of a sentence was skipped. These were fixed before release, and the controls now run in CI.

### 4. FBPA timeout classification

A memory-limiter kill is no longer reported as a timeout when scope teardown is slow.

## What this does not prove

Evidence `kind` and `coverage` are the reviewer's declarations. The policy checks that they are present and consistent; it does not prove that a command was run or a search was performed. The research-report audit checks only the passages its trace points at, and semantic judgments remain the reviewer's.

## Migrating

**To use the evidence discipline:** declare `schema_version: "0.7.0"` in the contract and return a `0.7.0` reviewer output. A `0.7.0` contract rejects an older reviewer output.

**Everyone else:** `0.3.0` and `0.6.0` contracts reviewed by `0.3.0` reviewer outputs reach the same verdicts as before. The policy identifier on new attestations changes regardless.

## Compatibility and boundaries

The attestation schema version stays `0.3.0`, with new optional fields. Historical entry points remain present.

Still out of scope:

- mutation testing;
- cryptographic signing and issuer authentication;
- hosted provider adapters or API-key installation;
- certification of an agent, model, organization, or workflow.

## Reproduce it

```console
python -m pip install -e .
python golden_cases/self_contained/doc-bundle-01/run_case.py
```
