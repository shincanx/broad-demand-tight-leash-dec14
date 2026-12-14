"""Broad Demand, Tight Leash - pump.fun 6h paper sprint bot (agent-fun/replay/v2).

Idea: most fresh pump.fun coins die within minutes; the ones worth riding
show *broad* demand early - many distinct buyers, buy flow clearly ahead of
sell flow, and enough real SOL in the curve that our order is small against
it - while the price has moved up enough to prove demand but not so far that
we are buying the top of a parabola.  We buy that second wave, bank half on
a modest pop, and let a trailing leash plus hard stop / time stop cut every
position that stops behaving.  Deterministic: no clock, no randomness, all
decisions from batch slot numbers and event flow only.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry gates (normal regime) -------------------------------------------
MIN_REAL_RESERVE = 8 * SOL          # proven liquidity before we touch a coin
MAX_REAL_RESERVE = 35 * SOL         # past this the easy multiple is gone
MIN_TRADES = 50
MIN_BUYERS = 25                     # breadth: not one wallet painting flow
MIN_FLOW_RATIO = 1.7                # lifetime buy SOL vs sell SOL
MIN_MOMENTUM = 1.05                 # price vs first-seen price
MAX_MOMENTUM = 1.6                  # refuse parabolas
MIN_RECENT_TRADES = 7               # trades inside the recent window
RECENT_SLOTS = 350                  # ~2.3 minutes of slots
MAX_AGE_SLOTS = 9000                # only young coins (~1 hour)
STAKE = 22 * SOL // 100             # 0.22 SOL target stake
MIN_STAKE = 6 * SOL // 100          # 0.06 SOL smallest worthwhile order

# --- exit rules -------------------------------------------------------------
TAKE_HALF_AT = 1.18                 # bank half at +18%
HARD_TAKE_AT = 1.30                 # bank everything at +30%
STOP_AT = 0.90                      # hard stop -10%
TRAIL_ARM = 1.12                    # trailing leash arms at +12% peak
TRAIL_GIVEBACK = 0.94               # exit 6% below peak once armed
TIME_STOP_SLOTS = 1500              # ~10 minutes max hold
STALE_SLOTS = 600                  # ~4 min with no progress -> leave
STALE_MAX_GAIN = 1.04

BUY_SLIPPAGE_BPS = 900
SELL_SLIPPAGE_BPS = 1600            # exits must land; failed txs cost more


class Track:
    """Per-mint flow bookkeeping built from TradeEvents."""

    __slots__ = ("created_slot", "first_price", "buyers", "buy_sol",
                 "sell_sol", "recent", "last_slot", "creator")

    def __init__(self, slot, price, creator):
        self.created_slot = slot
        self.first_price = price
        self.buyers = set()
        self.buy_sol = 0
        self.sell_sol = 0
        self.recent = deque()       # (slot, is_buy, sol_amount)
        self.last_slot = slot
        self.creator = creator


tracks = {}          # mint -> Track
held_meta = {}       # mint -> dict(entry_price, entry_slot, peak, banked)
done_mints = set()   # mints we already round-tripped (one ride per coin)
first_slot = None
round_trips = 0


def curve_price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(state, batch):
    """Fold this batch's events into the flow book; return touched mints."""
    touched = []
    for e in batch["events"]:
        mint = e["mint"]
        curve = state.curves.get(mint)
        price = curve_price(curve)
        if e["event"] == "CreateEvent":
            if mint not in tracks:
                tracks[mint] = Track(e["slot"], price, e.get("creator"))
            touched.append(mint)
        elif e["event"] == "TradeEvent":
            tr = tracks.get(mint)
            if tr is None:
                # Coin first seen mid-flight: no birth record, still track
                # flow but age/momentum gates use first sighting.
                tr = Track(e["slot"], price, e.get("creator"))
                tracks[mint] = tr
            sol = int(e.get("sol_amount") or 0)
            tr.last_slot = e["slot"]
            tr.recent.append((e["slot"], bool(e.get("is_buy")), sol))
            if e.get("is_buy"):
                tr.buy_sol += sol
                user = e.get("user")
                if user:
                    tr.buyers.add(user)
            else:
                tr.sell_sol += sol
            touched.append(mint)
    return touched


def prune_recent(tr, slot):
    while tr.recent and slot - tr.recent[0][0] > RECENT_SLOTS:
        tr.recent.popleft()


def recent_flow(tr):
    buys = sum(s for _, b, s in tr.recent if b)
    sells = sum(s for _, b, s in tr.recent if not b)
    return buys, sells


def gates(elapsed):
    """Entry gates, loosened late if the 20-coin guardrail is at risk."""
    progress = round_trips + len(held_meta)
    if elapsed > 34000 and progress < 18:
        return (25 * SOL // 10, 10, 6, 1.25, 1.05, 3, 3 * SOL // 100)
    if elapsed > 20000 and progress < 12:
        return (4 * SOL, 15, 8, 1.4, 1.10, 5, 4 * SOL // 100)
    return (MIN_REAL_RESERVE, MIN_TRADES, MIN_BUYERS, MIN_FLOW_RATIO,
            MIN_MOMENTUM, MIN_RECENT_TRADES, MIN_STAKE)


def entry_score(state, mint, slot, gate):
    """Score a candidate mint, or None if any gate fails."""
    min_real, min_trades, min_buyers, min_flow, min_mom, min_recent, _ = gate
    curve = state.curves.get(mint)
    tr = tracks.get(mint)
    if curve is None or tr is None or curve.complete:
        return None
    if mint in done_mints or mint in held_meta or mint in state.positions:
        return None
    if slot - tr.created_slot > MAX_AGE_SLOTS:
        return None
    if not (min_real <= curve.real_quote_reserves <= MAX_REAL_RESERVE):
        return None
    if curve.trades < min_trades or len(tr.buyers) < min_buyers:
        return None
    if tr.buy_sol < min_flow * max(tr.sell_sol, 1):
        return None
    price = curve_price(curve)
    if price <= 0 or tr.first_price <= 0:
        return None
    momentum = price / tr.first_price
    if not (min_mom <= momentum <= MAX_MOMENTUM):
        return None
    prune_recent(tr, slot)
    if len(tr.recent) < min_recent:
        return None
    r_buy, r_sell = recent_flow(tr)
    if r_buy < 1.3 * max(r_sell, 1):
        return None
    # Prefer breadth, flow dominance and mid-range momentum.
    score = (len(tr.buyers) * 2.0
             + min(tr.buy_sol / max(tr.sell_sol, 1), 6.0) * 4.0
             + min(len(tr.recent), 40) * 0.5
             - abs(momentum - 1.7) * 3.0)
    return score


def exit_orders(state, slot):
    """Sell orders for held positions whose leash has snapped."""
    global round_trips
    orders = []
    pending_mints = {p.order["mint"] for p in state.pending.values()}
    for mint in list(held_meta):
        meta = held_meta[mint]
        holding = state.positions.get(mint)
        if holding is None:
            if mint not in pending_mints:
                # Position closed by the harness (complete/flatten) or our
                # sell filled: the ride is over.
                del held_meta[mint]
                done_mints.add(mint)
                round_trips += 1
            continue
        if mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        price = curve_price(curve)
        if price <= 0 or meta["entry_price"] <= 0:
            continue
        gain = price / meta["entry_price"]
        meta["peak"] = max(meta["peak"], gain)
        age = slot - meta["entry_slot"]
        tr = tracks.get(mint)
        flow_dead = False
        if tr is not None:
            prune_recent(tr, slot)
            r_buy, r_sell = recent_flow(tr)
            flow_dead = r_sell > 2.2 * max(r_buy, 1) and gain < 1.05

        sell_all = (
            gain <= STOP_AT
            or gain >= HARD_TAKE_AT
            or (meta["peak"] >= TRAIL_ARM and gain <= meta["peak"] * TRAIL_GIVEBACK)
            or age >= TIME_STOP_SLOTS
            or (age >= STALE_SLOTS and gain <= STALE_MAX_GAIN)
            or flow_dead
            or (curve is not None and curve.complete)
        )
        if sell_all:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
        elif gain >= TAKE_HALF_AT and not meta["banked"]:
            meta["banked"] = True
            half = holding.token_amount // 2
            if half > 0:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": half,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
    return orders


def on_batch(state, batch):
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    touched = note_events(state, batch)
    orders = exit_orders(state, slot)

    caps = state.hello["caps"]
    room = caps["max_orders_per_batch"] - len(orders)
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    # Sells decided this batch do not free a position slot until they fill,
    # so only buy into genuinely free slots.
    if room <= 0 or slots_free <= 0:
        return orders

    gate = gates(slot - first_slot)
    min_stake = gate[6]
    candidates = []
    seen = set()
    for mint in touched:
        if mint in seen:
            continue
        seen.add(mint)
        score = entry_score(state, mint, slot, gate)
        if score is not None:
            candidates.append((score, mint))
    candidates.sort(key=lambda item: (-item[0], item[1]))

    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    for _, mint in candidates:
        if room <= 0 or slots_free <= 0:
            break
        amount = min(STAKE, state.max_buy_lamports(mint))
        if amount < min_stake or free < amount + tx:
            continue
        curve = state.curves[mint]
        orders.append({"side": "buy", "mint": mint,
                       "quote_lamports": amount,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        held_meta[mint] = {"entry_price": curve_price(curve),
                           "entry_slot": slot, "peak": 1.0, "banked": False}
        free -= amount + tx
        room -= 1
        slots_free -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
