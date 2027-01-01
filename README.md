# Governed metric request decisions — reproducibility artifact

Companion evidence for “Execute, Clarify, or Reject? An Empirical Study of LLM Decisions on Governed Metric Requests”.

Run from this directory with Python 3.10 or newer (standard library only):

    python -B reproduce.py

The verifier recomputes the 600-case synthetic manifest, reference-action results from 360 holdout and 720 main model-case records, governance strata, split and time sensitivity, exact two-sided nominal sign tests, candidate rule outcomes, normalized candidate fields, the historical 60-label audit tally, disagreement-only Direct error misses, dual-REJECT execution diagnostic, and all eight manuscript data tables. No network connection, model weights, API credentials or new inference are required.

The scored-record files are field projections of frozen evidence: B4 is Direct, B5 is candidate-assisted Review, B2 is the upstream interpreter. Original identifiers and hashes remain for provenance; descriptive paths distinguish main, holdout, and reference evidence. Other route outputs, operational manifests, reviewer notes and blind return keys are excluded. Minimal compatibility receipts provide projected-file hashes and reference counts used by the offline analysis. The summary and provenance reports retain their historical source digests; evidence/source-projection.json relates them to the projected inputs. These hashes identify historical sources, not files bundled in their entirety. Historical input names are descriptive aliases for the original digests; the private study preserves the original path mapping. Original prompts and deterministic benchmark schema/hash identifiers are retained verbatim where needed for evidence integrity. Historical references to MIA in the original prompts and hash-sensitive identifiers identify an earlier evaluation configuration outside the scope of this study. The present study evaluates Direct and Review decisions, with the upstream interpreter and the declared-rule diagnostic; no MIA validator implementation or results are included. The license is Apache-2.0.

## Scope

This package reproduces numerical analysis from frozen scored records, not new inference or complete raw-provider ledger replay. Model settings and source ledger digests are recorded in evidence/holdout-model-settings.json; raw provider ledgers, operational manifests, the inference runner, and the second rule implementation used for the original label cross-check are not included. The supplied reference-rule implementation is used for manifest and candidate-rule replay. Route-specific failure counts are restricted to the interpreter, Direct, and Review (B2, B4, and B5). Historical main-only audit labels are separate from holdout outcomes; two targeted correction rounds are prior audit summaries, not re-adjudicated. The 600 labels regenerated from supplied rules are not independent human labels. Review reference agreement is not candidate-conditioned correctness; no new human or AI semantic adjudication was performed. Normalized fields and declared-rule replay do not establish semantic fidelity. No query or numerical database result was evaluated.

## Time sensitivity and statistical interpretation

The broad exclusion removes 20 authority representatives per model using reference reasons (future or invalid time scope, incomplete time scope, missing snapshot point) or taxonomy families (future/reversed, missing start, missing snapshot point); 81 remain. Five future/reversed cases define the narrower exclusion. The exact two-sided binomial sign test uses discordant request-reference matches among available-candidate observations; its p-values are nominal because cases share worlds and templates.

## Files

- `evidence/`: frozen scored records, reference evidence, model configuration and historical audit summaries.
- `prompts/`: verbatim interpreter, Direct and Review prompts; original identifiers in their text are not renamed.
- `src/governed_metric_eval/`: synthetic benchmark and reference-rule replay, with only the authority-unit selection functions required by the study.
- `scripts/`: offline reanalysis and table generation.
- `reports/analysis/`: expected numerical results and provenance.
- `tables/`: eight generated manuscript tables.

Run `python -B scripts/generate_tables.py --check` to verify the rendered table sources independently.
