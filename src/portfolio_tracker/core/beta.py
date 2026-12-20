"""Twelve-month market beta and R-squared, computed on read from stored prices.

Everything is measured in euros using ``performance.series`` (which prefers
dividend-adjusted ``total_return_close`` when available and converts foreign
currencies at each day's ECB rate). Weekly ISO-week returns are used by default
so that T+1 NAV reporting lags (such as Turkish TEFAS funds) and EU/US/TR
market-close offsets do not bias same-day covariance toward zero.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta

from portfolio_tracker.core import performance, settings

DEFAULT_BENCHMARK_KEY = "LYY0.DE"
DEFAULT_BENCHMARK_NAME = "MSCI ACWI (LYY0.DE)"
LOOKBACK_DAYS = 372  # ~12M + 1 week buffer for the initial weekly anchor
MIN_WEEKLY_OBS = 20
MIN_DAILY_OBS = 15
RF_ANNUAL = 0.025  # Risk-free rate for Jensen's Alpha (matches Sharpe 2.5% hurdle)

# Money-market / cash-proxy keys or buckets excluded from the Equity + Gold sleeve.
_CASH_LIKE_BUCKETS = frozenset({"CASH", "MONEY_MARKET"})
_CASH_LIKE_KEYS = frozenset({"EGV2", "EGV2.DE"})

# Stamp-keyed cache for batch beta/alpha calls so repeated API hits
# (e.g. 8 overview ranges + 7 leaderboard levels) compute once per DB state.
_BETA_CACHE: dict[tuple[object, ...], dict[int, BetaEstimate]] = {}


@dataclass(frozen=True)
class BetaEstimate:
    """OLS beta, annualized Jensen's alpha, and R-squared against a benchmark."""

    beta: float | None
    r2: float | None
    obs: int
    alpha: float | None = None
    frequency: str = "weekly"
    benchmark: str = DEFAULT_BENCHMARK_KEY


@dataclass(frozen=True)
class PortfolioBetaSummary:
    """Historical (realized) and Expected (current-weight) 12M portfolio betas."""

    benchmark: str
    historical_all: BetaEstimate
    historical_equity_gold: BetaEstimate
    expected_all: BetaEstimate
    expected_equity_gold: BetaEstimate
    expected_all_prev: BetaEstimate | None = None
    expected_equity_gold_prev: BetaEstimate | None = None


def _weekly_returns_from_points(points: list[performance.Point]) -> dict[tuple[int, int], float]:
    """Compound/sample last price in each ISO week and return week-over-week returns."""
    by_week: dict[tuple[int, int], float] = {}
    for pt in points:
        iso = pt.on.isocalendar()
        by_week[(iso.year, iso.week)] = float(pt.level)
    weeks = sorted(by_week.keys())
    out: dict[tuple[int, int], float] = {}
    for i in range(1, len(weeks)):
        p0, p1 = by_week[weeks[i - 1]], by_week[weeks[i]]
        if p0 > 0:
            out[weeks[i]] = p1 / p0 - 1.0
    return out


def _daily_returns_from_points(points: list[performance.Point]) -> dict[date, float]:
    out: dict[date, float] = {}
    for i in range(1, len(points)):
        p0, p1 = float(points[i - 1].level), float(points[i].level)
        if p0 > 0:
            out[points[i].on] = p1 / p0 - 1.0
    return out


def _ols_beta_r2[K](
    xs_map: Mapping[K, float], ys_map: Mapping[K, float], periods_per_year: float = 52.0
) -> tuple[float | None, float | None, float | None, int]:
    """Compute OLS slope (beta), R^2, and annualized Jensen's alpha on aligned keys."""
    common = list(set(xs_map.keys()) & set(ys_map.keys()))
    n = len(common)
    if n < 10:
        return None, None, None, n
    xs = [xs_map[k] for k in common]
    ys = [ys_map[k] for k in common]
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    varx = sum((x - mx) ** 2 for x in xs)
    vary = sum((y - my) ** 2 for y in ys)
    if varx <= 0:
        return None, None, None, n
    beta = cov / varx
    r2 = (cov * cov) / (varx * vary) if vary > 0 else 0.0
    rf_period = (1.0 + RF_ANNUAL) ** (1.0 / periods_per_year) - 1.0
    alpha_period = (my - rf_period) - beta * (mx - rf_period)
    alpha_ann = alpha_period * periods_per_year
    return beta, r2, alpha_ann, n


def resolve_benchmark(conn: sqlite3.Connection) -> tuple[int | None, str, str]:
    """Return (instrument_id, import_key, currency) for the beta benchmark."""
    configured = settings.get(conn, "score_backtest_benchmark")
    candidates = [configured] if configured else []
    candidates.extend([DEFAULT_BENCHMARK_KEY, "LYY0"])
    for key in candidates:
        row = conn.execute(
            "SELECT id, import_key, currency FROM instrument "
            "WHERE import_key = ? OR price_symbol = ?",
            (key, key),
        ).fetchone()
        if row is not None:
            return int(row["id"]), str(row["import_key"]), str(row["currency"])
    return None, DEFAULT_BENCHMARK_KEY, "EUR"


def _benchmark_returns(
    conn: sqlite3.Connection, as_of: date
) -> tuple[str, dict[tuple[int, int], float], dict[date, float]]:
    bench_id, bench_key, bench_ccy = resolve_benchmark(conn)
    if bench_id is None:
        return bench_key, {}, {}
    start = as_of - timedelta(days=LOOKBACK_DAYS)
    pts, _, _ = performance.series(conn, bench_id, currency=bench_ccy, start=start, end=as_of)
    return bench_key, _weekly_returns_from_points(pts), _daily_returns_from_points(pts)


def instrument_beta(
    conn: sqlite3.Connection,
    instrument_id: int,
    *,
    currency: str,
    as_of: date | None = None,
    bench_data: tuple[str, dict[tuple[int, int], float], dict[date, float]] | None = None,
) -> BetaEstimate:
    """Compute 12M beta and R^2 for one instrument against the benchmark."""
    end = as_of or date.today()
    bench_key, bench_w, bench_d = bench_data or _benchmark_returns(conn, end)
    if not bench_w:
        return BetaEstimate(beta=None, r2=None, obs=0, benchmark=bench_key)

    start = end - timedelta(days=LOOKBACK_DAYS)
    pts, _, _ = performance.series(conn, instrument_id, currency=currency, start=start, end=end)
    if len(pts) < 10:
        return BetaEstimate(beta=None, r2=None, obs=len(pts), benchmark=bench_key)

    # Withhold Beta/Alpha as N/A if the instrument's price feed is stale relative to the benchmark.
    bench_latest = max(bench_d.keys()) if bench_d else end
    if (bench_latest - pts[-1].on).days > performance.MAX_STALE_CALENDAR_DAYS:
        return BetaEstimate(beta=None, r2=None, obs=0, benchmark=bench_key)

    asset_w = _weekly_returns_from_points(pts)
    b, r2, a, n = _ols_beta_r2(bench_w, asset_w, periods_per_year=52.0)
    if n >= MIN_WEEKLY_OBS and b is not None:
        return BetaEstimate(beta=b, r2=r2, obs=n, alpha=a, frequency="weekly", benchmark=bench_key)

    asset_d = _daily_returns_from_points(pts)
    b_d, r2_d, a_d, n_d = _ols_beta_r2(bench_d, asset_d, periods_per_year=252.0)
    if n_d >= MIN_DAILY_OBS and b_d is not None:
        return BetaEstimate(
            beta=b_d, r2=r2_d, obs=n_d, alpha=a_d, frequency="daily", benchmark=bench_key
        )

    return BetaEstimate(beta=None, r2=None, obs=n, frequency="weekly", benchmark=bench_key)


def all_instrument_betas(
    conn: sqlite3.Connection, *, as_of: date | None = None
) -> dict[int, BetaEstimate]:
    """Compute 12M beta and R^2 for every priced non-cash instrument in the DB."""
    if as_of is None:
        row = conn.execute("SELECT max(date) AS d FROM price").fetchone()
        as_of = date.fromisoformat(str(row["d"])) if row and row["d"] else date.today()

    stamp_row = conn.execute("SELECT count(*) AS n, max(date) AS d FROM price").fetchone()
    bench_id, bench_key, _ = resolve_benchmark(conn)
    cache_key = (
        as_of.isoformat(),
        bench_id,
        bench_key,
        int(stamp_row["n"]) if stamp_row else 0,
        str(stamp_row["d"]) if stamp_row else None,
    )
    if cache_key in _BETA_CACHE:
        return _BETA_CACHE[cache_key]

    bench_data = _benchmark_returns(conn, as_of)
    rows = conn.execute(
        """
        SELECT i.id, i.currency
        FROM instrument i
        WHERE i.is_cash_proxy = 0
          AND EXISTS (SELECT 1 FROM price p WHERE p.instrument_id = i.id)
        """
    ).fetchall()

    result = {
        int(r["id"]): instrument_beta(
            conn, int(r["id"]), currency=str(r["currency"]), as_of=as_of, bench_data=bench_data
        )
        for r in rows
    }
    if len(_BETA_CACHE) > 8:
        _BETA_CACHE.clear()
    _BETA_CACHE[cache_key] = result
    return result


def all_instrument_betas_with_prev(
    conn: sqlite3.Connection, *, as_of: date | None = None, lookback_shift_days: int = 30
) -> tuple[dict[int, BetaEstimate], dict[int, BetaEstimate]]:
    """Compute current 12M beta/alpha and the 1M-ago snapshot for trajectory charts."""
    if as_of is None:
        row = conn.execute("SELECT max(date) AS d FROM price").fetchone()
        as_of = date.fromisoformat(str(row["d"])) if row and row["d"] else date.today()
    prev_as_of = as_of - timedelta(days=lookback_shift_days)
    return (
        all_instrument_betas(conn, as_of=as_of),
        all_instrument_betas(conn, as_of=prev_as_of),
    )


def _compound_weekly(daily_map: dict[date, float]) -> dict[tuple[int, int], float]:
    """Compound daily returns into ISO-week returns."""
    by_week: dict[tuple[int, int], float] = {}
    for d in sorted(daily_map.keys()):
        iso = d.isocalendar()
        key = (iso.year, iso.week)
        by_week[key] = (1.0 + by_week.get(key, 0.0)) * (1.0 + daily_map[d]) - 1.0
    return by_week


def _is_cash_like(import_key: str, is_cash_proxy: int, risk_bucket: str | None) -> bool:
    return (
        bool(is_cash_proxy)
        or (risk_bucket in _CASH_LIKE_BUCKETS)
        or (import_key.upper() in _CASH_LIKE_KEYS)
    )


def portfolio_beta(
    conn: sqlite3.Connection, *, person_id: int = 1, as_of: date | None = None
) -> PortfolioBetaSummary:
    """Compute Historical and Expected 12M portfolio betas (All vs. Equity + Gold)."""
    if as_of is None:
        row = conn.execute(
            "SELECT max(date) AS d FROM portfolio_daily WHERE person_id = ?", (person_id,)
        ).fetchone()
        as_of = date.fromisoformat(str(row["d"])) if row and row["d"] else date.today()

    bench_data = _benchmark_returns(conn, as_of)
    bench_key, bench_w, _ = bench_data
    start = as_of - timedelta(days=LOOKBACK_DAYS)

    # 1. Historical Beta (All): realized portfolio_daily.daily_return
    pd_rows = conn.execute(
        """
        SELECT date, daily_return
        FROM portfolio_daily
        WHERE person_id = ? AND date >= ? AND date <= ? AND daily_return IS NOT NULL
        ORDER BY date
        """,
        (person_id, start.isoformat(), as_of.isoformat()),
    ).fetchall()
    port_daily = {date.fromisoformat(str(r["date"])): float(r["daily_return"]) for r in pd_rows}
    hist_all_b, hist_all_r2, hist_all_a, hist_all_n = _ols_beta_r2(
        bench_w, _compound_weekly(port_daily)
    )
    historical_all = BetaEstimate(
        beta=hist_all_b, r2=hist_all_r2, obs=hist_all_n, alpha=hist_all_a, benchmark=bench_key
    )

    # 2. Historical Beta (Equity + Gold): realized TWR of non-cash/non-money-market holdings.
    #    Uses each holding's prior-day market_value_eur as weight and its EUR price return,
    #    which is immune to buys/sells on the day and reflects dividend-adjusted series.
    pos_rows = conn.execute(
        """
        SELECT p.date, p.instrument_id, SUM(p.market_value_eur) AS mv_eur,
               i.import_key, i.currency, i.is_cash_proxy, i.risk_bucket
        FROM position_daily p
        JOIN account a ON a.id = p.account_id
        JOIN instrument i ON i.id = p.instrument_id
        WHERE a.person_id = ? AND p.date >= ? AND p.date <= ? AND p.quantity > 0
        GROUP BY p.date, p.instrument_id
        ORDER BY p.date
        """,
        (person_id, start.isoformat(), as_of.isoformat()),
    ).fetchall()

    eq_mvs_by_date: dict[date, dict[int, float]] = {}
    eq_currencies: dict[int, str] = {}
    for r in pos_rows:
        if _is_cash_like(str(r["import_key"]), int(r["is_cash_proxy"] or 0), r["risk_bucket"]):
            continue
        iid = int(r["instrument_id"])
        mv = float(r["mv_eur"] or 0.0)
        if mv > 0:
            d = date.fromisoformat(str(r["date"]))
            eq_mvs_by_date.setdefault(d, {})[iid] = mv
            eq_currencies[iid] = str(r["currency"])

    inst_daily_rets: dict[int, dict[date, float]] = {}
    for iid, ccy in eq_currencies.items():
        pts, _, _ = performance.series(conn, iid, currency=ccy, start=start, end=as_of)
        inst_daily_rets[iid] = _daily_returns_from_points(pts)

    eq_daily: dict[date, float] = {}
    sorted_eq_dates = sorted(eq_mvs_by_date.keys())
    for i in range(1, len(sorted_eq_dates)):
        d0, d1 = sorted_eq_dates[i - 1], sorted_eq_dates[i]
        weights = eq_mvs_by_date[d0]
        num = 0.0
        den = 0.0
        for iid, mv0 in weights.items():
            ret = inst_daily_rets.get(iid, {}).get(d1)
            if ret is not None:
                num += mv0 * ret
                den += mv0
        if den > 0:
            eq_daily[d1] = num / den

    hist_eq_b, hist_eq_r2, hist_eq_a, hist_eq_n = _ols_beta_r2(bench_w, _compound_weekly(eq_daily))
    historical_equity_gold = BetaEstimate(
        beta=hist_eq_b, r2=hist_eq_r2, obs=hist_eq_n, alpha=hist_eq_a, benchmark=bench_key
    )

    # 3. Expected Beta (All & Equity + Gold): what would have happened if current
    #    holdings were held over the last 12M (simulated weekly return series).
    latest_cash_row = conn.execute(
        "SELECT cash_eur FROM portfolio_daily WHERE person_id = ? AND date = ?",
        (person_id, as_of.isoformat()),
    ).fetchone()
    cash_eur = float(latest_cash_row["cash_eur"] or 0.0) if latest_cash_row else 0.0

    held_rows = conn.execute(
        """
        SELECT i.id, i.import_key, i.currency, i.is_cash_proxy, i.risk_bucket,
               SUM(p.market_value_eur) AS mv_eur
        FROM position_daily p
        JOIN account a ON a.id = p.account_id
        JOIN instrument i ON i.id = p.instrument_id
        WHERE a.person_id = ? AND p.date = ? AND p.quantity > 0
        GROUP BY i.id
        """,
        (person_id, as_of.isoformat()),
    ).fetchall()

    held_items: list[tuple[float, bool, dict[tuple[int, int], float]]] = []
    all_mv = max(cash_eur, 0.0)
    eq_mv = 0.0
    for r in held_rows:
        mv = float(r["mv_eur"] or 0.0)
        if mv <= 0:
            continue
        is_cash = _is_cash_like(
            str(r["import_key"]), int(r["is_cash_proxy"] or 0), r["risk_bucket"]
        )
        pts, _, _ = performance.series(
            conn, int(r["id"]), currency=str(r["currency"]), start=start, end=as_of
        )
        w_rets = _weekly_returns_from_points(pts)
        held_items.append((mv, is_cash, w_rets))
        all_mv += mv
        if not is_cash:
            eq_mv += mv

    sim_all_w: dict[tuple[int, int], float] = {}
    sim_eq_w: dict[tuple[int, int], float] = {}
    for wk in bench_w:
        if all_mv > 0:
            sim_all_w[wk] = sum(mv * w_rets.get(wk, 0.0) for mv, _, w_rets in held_items) / all_mv
        if eq_mv > 0:
            sim_eq_w[wk] = (
                sum(mv * w_rets.get(wk, 0.0) for mv, is_cash, w_rets in held_items if not is_cash)
                / eq_mv
            )

    exp_all_b, exp_all_r2, exp_all_a, exp_all_n = _ols_beta_r2(bench_w, sim_all_w)
    exp_eq_b, exp_eq_r2, exp_eq_a, exp_eq_n = _ols_beta_r2(bench_w, sim_eq_w)
    expected_all = BetaEstimate(
        beta=exp_all_b, r2=exp_all_r2, obs=exp_all_n, alpha=exp_all_a, benchmark=bench_key
    )
    expected_equity_gold = BetaEstimate(
        beta=exp_eq_b, r2=exp_eq_r2, obs=exp_eq_n, alpha=exp_eq_a, benchmark=bench_key
    )

    # 4. Expected Beta 1M ago (using current weights over the 12M window ending as_of - 30d)
    prev_as_of = as_of - timedelta(days=30)
    prev_start = prev_as_of - timedelta(days=LOOKBACK_DAYS)
    _, prev_bench_w, _ = _benchmark_returns(conn, prev_as_of)
    prev_items: list[tuple[float, bool, dict[tuple[int, int], float]]] = []
    for r in held_rows:
        mv = float(r["mv_eur"] or 0.0)
        if mv <= 0:
            continue
        is_cash = _is_cash_like(
            str(r["import_key"]), int(r["is_cash_proxy"] or 0), r["risk_bucket"]
        )
        pts, _, _ = performance.series(
            conn, int(r["id"]), currency=str(r["currency"]), start=prev_start, end=prev_as_of
        )
        prev_items.append((mv, is_cash, _weekly_returns_from_points(pts)))

    prev_sim_all_w: dict[tuple[int, int], float] = {}
    prev_sim_eq_w: dict[tuple[int, int], float] = {}
    for wk in prev_bench_w:
        if all_mv > 0:
            prev_sim_all_w[wk] = (
                sum(mv * w_rets.get(wk, 0.0) for mv, _, w_rets in prev_items) / all_mv
            )
        if eq_mv > 0:
            prev_sim_eq_w[wk] = (
                sum(mv * w_rets.get(wk, 0.0) for mv, is_cash, w_rets in prev_items if not is_cash)
                / eq_mv
            )

    p_all_b, p_all_r2, p_all_a, p_all_n = _ols_beta_r2(prev_bench_w, prev_sim_all_w)
    p_eq_b, p_eq_r2, p_eq_a, p_eq_n = _ols_beta_r2(prev_bench_w, prev_sim_eq_w)
    expected_all_prev = BetaEstimate(
        beta=p_all_b, r2=p_all_r2, obs=p_all_n, alpha=p_all_a, benchmark=bench_key
    )
    expected_equity_gold_prev = BetaEstimate(
        beta=p_eq_b, r2=p_eq_r2, obs=p_eq_n, alpha=p_eq_a, benchmark=bench_key
    )

    return PortfolioBetaSummary(
        benchmark=bench_key,
        historical_all=historical_all,
        historical_equity_gold=historical_equity_gold,
        expected_all=expected_all,
        expected_equity_gold=expected_equity_gold,
        expected_all_prev=expected_all_prev,
        expected_equity_gold_prev=expected_equity_gold_prev,
    )
