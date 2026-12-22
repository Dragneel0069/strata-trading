"""Intraday NIFTY 50 signals with separate, time-aligned NFO option premiums."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from .engine import Signals, Simulation


@dataclass(frozen=True, slots=True)
class Premium:
    opening: float
    close: float
    bid: float | None = None
    ask: float | None = None

    def __post_init__(self):
        if not (0 < self.opening <= 1e7 and 0 < self.close <= 1e7):
            raise ValueError("Use positive, finite option premiums.")
        if (self.bid is None) != (self.ask is None) or (
            self.bid is not None and not 0 < self.bid <= self.ask <= 1e7
        ):
            raise ValueError("Check the option bid and ask.")

    @classmethod
    def quote(cls, bid, ask):
        mid = (bid + ask) / 2
        return cls(mid, mid, bid, ask)


@dataclass(slots=True)
class Frame:
    # t is the intraday bar start or the quote time in IST. Only the index drives signals.
    t: str
    close: float
    legs: dict[tuple[int, str], Premium]
    expiry: date
    lot_size: int
    session_end: bool = False
    high: float | None = None
    low: float | None = None
    opening: float | None = None

    def __post_init__(self):
        if self.high is not None or self.low is not None:
            if (
                self.high is None
                or self.low is None
                or not 0 < self.low <= self.close <= self.high <= 1e7
            ):
                raise ValueError("Index high and low must contain the close.")
        if self.opening is not None and not (
            0 < self.opening <= 1e7
            and (self.low is None or self.low <= self.opening <= self.high)
        ):
            raise ValueError("Check the index open against its high and low.")
        if not 0 < self.close <= 1e7 or not 0 < self.lot_size <= 10000:
            raise ValueError("Check the NIFTY 50 close and lot size.")
        if self.t[:10] > self.expiry.isoformat() or not "09:15" <= self.t[11:16] < "15:30":
            raise ValueError(
                "NIFTY observations must be within the 09:15–15:30 IST session and on or before expiry."
            )


def fill_price(raw, buy, slip, tick):
    """Round adverse slippage outwards to a valid premium tick."""
    grid = Decimal(str(tick))
    units = Decimal(str(raw)) * (1 + Decimal(str(slip)) * (1 if buy else -1) / 10000) / grid
    count = units.to_integral_value(rounding=ROUND_CEILING if buy else ROUND_FLOOR)
    return float(max(1, count) * grid)


def charges(cfg, turnover, buy):
    if cfg.cost_model == "bps":
        return turnover * cfg.fee / 10000
    # Estimate for a regular Zerodha options order. See README for schedule and exclusions.
    taxable = 20 + turnover * (0.0003553 + 0.000001)
    return round(taxable * 1.18 + turnover * (0.00003 if buy else 0.0015), 2)


class NiftySimulation(Simulation):
    """Long CE or PE, one side at a time. No naked shorts or rollover."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.session = None
        self.sampled_range = cfg.source == "sample"
        self.has_fill_window = False
        self.next_leg = None
        self.bars_today = 0
        self.wait_neutral = None

    def _order(self, frame, leg, buy, reason, at_close=False):
        cfg = self.cfg
        strike, right = leg
        quote = frame.legs.get(leg)
        meta = dict(
            contract=f"NIFTY {strike} {right}",
            strike=strike,
            right=right,
            expiry=cfg.expiry.isoformat(),
            lots=cfg.lots,
            lot_size=cfg.lot_size,
        )
        if quote is None:
            raise ValueError(f"Missing {strike} {right} premium at {frame.t} IST.")
        raw = (quote.ask if buy else quote.bid) or (quote.close if at_close else quote.opening)
        price = fill_price(raw, buy, cfg.slip, cfg.tick_size)
        qty = cfg.lots * cfg.lot_size
        turnover = price * qty
        fee = charges(cfg, turnover, buy)
        if buy:
            if turnover + fee > self.cash * cfg.allocation / 100:
                self.events.append(
                    dict(
                        t=frame.t,
                        side="Skip",
                        price=price,
                        qty=0,
                        fee=0,
                        reason="Insufficient allocated cash",
                        **meta,
                    )
                )
                self.wait_neutral = right
                return
            self.cash -= turnover + fee
            self.position = dict(entry=frame.t, buy=price, qty=qty, entry_fee=fee, **meta)
        else:
            p = self.position
            assert (p["strike"], p["right"]) == leg
            self.cash += turnover - fee
            cost = p["buy"] * qty + p["entry_fee"]
            net = turnover - fee - cost
            self.trades.append(
                dict(
                    **p,
                    exit=frame.t,
                    sell=price,
                    fee=p["entry_fee"] + fee,
                    pnl=net,
                    pct=100 * net / cost,
                    reason=reason,
                )
            )
            self.wins += int(net > 0)
            self.gains += max(net, 0)
            self.losses += max(-net, 0)
            self.position = None
        self.fees += fee
        self.events.append(
            dict(
                t=frame.t,
                side="Buy" if buy else "Sell",
                price=price,
                qty=qty,
                fee=fee,
                reason=reason,
                **meta,
            )
        )

    def _held(self):
        return self.position["strike"], self.position["right"]

    def advance(self, bar: Frame, *, final=False):
        c = self.cfg
        if bar.expiry != c.expiry or bar.lot_size != c.lot_size:
            raise ValueError("Contract expiry or lot size changed during replay.")
        if self.session != bar.t[:10]:
            if self.position:
                raise ValueError(
                    "Session ended without an exit quote. Reset before starting another day."
                )
            self.session = bar.t[:10]
            self.pending = self.next_leg = self.wait_neutral = None
            self.signals = Signals(c)
            self.bars_today = 0
        self.bars_today += 1
        if bar.high is None:
            self.sampled_range = True
        self.first_price = self.first_price or bar.close
        cutoff = bar.t[11:16] >= c.square_off
        end = final or bar.session_end
        # A decision needs one later observation eligible for an entry.
        if not cutoff and not end and self.signals.value is not None:
            self.has_fill_window = True
        # Execute the previous signal using only the current open or executable quote.
        if self.position and (cutoff or self.pending):
            self._order(bar, self._held(), False, "Intraday cutoff" if cutoff else self.pending[1])
        if self.next_leg and not cutoff and not end and not self.halted:
            self._order(bar, self.next_leg, True, self.pending[1])
        self.next_leg = self.pending = None
        self.exposed += int(self.position is not None)
        if end and self.position:
            self._order(bar, self._held(), False, "Last available close", at_close=True)
        held = self.position
        mark = 0
        if held:
            q = bar.legs.get(self._held())
            if q is None:
                raise ValueError("Missing option premium while a position was open.")
            mark = q.bid or q.close
        self.equity = self.cash + (held["qty"] * mark if held else 0)
        self.peak = max(self.peak, self.equity)
        dd = (self.equity / self.peak - 1) * 100
        self.drawdown = min(self.drawdown, dd)
        if dd <= -c.loss_limit + 1e-10:
            self.halted = True
        vote = self.signals.update(bar)
        if c.strategy == "ema" and self.signals.value == 0:
            vote = 0
        direction = "CE" if vote > 0 else "PE" if vote < 0 else None
        if direction and direction != self.wait_neutral:
            self.wait_neutral = None
        if not cutoff and not end:
            reason = None
            if held:
                change = (mark / held["buy"] - 1) * 100
                if self.halted:
                    reason = "Drawdown limit"
                elif c.stop and change <= -c.stop + 1e-10:
                    reason = "Premium stop"
                elif c.target and change >= c.target - 1e-10:
                    reason = "Premium target"
            if reason:
                self.pending = ("Sell " + held["right"], reason)
                self.wait_neutral = held["right"]
            elif (
                held
                and not direction
                and (flat := self.signals.exit_reason(1 if held["right"] == "CE" else -1))
            ):
                self.pending = ("Sell " + held["right"], flat)
            elif direction and (not held or held["right"] != direction):
                allowed = c.direction in ("both", direction)
                if allowed and direction != self.wait_neutral and not self.halted:
                    # Lock the nearest 50-point strike when the signal is observed.
                    strike = int((bar.close + 25) // 50) * 50 if c.selection == "atm" else c.strike
                    if (strike, direction) not in bar.legs:
                        raise ValueError(
                            f"No {strike} {direction} at {bar.t} IST. Select a fixed strike or import more strikes."
                        )
                    self.next_leg = (strike, direction)
                    self.pending = (
                        ("Switch to " if held else "Buy ") + direction,
                        "Bullish index" if vote > 0 else "Bearish index",
                    )
                elif held:
                    self.pending = ("Sell " + held["right"], "Index reversal")
        selected = (
            self._held()[0]
            if self.position
            else (int((bar.close + 25) // 50) * 50 if c.selection == "atm" else c.strike)
        )
        ce, pe = (bar.legs.get((selected, side)) for side in ("CE", "PE"))
        self.curve.append(
            [
                bar.t,
                self.equity,
                c.capital * bar.close / self.first_price,
                dd,
                bar.opening,
                bar.high,
                bar.low,
                bar.close,
                self.signals.value,
                selected,
                ce.close if ce else None,
                pe.close if pe else None,
            ]
        )

    def result(self):
        return dict(
            **super().result(),
            bars_today=self.bars_today,
            sampled_range=self.sampled_range,
            has_fill_window=self.has_fill_window,
        )
