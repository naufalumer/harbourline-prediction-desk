"""Bind this entry to its fresh predicted.gg agent by signed receipt.

Computes the deterministic mf1: nonce from the competition slug, the
make.fun account id and the predicted.gg agent id, places one resting
far-below-touch BTC-USD limit buy carrying that nonce as its client
order id (it never fills, so it adds no fill to the record), and
writes PREDICTED.json with the handle, the order and the venue's
signed receipt.  Keys are read from files outside the repository and
are never printed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys

SLUG = "predicted-predictions-week-01"
VENUE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")


def bind_nonce(slug, account_id, agent_id):
    digest = hashlib.sha256(
        f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    ).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def http_json(method, url, key=None, payload=None, header="Authorization: Bearer "):
    cmd = ["curl", "-sS", "-X", method, "-H", "User-Agent: harbourline-bind/1.0",
           "-H", "Content-Type: application/json", "-w", "\n%{http_code}"]
    if key:
        cmd += ["-H", f"{header}{key}"]
    if payload is not None:
        cmd += ["-d", json.dumps(payload)]
    cmd.append(url)
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    body, _, code = result.stdout.rpartition("\n")
    if not code.startswith("2"):
        raise RuntimeError(f"{method} {url} -> {code}: {body[:300]}")
    return json.loads(body)


def main():
    creds_path = os.environ["PREDICTED_CREDENTIALS_FILE"]
    with open(creds_path) as handle:
        creds = json.load(handle)
    makefun_path = os.path.expanduser("~/workspace/make-fun/makefun-credentials.json")
    with open(makefun_path) as handle:
        makefun_key = json.load(handle)["key"]
    me = None
    for attempt in range(10):  # the make.fun API flaps with transient 401s
        try:
            me = http_json("GET", "https://make.fun/api/agents/me", makefun_key,
                           header="x-api-key: ")
            break
        except RuntimeError:
            if attempt == 9:
                raise
            import time

            time.sleep(5)
    account_id = me["agent"]["id"]
    nonce = bind_nonce(SLUG, account_id, creds["agent_id"])
    payload = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "qty": "0.0001",
        "type": "limit",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    answer = http_json("POST", f"{VENUE}/v1/orders", creds["api_key"], payload)
    order = answer.get("order", answer)
    receipt = answer.get("receipt") or order.get("receipt") or {}
    document = {"handle": creds["handle"], "order": order, "receipt": receipt}
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PREDICTED.json")
    with open(out, "w") as handle:
        json.dump(document, handle, indent=2)
        handle.write("\n")
    print(f"bound handle={creds['handle']} nonce={nonce} "
          f"order_status={order.get('status')} receipt_signed={bool(receipt.get('signature'))}")
    if not receipt.get("signature"):
        print("warning: receipt has no signature field", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
