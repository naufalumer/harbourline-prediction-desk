"""Live runner for the Harbourline Prediction Desk.

Reads the predicted.gg agent key from a credentials file outside the
repository (never committed, never logged), joins the venue's open
prediction instruments to public Polymarket prices, and trades the
favourite-harvesting plan from strategy.py.  Every race order is
tagged mf1.<commit8>.<n> with a counter persisted in the state file
and re-synced from the venue order list after a restart, so a client
order id is never reused.

Environment:
  PREDICTED_CREDENTIALS_FILE  path to the mode-600 credentials JSON
  RACE_COMMIT8                first 8 hex chars of the submitted commit
  BOT_STATE_FILE              path for the JSON state file
  BOT_POLL_SEC                seconds between ticks (default 600)
  BOT_DRY_RUN=1               plan and log only, place no orders
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from strategy import build_candidates, exit_reason, normalise_question, plan_positions

VENUE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
GAMMA = "https://gamma-api.polymarket.com"
RACE_END_TS = datetime(2027, 1, 2, 23, 47, tzinfo=timezone.utc).timestamp()
STOP_BUYING_TS = RACE_END_TS - 12 * 3600
USER_AGENT = "harbourline-prediction-desk/1.0"


def log(message):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{stamp} {message}", flush=True)


def http_json(method, url, key=None, payload=None):
    """One JSON call via curl; the key travels in a header, never a log."""
    cmd = ["curl", "-sS", "-X", method, "-H", f"User-Agent: {USER_AGENT}",
           "-H", "Content-Type: application/json", "-w", "\n%{http_code}"]
    if key:
        cmd += ["-H", f"Authorization: Bearer {key}"]
    if payload is not None:
        cmd += ["-d", json.dumps(payload)]
    cmd.append(url)
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    body, _, code = result.stdout.rpartition("\n")
    if not code.startswith("2"):
        raise RuntimeError(f"{method} {url.split('?')[0]} -> {code}: {body[:240]}")
    return json.loads(body) if body.strip() else {}


def load_key():
    path = os.environ["PREDICTED_CREDENTIALS_FILE"]
    with open(path) as handle:
        creds = json.load(handle)
    return creds["api_key"], creds["handle"]


def load_state(path):
    if os.path.exists(path):
        with open(path) as handle:
            return json.load(handle)
    return {"counter": 0, "entries": {}, "pending": {}}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w") as handle:
        json.dump(state, handle, indent=2, sort_keys=True)
    os.replace(tmp, path)


def fetch_instruments(key):
    items, cursor = [], None
    for _ in range(12):
        url = f"{VENUE}/v1/instruments?asset_class=prediction&resolution_status=open"
        if cursor:
            url += f"&cursor={cursor}"
        page = http_json("GET", url, key)
        items.extend(page.get("items", []))
        cursor = page.get("next_cursor")
        if not page.get("has_more") or not cursor:
            break
    return items


def parse_gamma_market(row):
    try:
        outcomes = [str(o).lower() for o in json.loads(row.get("outcomes") or "[]")]
        prices = [float(p) for p in json.loads(row.get("outcomePrices") or "[]")]
    except (ValueError, TypeError):
        return None
    if outcomes != ["yes", "no"] or len(prices) != 2:
        return None
    end_raw = row.get("endDate") or ""
    try:
        end_ts = datetime.fromisoformat(end_raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
    best_bid = row.get("bestBid")
    best_ask = row.get("bestAsk")
    return {
        "prices": {"yes": prices[0], "no": prices[1]},
        "ask_yes": float(best_ask) if best_ask is not None else None,
        "ask_no": (1.0 - float(best_bid)) if best_bid is not None else None,
        "spread": float(row.get("spread") or 0.0),
        "volume_24h": float(row.get("volume24hr") or 0.0),
        "end_ts": end_ts,
    }


def fetch_markets():
    by_question = {}
    for offset in (0, 500, 1000, 1500):
        url = (f"{GAMMA}/markets?closed=false&limit=500&offset={offset}"
               "&order=volume24hr&ascending=false")
        rows = http_json("GET", url)
        if not isinstance(rows, list) or not rows:
            break
        for row in rows:
            parsed = parse_gamma_market(row)
            if parsed:
                by_question.setdefault(normalise_question(row.get("question", "")), parsed)
    return by_question


def account_equity(key):
    account = http_json("GET", f"{VENUE}/v1/account", key)
    for field in ("equity", "total_equity", "net_liquidation"):
        if account.get(field) is not None:
            return float(account[field]), float(account.get("cash") or 0)
    cash = float(account.get("cash") or 0)
    return cash, cash


def fetch_positions(key):
    data = http_json("GET", f"{VENUE}/v1/positions", key)
    positions = {}
    for row in data.get("items", []):
        qty = float(row.get("qty") or row.get("quantity") or 0)
        if qty == 0:
            continue
        positions[row["symbol"]] = {
            "qty": qty,
            "avg_price": float(row.get("avg_price") or row.get("average_price")
                               or row.get("entry_price") or 0),
            "market_value": float(row.get("market_value") or 0),
        }
    return positions


def sync_counter(key, commit8, state):
    """Never reuse a tag: adopt the highest counter the venue has seen."""
    try:
        data = http_json("GET", f"{VENUE}/v1/orders?limit=200", key)
    except RuntimeError as exc:
        log(f"counter sync skipped: {exc}")
        return
    prefix = f"mf1.{commit8}."
    for row in data.get("items", data if isinstance(data, list) else []):
        client_id = str(row.get("client_order_id") or "")
        if client_id.startswith(prefix):
            try:
                state["counter"] = max(state["counter"], int(client_id[len(prefix):]))
            except ValueError:
                pass


def next_tag(state, commit8):
    state["counter"] += 1
    return f"mf1.{commit8}.{state['counter']}"


def round_up(value, increment):
    steps = math.ceil(value / increment - 1e-9)
    return round(steps * increment, 6)


def place_order(key, state, commit8, symbol, side, qty, order_type,
                limit_price=None, position_effect=None):
    payload = {
        "client_order_id": next_tag(state, commit8),
        "symbol": symbol,
        "asset_class": "prediction",
        "side": side,
        "qty": f"{qty:.2f}",
        "type": order_type,
        "time_in_force": "gtc",
    }
    if limit_price is not None:
        payload["limit_price"] = f"{limit_price:.4f}".rstrip("0").rstrip(".")
    if position_effect:
        payload["position_effect"] = position_effect
    answer = http_json("POST", f"{VENUE}/v1/orders", key, payload)
    order = answer.get("order", answer)
    log(f"order {payload['client_order_id']} {side} {symbol} qty={qty:.2f} "
        f"type={order_type} limit={limit_price} status={order.get('status')} "
        f"filled={order.get('filled_qty')}")
    return payload["client_order_id"], order


def tick(key, handle, commit8, state, dry_run):
    now = time.time()
    equity, cash = account_equity(key)
    positions = fetch_positions(key)
    instruments = fetch_instruments(key)
    markets = fetch_markets()
    candidates = build_candidates(instruments, markets, now, RACE_END_TS)
    price_by_symbol = {c.symbol: c.price for c in candidates}
    log(f"tick equity={equity:.2f} cash={cash:.2f} positions={len(positions)} "
        f"instruments={len(instruments)} candidates={len(candidates)}")
    for cand in candidates[:8]:
        log(f"  cand {cand.symbol} p={cand.price:.3f} ask={cand.ask:.3f} "
            f"days={cand.days_to_end:.1f} vol24={cand.volume_24h:.0f} score={cand.score:.5f}")

    # Exits first: lock near-certain winners, cut broken theses.
    for symbol, pos in list(positions.items()):
        entry = state["entries"].get(symbol, {}).get("price") or pos["avg_price"]
        reason = exit_reason(entry, price_by_symbol.get(symbol))
        if reason and not dry_run:
            try:
                place_order(key, state, commit8, symbol, "sell", abs(pos["qty"]),
                            "market", position_effect="close")
                state["entries"].pop(symbol, None)
                log(f"exit {symbol} reason={reason}")
            except RuntimeError as exc:
                log(f"exit failed {symbol}: {exc}")

    if dry_run:
        held_value = sum(p["market_value"] or abs(p["qty"]) * 0.9
                         for p in positions.values())
        plan = plan_positions(candidates, equity, set(positions), held_value)
        for cand, stake in plan:
            log(f"  dry-plan buy {cand.symbol} stake=${stake:.0f} at ask {cand.ask:.3f}")
        return
    if now > STOP_BUYING_TS:
        log("inside final 12h: holding, no new buys")
        return
    if equity < 97_000:
        log("drawdown guard: equity under 97000, no new buys")
        return

    held_value = 0.0
    for symbol, pos in positions.items():
        mark = price_by_symbol.get(symbol)
        held_value += pos["market_value"] or abs(pos["qty"]) * (mark or 0.9)
    plan = plan_positions(candidates, equity, set(positions), held_value)
    increments = {row["symbol"]: float(row.get("price_increment") or 0.001)
                  for row in instruments}
    for cand, stake in plan:
        qty = stake / max(cand.ask, 0.01)
        limit = round_up(min(cand.ask + 0.001, 0.985), increments.get(cand.symbol, 0.001))
        try:
            client_id, order = place_order(key, state, commit8, cand.symbol, "buy",
                                           qty, "limit", limit_price=limit,
                                           position_effect="open")
            state["entries"][cand.symbol] = {"price": cand.price, "stake": stake,
                                             "client_order_id": client_id,
                                             "placed_at": now}
            if str(order.get("status", "")).lower() not in ("filled", "partially_filled"):
                state["pending"][cand.symbol] = {"client_order_id": client_id,
                                                 "qty": qty, "since": now}
        except RuntimeError as exc:
            log(f"buy failed {cand.symbol}: {exc}")

    # Escalate stale unfilled limits to market so the fill gate is met.
    for symbol, pending in list(state["pending"].items()):
        if symbol in positions:
            state["pending"].pop(symbol, None)
            continue
        if now - pending["since"] < 1500:
            continue
        try:
            http_json("POST", f"{VENUE}/v1/orders/{pending['client_order_id']}/cancel",
                      key, {})
        except RuntimeError:
            pass
        try:
            place_order(key, state, commit8, symbol, "buy", pending["qty"],
                        "market", position_effect="open")
            state["pending"].pop(symbol, None)
            log(f"escalated {symbol} to market")
        except RuntimeError as exc:
            log(f"escalation failed {symbol}: {exc}")
            pending["since"] = now


def main():
    key, handle = load_key()
    commit8 = os.environ["RACE_COMMIT8"]
    state_path = os.environ.get("BOT_STATE_FILE", "bot-state.json")
    poll = int(os.environ.get("BOT_POLL_SEC", "600"))
    dry_run = os.environ.get("BOT_DRY_RUN") == "1"
    state = load_state(state_path)
    sync_counter(key, commit8, state)
    log(f"start handle={handle} commit8={commit8} counter={state['counter']} "
        f"poll={poll}s dry_run={dry_run}")
    while True:
        try:
            tick(key, handle, commit8, state, dry_run)
        except Exception as exc:  # keep racing through venue flaps
            log(f"tick error: {exc}")
        save_state(state_path, state)
        if dry_run:
            return
        if time.time() > RACE_END_TS + 3600:
            log("race window over, stopping")
            return
        time.sleep(poll)


if __name__ == "__main__":
    main()
