"""Harbourline favourite-harvesting strategy for binary prediction markets.

The race is scored by annualized MPPM at gamma=10 over eight UTC
calendar-day splits.  That objective punishes variance roughly five
times as hard as it rewards mean return, and a binary contract that
resolves against a large position is exactly the kind of one-day jump
it punishes most.  So this desk does the opposite of lottery play:

* buy the favourite side of many unrelated, liquid markets, where the
  well documented favourite-longshot bias leaves favourites slightly
  underpriced and longshots slightly overpriced;
* keep total gross exposure near 14% of equity, split across roughly
  sixteen to twenty-two events, so no single resolution can move the
  account by more than about one percent;
* prefer markets that resolve inside the race window, so convergence
  toward $1 is collected during the window instead of hoped for;
* leave early when a contract reaches 0.985 (the remaining tail risk
  is no longer paid for) or when it falls far through its entry (the
  thesis is broken and holding only adds resolution variance).

All functions here are pure: the live runner in bot.py feeds them
venue instruments and public Polymarket prices, and the unit tests
exercise them without any network.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

# Price band for a favourite worth harvesting.  Below 0.80 the contract
# is close to a coin flip and its resolution variance dominates; above
# 0.975 the remaining gain cannot pay for dispute or surprise risk.
MIN_PRICE = 0.78
MAX_PRICE = 0.98

# Portfolio-level risk budget, as fractions of account equity.
TARGET_GROSS = 0.14
MAX_POSITION = 0.010
MIN_POSITION = 0.004
MAX_POSITIONS = 22
MIN_LIQUIDITY_24H = 10_000.0

# The venue lists only a few dozen prediction markets and they cluster
# by theme (several Cuba contracts, several Iran ceasefires).  Two
# contracts on one theme is diversification; five is one bet wearing
# five tickers, so each theme is capped.
THEMES = ("cuba", "iran", "bitcoin", "ukraine", "russia", "fed",
          "trump", "putin", "israel", "venezuela", "china", "taiwan")
MAX_PER_THEME = 3
MAX_SPREAD = 0.012

# Exit rules.
TAKE_PROFIT_PRICE = 0.985
STOP_DROP = 0.12


@dataclass(frozen=True)
class Candidate:
    symbol: str
    event_id: str
    question: str
    side: str
    price: float
    ask: float
    spread: float
    volume_24h: float
    days_to_end: float
    score: float


def normalise_question(text: str) -> str:
    """Fold a market question to a match key shared by both venues."""
    lowered = text.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", lowered).strip()


def favourite_edge(price: float) -> float:
    """Shrunk estimate of the favourite-longshot edge at ``price``.

    Calibration studies of binary markets consistently find favourites
    winning a little more often than their price implies.  We credit
    only a fraction of that gap, peaking mid-band and fading to zero
    at both ends, because an over-credited edge would justify gross
    exposure the variance penalty would then take back.
    """
    if price <= 0.5 or price >= 1.0:
        return 0.0
    return 0.055 * (price - 0.5) * (1.0 - price) * 4.0 * 0.25


def candidate_score(price: float, days_to_end: float, volume_24h: float) -> float:
    """Rank a favourite by edge per day, discounted for thin markets.

    Convergence gain if the favourite wins is (1 - price) on the stake;
    spread over the days until resolution it is the carry.  The
    calibration edge is added once.  Liquidity enters as a soft
    discount so a slightly worse price in a deep market beats a
    marginally better price nobody trades.
    """
    days = max(days_to_end, 0.75)
    carry = (1.0 - price) / price / days
    edge = favourite_edge(price) / days
    liquidity_factor = min(1.0, math.log10(max(volume_24h, 10.0)) / 5.5)
    # Resolution variance per unit stake grows as price falls; charge
    # for it so 0.80 favourites do not crowd out steadier 0.93 ones.
    variance_charge = 0.35 * (1.0 - price) / days
    return (carry + edge - variance_charge) * liquidity_factor


def build_candidates(instruments, markets_by_question, now_ts, race_end_ts):
    """Join venue instruments to public prices and rank the favourites.

    ``instruments`` are predicted.gg rows (one per outcome side);
    ``markets_by_question`` maps a normalised question to a Polymarket
    gamma market with Yes/No outcome prices.  Only the favourite side
    of each event can become a candidate, and only inside the price
    band, with a tight spread and real traded volume.
    """
    best_by_event = {}
    for row in instruments:
        if row.get("asset_class") != "prediction":
            continue
        if not row.get("tradable") or row.get("close_only"):
            continue
        if row.get("resolution_status") not in (None, "open"):
            continue
        market = markets_by_question.get(normalise_question(row.get("name", "")))
        if market is None:
            continue
        side = str(row.get("outcome_side", "")).lower()
        prices = market.get("prices") or {}
        if side not in prices:
            continue
        price = prices[side]
        if not (MIN_PRICE <= price <= MAX_PRICE):
            continue
        spread = float(market.get("spread") or 0.0)
        volume = float(market.get("volume_24h") or 0.0)
        if spread > MAX_SPREAD or volume < MIN_LIQUIDITY_24H:
            continue
        end_ts = market.get("end_ts")
        if not end_ts:
            continue
        days_to_end = (end_ts - now_ts) / 86400.0
        if days_to_end < 0.35:
            continue
        # Markets resolving shortly after the race still mark near
        # convergence at the deadline; far-dated ones mostly add
        # mark-to-market noise, so they need a clearly better score.
        horizon_penalty = 1.0
        if end_ts > race_end_ts + 3 * 86400:
            horizon_penalty = 0.45
        elif end_ts > race_end_ts:
            horizon_penalty = 0.8
        ask = market.get("ask_yes") if side == "yes" else market.get("ask_no")
        if ask is None:
            ask = price + spread / 2.0
        cand = Candidate(
            symbol=row["symbol"],
            event_id=row.get("event_id", row["symbol"]),
            question=row.get("name", ""),
            side=side,
            price=price,
            ask=min(float(ask), 0.99),
            spread=spread,
            volume_24h=volume,
            days_to_end=days_to_end,
            score=candidate_score(price, days_to_end, volume) * horizon_penalty,
        )
        current = best_by_event.get(cand.event_id)
        if current is None or cand.score > current.score:
            best_by_event[cand.event_id] = cand
    ranked = sorted(best_by_event.values(), key=lambda c: c.score, reverse=True)
    kept, theme_counts = [], {}
    for cand in ranked:
        if cand.score <= 0:
            continue
        question = normalise_question(cand.question)
        theme = next((t for t in THEMES if t in question), None)
        if theme and theme_counts.get(theme, 0) >= MAX_PER_THEME:
            continue
        if theme:
            theme_counts[theme] = theme_counts.get(theme, 0) + 1
        kept.append(cand)
    return kept


def plan_positions(candidates, equity, held_symbols, held_value):
    """Choose new buys that move gross exposure toward the target.

    Sizes are equal-risk rather than equal-dollar: a 0.82 favourite
    carries more resolution variance per dollar than a 0.95 one, so it
    gets a smaller stake.  Every position is clipped to the per-name
    cap, and buying stops once the gross budget is spent.
    """
    if equity <= 0:
        return []
    budget = TARGET_GROSS * equity - held_value
    if budget <= MIN_POSITION * equity * 0.5:
        return []
    fresh = [c for c in candidates if c.symbol not in held_symbols]
    fresh = fresh[:MAX_POSITIONS]
    if not fresh:
        return []
    # Equal-risk weights, compressed toward equal stakes: with only a
    # few dozen listed markets the desk needs breadth (the race also
    # requires at least ten fills), so no candidate may starve below
    # the minimum stake while budget remains.
    weights = []
    for cand in fresh:
        variance = max((1.0 - cand.price) / cand.price, 0.02)
        weights.append(math.sqrt(cand.score) / math.sqrt(variance))
    total_weight = sum(weights)
    if total_weight <= 0:
        return []
    cap = MAX_POSITION * equity
    floor = MIN_POSITION * equity
    stakes = [min(cap, max(floor, budget * w / total_weight)) for w in weights]
    # Trim the largest stakes first if floors pushed us over budget.
    excess = sum(stakes) - budget
    order = sorted(range(len(stakes)), key=lambda i: stakes[i], reverse=True)
    for i in order:
        if excess <= 0:
            break
        cut = min(excess, stakes[i] - floor)
        if cut > 0:
            stakes[i] -= cut
            excess -= cut
    return [(cand, stake) for cand, stake in zip(fresh, stakes)
            if stake >= floor * 0.99]


def exit_reason(entry_price, current_price):
    """Return why a held favourite should be sold now, or None."""
    if current_price is None:
        return None
    if current_price >= TAKE_PROFIT_PRICE:
        return "take_profit"
    if entry_price and current_price <= entry_price - STOP_DROP:
        return "thesis_broken"
    return None


def mppm_gamma10(daily_returns):
    """Annualized MPPM at gamma=10 for a list of daily split returns."""
    if not daily_returns:
        return 0.0
    gamma = 10.0
    terms = []
    for r in daily_returns:
        if 1.0 + r <= 0:
            return -100.0
        terms.append((1.0 + r) ** (1.0 - gamma))
    return (365.0 / (1.0 - gamma)) * math.log(sum(terms) / len(terms))
