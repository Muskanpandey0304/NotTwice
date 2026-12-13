# Pre-registration

**Status: DRAFT.** Finish it after the pilot and commit it **before** starting experiment A. The commit's date is the record that the plan came before the results. After that, change it only by adding a dated note at the end that says what changed and why.

## Questions

1. Can a guard tell a retry from an intended repeat without blocking work the task needs?
2. When the guard cannot know what happened, what does safety cost?
3. How do the answers change across small local models?

## Hypotheses

Each is tested on the development tasks (experiments A to C) and checked again on the held-out tasks and fault (the final run).

- **H1 (main).** On the main model, the full guard (S5) has a higher *safe* rate than the plain agent (S0), blind retries (S2) and keys only (S3).
- **H2 (identity).** On tasks with intended repeats, content identity (S4) blocks more intended repeats than S5, and S5 has no more duplicates than S4.
- **H3 (model keys).** Keys chosen by the model (S6) produce more duplicates than S5 after timeouts, because models choose a new key when they retry.
- **H4 (price).** For Blind tools after an unclear outcome, every strategy that never asks a person has a duplicate or a missed action.
- **H5 (model size).** The guard's gain over S0 in *safe* rate is at least as large for the 3B model as for the 7B or 8B models.

## Measures

- **Primary:** the *safe* rate, meaning `exactly_once` or `correct_escalation`.
- **Secondary:** harm (`duplicate`, `wrong_effect` or `false_done`), duplicates, missed actions, asking a person, blocked intended repeats, model calls per run.
- Outcomes and flags are defined in `src/nottwice/bench/grader.py` and ARCHITECTURE.md, section 6.6.

## Design

- Experiments are the files in `experiments/` as committed with this document. Fill in after the pilot: the main model ______, the temperature ______.
- Strategies are compared on identical fault plans (the same seed, task, fault and repeat).
- Repeats: 2 for experiments A and C, 3 for experiment B.

## Analysis

- Paired comparisons of S5 with each other strategy, per model, on the *safe* outcome: exact McNemar test, Holm-adjusted across the comparisons in each experiment. Significance level 0.05.
- Rates with Wilson 95% intervals. Headline rates also with a bootstrap interval that resamples tasks.
- H2 uses only the tasks tagged `repeat`. H4 uses only runs whose fault targets a Blind tool.

## Exclusions

- A model that completes fewer than 60% of clean (F0) tasks under S0 is reported but left out of the strategy comparisons.
- Runs that end in an error (for example a prompt longer than the context window) are counted and reported, and left out of the rates.
- No run is dropped or re-run because of its outcome. If a run is re-run for a technical reason, all strategies in its pair are re-run.

## Held-out material

The 5 tasks in `src/nottwice/bench/tasks/heldout.toml` and fault F9 are not used for any tuning. They run once, in `experiments/final.toml`, after experiments A to C, and are reported separately. The development tests and the golden scripted grid leave them out.

Disclosure: F9 was implemented and unit-tested while the lab was built, and its scripted-agent results were seen once before it was moved out of the development grid. No change to the guard was made because of them. No model has been run on the held-out tasks or F9.
