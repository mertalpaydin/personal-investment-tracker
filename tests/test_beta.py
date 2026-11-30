"""Tests for 12M beta and R-squared calculations."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

from portfolio_tracker.core import beta
from portfolio_tracker.db import migrate as M
from portfolio_tracker.db.connection import connect


@pytest.fixture
def db() -> sqlite3.Connection:
    conn = connect(":memory:")
    M.migrate(conn)
    return conn


def _seed_weekly_prices(
    conn: sqlite3.Connection,
    instrument_id: int,
    returns_by_week: list[float],
    start: date = date(2025, 11, 17),
) -> None:
    px = 100.0
    d = start
    conn.execute(
        "INSERT INTO price (instrument_id, date, close, total_return_close, currency, source, fetched_at) "
        "VALUES (?, ?, ?, ?, 'EUR', 'test', '2026-11-30T00:00:00Z')",
        (instrument_id, d.isoformat(), f"{px:.6f}", f"{px:.6f}"),
    )
    for r in returns_by_week:
        d += timedelta(days=7)
        px *= 1.0 + r
        conn.execute(
            "INSERT INTO price (instrument_id, date, close, total_return_close, currency, source, fetched_at) "
            "VALUES (?, ?, ?, ?, 'EUR', 'test', '2026-11-30T00:00:00Z')",
            (instrument_id, d.isoformat(), f"{px:.6f}", f"{px:.6f}"),
        )


def test_instrument_beta_benchmark_cash_and_leveraged(db: sqlite3.Connection) -> None:
    with db:
        db.execute(
            "INSERT INTO instrument (id, import_key, name, asset_class, currency) "
            "VALUES (1, 'LYY0.DE', 'MSCI ACWI', 'ETF', 'EUR')"
        )
        db.execute(
            "INSERT INTO instrument (id, import_key, name, asset_class, currency) "
            "VALUES (2, 'EGV2.DE', 'Overnight', 'ETF', 'EUR')"
        )
        db.execute(
            "INSERT INTO instrument (id, import_key, name, asset_class, currency) "
            "VALUES (3, 'LEV2X', '2x Equity', 'ETF', 'EUR')"
        )

    bench_rets = [0.02 if i % 2 == 0 else -0.015 for i in range(30)]
    cash_rets = [0.0006 for _ in range(30)]  # steady ~3% annualised carry
    lev_rets = [2.0 * r for r in bench_rets]

    with db:
        _seed_weekly_prices(db, 1, bench_rets)
        _seed_weekly_prices(db, 2, cash_rets)
        _seed_weekly_prices(db, 3, lev_rets)

    as_of = date(2025, 11, 17) + timedelta(days=7 * 30)
    b_self = beta.instrument_beta(db, 1, currency="EUR", as_of=as_of)
    b_cash = beta.instrument_beta(db, 2, currency="EUR", as_of=as_of)
    b_lev = beta.instrument_beta(db, 3, currency="EUR", as_of=as_of)

    assert b_self.beta == pytest.approx(1.0, abs=1e-6)
    assert b_self.r2 == pytest.approx(1.0, abs=1e-6)

    # Constant positive carry has zero covariance with market swings => beta ~ 0.
    assert b_cash.beta == pytest.approx(0.0, abs=1e-4)
    assert b_cash.r2 is not None and b_cash.r2 < 0.01

    assert b_lev.beta == pytest.approx(2.0, abs=1e-6)
    assert b_lev.r2 == pytest.approx(1.0, abs=1e-6)
