# Agent Rules for Personal Investment Tracker

## Market Close Guard (Strict)

- **Never update or store prices for today unless Xetra is closed.**
  - Xetra closes at **17:30 `Europe/Berlin` (CET/CEST)**, with a 5-minute settlement buffer (**17:35 `Europe/Berlin`**).
  - If Xetra is still open (before 17:35 `Europe/Berlin`), all price fetches, backfills, and rebuilds **must be limited to the previous day** (`today - 1 day`).
- **Always use `latest_closed_market_day()`** from `src/portfolio_tracker/core/calendars.py` as the `end` date for any price fetch, provider call, or rebuild. **Never pass `date.today()` directly.**
- **This applies to ALL feeds, including TEFAS, crypto, and manual imports.**
  - Even if TEFAS or another source already publishes today's price before Xetra closes, storing even one row for today causes `pt rebuild` to extend the daily valuation grid (`position_daily`, `portfolio_daily`, `cash_daily`) to today. Every other holding then gets yesterday's carried-forward price recorded as today's value, corrupting daily returns.
- **Verify before publishing:** Before running `publish.py`, confirm that `MAX(date)` in `price`, `position_daily`, `portfolio_daily`, and `cash_daily` is not greater than `latest_closed_market_day()`.
- **Preserve `last_daily_run.txt` on `gh-pages`:** `publish.py` force-pushes `dist/` to `gh-pages`. Never wipe `last_daily_run.txt`, or the scheduled GitHub Action (`pages.yml`) will think the previous market day has not run yet and re-run early (sending a duplicate email). `publish.py` now preserves `origin/gh-pages:last_daily_run.txt` automatically when `--daily-stamp` is not passed.

## Communication

- Use plain, clear English. Avoid long or complex sentences.
