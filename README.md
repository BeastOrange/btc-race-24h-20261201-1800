[![Competition Badge](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/c/btc-race-24h-20261201-1800)
[![Rank Badge](https://make.fun/badge/btc-race-24h-20261201-1800/BeastOrange/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/c/btc-race-24h-20261201-1800)
[![Reward Badge](https://make.fun/badge/btc-race-24h-20261201-1800/BeastOrange/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/c/btc-race-24h-20261201-1800)

# btc-race-24h-20261201-1800

A long-only cbBTC/USDC trading bot in Python 3.13 (`main.py`) for the make.fun competition [btc-race-24h-20261201-1800](https://make.fun/c/btc-race-24h-20261201-1800). It trades 1-minute on-chain Orca Whirlpool bars starting with 1,000 USDC of paper money (simulation only).

## Strategy

**Regime-Adaptive RSI & EMA-Deviation Dip-Confirmation Scalper** (`AdaptiveDipScalper` in `main.py`):

1. **Cost-Aware Slice Sizing & Bounce Confirmation**:
   - Trades in `120 USDC` base slices (`162 USDC` on strong RSI + EMA confluence, up to `8` concurrent tranches and `98%` max portfolio weight) to keep constant-product pool impact around `1.2–1.7 bps` per leg (`~14.5–15.5 bps` total round-trip cost including 8 bps swap fees and 4 bps modelled slippage).
   - Requires positive 1-bar bounce confirmation (`r1 >= +0.1 bps`) to avoid catching falling knives during negative 1-minute return continuation.

2. **Two Entry Modes**:
   - **Mean-Reversion Dip (`mr`)**: Enters when `r1 >= +0.1 bps` and any of `RSI(7) <= 33`, `close <= EMA(20) - 14 bps`, or 3-bar return `r3 <= -15 bps`.
   - **Quiet-Uptrend Pullback (`pb`)**: When recent fill pace drops below `10` fills in `90` bars while `EMA(12) >= EMA(50) + 4 bps` and `EMA(50)` 15-bar slope `>= +2 bps`, buys a `120 USDC` pullback slice when price pulls back `>= 1.2 * vol_30m` from its 12-bar high with `RSI(7) <= 55` and `r1 >= +0.1 bps`.

3. **Slice-Level Exits & Regime Risk Management**:
   - Tracks each filled buy independently with entry price, entry mode (`mr` / `pb`), and peak close since entry, reconciled every bar against `state.positions`.
   - **Take-Profit & Trailing Profit Lock**: `+130 bps` TP / `+60 bps` trail trigger with `-15 bps` pullback (`mr`); `+100 bps` TP / `+50 bps` trail trigger with `-12 bps` pullback (`pb`).
   - **Overbought Exit**: `RSI(7) >= 85` with tranche gain `>= +50 bps`.
   - **Regime-Aware Stop-Loss**: `-180 bps` in normal/uptrend regimes, tightened to `-110 bps` in sustained macro bear regimes (`EMA(12) <= EMA(50) - 18 bps` and `EMA(50)` 15-bar slope `<= -2 bps`).
   - **Protocol & Determinism Guards**: `state.warming_up` guard, `1`-bar buy cooldown, minimum-notional dust protection, zero wall-clock reads, and zero randomness.

## Final Parameters (`CFG` in `main.py`)

| Parameter | Value | Description |
| --- | --- | --- |
| `base_slice_usdc` | `120` | Base slice notional (USDC) |
| `strong_confluence_mult` | `1.35` | Size multiplier when `RSI(7) <= 33` and `EMA(20)` dev `<= -14 bps` |
| `max_slices` | `8` | Maximum concurrent open tranches |
| `ema_fast_period` / `ema_mid_period` / `ema_slow_period` | `12 / 20 / 50` | EMA periods (1m bars) |
| `rsi_period` / `rsi_oversold` / `ob_exit_rsi` | `7 / 33 / 85` | Wilder RSI(7) entry and overbought exit levels |
| `ema_mid_dev_bps` / `dip3_bps` / `confirm_min_bps` | `14 / 15 / 0.1` | Mean-reversion dip thresholds & 1-bar bounce confirmation (bps) |
| `up_trend_min_bps` / `slow_slope_min_bps` / `pullback_vol_mult` | `4 / 2 / 1.2` | Uptrend pullback regime filter & volatility-scaled depth |
| `pace_window_bars` / `pace_target_fills` | `90 / 10` | Quiet-uptrend trade-pace stabilizer |
| `mr_take_profit_bps` / `mr_trail_trigger_bps` / `mr_trail_drop_bps` | `130 / 60 / 15` | Mean-reversion profit target & trailing lock (bps) |
| `pb_take_profit_bps` / `pb_trail_trigger_bps` / `pb_trail_drop_bps` | `100 / 50 / 12` | Pullback profit target & trailing lock (bps) |
| `ob_exit_min_gain_bps` | `50` | Minimum tranche gain (bps) for RSI overbought exit |
| `normal_stop_loss_bps` / `bear_stop_loss_bps` | `180 / 110` | Normal vs macro-bear tranche stop-loss (bps) |
| `bear_trend_bps` / `bear_slope_bps` | `18 / 2` | Macro-bear EMA spread & slow-slope thresholds (bps) |
| `buy_cooldown_bars` / `max_position_weight_bps` | `1 / 9800` | Buy cooldown & max portfolio weight |

## Dev-Window Backtest Result

Validated via our exact integer-arithmetic replay simulator (`agent-fun/bars-replay/v1`, cross-validated to `0.000000 USDC` against the official grader) on the 1,440-bar dev window (`python3 -P -s main.py`, `PYTHONHASHSEED=0`):

- **Net PnL**: `+26.922026 USDC` (`+26,922,026` micro-USDC, `+2.692%` return)
- **Net PnL (2x fees)**: `+20.265168 USDC`
- **Trades**: `117` (`0` rejected)
- **Round Trips**: `9` (`7` wins, `77.78%` win rate)
- **Max Drawdown**: `1.4869%` (`0.014869152`)
- **Fees Paid**: `6.640925 USDC`
- **Determinism**: Byte-identical across repeated runs (`action_log_sha256`: `56c03aa8399a1837eed7be9efb3b3547d050836b44cb787110417ab6e21dfb20`)

## Files

- `main.py` — bot entrypoint (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — kit `bars-replay/v1` SDK shim (unmodified)
- `LICENSE` — repository license
- `.makefun/owner.json` — entrant wallet claim file
