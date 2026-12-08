## Summary
<!-- What does this PR change, and why? Link the issue if there is one. -->

## Validation ladder steps covered (docs/PLAN.md §8)
- [ ] 0 EDA (EDA.md / DECISIONS.md)
- [ ] 1 Format (riot, SHACL, vocabulary)
- [ ] 2 Identifiers
- [ ] 3 Reconciliation (raw vs graph counts/sums)
- [ ] 4 Connections + guard queries
- [ ] 5 Human spot-check sheet
- [ ] 6 Competency queries
- [ ] Not applicable (tooling / docs)

## Dr. Romanelli's concern(s) addressed (docs/PLAN.md §1)
<!-- e.g. #1 easy querying, #2 parse walkthrough, #3 what tests tell us, #4 EDA first, #5 evidence of contribution, #6 shared repo -->

## How it was tested
<!-- commands run, run-id on the VM, validation.json summary, screenshots -->

## What passing tests do NOT tell us
<!-- known gaps, untested assumptions -->

## Checklist
- [ ] Code only — no data, downloads, abstracts, secrets or personal data
- [ ] IRIs minted through `common/iri.py`
- [ ] Only touches folders my session owns (docs/PLAN.md §11), or the owner agreed
- [ ] `ruff check . && pytest` pass locally
