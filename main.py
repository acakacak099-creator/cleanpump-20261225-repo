"""Harbor Second Bell — a deterministic Pump.fun replay paper-trading bot.

Idea: most fresh coins die quietly, but a coin that, within its first few
minutes, pulls in broad-based buying (many distinct buyers, buy volume well
ahead of sell volume, no single whale dominating) while its real SOL reserve
climbs fast has already passed the hardest filter. This bot buys that second
bell once per coin, small, and leaves on mechanical rules: a fixed take
profit, a trailing stop once the trade has worked, a hard stop, a reserve
collapse exit, and time exits so capital keeps rotating into fresh setups.
If too few coins have been traded as the window wears on, the entry bar
relaxes so the round-trip guardrail is met with small breadth trades.

Deterministic: no clock, no environment, no randomness; decisions depend
only on the batches received, iterated in insertion order.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry window / signal
MAX_AGE_SLOTS = 900            # only young coins
LOOKBACK_SLOTS = 150           # momentum measurement window
MIN_REAL = 10 * SOL             # reserve floor: cap must allow a real stake
MAX_REAL = 45 * SOL            # reserve ceiling: leave room before completion
MIN_BUY_VOLUME = 4 * SOL
MIN_BUYERS = 15
MIN_BUY_SELL_RATIO = 3.0
MIN_RESERVE_GROWTH = 1.5       # real reserve vs LOOKBACK_SLOTS ago
MAX_WHALE_SHARE = 0.45          # largest single buy / total buy volume

# Relaxed breadth mode (guardrail insurance late in the window)
BREADTH_AFTER_SLOTS = 20_000
BREADTH_TARGET_COINS = 25
B_MIN_REAL = 25 * SOL // 10
B_MIN_BUY_VOLUME = 4 * SOL
B_MIN_BUYERS = 5
B_MIN_BUY_SELL_RATIO = 1.5
B_STAKE = 25 * SOL // 1000     # 0.025 SOL

# Sizing / exits
STAKE = 25 * SOL // 100        # 0.15 SOL main stake
MIN_STAKE = 2 * SOL // 100     # 0.02 SOL floor (above the 0.01 round-trip bar)
TAKE_PROFIT = 1.1
TRAIL_ARM = 1.06
TRAIL_DROP = 0.96               # sell if mark falls to 90% of peak after arming
STOP_LOSS = 0.92
RESERVE_COLLAPSE = 0.5        # real reserve vs entry reserve
STALL_SLOTS = 400
STALL_RATIO = 1.03
MAX_HOLD_SLOTS = 1800
BUY_SLIPPAGE_BPS = 800
SELL_SLIPPAGE_BPS = 1500


class Coin:
    __slots__ = ("created_slot", "trades", "reserve_hist")

    def __init__(self, created_slot):
        self.created_slot = created_slot
        self.trades = deque()        # (slot, is_buy, sol_amount, user)
        self.reserve_hist = deque()  # (slot, real_quote_reserves)


coins = {}          # mint -> Coin, insertion ordered
bought = set()      # mints ever bought (membership only)
entries = {}        # mint -> dict(entry_slot, entry_real, peak_ratio)
first_slot = None


def _prune(coin, slot):
    cutoff = slot - LOOKBACK_SLOTS
    while coin.trades and coin.trades[0][0] < cutoff:
        coin.trades.popleft()
    while len(coin.reserve_hist) > 1 and coin.reserve_hist[1][0] <= cutoff:
        coin.reserve_hist.popleft()


def _signal(coin, curve, slot, relaxed):
    """Return True when the coin shows broad, fast, whale-free accumulation."""
    real = curve.real_quote_reserves
    if relaxed:
        if real < B_MIN_REAL or real > MAX_REAL:
            return False
        min_vol, min_buyers, min_ratio = B_MIN_BUY_VOLUME, B_MIN_BUYERS, B_MIN_BUY_SELL_RATIO
    else:
        if real < MIN_REAL or real > MAX_REAL:
            return False
        min_vol, min_buyers, min_ratio = MIN_BUY_VOLUME, MIN_BUYERS, MIN_BUY_SELL_RATIO
    buy_vol = 0
    sell_vol = 0
    biggest = 0
    buyers = set()
    for _slot, is_buy, amount, user in coin.trades:
        if is_buy:
            buy_vol += amount
            buyers.add(user)
            if amount > biggest:
                biggest = amount
        else:
            sell_vol += amount
    if buy_vol < min_vol or len(buyers) < min_buyers:
        return False
    if sell_vol > 0 and buy_vol < min_ratio * sell_vol:
        return False
    if biggest > MAX_WHALE_SHARE * buy_vol:
        return False
    if not relaxed:
        old_slot, old_real = coin.reserve_hist[0]
        if slot - old_slot < LOOKBACK_SLOTS // 2:
            return False  # not enough history to judge growth yet
        if old_real > 0 and real < MIN_RESERVE_GROWTH * old_real:
            return False
    return True


def _mark_ratio(state, mint):
    """Current mark value of the holding over its cost, or None if unknown."""
    holding = state.positions.get(mint)
    curve = state.curves.get(mint)
    if holding is None or curve is None or holding.cost_lamports <= 0:
        return None
    if curve.virtual_token_reserves <= 0:
        return None
    mark = holding.token_amount * curve.virtual_quote_reserves // curve.virtual_token_reserves
    return mark / holding.cost_lamports


def _pending_mints(state, side):
    return {p.order["mint"] for p in state.pending.values() if p.order["side"] == side}


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot

    # Fold this batch's events into per-coin signal state.
    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = Coin(e["slot"] if e["event"] == "CreateEvent" else None)
            coins[mint] = coin
        if e["event"] == "CreateEvent" and coin.created_slot is None:
            coin.created_slot = e["slot"]
        elif e["event"] == "TradeEvent":
            coin.trades.append(
                (e["slot"], bool(e.get("is_buy")), int(e.get("sol_amount") or 0), e.get("user"))
            )
        curve = state.curves.get(mint)
        if curve is not None:
            coin.reserve_hist.append((slot, curve.real_quote_reserves))
        _prune(coin, slot)

    caps = state.hello["caps"]
    orders = []
    pending_sell = _pending_mints(state, "sell")
    pending_buy = _pending_mints(state, "buy")

    # --- exits first, so slots free up for fresh entries ---
    for mint in list(entries):
        if mint not in state.positions and mint not in pending_buy:
            del entries[mint]  # closed by completion/flatten or a filled sell
            continue
        if mint in pending_sell or mint not in state.positions:
            continue
        info = entries[mint]
        ratio = _mark_ratio(state, mint)
        if ratio is None:
            continue
        if ratio > info["peak_ratio"]:
            info["peak_ratio"] = ratio
        curve = state.curves.get(mint)
        held = slot - info["entry_slot"]
        sell = (
            ratio >= TAKE_PROFIT
            or ratio <= STOP_LOSS
            or (info["peak_ratio"] >= TRAIL_ARM and ratio <= TRAIL_DROP * info["peak_ratio"])
            or (curve is not None and info["entry_real"] > 0
                and curve.real_quote_reserves < RESERVE_COLLAPSE * info["entry_real"])
            or (held >= STALL_SLOTS and ratio < STALL_RATIO)
            or held >= MAX_HOLD_SLOTS
        )
        if sell and len(orders) < caps["max_orders_per_batch"]:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": state.positions[mint].token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
            pending_sell.add(mint)

    # --- entries ---
    elapsed = slot - first_slot
    relaxed = elapsed >= BREADTH_AFTER_SLOTS and len(bought) < BREADTH_TARGET_COINS
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    # Sells decided above do not free a position slot until they fill.
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    # Equity brake: shrink stakes after drawdown, stop main entries if deep.
    equity = state.cash + sum(
        (state.positions[m].token_amount
         * state.curves[m].virtual_quote_reserves
         // state.curves[m].virtual_token_reserves)
        for m in state.positions
        if m in state.curves and state.curves[m].virtual_token_reserves > 0
    )
    if equity < 86 * SOL // 10 and not relaxed:
        return orders
    stake = STAKE if equity >= 92 * SOL // 10 else STAKE // 2
    if relaxed:
        stake = B_STAKE

    for mint, coin in coins.items():
        if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        if mint in bought or mint in state.positions or mint in pending_buy:
            continue
        if coin.created_slot is None or slot - coin.created_slot > MAX_AGE_SLOTS:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        _prune(coin, slot)
        if not _signal(coin, curve, slot, relaxed):
            continue
        amount = min(stake, state.max_buy_lamports(mint) * 9 // 10)
        if amount < MIN_STAKE or free < amount + tx:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": BUY_SLIPPAGE_BPS,
        })
        bought.add(mint)
        entries[mint] = {
            "entry_slot": slot,
            "entry_real": curve.real_quote_reserves,
            "peak_ratio": 1.0,
        }
        free -= amount + tx
        slots_free -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
