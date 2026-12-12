"""נטו engine, ported from wealth-terminal's backend tests (performance, valuation, tax & broker,
market cache, seed, importers, ShadowBroker) — pure engine, on in-memory databases built by
`db/wealth.ensure_schema`. No HTTP here; see test_wealth_api_e2e.py for the routes.
"""
from __future__ import annotations

import math
import sqlite3
import sys
import types
from datetime import date

import numpy as np
import pandas as pd
import pytest
from wealth_seed import seed

from app.backend.app.db import wealth as wealth_schema
from app.backend.app.services.wealth import importers
from app.backend.app.services.wealth import market as market_cache
from app.backend.app.services.wealth import performance as perf
from app.backend.app.services.wealth.analytics import holdings, leaderboard, net_worth, portfolio_valuation
from app.backend.app.services.wealth.broker import (
    PaperAccount,
    provident_account,
    provident_deposit,
    provident_management_fee,
)
from app.backend.app.services.wealth.config import (
    BENCHMARK_TICKER,
    FX_TICKER,
    IBI_COSTS,
    SHADOW_COSTS,
    TAX_DEFERRED,
    CostModel,
    ProvidentFees,
)
from app.backend.app.services.wealth.ledger import COLUMNS, Txn, cash_txn, load_ledger, to_frame
from app.backend.app.services.wealth.shadow import ShadowBroker
from app.backend.app.services.wealth.tax import TaxLots, real_gain
from app.backend.app.services.wealth.valuation import benchmark_returns, build_valuation, combine

DAYS = pd.bdate_range("2024-01-01", periods=10)  # Mon 1 Jan .. Fri 12 Jan 2024
END = date(2026, 12, 11)
AT = "2026-12-11T17:00:00"


# -- helpers (wealth-terminal's conftest) ---------------------------------------

def connect_memory() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    wealth_schema.ensure_schema(connection)
    connection.commit()
    return connection


def market(asset=None, fx=None, ticker="AAA", days=DAYS) -> tuple[pd.DataFrame, pd.Series]:
    """Price frame + FX series over `days`; a scalar means a flat line."""
    def line(values, default):
        if values is None:
            values = default
        if isinstance(values, (int, float)):
            values = [values] * len(days)
        return pd.Series([float(v) for v in values], index=days)

    return pd.DataFrame({ticker: line(asset, 100.0)}), line(fx, 4.0).rename(FX_TICKER)


def dep(day, amount, pid="p", kind="REAL", fx=4.0, currency="ILS") -> Txn:
    return cash_txn(str(day), pid, kind, "DEPOSIT", amount, currency, fx)


def wd(day, amount, pid="p", kind="REAL", fx=4.0) -> Txn:
    return cash_txn(str(day), pid, kind, "WITHDRAWAL", amount, "ILS", fx)


def trade(day, action, qty, price, ticker="AAA", currency="ILS", fx=4.0, commission=0.0, tax=0.0,
          pid="p", kind="REAL") -> Txn:
    return Txn(str(day), pid, kind, ticker, action, qty, price, currency, fx, commission, tax)


def value(txns, prices, fx, **kwargs):
    return build_valuation(to_frame(txns), prices, fx, **kwargs)


@pytest.fixture
def conn():
    connection = connect_memory()
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def seeded_shared():
    connection = connect_memory()
    seed(connection, end=END)
    yield connection
    connection.close()


@pytest.fixture
def seeded():
    connection = connect_memory()
    seed(connection, end=END)
    yield connection
    connection.close()


def test_schema_is_idempotent(conn):
    wealth_schema.ensure_schema(conn)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"wealth_portfolios", "wealth_transactions", "wealth_prices"} <= tables
    assert "cpi" not in tables


# == performance ===============================================================

IDX = pd.bdate_range("2024-01-01", periods=4)


def s(values, index=IDX):
    return pd.Series([float(v) for v in values], index=index[: len(values)])


def test_twr_is_zero_when_only_deposits_move_the_value():
    returns = perf.twr_returns(s([100, 100, 300, 300]), s([100, 0, 200, 0]))
    assert perf.total_return(returns) == pytest.approx(0.0)


def test_twr_ignores_the_size_and_timing_of_a_deposit():
    # +10%, then +10% again with a deposit at the close that doubles the money put in
    v, flows = s([100, 110, 231]), s([100, 0, 110])
    assert perf.total_return(perf.twr_returns(v, flows)) == pytest.approx(0.21)
    naive = (231 - 210) / 210
    assert naive == pytest.approx(0.10)  # what a glance at "value vs money put in" would say


def test_twr_ignores_a_withdrawal():
    # +10%, then -10% with half the money taken out at the close
    v, flows = s([100, 110, 44]), s([100, 0, -55])
    assert perf.total_return(perf.twr_returns(v, flows)) == pytest.approx(1.1 * 0.9 - 1)


def test_twr_addback_removes_a_cost_from_the_return():
    v, flows, fees = s([100, 99]), s([100, 0]), s([0, 1])
    assert perf.total_return(perf.twr_returns(v, flows)) == pytest.approx(-0.01)
    assert perf.total_return(perf.twr_returns(v, flows, fees)) == pytest.approx(0.0)


def test_twr_day_without_capital_returns_zero():
    returns = perf.twr_returns(s([0, 100, 110]), s([0, 100, 0]))
    assert list(returns.round(6)) == [0.0, 0.0, 0.1]


def test_xirr_one_year_ten_percent():
    assert perf.xirr(["2023-01-01", "2024-01-01"], [-1000, 1100]) == pytest.approx(0.10, abs=1e-9)


def test_xirr_half_year_annualizes():
    rate = perf.xirr(["2024-01-01", "2024-07-01"], [-1000, 1050])
    assert rate == pytest.approx(1.05 ** (365 / 182) - 1, abs=1e-9)


def test_xirr_weights_money_by_time_invested():
    # second deposit arrives just before a loss: money-weighted return is below the 0% TWR
    dates = ["2023-01-01", "2023-07-01", "2024-01-01"]
    rate = perf.xirr(dates, [-1000, -10000, 10000 * 0.9 + 1000 * 1.1 * 0.9 + 110])
    assert perf.xnpv(rate, dates, [-1000, -10000, 10100]) == pytest.approx(0.0, abs=1e-6)
    assert rate < 0


def test_xirr_without_sign_change_is_nan():
    assert math.isnan(perf.xirr(["2024-01-01", "2024-06-01"], [-100, -50]))


def test_xirr_bisection_widens_the_bracket_for_a_huge_return():
    rate = perf.xirr(["2024-01-01", "2025-01-01"], [-1, 50])  # +4900% in a year (366 days)
    assert rate == pytest.approx(50 ** (365 / 366) - 1, abs=1e-9)


def test_xirr_from_series_closes_out_at_final_value():
    index = pd.DatetimeIndex(["2023-01-02", "2023-06-01", "2024-01-02"])
    rate = perf.xirr_from_series(s([1000, 1000, 1100], index), s([1000, 0, 0], index))
    assert rate == pytest.approx(0.10, abs=1e-9)


def test_cagr_annualizes_the_total_return():
    index = pd.DatetimeIndex(["2022-01-03", "2023-01-03", "2024-01-03"])
    assert perf.cagr(s([0, 0.10, 0.10], index)) == pytest.approx(0.10, abs=1e-3)


def test_max_drawdown_is_the_worst_peak_to_trough():
    assert perf.max_drawdown(s([0, 0.10, -0.50, 0.20])) == pytest.approx(-0.5)
    assert perf.max_drawdown(s([0, 0.01, 0.02])) == 0.0


def test_sharpe_matches_the_definition():
    returns = s([0.01, -0.005, 0.02, 0.0])
    expected = returns.mean() / returns.std(ddof=1) * np.sqrt(252)
    assert perf.sharpe(returns) == pytest.approx(expected)
    assert math.isnan(perf.sharpe(s([0.01, 0.01, 0.01, 0.01])))


def test_rebase_starts_every_window_at_zero():
    returns = s([0.0, 0.10, 0.10, -0.05])
    window = perf.rebase(returns, start=IDX[2])
    assert window.iloc[0] == 0.0
    assert window.iloc[-1] == pytest.approx(-0.05)


def test_jensen_alpha_of_a_levered_benchmark():
    rng = np.random.default_rng(0)
    bench = pd.Series(rng.normal(0.0005, 0.01, 300), index=pd.bdate_range("2023-01-02", periods=300))
    alpha, beta = perf.jensen_alpha(1.5 * bench + 0.0002, bench)
    assert beta == pytest.approx(1.5)
    assert alpha == pytest.approx(0.0002 * 252)


# == valuation =================================================================

PATH = [100, 102, 101, 105, 107, 110, 108, 111, 115, 120]


def test_twr_equals_the_asset_return_through_deposits_and_a_withdrawal():
    prices, fx = market(PATH)
    txns = [
        dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100),
        dep(DAYS[3], 500), trade(DAYS[3], "BUY", 500 / 105, 105),
        trade(DAYS[6], "SELL", 2, 108), wd(DAYS[6], 216),
    ]
    v = value(txns, prices, fx)
    assert v.daily["cash_ils"].abs().max() < 1e-9
    for mode in ("GROSS", "NET_FEES"):
        assert perf.total_return(v.returns(mode)) == pytest.approx(0.20)
    # the money-weighted figure is a different number: it depends on when the cash arrived
    series = v.series("NET_FEES")
    assert perf.xirr_from_series(series["value"], series["flow"]) != pytest.approx(0.20, abs=1e-3)


def test_usd_asset_return_in_both_currencies():
    fx_path = [4.0 + 0.4 * i / 9 for i in range(10)]  # shekel weakens 10%
    prices, fx = market(50.0, fx_path)
    v = value([dep(DAYS[0], 4000), trade(DAYS[0], "BUY", 20, 50, currency="USD")], prices, fx)
    assert perf.total_return(v.returns("NET_FEES", "ILS")) == pytest.approx(0.10)
    assert perf.total_return(v.returns("NET_FEES", "USD")) == pytest.approx(0.0)
    usd = v.series("NET_FEES", "USD")
    assert usd["flow"].iloc[0] == pytest.approx(1000.0)
    assert usd["value"].iloc[-1] == pytest.approx(1000.0)
    assert v.daily["value_ils"].iloc[-1] == pytest.approx(4400.0)


def test_usd_deposit_is_converted_at_its_own_rate():
    prices, fx = market(50.0, 4.0)
    v = value([dep(DAYS[0], 1000, currency="USD")], prices, fx)
    assert v.daily["value_ils"].iloc[-1] == pytest.approx(4000.0)
    assert v.daily["flow_ils"].iloc[0] == pytest.approx(4000.0)


def test_benchmark_is_fx_adjusted_in_ils_mode():
    fx_path = [4.0 + 0.4 * i / 9 for i in range(10)]
    prices, fx = market(5000.0, fx_path, ticker=BENCHMARK_TICKER)
    assert perf.total_return(benchmark_returns(prices, fx, DAYS, "USD")) == pytest.approx(0.0)
    assert perf.total_return(benchmark_returns(prices, fx, DAYS, "ILS")) == pytest.approx(0.10)


def test_gross_strips_fees_and_net_keeps_them():
    prices, fx = market([100] * 9 + [110])
    txns = [
        dep(DAYS[0], 1010), trade(DAYS[0], "BUY", 10, 100, commission=10),
        trade(DAYS[4], "SELL", 0.05, 100),
        cash_txn(str(DAYS[4]), "p", "REAL", "FEE", 5, "ILS", 4.0, ticker="MGMT_FEE"),
    ]
    v = value(txns, prices, fx)
    assert v.daily["fees_ils"].sum() == pytest.approx(15.0)
    assert perf.total_return(v.returns("GROSS")) == pytest.approx(0.10)
    assert perf.total_return(v.returns("NET_FEES")) == pytest.approx(9.95 * 110 / 1010 - 1)
    assert v.series("GROSS")["display"].iloc[-1] == pytest.approx(9.95 * 110 + 15)


def test_net_tax_deducts_the_unrealized_liability():
    prices, fx = market([100] * 9 + [120])
    v = value([dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100)], prices, fx)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(50.0)  # 25% of a 200 gain
    assert perf.total_return(v.returns("NET_FEES")) == pytest.approx(0.20)
    assert perf.total_return(v.returns("NET_TAX")) == pytest.approx(0.15)


def test_a_pure_currency_gain_on_a_usd_asset_is_not_taxed():
    fx_path = [4.0] * 9 + [4.4]
    prices, fx = market(50.0, fx_path)
    v = value([dep(DAYS[0], 4000), trade(DAYS[0], "BUY", 20, 50, currency="USD")], prices, fx)
    assert v.daily["value_ils"].iloc[-1] == pytest.approx(4400.0)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.0)


def test_usd_gain_is_indexed_to_the_exchange_rate():
    prices, fx = market([50.0] * 9 + [60.0], [4.0] * 9 + [4.4])
    v = value([dep(DAYS[0], 4000), trade(DAYS[0], "BUY", 20, 50, currency="USD")], prices, fx)
    # proceeds 5280, cost 4000, inflationary amount 400 -> real gain 880
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(220.0)


def test_a_falling_dollar_does_not_inflate_the_taxable_gain():
    prices, fx = market([50.0] * 9 + [60.0], [4.0] * 9 + [3.6])
    v = value([dep(DAYS[0], 4000), trade(DAYS[0], "BUY", 20, 50, currency="USD")], prices, fx)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.25 * 320)  # nominal ILS gain only


def test_losses_offset_gains_inside_the_portfolio():
    prices, fx = market([100] * 9 + [130])
    prices["BBB"] = [100.0] * 9 + [80.0]
    txns = [dep(DAYS[0], 2000), trade(DAYS[0], "BUY", 10, 100), trade(DAYS[0], "BUY", 10, 100, ticker="BBB")]
    v = value(txns, prices, fx)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.25 * (300 - 200))


def test_cpi_indexation_for_an_ils_asset():
    # The app keeps no CPI table, but a CPI series passed straight in is still honoured.
    prices, fx = market([100] * 9 + [130])
    cpi = pd.Series([100.0, 110.0], index=pd.to_datetime(["2023-12-01", "2024-01-12"]))
    v = value([dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100)], prices, fx, cpi=cpi)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.25 * (300 - 100))


def test_without_cpi_an_ils_asset_is_taxed_on_the_nominal_gain():
    prices, fx = market([100] * 9 + [130])
    v = value([dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100)], prices, fx, cpi=None)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.25 * 300)


def test_a_tax_deferred_portfolio_carries_no_liability():
    prices, fx = market([100] * 9 + [150])
    v = value([dep(DAYS[0], 1000, kind="PROVIDENT"), trade(DAYS[0], "BUY", 10, 100, kind="PROVIDENT")],
              prices, fx, tax=TAX_DEFERRED)
    assert (v.daily["tax_liability_ils"] == 0).all()
    assert perf.total_return(v.returns("NET_TAX")) == pytest.approx(0.50)


def test_tax_paid_on_a_sale_counts_in_net_tax_only():
    prices, fx = market([100] * 4 + [120] * 6)
    txns = [dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100), trade(DAYS[4], "SELL", 10, 120, tax=50)]
    v = value(txns, prices, fx)
    assert v.daily["tax_paid_ils"].sum() == pytest.approx(50.0)
    assert v.daily["value_ils"].iloc[-1] == pytest.approx(1150.0)
    assert perf.total_return(v.returns("NET_FEES")) == pytest.approx(0.20)
    assert perf.total_return(v.returns("NET_TAX")) == pytest.approx(0.15)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.0)


def test_partial_sale_keeps_the_liability_on_the_remaining_lot():
    prices, fx = market([100] * 4 + [120] * 6)
    txns = [dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100), trade(DAYS[4], "SELL", 4, 120, tax=20)]
    v = value(txns, prices, fx)
    assert v.daily["tax_liability_ils"].iloc[-1] == pytest.approx(0.25 * 6 * 20)
    assert v.positions["AAA"].iloc[-1] == pytest.approx(6.0)


def test_weekend_event_lands_on_the_next_trading_day():
    prices, fx = market()
    v = value([dep("2024-01-06", 1000)], prices, fx)  # a Saturday
    assert v.daily.index[0] == pd.Timestamp("2024-01-08")
    assert v.daily["flow_ils"].iloc[0] == 1000.0


def test_holding_an_asset_without_a_price_is_an_error():
    prices, fx = market()
    with pytest.raises(ValueError, match="no cached prices"):
        value([dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 1, 100, ticker="ZZZ")], prices, fx)


def test_combine_sums_portfolios_and_keeps_twr_flow_neutral():
    prices, fx = market(PATH)
    a = value([dep(DAYS[0], 1000), trade(DAYS[0], "BUY", 10, 100)], prices, fx)
    b = value([dep(DAYS[5], 2200, pid="q"), trade(DAYS[5], "BUY", 20, 110, pid="q")], prices, fx)
    total = combine([a, b])
    assert total.daily["value_ils"].iloc[-1] == pytest.approx(30 * 120)
    assert total.positions["AAA"].iloc[-1] == pytest.approx(30.0)
    assert perf.total_return(total.returns("NET_FEES")) == pytest.approx(0.20)


# == tax lots and the cost engine ================================================

T0, T1 = "2024-01-01", "2024-01-05"


def test_real_gain_rules():
    assert float(real_gain(1300, 1000, 1.1)) == pytest.approx(200)  # 300 nominal - 100 inflationary
    assert float(real_gain(1050, 1000, 1.1)) == 0.0  # indexation never creates a loss
    assert float(real_gain(1300, 1000, 0.9)) == pytest.approx(300)  # a falling index is ignored
    assert float(real_gain(900, 1000, 1.1)) == pytest.approx(-100)  # a nominal loss stays as is


def test_lots_are_consumed_first_in_first_out():
    lots = TaxLots()
    lots.buy("AAA", "ILS", 10, 1000, T0, 4.0)
    lots.buy("AAA", "ILS", 10, 2000, T0, 4.0)
    tax = lots.sell("AAA", 15, 15 * 300, T1, 4.0)
    assert tax == pytest.approx(0.25 * (4500 - 2000))  # all of lot 1 + half of lot 2
    (rest,) = lots.snapshot()
    assert (rest.quantity, rest.cost_ils) == (pytest.approx(5), pytest.approx(1000))


def test_a_realized_loss_shields_a_later_gain():
    lots = TaxLots()
    lots.buy("AAA", "ILS", 10, 1000, T0, 4.0)
    lots.buy("BBB", "ILS", 10, 1000, T0, 4.0)
    assert lots.sell("AAA", 10, 500, T1, 4.0) == 0.0
    assert lots.sell("BBB", 10, 1800, T1, 4.0) == pytest.approx(0.25 * (800 - 500))
    assert lots.loss_shield == pytest.approx(0.0)


def test_usd_lot_is_indexed_to_the_rate_at_sale():
    lots = TaxLots()
    lots.buy("AAA", "USD", 10, 4000, T0, 4.0)
    assert lots.sell("AAA", 10, 10 * 120 * 4.4, T1, 4.4) == pytest.approx(0.25 * (5280 - 4000 - 400))


def test_cannot_sell_more_than_held():
    lots = TaxLots()
    lots.buy("AAA", "ILS", 1, 100, T0, 4.0)
    with pytest.raises(ValueError):
        lots.sell("AAA", 2, 300, T1, 4.0)


def test_usd_buy_pays_commission_floor_and_fx_spread():
    acct = PaperAccount("p", "REAL", IBI_COSTS)
    acct.deposit(T0, 5000, 4.0)
    acct.buy(T0, "AAA", 10, 100, "USD", 4.0)
    buy, spread = acct.txns[1], acct.txns[2]
    assert buy.commission_ils == pytest.approx(5 * 4.0)  # 0.08% of $1000 is below the $5 floor
    assert (spread.action, spread.asset_ticker) == ("FEE", "FX_SPREAD")
    assert spread.notional_ils == pytest.approx(4000 * 0.007)  # IBI: 0.7% per conversion under $15,000
    assert acct.cash_ils == pytest.approx(5000 - 4000 - 20 - 28)


def test_percentage_commission_above_the_floor():
    acct = PaperAccount("p", "REAL", IBI_COSTS)
    acct.deposit(T0, 500_000, 4.0)
    acct.buy(T0, "AAA", 1000, 100, "USD", 4.0)
    assert acct.txns[1].commission_ils == pytest.approx(100_000 * 0.0008 * 4.0)


def test_sale_withholds_tax_on_the_real_gain_after_costs():
    acct = PaperAccount("p", "REAL", IBI_COSTS)
    acct.deposit(T0, 5000, 4.0)
    acct.buy(T0, "AAA", 10, 100, "USD", 4.0)
    sale = acct.sell(T1, "AAA", 10, 150, "USD", 4.0)
    # proceeds 6000 - 20 commission, cost 4000 + 20 commission
    assert sale.tax_withheld_ils == pytest.approx(0.25 * (5980 - 4020))
    assert acct.positions == {}


def test_shadow_trades_pay_the_same_costs_plus_slippage():
    same = CostModel()
    real, shadow = PaperAccount("r", "REAL", same), PaperAccount("s", "SHADOW", same)
    for acct in (real, shadow):
        acct.deposit(T0, 10_000, 4.0)
        acct.buy(T0, "AAA", 20, 100, "USD", 4.0)
        acct.sell(T1, "AAA", 20, 130, "USD", 4.1)
    assert shadow.cash_ils == pytest.approx(real.cash_ils)

    slipped = PaperAccount("s", "SHADOW", SHADOW_COSTS)
    slipped.deposit(T0, 10_000, 4.0)
    slipped.buy(T0, "AAA", 20, 100, "USD", 4.0)
    assert [t.asset_ticker for t in slipped.txns] == ["CASH", "AAA", "FX_SPREAD", "SLIPPAGE"]
    assert slipped.txns[3].notional_ils == pytest.approx(8000 * 5 / 1e4)


@pytest.mark.parametrize("budget", [150, 430, 1000, 4321, 25_000, 250_000])
def test_affordable_quantity_never_overdraws(budget):
    acct = PaperAccount("s", "SHADOW", SHADOW_COSTS)
    acct.deposit(T0, budget, 3.7)
    qty = acct.affordable_quantity(budget, 97.3, "USD", 3.7)
    acct.buy(T0, "AAA", qty, 97.3, "USD", 3.7)
    assert acct.cash_ils >= -0.01
    assert acct.cash_ils < 97.3 * 3.7 * 1.01 + 5 * 3.7  # and no whole share was left on the table


def test_buy_beyond_cash_is_rejected_without_side_effects():
    acct = PaperAccount("p", "REAL", IBI_COSTS)
    acct.deposit(T0, 4000, 4.0)
    with pytest.raises(ValueError, match="only"):
        acct.buy(T0, "AAA", 10, 100, "USD", 4.0)  # 4000 + costs
    assert len(acct.txns) == 1 and acct.cash_ils == 4000


def test_dividend_is_withheld_at_source():
    acct = PaperAccount("p", "REAL", IBI_COSTS)
    acct.deposit(T0, 5000, 4.0)
    acct.buy(T0, "AAA", 10, 100, "USD", 4.0)
    before = acct.cash_ils
    div = acct.dividend(T1, "AAA", 2.0, "USD", 4.0)
    assert div.tax_withheld_ils == pytest.approx(80 * 0.25)
    assert acct.cash_ils - before == pytest.approx(60.0)


def test_rebalance_reaches_the_target_weights():
    acct = PaperAccount("s", "SHADOW", SHADOW_COSTS)
    acct.deposit(T0, 100_000, 4.0)
    px = {"AAA": 100.0, "BBB": 50.0}
    acct.rebalance(T0, {"AAA": 0.49, "BBB": 0.49}, px, 4.0, {"AAA": "USD", "BBB": "USD"})
    equity = acct.equity_ils(px, 4.0)
    assert acct.positions["AAA"] * 400 / equity == pytest.approx(0.49, abs=0.01)
    acct.rebalance(T1, {"BBB": 0.98}, px, 4.0)
    assert "AAA" not in acct.positions
    assert acct.positions["BBB"] * 200 / acct.equity_ils(px, 4.0) == pytest.approx(0.98, abs=0.01)
    assert acct.cash_ils >= 0


def test_provident_deposit_fee_and_management_fee_accrual():
    fees = ProvidentFees(management_fee_pct=0.007, deposit_fee_pct=0.005)
    acct = provident_account("harel", TAX_DEFERRED)
    provident_deposit(acct, T0, 1000, "FUND", 100.0, 4.0, fees)
    assert acct.positions["FUND"] == pytest.approx(9.95)
    months = pd.bdate_range("2024-01-31", periods=12, freq="BME")
    for day in months:
        provident_management_fee(acct, day, "FUND", 100.0, 4.0, fees)
    assert acct.positions["FUND"] * 100 == pytest.approx(995 * (1 - 0.007 / 12) ** 12)
    assert abs(acct.cash_ils) < 1e-6

    days = pd.bdate_range("2024-01-01", months[-1])
    prices, fx = market(100.0, 4.0, ticker="FUND", days=days)
    v = build_valuation(to_frame(acct.txns), prices, fx, tax=TAX_DEFERRED)
    total_fees = 5 + 995 * (1 - (1 - 0.007 / 12) ** 12)
    assert v.daily["fees_ils"].sum() == pytest.approx(total_fees)
    assert perf.total_return(v.returns("GROSS")) == pytest.approx(0.0, abs=1e-9)
    assert perf.total_return(v.returns("NET_FEES")) == pytest.approx(-total_fees / 1000)
    assert (v.daily["tax_liability_ils"] == 0).all()


def test_paper_account_ledger_replays_to_the_same_cash():
    acct = PaperAccount("p", "REAL", IBI_COSTS)
    acct.deposit(DAYS[0], 20_000, 4.0)
    acct.buy(DAYS[0], "AAA", 30, 100, "USD", 4.0)
    acct.sell(DAYS[5], "AAA", 10, 100, "USD", 4.0)
    prices, fx = market(100.0, 4.0)
    v = build_valuation(to_frame(acct.txns), prices, fx)
    assert v.daily["cash_ils"].iloc[-1] == pytest.approx(acct.cash_ils)
    assert v.positions["AAA"].iloc[-1] == 20


# == market cache and the seeded market ==========================================

def test_price_cache_round_trip(conn):
    days = pd.bdate_range("2024-01-01", periods=3)
    market_cache.store_prices(conn, "VOO", pd.Series([1.0, 2.0, 3.0], index=days))
    market_cache.store_prices(conn, "VOO", pd.Series([2.5], index=days[1:2]))  # upsert
    market_cache.store_prices(conn, FX_TICKER, pd.Series([3.6, 3.7, 3.8], index=days))
    frame = market_cache.load_prices(conn, ["VOO", "MISSING"], start=days[1])
    assert list(frame["VOO"]) == [2.5, 3.0]
    assert frame["MISSING"].isna().all()
    assert market_cache.load_fx(conn).iloc[-1] == 3.8
    assert market_cache.cached_range(conn, "VOO") == (date(2024, 1, 1), date(2024, 1, 3))


def test_refresh_downloads_only_the_missing_span(conn, monkeypatch):
    calls = []

    def download(ticker, start, end, **_):
        calls.append((ticker, start, end))
        index = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1))
        return pd.DataFrame({"Close": [10.0] * len(index)}, index=index)

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    market_cache.store_prices(conn, "VOO", pd.Series([1.0, 1.0], index=pd.to_datetime(["2024-01-08", "2024-01-12"])))
    market_cache.refresh(conn, ["VOO"], date(2024, 1, 8), date(2024, 1, 19))
    assert ("VOO", "2024-01-13", "2024-01-20") in calls
    assert (FX_TICKER, "2024-01-08", "2024-01-20") in calls
    assert len([c for c in calls if c[0] == "VOO"]) == 1
    assert market_cache.cached_range(conn, "VOO")[1] == date(2024, 1, 19)


def test_ledger_rejects_malformed_rows():
    with pytest.raises(ValueError):
        Txn("2024-01-01", "p", "REAL", "AAA", "SHORT", 1, 1, "USD", 4.0)
    with pytest.raises(ValueError):
        Txn("2024-01-01", "p", "REAL", "AAA", "BUY", -1, 1, "USD", 4.0)
    with pytest.raises(ValueError):
        Txn("2024-01-01", "p", "REAL", "AAA", "BUY", 1, 1, "EUR", 4.0)


def test_seed_writes_every_portfolio_type_into_one_ledger(seeded_shared):
    ledger = load_ledger(seeded_shared)
    assert set(COLUMNS) <= set(ledger.columns)
    assert set(ledger["portfolio_type"]) == {"REAL", "PROVIDENT", "SHADOW"}
    assert ledger["portfolio_id"].nunique() == 4
    assert set(ledger["action"]) == {"BUY", "SELL", "DEPOSIT", "WITHDRAWAL", "FEE", "DIVIDEND"}
    span = ledger["timestamp"].max() - ledger["timestamp"].min()
    assert span.days > 700


def test_seed_is_deterministic(seeded_shared):
    other = connect_memory()
    try:
        seed(other, end=END)
        pd.testing.assert_frame_equal(load_ledger(seeded_shared), load_ledger(other))
    finally:
        other.close()


def test_seeded_portfolios_never_spend_money_they_do_not_have(seeded_shared):
    for pid in ("ibi-spark", "harel-gemel", "shadow-momentum", "shadow-trend"):
        v = portfolio_valuation(seeded_shared, pid)
        assert v.daily["cash_ils"].min() > -0.05, pid
        assert v.daily["value_ils"].iloc[-1] > 0
        assert (v.daily["tax_liability_ils"] >= 0).all()
    assert (portfolio_valuation(seeded_shared, "harel-gemel").daily["tax_liability_ils"] == 0).all()


def test_truth_modes_are_ordered_on_seeded_data(seeded_shared):
    boards = {mode: leaderboard(seeded_shared, mode, "ILS") for mode in ("GROSS", "NET_FEES", "NET_TAX")}
    for pid in ("ibi-spark", "harel-gemel", "shadow-momentum", "shadow-trend", "net-worth"):
        gross, net = boards["GROSS"].at[pid, "net_return"], boards["NET_FEES"].at[pid, "net_return"]
        assert gross > net, pid
        assert boards["NET_TAX"].at[pid, "value"] <= boards["NET_FEES"].at[pid, "value"] + 1e-6
        assert boards["GROSS"].at[pid, "total_fees_ils"] > 0
    assert boards["NET_FEES"].at["benchmark", "alpha_vs_benchmark"] == 0.0


def test_net_worth_excludes_paper_money_and_converts_to_usd(seeded_shared):
    total = net_worth(seeded_shared)
    parts = sum(portfolio_valuation(seeded_shared, pid).daily["value_ils"].iloc[-1]
                for pid in ("ibi-spark", "harel-gemel"))
    assert total.daily["value_ils"].iloc[-1] == pytest.approx(parts)
    usd = total.series("NET_FEES", "USD")["value"].iloc[-1]
    assert usd == pytest.approx(parts / total.daily["fx"].iloc[-1])
    ils_board, usd_board = leaderboard(seeded_shared, "NET_FEES", "ILS"), leaderboard(seeded_shared, "NET_FEES", "USD")
    assert ils_board.at["benchmark", "net_return"] != pytest.approx(usd_board.at["benchmark", "net_return"])


def test_holdings_weights_and_fee_breakdown(seeded_shared):
    held = holdings(seeded_shared, "ibi-spark")
    assert sum(h["weight"] for h in held["holdings"]) + held["cash_ils"] / held["total_ils"] == pytest.approx(1)
    assert all(h["pnl_net_ils"] <= h["pnl_gross_ils"] for h in held["holdings"])
    assert "FX_SPREAD" in held["fees_by_kind_ils"]


# == ShadowBroker ==============================================================

def test_shadow_order_writes_the_trade_and_its_costs(seeded):
    broker = ShadowBroker("lgbm", name="LightGBM v1", conn=seeded)
    broker.deposit(50_000, at=AT)
    rows = broker.buy("VOO", notional_ils=20_000, at=AT)
    assert [(r["action"], r["asset_ticker"]) for r in rows] == [
        ("BUY", "VOO"), ("FEE", "FX_SPREAD"), ("FEE", "SLIPPAGE")]
    assert rows[0]["commission_ils"] > 0 and rows[0]["portfolio_type"] == "SHADOW"
    spent = 50_000 - broker.cash_ils
    assert 20_000 - rows[0]["price_native"] * rows[0]["fx_rate_usd_ils"] < spent <= 20_000

    again = ShadowBroker("lgbm", conn=seeded)  # state lives in the ledger, not the object
    assert again.positions == {"VOO": rows[0]["quantity"]}
    v = portfolio_valuation(seeded, "lgbm")
    assert v.daily["value_ils"].iloc[-1] == pytest.approx(50_000 - v.daily["fees_ils"].sum())


def test_shadow_target_weights_and_full_exit(seeded):
    broker = ShadowBroker("algo", conn=seeded)
    broker.deposit(100_000, at="2026-06-01T10:00:00")
    broker.target_weights({"VOO": 0.5, "TSM": 0.3}, at="2026-06-01T16:00:00")
    assert set(broker.positions) == {"VOO", "TSM"}
    rows = broker.sell("TSM", at=AT)
    assert rows[0]["action"] == "SELL" and "TSM" not in broker.positions
    assert rows[0]["tax_withheld_ils"] >= 0
    broker.target_weights({}, at=AT)
    assert broker.positions == {}
    assert broker.cash_ils > 0


def test_shadow_rejects_bad_orders(seeded):
    broker = ShadowBroker("algo", conn=seeded)
    broker.deposit(10_000, at=AT)
    with pytest.raises(ValueError, match="before the portfolio's last row"):
        broker.buy("VOO", quantity=1, at="2026-01-05")
    with pytest.raises(LookupError, match="no cached price"):
        broker.buy("NOPE", quantity=1, at=AT)
    with pytest.raises(ValueError, match="only"):
        broker.buy("VOO", quantity=1000, at=AT)
    with pytest.raises(ValueError, match="no TSM position"):
        broker.sell("TSM", at=AT)
    with pytest.raises(ValueError, match="sum to at most 1"):
        broker.target_weights({"VOO": 0.8, "TSM": 0.5}, at=AT)
    with pytest.raises(ValueError, match="not a shadow"):
        ShadowBroker("ibi-spark", conn=seeded)
    assert len(load_ledger(seeded, "algo")) == 1  # nothing half-written


def test_shadow_broker_needs_a_connection():
    with pytest.raises(TypeError):
        ShadowBroker("algo")  # no hidden database: the caller always passes its connection


# == IBI import ================================================================

IBI_CSV = """תאריך,סוג פעולה,סימול,כמות,שער,מטבע,עמלה,מס,סכום
01/06/2026,הפקדה,,,,שקל,,,"20,000"
02/06/2026,קניה,VOO,5,600.5,דולר,5,,
15/09/2026,דיבידנד,VOO,5,1.8,דולר,,8.2,
20/10/2026,מכירה,VOO,2,640,דולר,5,95.5,
"""


def test_ibi_import_hebrew_export(seeded):
    result = importers.import_ibi(seeded, IBI_CSV.encode("utf-8-sig"), "export.csv", "ibi-test", "IBI test")
    assert result.ok and result.inserted == 4 and result.tickers == ["VOO"]
    ledger = load_ledger(seeded, "ibi-test")
    assert list(ledger["action"]) == ["DEPOSIT", "BUY", "DIVIDEND", "SELL"]
    buy = ledger.iloc[1]
    assert (buy["timestamp"], buy["currency"]) == (pd.Timestamp("2026-06-02"), "USD")
    assert buy["commission_ils"] == pytest.approx(5 * buy["fx_rate_usd_ils"])  # USD commission -> ILS
    assert ledger.iloc[0]["notional_ils"] == 20_000 and ledger.iloc[0]["currency"] == "ILS"
    assert ledger.iloc[3]["tax_withheld_ils"] == 95.5
    assert portfolio_valuation(seeded, "ibi-test").positions["VOO"].iloc[-1] == 3

    repeat = importers.import_ibi(seeded, IBI_CSV.encode("cp1255"), "export.csv", "ibi-test")
    assert (repeat.inserted, repeat.duplicates) == (0, 4)


def test_ibi_import_is_all_or_nothing_and_names_the_bad_rows(seeded):
    bad = IBI_CSV + "21/10/2026,שורט,VOO,1,600,דולר,,,\n22/10/2026,קניה,,1,600,דולר,,,\n"
    result = importers.import_ibi(seeded, bad.encode("utf-8"), "export.csv", "ibi-test")
    assert not result.ok and result.inserted == 0
    assert [e.split(":")[0] for e in result.errors] == ["row 6", "row 7"]
    assert load_ledger(seeded, "ibi-test").empty


def test_ibi_import_with_an_explicit_column_mapping(seeded):
    csv = "When;Side;Sym;Units;Px\n2026-06-02;BUY;TSM;3;200\n"
    result = importers.import_ibi(seeded, csv.encode(), "x.csv", "ibi-map", mapping={
        "timestamp": "When", "action": "Side", "ticker": "Sym", "quantity": "Units", "price": "Px"})
    assert result.ok and result.inserted == 1
    with pytest.raises(ValueError, match="not in the file"):
        importers.import_ibi(seeded, csv.encode(), "x.csv", "ibi-map", mapping={"price": "Nope"})


# == provident statements ========================================================

def test_provident_statements_reproduce_the_reported_balances(seeded):
    statements = [
        importers.Statement("2026-01-30", 10_000),  # opening balance
        importers.Statement("2026-02-27", 10_600, deposit=500, management_fee=6, deposit_fee=0),
        importers.Statement("2026-03-31", 11_000, deposit=500, management_fee=6.2, deposit_fee=2.5),
    ]
    result = importers.import_statements(seeded, statements, "gemel-test", "Test fund", "TEST.NAV")
    assert result.ok
    v = portfolio_valuation(seeded, "gemel-test")
    assert v.daily.at[pd.Timestamp("2026-02-27"), "value_ils"] == pytest.approx(10_600)
    assert v.daily["value_ils"].iloc[-1] == pytest.approx(11_000)
    assert v.daily["fees_ils"].sum() == pytest.approx(6 + 6.2 + 2.5)
    assert v.daily["flow_ils"].sum() == pytest.approx(11_000)
    # February: the fund itself earned (10600 - 500 + 6) / 10000 - 1 before fees
    feb = v.returns("GROSS").loc["2026-02-01":"2026-02-28"]
    assert (1 + feb).prod() - 1 == pytest.approx(0.0106)
    assert (v.daily["tax_liability_ils"] == 0).all()

    repeat = importers.import_statements(seeded, statements, "gemel-test", fund_ticker="TEST.NAV")
    assert (repeat.inserted, repeat.duplicates) == (0, 3)


def test_provident_statement_file_with_hebrew_headers():
    frame = pd.DataFrame({"חודש": ["31/01/2026", "28/02/2026"], "יתרה": ["10,000", "10,600"], "הפקדה": ["", "500"]})
    first, second = importers.parse_statements(frame)
    assert (first.balance, first.deposit) == (10_000, 0)
    assert (second.date[:10], second.deposit, second.management_fee) == ("2026-02-28", 500, None)


def test_refresh_fills_the_holes_between_lonely_cached_days(conn, monkeypatch):
    """A statement import caches one price per statement day; the months between are missing too."""
    calls = []

    def download(ticker, start, end, **_):
        calls.append((ticker, start, end))
        index = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1))
        return pd.DataFrame({"Close": [10.0] * len(index)}, index=index)

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=download))
    lonely = pd.to_datetime(["2024-01-31", "2024-02-29"])
    market_cache.store_prices(conn, "VOO", pd.Series([7.0, 8.0], index=lonely))
    market_cache.store_prices(conn, "VOO", pd.Series(9.0, index=pd.bdate_range("2024-03-04", "2024-03-15")))
    market_cache.refresh(conn, ["VOO"], date(2024, 1, 31), date(2024, 3, 15))
    assert [c[1:] for c in calls if c[0] == "VOO"] == [("2024-02-01", "2024-02-29")]
    frame = market_cache.load_prices(conn, ["VOO"])["VOO"]
    assert frame[pd.Timestamp("2024-01-31")] == 7.0 and frame[pd.Timestamp("2024-02-29")] == 8.0  # kept
    assert frame[pd.Timestamp("2024-02-15")] == 10.0

    calls.clear()
    market_cache.refresh(conn, ["VOO"], date(2024, 1, 31), date(2024, 3, 15))
    assert not [c for c in calls if c[0] == "VOO"]  # a long weekend is not a hole
