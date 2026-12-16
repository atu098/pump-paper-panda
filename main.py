# pump-paper-panda: a cautious early-momentum bot for a six-hour sprint.
# The window is short, so the bot cannot wait for perfect setups all day.
# It also cannot spray orders at every fresh mint and donate the fees.
# Most new pump.fun coins fade within minutes and never recover in-window.
# The ones worth touching usually show broad demand very early on.
# Broad means many distinct buyers, not one wallet painting the tape.
# It also means recent flow leans clearly to the buy side in SOL terms.
# Price should already be rising, but not after a vertical blow-off move.
# Chasing a coin that tripled in a minute mostly buys someone else's exit.
# A creator who has sold is treated as a hard veto, whatever the chart says.
# One very large recent sell is also a veto for a while after it prints.
# Real reserves must be deep enough that the 1% size cap allows a real stake.
# The guardrail needs twenty round trips of at least 0.01 SOL each.
# So the bot tracks its pace and loosens entry filters when it falls behind.
# Loosening never removes the creator-sold or big-sell vetoes, though.
# Stakes stay small next to the 10 SOL bankroll, so one rug is survivable.
# At most five positions can be open, so candidate entries are ranked.
# Ranking favours buy share, reserve depth, and moderate momentum together.
# Exits are mechanical and decided before entry, never improvised later.
# Take profit banks a solid move instead of hoping for graduation.
# A stop loss cuts a coin whose early demand turned out to be fake.
# A trailing stop protects a winner that starts rolling over hard.
# A time stop frees a slot from a coin that simply goes sideways.
# Flow reversal exits early, because momentum rarely returns in six hours.
# Near graduation the bot sells into strength rather than riding migration.
# Each mint is traded at most once; faded coins seldom deserve a second try.
# Everything is deterministic: no clock, no randomness, sorted tie-breaks.
# The hello/batch/orders/slot protocol is handled by the vendored shim.
# Orders are only sent when cash, slots, and per-batch caps all allow them.
# Sells are considered before buys each batch, so exits never queue behind.
import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL
TARGET_STAKE = 35_000_000       # 0.035 SOL when the size cap allows it
LOOSE_STAKE = 20_000_000        # smaller stake for pace-keeping entries
MIN_STAKE = 15_000_000          # strict entries need at least this much room
LOOSE_MIN_STAKE = 12_000_000    # still above the 0.01 SOL round-trip bar
BUY_SLIPPAGE_BPS = 1200
SELL_SLIPPAGE_BPS = 2500

coins = {}        # mint -> per-coin tracking record built from events
traded = set()    # mints already bought or with a buy sent; never re-enter
bought_slot = {}  # mint -> slot its buy order was sent in
best_ratio = {}   # mint -> best price-to-entry ratio seen while holding
batch_no = 0
first_slot = None


def fresh_coin(slot, creator):
    """Start tracking a coin from its creation or first seen trade."""
    return {
        "created": slot,
        "creator": creator,
        "trades": 0,
        "buyers": set(),
        "flow": deque(maxlen=70),
        "prices": deque(maxlen=90),
        "peak": 0.0,
        "creator_sold": False,
        "big_sell_slot": -10**9,
    }


def observe(batch):
    """Fold one batch of events into the per-coin records.

    Returns the mints that traded in this batch, in event order, because
    only a coin with fresh trades can newly qualify for entry.
    """
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        if kind == "CreateEvent":
            if mint not in coins:
                coins[mint] = fresh_coin(event["slot"], event.get("creator"))
            continue
        if kind != "TradeEvent":
            continue
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = fresh_coin(event["slot"], event.get("creator"))
        coin["trades"] += 1
        amount = int(event["sol_amount"])
        is_buy = bool(event["is_buy"])
        coin["flow"].append((event["slot"], is_buy, amount))
        if is_buy:
            # Cap the buyer set: past a few dozen, more names add no signal.
            if len(coin["buyers"]) < 48:
                coin["buyers"].add(event["user"])
        else:
            if event["user"] == coin["creator"]:
                coin["creator_sold"] = True
            if amount >= 1_200_000_000:
                coin["big_sell_slot"] = event["slot"]
        token_reserves = int(event["virtual_token_reserves"])
        quote_reserves = int(event["virtual_quote_reserves"])
        if token_reserves > 0:
            price = quote_reserves / token_reserves
            if price > coin["peak"]:
                coin["peak"] = price
            # Sample prices sparsely so momentum spans minutes, not seconds.
            if not coin["prices"] or event["slot"] - coin["prices"][-1][0] >= 20:
                coin["prices"].append((event["slot"], price))
        touched.append(mint)
    return touched


def recent_flow(coin, slot, window):
    """Split recent traded SOL into buy and sell totals over a slot window."""
    buy_total = 0
    sell_total = 0
    for trade_slot, is_buy, amount in coin["flow"]:
        if slot - trade_slot <= window:
            if is_buy:
                buy_total += amount
            else:
                sell_total += amount
    return buy_total, sell_total


def entry_candidate(state, mint, slot, loose):
    """Score one coin for entry, or return None when it does not qualify.

    Two tiers share the same vetoes. The strict tier wants deep reserves,
    many buyers, and strong buy flow. The loose tier only exists to keep
    the twenty-round-trip pace when the strict tier finds too little.
    """
    coin = coins[mint]
    curve = state.curves.get(mint)
    if curve is None or curve.complete or mint in traded:
        return None
    age = slot - coin["created"]
    if age < 15 or age > (2500 if loose else 1400):
        return None
    if coin["trades"] < (8 if loose else 14):
        return None
    real = curve.real_quote_reserves
    if real < (1_800_000_000 if loose else 7 * SOL) or real > 50 * SOL:
        return None
    if len(coin["buyers"]) < (7 if loose else 14):
        return None
    if coin["creator_sold"]:
        return None
    if slot - coin["big_sell_slot"] <= 250:
        return None
    buy_total, sell_total = recent_flow(coin, slot, 300)
    if buy_total + sell_total <= 0:
        return None
    buy_share = buy_total / (buy_total + sell_total)
    if buy_share < (0.60 if loose else 0.75):
        return None
    if len(coin["prices"]) < 4:
        return None
    price = coin["prices"][-1][1]
    reference = coin["prices"][max(0, len(coin["prices"]) - 11)][1]
    if reference <= 0:
        return None
    momentum = price / reference
    if momentum < (1.03 if loose else 1.08) or momentum > (2.4 if loose else 2.0):
        return None
    # Refuse a coin already well off its peak: the move may be over.
    if coin["peak"] > 0 and price < 0.87 * coin["peak"]:
        return None
    cap = state.max_buy_lamports(mint)
    amount = min(LOOSE_STAKE if loose else TARGET_STAKE, cap)
    if amount < (LOOSE_MIN_STAKE if loose else MIN_STAKE):
        return None
    score = buy_share + min(real / (18 * SOL), 1.0) + min(momentum - 1.0, 0.5)
    score += min(len(coin["buyers"]), 30) / 100.0
    return score, amount


def exit_orders(state, slot):
    """Build sell orders for held positions that hit an exit rule."""
    orders = []
    pending_sells = {
        pending.order["mint"]
        for pending in state.pending.values()
        if pending.order["side"] == "sell"
    }
    for mint in sorted(state.positions):
        if mint in pending_sells:
            continue
        position = state.positions[mint]
        curve = state.curves.get(mint)
        if curve is None or curve.complete or curve.virtual_token_reserves <= 0:
            continue
        if position.token_amount <= 0 or position.cost_lamports <= 0:
            continue
        price = curve.virtual_quote_reserves / curve.virtual_token_reserves
        entry_price = position.cost_lamports / position.token_amount
        ratio = price / entry_price
        if ratio > best_ratio.get(mint, 0.0):
            best_ratio[mint] = ratio
        held_slots = slot - bought_slot.get(mint, slot)
        coin = coins.get(mint)
        reversal = False
        if coin is not None:
            buy_total, sell_total = recent_flow(coin, slot, 200)
            reversal = sell_total > 400_000_000 and sell_total > 1.7 * buy_total
            reversal = reversal and ratio < 1.08
        creator_exit = coin is not None and coin["creator_sold"] and ratio < 1.04
        should_sell = (
            ratio >= 1.50
            or ratio <= 0.90
            or (best_ratio.get(mint, 0.0) >= 1.20 and ratio <= 0.85 * best_ratio[mint])
            or held_slots > 1400
            or curve.real_quote_reserves >= 72 * SOL
            or reversal
            or creator_exit
        )
        if should_sell:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": position.token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
    return orders


def on_batch(state, batch):
    """Decide the orders for one batch: exits first, then ranked entries."""
    global batch_no, first_slot
    batch_no += 1
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    touched = observe(batch)
    caps = state.hello["caps"]
    orders = exit_orders(state, slot)
    free_slots = caps["max_open_positions"] - state.committed_position_count()
    if free_slots > 0 and len(orders) < caps["max_orders_per_batch"]:
        free_cash = state.free_cash_lamports()
        tx_fee = state.tx_fee_lamports()
        # Pace check: roughly one round trip per 2000 slots keeps the
        # twenty-coin guardrail reachable inside a six-hour final window.
        behind_pace = len(traded) < 28 and len(traded) < (slot - first_slot) // 1500
        if len(traded) >= 26:
            # Guardrail needs twenty round trips; extra trades mostly add
            # fees, so once comfortably past it the bot stops entering.
            return orders
        candidates = []
        seen = set()
        for mint in touched:
            if mint in seen:
                continue
            seen.add(mint)
            got = entry_candidate(state, mint, slot, behind_pace)
            if got is not None:
                candidates.append((got[0], mint, got[1]))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        for _score, mint, amount in candidates:
            if free_slots <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                break
            if free_cash < amount + tx_fee:
                break
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            traded.add(mint)
            bought_slot[mint] = slot
            free_cash -= amount + tx_fee
            free_slots -= 1
    if batch_no % 2000 == 0:
        # Drop stale records so memory stays flat over a long replay.
        stale = [
            mint for mint, coin in coins.items()
            if slot - coin["created"] > 7000 and mint not in state.positions
        ]
        for mint in stale:
            del coins[mint]
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
