# Unattended Cloud Scheduling (GitHub Actions + Gemini API)

Running `coach run` on a laptop scheduler (`launchd` / `cron`) fails whenever
the machine is closed, asleep, or offline at Sunday 18:00. Running it in
**GitHub Actions** with the built-in **Gemini API provider** (`COACH_LLM=gemini`)
keeps your weekly planning running automatically even when your laptop is off.

---

## 1. Repository Layout

Keep your personal `policy/` and `logs/` in a **private** GitHub repository
(separate from `coach-core`). Do **not** commit `.env` — credentials live in
GitHub Actions Secrets.

---

## 2. Add GitHub Actions Secrets

In your private repository go to **Settings → Secrets and variables → Actions →
New repository secret** and add:

| Secret | Where to get it |
|---|---|
| `ICU_ATHLETE_ID` | intervals.icu → Settings → Developer Settings (e.g. `i123456`) |
| `ICU_API_KEY` | intervals.icu → Settings → Developer Settings |
| `GEMINI_API_KEY` | Google AI Studio → API Keys (`https://aistudio.google.com/apikey`) |

*(A single weekly run uses only ~5,000 tokens total — ~20,000 tokens/month.)*

---

## 3. Add `.github/workflows/weekly-coach.yml`

```yaml
name: Weekly Coach Plan

on:
  schedule:
    # Every Sunday at 17:00 UTC (18:00 CET / 19:00 CEST)
    - cron: "0 17 * * 0"
  workflow_dispatch:
    inputs:
      dry_run:
        description: "Run coach plan (dry-run, write nothing)"
        type: boolean
        default: false

permissions:
  contents: write

jobs:
  plan:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout private training repo
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install coach-core
        run: pip install "git+https://github.com/<owner>/coach-core.git"

      - name: Run weekly planner
        env:
          ICU_ATHLETE_ID: ${{ secrets.ICU_ATHLETE_ID }}
          ICU_API_KEY: ${{ secrets.ICU_API_KEY }}
          COACH_LLM: gemini
          COACH_LLM_MODEL: gemini-4-neon
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
        run: |
          if [ "${{ inputs.dry_run }}" = "true" ]; then
            coach plan
          else
            coach run
          fi

      - name: Commit updated ledger and weekly audit log
        if: always()
        run: |
          git config user.name "coach-bot"
          git config user.email "coach-bot@users.noreply.github.com"
          git add logs/
          if ! git diff --cached --quiet; then
            git commit -m "Weekly coach run $(date -u +%Y-%m-%d)"
            git push
          fi
```

---

## 4. Test & Disable Local Cron

1. Push the workflow to your private repo, then open **Actions → Weekly Coach
   Plan → Run workflow** with `dry_run: true` to verify credentials, wellness
   trends, and validator output without touching your calendar.
2. Once the dry-run passes, unload any local `launchd` / `cron` job so your
   laptop and GitHub Actions do not both run on Sunday evening.
