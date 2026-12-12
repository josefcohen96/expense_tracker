"""Static configuration: enums, cost and tax models, well-known tickers."""
from __future__ import annotations

from dataclasses import dataclass

PORTFOLIO_TYPES = ("REAL", "PROVIDENT", "SHADOW")
ACTIONS = ("BUY", "SELL", "DEPOSIT", "WITHDRAWAL", "FEE", "DIVIDEND")
CURRENCIES = ("USD", "ILS")

FX_TICKER = "USDILS=X"  # ILS per 1 USD
BENCHMARK_TICKER = "^GSPC"  # S&P 500 price index, quoted in USD
CASH_TICKER = "CASH"

# asset_ticker labels used on FEE rows, so every friction is its own ledger line
FEE_FX_SPREAD = "FX_SPREAD"
FEE_SLIPPAGE = "SLIPPAGE"
FEE_MANAGEMENT = "MGMT_FEE"
FEE_DEPOSIT = "DEPOSIT_FEE"

TRUTH_MODES = ("GROSS", "NET_FEES", "NET_TAX")
TRADING_DAYS = 252


@dataclass(frozen=True)
class CostModel:
    """Frictions applied to every executed trade, real-import or simulated."""

    commission_pct: float = 0.0008  # of trade notional
    commission_min_usd: float = 5.0  # floor for a USD-quoted trade
    commission_min_ils: float = 3.0  # floor for an ILS-quoted trade
    fx_spread_pct: float = 0.007  # cost of converting ILS<->USD, of notional (IBI: 0.7% under $15,000)
    slippage_bps: float = 0.0  # paper-trading fill slippage, of notional

    def commission_ils(self, notional_native: float, currency: str, fx: float) -> float:
        if notional_native <= 0:
            return 0.0
        if currency == "USD":
            return max(notional_native * self.commission_pct, self.commission_min_usd) * fx
        return max(notional_native * self.commission_pct, self.commission_min_ils)


@dataclass(frozen=True)
class TaxModel:
    """Israeli capital gains tax on the *real* gain.

    A USD-quoted security is indexed to the USD/ILS rate, an ILS-quoted one to
    the CPI: only the gain beyond the index move is taxed. With no CPI given
    (the app keeps none), an ILS-quoted asset is taxed on its nominal gain.

    Modelling assumptions (verify against your own tax advice):
    - the inflationary amount is never negative (a falling index does not
      enlarge the taxable gain beyond the nominal ILS gain);
    - indexation can shrink a gain to zero but never turns it into a loss;
    - a nominal loss is taken as is, and offsets gains inside the portfolio.
    """

    rate: float = 0.25
    deferred: bool = False  # provident funds: no liability layer while invested
    dividend_withholding: float = 0.25


IBI_COSTS = CostModel()
SHADOW_COSTS = CostModel(slippage_bps=5.0)
TAXABLE = TaxModel()
TAX_DEFERRED = TaxModel(deferred=True)


@dataclass(frozen=True)
class ProvidentFees:
    management_fee_pct: float = 0.007  # p.a., from the accumulated balance
    deposit_fee_pct: float = 0.005  # of every deposit
