# Onboarding Guide

Welcome to `coach-core`! You can set up your personal training policy in two
ways: via the **interactive CLI wizard** (`coach init`) or via a **guided
AI-agent interview** (if you open this repo in an AI coding assistant).

---

## Option A: Interactive CLI Setup (2 minutes)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
coach init
```

`coach init` asks a short sequence of questions about your primary sport,
equipment (including whether your indoor trainer is ERG-only), goal race,
weekly hour cap, guardrails, daily availability, and optional `intervals.icu`
credentials. It writes `policy/{athlete,goals,availability,principles}.yaml`,
validates them immediately, and tells you the exact verification commands:

```bash
coach doctor   # verify intervals.icu connection, zones & visible activities
coach state    # inspect CTL/ATL/form, 28d volume & 7-day wellness trends
coach plan     # dry-run your first week without writing to your calendar
```

---

## Option B: Guided AI-Agent Onboarding

If you use an AI agent (Antigravity, Claude Code, Cursor, Codex, etc.), open
this repository and tell it:

> *"Walk me through onboarding for coach-core using `docs/onboarding.md`."*

### Instructions for the Agent

Interview the athlete **one question at a time**, resolving dependencies in
order, and explain the evidence-backed default from
[`docs/training-science.md`](training-science.md) briefly for each choice:

1. **Sports & Equipment:** Primary and secondary sport (`BIKE` / `RUN`),
   indoor cycling allowed, power meter available, indoor trainer ERG-only
   (no shifting → enables `trainer_erg_only: true` and 30/15 VO2max preference),
   run target preference (`hr` vs `pace` — note pace requires a run threshold
   pace configured in intervals.icu).
2. **Goal Event & Timeline:** Race name, date (`YYYY-MM-DD`), distance/elevation,
   and whether the athlete wants to race hard or finish comfortably.
3. **Weekly Budget & Strength:** Realistic weekly hours for bike + run
   (`max_weekly_hours`), whether they want 1–2×/week heavy strength training
   (`STRENGTH`), and whether strength counts inside or in addition to the
   weekly hour cap (`count_strength_in_weekly_cap`).
4. **Guardrails (`policy/principles.yaml`):**
   - `max_consecutive_hard_days`: recommend `1` (≥48 h recovery between key
     sessions) unless tight schedules require `2`.
   - `min_rest_days_per_week`: recommend `1`.
   - `long_run.max_duration_min` and `long_run.max_single_jump_pct`: recommend
     `15`% cap above the 28-day longest run to prevent single-run injury spikes.
   - `max_weekly_ramp_pct`: `null` (when using `max_weekly_hours`) or `10`.
5. **Daily Availability (`policy/availability.yaml`):** Timezone, available
   days, weekday vs. weekend minute budgets (raise weekday budgets to ~135 min
   on days that pair a morning ride with an evening strength session), and
   morning/evening windows.
6. **Credentials & Live Verification:**
   - Have the athlete create `.env` from `.env.example` (never echo API keys
     back into chat or commit `.env`).
   - Run `coach doctor` to confirm activities are visible (not Strava-hidden)
     and zones (FTP / LTHR / threshold pace) are set.
   - Run `coach state` to verify fitness and 7-day wellness trends.
   - Run `coach plan` (dry-run) and review the proposed week together before
     running `coach run`.

---

## Keeping Your Personal Data Private

`policy/`, `.env`, and `logs/` are gitignored in `coach-core` on purpose. If
you want to version-control your personal policy and weekly audit logs, create
a separate **private** repository with `coach-core` installed as a dependency
(`pip install ../coach-core`), keeping engine updates and personal config
cleanly separated.
