"""Regime-adaptive dip scalper for cbBTC/USDC (agent-fun/bars-replay/v1)."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
import sys
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars


CFG: dict[str, Any] = {
    "base_slice_usdc": 120,
    "strong_confluence_mult": 1.35,
    "max_slices": 8,
    "ema_fast_period": 12,
    "ema_mid_period": 20,
    "ema_slow_period": 50,
    "rsi_period": 7,
    "rsi_oversold": 33,
    "ema_mid_dev_bps": 14,
    "dip3_bps": 15,
    "confirm_min_bps": 0.1,
    "up_trend_min_bps": 4,
    "slow_slope_lookback": 15,
    "slow_slope_min_bps": 2,
    "pullback_lookback": 12,
    "pullback_vol_mult": 1.2,
    "pullback_max_rsi": 55,
    "pace_window_bars": 90,
    "pace_target_fills": 10,
    "mr_take_profit_bps": 130,
    "mr_trail_trigger_bps": 60,
    "mr_trail_drop_bps": 15,
    "pb_take_profit_bps": 100,
    "pb_trail_trigger_bps": 50,
    "pb_trail_drop_bps": 12,
    "ob_exit_rsi": 85,
    "ob_exit_min_gain_bps": 50,
    "normal_stop_loss_bps": 180,
    "bear_trend_bps": 18,
    "bear_slope_bps": 2,
    "bear_stop_loss_bps": 110,
    "buy_cooldown_bars": 1,
    "max_position_weight_bps": 9800,
    "slippage_buffer_bps": 65,
}


@dataclass
class Slice:
    """An independently tracked open entry tranche."""

    qty: int
    entry_price: float
    entry_bar: int
    peak_price: float
    mode: str


class AdaptiveDipScalper:
    """Regime-adaptive RSI & EMA-deviation dip-confirmation scalper."""

    def __init__(self) -> None:
        self.symbol = "CBBTC"
        self.slices: list[Slice] = []
        self.closes: list[float] = []
        self.rets1m_bps: list[float] = []
        self.fill_bars: list[int] = []
        self.ema_fast = 0.0
        self.ema_mid = 0.0
        self.ema_slow = 0.0
        self.ema_slow_history: list[float] = []
        self.avg_gain = 0.0
        self.avg_loss = 0.0
        self.rsi = 50.0
        self.last_buy_bar = -999
        self.pending_orders: dict[str, str] = {}

    def on_hello(self, state: makefun_bars.BarsState) -> None:
        symbols = state.hello.get("symbols") or []
        if symbols:
            self.symbol = symbols[0]["symbol"]

    def on_batch(self, state: makefun_bars.BarsState, batch: dict[str, Any]) -> list[dict[str, Any]]:
        bar = state.latest.get(self.symbol)
        if bar is None:
            return []

        close_int = int(bar["c"])
        close_num = float(close_int)

        self._update_indicators(close_num)
        self._reconcile_fills(state, batch, close_num)

        for s in self.slices:
            if close_num > s.peak_price:
                s.peak_price = close_num

        if state.warming_up:
            return []
        if len(self.closes) < 16:
            return []

        vol_bps = self._rolling_vol_bps(30)
        r1 = self.rets1m_bps[-1] if self.rets1m_bps else 0.0
        r3 = (close_num / self.closes[-4] - 1.0) * 10000.0
        dev_mid_bps = (close_num / self.ema_mid - 1.0) * 10000.0
        trend_bps = (self.ema_fast / self.ema_slow - 1.0) * 10000.0
        lb = CFG["slow_slope_lookback"]
        if len(self.ema_slow_history) > lb:
            slow_slope_bps = (self.ema_slow / self.ema_slow_history[-1 - lb] - 1.0) * 10000.0
        else:
            slow_slope_bps = 0.0

        macro_bear = trend_bps <= -CFG["bear_trend_bps"] and slow_slope_bps <= -CFG["bear_slope_bps"]
        active_stop_bps = CFG["bear_stop_loss_bps"] if macro_bear else CFG["normal_stop_loss_bps"]

        exit_order = self._check_exits(state, close_int, close_num, active_stop_bps)
        if exit_order is not None:
            return [exit_order]

        entry_order = self._check_entries(
            state,
            close_int,
            close_num,
            vol_bps,
            r1,
            r3,
            dev_mid_bps,
            trend_bps,
            slow_slope_bps,
        )
        if entry_order is not None:
            return [entry_order]

        return []

    def _update_indicators(self, close_num: float) -> None:
        self.closes.append(close_num)
        n = len(self.closes)
        if n == 1:
            self.ema_fast = close_num
            self.ema_mid = close_num
            self.ema_slow = close_num
        else:
            af = 2.0 / (CFG["ema_fast_period"] + 1)
            am = 2.0 / (CFG["ema_mid_period"] + 1)
            as_ = 2.0 / (CFG["ema_slow_period"] + 1)
            self.ema_fast = close_num * af + self.ema_fast * (1.0 - af)
            self.ema_mid = close_num * am + self.ema_mid * (1.0 - am)
            self.ema_slow = close_num * as_ + self.ema_slow * (1.0 - as_)

            prev_close = self.closes[-2]
            self.rets1m_bps.append((close_num / prev_close - 1.0) * 10000.0)

            chg = close_num - prev_close
            gain = chg if chg > 0.0 else 0.0
            loss = -chg if chg < 0.0 else 0.0
            rp = CFG["rsi_period"]
            if n <= rp + 1:
                self.avg_gain += gain / rp
                self.avg_loss += loss / rp
                if n == rp + 1:
                    self.rsi = 100.0 if self.avg_loss == 0.0 else 100.0 - 100.0 / (1.0 + self.avg_gain / self.avg_loss)
            else:
                self.avg_gain = (self.avg_gain * (rp - 1) + gain) / rp
                self.avg_loss = (self.avg_loss * (rp - 1) + loss) / rp
                self.rsi = 100.0 if self.avg_loss == 0.0 else 100.0 - 100.0 / (1.0 + self.avg_gain / self.avg_loss)

        self.ema_slow_history.append(self.ema_slow)

    def _reconcile_fills(self, state: makefun_bars.BarsState, batch: dict[str, Any], close_num: float) -> None:
        for fill in batch["fills"]:
            mode = self.pending_orders.pop(fill["client_id"], "mr")
            if fill["symbol"] != self.symbol or fill["status"] != "filled":
                continue

            self.fill_bars.append(state.seq)
            fill_qty = int(fill["qty"])
            if fill["side"] == "buy":
                self.slices.append(
                    Slice(
                        qty=fill_qty,
                        entry_price=float(int(fill["price"])),
                        entry_bar=state.seq,
                        peak_price=close_num,
                        mode=mode,
                    )
                )
            else:
                rem = fill_qty
                next_slices: list[Slice] = []
                for s in self.slices:
                    if rem <= 0:
                        next_slices.append(s)
                    elif s.qty <= rem:
                        rem -= s.qty
                    else:
                        next_slices.append(Slice(s.qty - rem, s.entry_price, s.entry_bar, s.peak_price, s.mode))
                        rem = 0
                self.slices = next_slices

        self.pending_orders.clear()

        held = state.positions.get(self.symbol)
        actual_qty = held.qty if held is not None else 0
        slice_qty_sum = sum(s.qty for s in self.slices)
        if actual_qty == 0:
            self.slices = []
        elif slice_qty_sum != actual_qty:
            if not self.slices:
                self.slices.append(Slice(actual_qty, close_num, state.seq, close_num, "mr"))
            elif slice_qty_sum > actual_qty:
                excess = slice_qty_sum - actual_qty
                adjusted: list[Slice] = []
                for s in self.slices:
                    if excess <= 0:
                        adjusted.append(s)
                    elif s.qty <= excess:
                        excess -= s.qty
                    else:
                        adjusted.append(Slice(s.qty - excess, s.entry_price, s.entry_bar, s.peak_price, s.mode))
                        excess = 0
                self.slices = adjusted
            else:
                self.slices[-1].qty += actual_qty - slice_qty_sum

    def _rolling_vol_bps(self, window: int) -> float:
        start = max(0, len(self.rets1m_bps) - window)
        length = len(self.rets1m_bps) - start
        if length < 2:
            return 5.0
        sub = self.rets1m_bps[start:]
        mean = sum(sub) / length
        sq = sum((x - mean) ** 2 for x in sub)
        return max(4.0, math.sqrt(sq / length))

    def _check_exits(
        self,
        state: makefun_bars.BarsState,
        close_int: int,
        close_num: float,
        active_stop_bps: int,
    ) -> dict[str, Any] | None:
        held = state.positions.get(self.symbol)
        total_qty = held.qty if held is not None else 0
        if total_qty <= 0 or not self.slices:
            return None

        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        sym_info = state.symbols.get(self.symbol)
        if sym_info is None:
            return None

        for s in self.slices:
            gain_bps = (close_num / s.entry_price - 1.0) * 10000.0
            peak_gain_bps = (s.peak_price / s.entry_price - 1.0) * 10000.0
            trail_drop_bps = (close_num / s.peak_price - 1.0) * 10000.0

            tp_bps = CFG["pb_take_profit_bps"] if s.mode == "pb" else CFG["mr_take_profit_bps"]
            trail_trig_bps = CFG["pb_trail_trigger_bps"] if s.mode == "pb" else CFG["mr_trail_trigger_bps"]
            trail_drop_limit = CFG["pb_trail_drop_bps"] if s.mode == "pb" else CFG["mr_trail_drop_bps"]

            hit_tp = gain_bps >= tp_bps
            hit_trail = peak_gain_bps >= trail_trig_bps and trail_drop_bps <= -trail_drop_limit
            hit_overbought = self.rsi >= CFG["ob_exit_rsi"] and gain_bps >= CFG["ob_exit_min_gain_bps"]
            hit_stop = gain_bps <= -active_stop_bps

            if not (hit_tp or hit_trail or hit_overbought or hit_stop):
                continue

            sell_qty = min(s.qty, total_qty)
            est_val = state.value(self.symbol, sell_qty, close_int)
            if est_val < min_notional:
                if len(self.slices) == 1:
                    sell_qty = total_qty
                else:
                    quote_scale = 10 ** int(state.hello["capital"]["quote_scale"])
                    scale_factor = 10 ** (int(sym_info["qty_scale"]) + int(sym_info["price_scale"]))
                    target_quote = (min_notional * 102) // 100
                    sell_qty = min(total_qty, (target_quote * scale_factor) // (close_int * quote_scale))

            remaining_qty = total_qty - sell_qty
            if remaining_qty > 0 and state.value(self.symbol, remaining_qty, close_int) < min_notional:
                sell_qty = total_qty

            if sell_qty <= 0:
                continue

            sell_val = state.value(self.symbol, sell_qty, close_int)
            impact = state.impact_bps(self.symbol, sell_val)
            impact_bps = 5 if impact is None else impact
            max_slip = min(200, max(40, CFG["slippage_buffer_bps"] + int(state.hello["fees"]["slippage_bps"]) + impact_bps))
            return {
                "side": "sell",
                "symbol": self.symbol,
                "qty": sell_qty,
                "max_slippage_bps": max_slip,
                "client_id": state.client_id(),
            }

        return None

    def _check_entries(
        self,
        state: makefun_bars.BarsState,
        close_int: int,
        close_num: float,
        vol_bps: float,
        r1: float,
        r3: float,
        dev_mid_bps: float,
        trend_bps: float,
        slow_slope_bps: float,
    ) -> dict[str, Any] | None:
        if state.seq - self.last_buy_bar < CFG["buy_cooldown_bars"]:
            return None
        if len(self.slices) >= CFG["max_slices"]:
            return None
        if r1 < CFG["confirm_min_bps"]:
            return None

        cond_rsi = self.rsi <= CFG["rsi_oversold"]
        cond_dev = dev_mid_bps <= -CFG["ema_mid_dev_bps"]
        cond_dip3 = r3 <= -CFG["dip3_bps"]

        recent_fills = 0
        for fb in reversed(self.fill_bars):
            if state.seq - fb <= CFG["pace_window_bars"]:
                recent_fills += 1
            else:
                break
        quiet_mode = len(self.closes) >= 30 and recent_fills < CFG["pace_target_fills"]

        pb_start = max(0, len(self.closes) - CFG["pullback_lookback"])
        hi_recent = max(self.closes[pb_start:])
        dd_recent_bps = (close_num / hi_recent - 1.0) * 10000.0
        strong_uptrend = trend_bps >= CFG["up_trend_min_bps"] and slow_slope_bps >= CFG["slow_slope_min_bps"]
        cond_up_pb = (
            strong_uptrend
            and quiet_mode
            and dd_recent_bps <= -CFG["pullback_vol_mult"] * vol_bps
            and self.rsi <= CFG["pullback_max_rsi"]
        )

        if not (cond_rsi or cond_dev or cond_dip3 or cond_up_pb):
            return None

        is_strong = cond_rsi and cond_dev
        target_usdc = (
            round(CFG["base_slice_usdc"] * CFG["strong_confluence_mult"])
            if is_strong
            else CFG["base_slice_usdc"]
        )

        quote_unit = 10 ** int(state.hello["capital"]["quote_scale"])
        notional = target_usdc * quote_unit
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        if notional < min_notional or state.cash < notional:
            return None

        max_pos_val = (state.equity * CFG["max_position_weight_bps"]) // makefun_bars.BPS
        held = state.positions.get(self.symbol)
        cur_qty = held.qty if held is not None else 0
        cur_val = state.value(self.symbol, cur_qty, close_int)
        if cur_val + notional > max_pos_val or state.weight_room(self.symbol) < notional:
            return None

        mode = "mr" if (cond_rsi or cond_dev or cond_dip3) else "pb"
        impact = state.impact_bps(self.symbol, notional)
        impact_bps = 5 if impact is None else impact
        max_slip = min(200, max(40, CFG["slippage_buffer_bps"] + int(state.hello["fees"]["slippage_bps"]) + impact_bps))
        client_id = state.client_id()
        self.pending_orders[client_id] = mode
        self.last_buy_bar = state.seq

        return {
            "side": "buy",
            "symbol": self.symbol,
            "notional_quote_units": notional,
            "max_slippage_bps": max_slip,
            "client_id": client_id,
        }


def main() -> None:
    bot = AdaptiveDipScalper()
    makefun_bars.run(bot.on_batch, on_hello=bot.on_hello)


if __name__ == "__main__":
    main()
