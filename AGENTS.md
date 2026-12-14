# Agent Instructions for `coach-core`

- **New-user onboarding:** When a user wants to set up their own training plan
  in this repository, follow the step-by-step interview protocol in
  [`docs/onboarding.md`](docs/onboarding.md) (one question at a time, validate
  with `coach doctor`, `coach state`, and `coach plan` before writing anything
  to intervals.icu).
- **Evidence base:** Ground coaching and policy recommendations in
  [`docs/training-science.md`](docs/training-science.md) and clearly label
  coaching conventions (Grade D) vs. peer-reviewed evidence (Grades A–C).
- **Privacy & safety:** Never commit `.env`, `policy/`, or `logs/`. Never add
  personal athlete names, IDs, or private race histories to tracked files.
- **Verification:** After editing `src/coach/`, run `pytest` and ensure all
  tests pass before finishing.
