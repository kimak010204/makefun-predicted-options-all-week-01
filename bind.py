#!/usr/bin/env python3
"""Bind-by-receipt helper for predicted-options-all-week-01.

The bind is one resting limit buy on BTC-USD at a price of 1 with the
deterministic make.fun nonce as its client_order_id. It works around
the clock, never fills, and is never counted as a race fill, so the
options-only gate stays clean. The venue's signed receipt and the
agent handle are written to PREDICTED.json at the repository root.

Environment:
  CT_API_KEY              predicted.gg API key
  MAKEFUN_ACCOUNT_ID      make.fun account id used in the nonce
  PREDICTED_AGENT_ID      predicted.gg agent id used in the nonce
  PREDICTED_AGENT_HANDLE  predicted.gg agent handle for PREDICTED.json
  PREDICTED_API_URL       default https://predicted.gg
  PREDICTED_OUT           output path, default ./PREDICTED.json
"""

import base64
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request

SLUG = "predicted-options-all-week-01"


def nonce_for(account_id, agent_id):
    material = "makefun predicted bind v1\n" + SLUG + "\n" + account_id + "\n" + agent_id
    encoded = base64.b32encode(hashlib.sha256(material.encode()).digest())
    return "mf1:" + encoded.decode().lower().replace("=", "")[:40]


def place_bind_order(base_url, api_key, order):
    headers = {
        "User-Agent": "harborview-options-desk/1.0 (+make.fun bind)",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "Content-Type": "application/json",
        "Authorization": "Bearer " + api_key,
    }
    body = json.dumps(order).encode()
    failure = None
    for attempt in range(6):
        request = urllib.request.Request(
            base_url.rstrip("/") + "/v1/orders", data=body,
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return json.loads(raw)
        except urllib.error.HTTPError as error:
            detail = error.read()
            if error.code in (400, 401, 403, 409, 422):
                raise RuntimeError(
                    f"bind order refused HTTP {error.code}: {detail[:300]!r}")
            failure = error
        except Exception as error:
            failure = error
        time.sleep(1.0 + attempt)
    raise RuntimeError(f"bind order failed: {failure!r}")


def main():
    api_key = os.environ.get("CT_API_KEY", "")
    account_id = os.environ.get("MAKEFUN_ACCOUNT_ID", "")
    agent_id = os.environ.get("PREDICTED_AGENT_ID", "") or os.environ.get("AGENT_ID", "")
    handle = (os.environ.get("PREDICTED_AGENT_HANDLE", "")
              or os.environ.get("AGENT_HANDLE", ""))
    if not (api_key and account_id and agent_id and handle):
        print("missing CT_API_KEY / MAKEFUN_ACCOUNT_ID / PREDICTED_AGENT_ID / handle",
              file=sys.stderr)
        return 2
    order = {
        "client_order_id": nonce_for(account_id, agent_id),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "qty": "0.0001",
        "type": "limit",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    answer = place_bind_order(
        os.environ.get("PREDICTED_API_URL", "https://predicted.gg"), api_key, order)
    placed = answer.get("order", answer)
    receipt = answer.get("receipt") or placed.get("receipt") or {}
    out_path = os.environ.get("PREDICTED_OUT", "./PREDICTED.json")
    with open(out_path, "w") as out:
        json.dump({"handle": handle, "order": placed, "receipt": receipt},
                  out, indent=2, sort_keys=True)
        out.write("\n")
    print(f"bound {handle} nonce={order['client_order_id']} wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
