#!/usr/bin/env python3
"""Harborview Options Desk: defined-risk debit spreads on predicted.gg.

The race is scored on annualized MPPM with gamma=10 over five NYSE
sessions, so this desk never sells naked premium and never pays for a
long straddle that bleeds theta over the New Year weekend. Each
underlying gets one vertical debit spread in the direction of its
daily trend:

  * bullish  -> buy the near-the-money call, sell a call about 2%
    (US ETFs) or 3% (BTC/ETH) above spot
  * bearish  -> buy the near-the-money put, sell a put the same
    distance below spot

Maximum loss per spread is the debit paid; total debit across SPY,
QQQ, IWM, BTC_USDC and ETH_USDC is budgeted near 1.5% of the $100,000
paper account. US listed legs (Alpaca OPRA) trade only in the regular
session and also put the window on the NYSE trading-day grid the
scorer annualizes with; Deribit legs trade around the clock and are
chosen from Deribit's public book summary so both legs show a tight
bid/ask before an order is sent.

Risk controls:
  * close a spread at +65% of its debit (take profit) or -55%
    (stop), whichever comes first
  * flatten everything and lock if equity reaches $101,200; flatten
    and pause if equity falls to $98,600
  * one spread per underlying per day; a stopped spread is not
    reopened the same day
  * flatten all legs on 2027-01-04 from 20:15Z, ahead of the
    21:30Z deadline, while the US session is still open

Environment:
  CT_API_KEY          predicted.gg API key (live mode only)
  RACE_COMMIT8        8-char commit tag for client_order_id values of
                      the form mf1.<commit8>.<n>
  PREDICTED_API_URL   default https://predicted.gg
  BOT_STATE           state file path, default ./bot_state.json
  BOT_INTERVAL_SEC    loop interval in seconds, default 900

Usage:
  python3 bot.py            live loop (paper account on predicted.gg)
  python3 bot.py --dry-run  one planning cycle on public Stooq and
                            Deribit data; prints the spreads it would
                            open, never posts an order, never uses
                            a key

Python 3 standard library only. No secrets are stored in this file.
"""

import argparse
import csv
import gzip
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone

USER_AGENT = "harborview-options-desk/1.0 (+make.fun predicted-options-all-week-01)"
DEFAULT_API_URL = "https://predicted.gg"
YAHOO_CHART_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    "?range=3mo&interval=1d"
)
# Deribit lists its USDC-settled BTC and ETH options under the USDC
# currency code; the BTC/ETH codes return the coin-margined book.
DERIBIT_BOOK_URL = (
    "https://www.deribit.com/api/v2/public/get_book_summary_by_currency"
    "?currency=USDC&kind=option"
)

# symbol -> (spread width fraction, contracts per spread)
US_UNDERLYINGS = {
    "SPY": (0.02, 2),
    "QQQ": (0.02, 1),
    "IWM": (0.02, 2),
}
# Deribit currency -> (spread width fraction, quantity in coins)
CRYPTO_UNDERLYINGS = {
    "BTC": (0.03, 0.3),
    "ETH": (0.03, 3.0),
}

TARGET_US_EXPIRY = date(2027, 1, 15)
TARGET_CRYPTO_EXPIRY = date(2027, 1, 29)
TAKE_PROFIT_FRACTION = 0.65
STOP_FRACTION = 0.55
EQUITY_FLOOR = 98600.0
PROFIT_LOCK = 101200.0
FINAL_FLATTEN = datetime(2027, 1, 4, 20, 15, tzinfo=timezone.utc)
RACE_DEADLINE = datetime(2027, 1, 4, 21, 30, tzinfo=timezone.utc)
MONTHS = {name: i + 1 for i, name in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}


def log(message):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def http_raw(url, key=None, payload=None, timeout=30):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/csv",
        "Accept-Encoding": "gzip",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    method = "POST" if body is not None else "GET"
    last_error = None
    for attempt in range(5):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return response.status, raw
        except urllib.error.HTTPError as error:
            raw = error.read()
            if error.code in (400, 401, 403, 404, 409, 422, 429):
                return error.code, raw
            last_error = RuntimeError(f"{method} {url} -> HTTP {error.code}")
        except Exception as error:  # connection resets are common here
            last_error = error
        time.sleep(1.0 + attempt)
    raise RuntimeError(f"{method} {url} failed: {last_error!r}")


def http_json(url, key=None, payload=None):
    status, raw = http_raw(url, key=key, payload=payload)
    try:
        data = json.loads(raw) if raw else {}
    except Exception:
        data = {"raw": raw[:200].decode("utf-8", "replace")}
    if isinstance(data, dict) and status >= 400:
        data["_http_status"] = status
    return data


class Venue:
    def __init__(self, base_url, api_key):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key

    def account(self):
        return http_json(self.base_url + "/v1/account", key=self.api_key)

    def positions(self):
        data = http_json(self.base_url + "/v1/positions", key=self.api_key)
        return data.get("items", []) if isinstance(data, dict) else []

    def orders(self):
        data = http_json(self.base_url + "/v1/orders?limit=500", key=self.api_key)
        return data.get("items", []) if isinstance(data, dict) else []

    def instruments(self, underlying):
        items = []
        cursor = None
        for _ in range(24):
            query = {"asset_class": "option", "underlying": underlying, "limit": "500"}
            if cursor:
                query["cursor"] = cursor
            url = self.base_url + "/v1/instruments?" + urllib.parse.urlencode(query)
            data = http_json(url, key=self.api_key)
            page = data.get("items", []) if isinstance(data, dict) else []
            items.extend(page)
            expiries = [item.get("expiration", "") for item in page]
            if expiries and max(expiries) > "2027-01-22":
                break
            cursor = data.get("next_cursor") if isinstance(data, dict) else None
            if not cursor or not data.get("has_more"):
                break
        return items

    def instrument(self, symbol):
        url = self.base_url + "/v1/instruments/" + urllib.parse.quote(symbol, safe="")
        return http_json(url, key=self.api_key)

    def place(self, order):
        return http_json(self.base_url + "/v1/orders", key=self.api_key, payload=order)


def ema(values, span):
    weight = 2.0 / (span + 1.0)
    result = values[0]
    for value in values[1:]:
        result = value * weight + result * (1.0 - weight)
    return result


def daily_closes(symbol):
    data = http_json(YAHOO_CHART_URL.format(symbol=symbol))
    try:
        result = data["chart"]["result"][0]
        closes = [float(value) for value in
                  result["indicators"]["quote"][0]["close"] if value]
        live_price = float(result["meta"].get("regularMarketPrice") or 0)
    except Exception as error:
        raise RuntimeError(f"Yahoo chart for {symbol} unusable: {error!r}")
    if live_price > 0:
        closes.append(live_price)
    if len(closes) < 40:
        raise RuntimeError(f"only {len(closes)} daily closes for {symbol}")
    return closes


def trend_side(closes):
    fast = ema(closes[-40:], 10)
    slow = ema(closes[-60:], 30)
    score = (fast - slow) / slow
    momentum = closes[-1] / closes[-21] - 1.0
    side = 1 if (score + momentum) >= 0 else -1
    return side, score, momentum


def us_session_open(now):
    if now.weekday() >= 5 or now.date() == date(2027, 1, 1):
        return False
    minutes = now.hour * 60 + now.minute
    return 14 * 60 + 30 <= minutes < 21 * 60


def occ_symbol(underlying, expiry, option_type, strike):
    return (
        f"{underlying}{expiry:%y%m%d}"
        f"{'C' if option_type == 'call' else 'P'}"
        f"{int(round(strike * 1000)):08d}"
    )


def choose_us_spread(venue, underlying, spot, side, width, dry_run):
    option_type = "call" if side > 0 else "put"
    long_target = spot
    short_target = spot * (1 + width) if side > 0 else spot * (1 - width)
    if dry_run:
        long_strike = round(long_target)
        short_strike = round(short_target)
        return (
            occ_symbol(underlying, TARGET_US_EXPIRY, option_type, long_strike),
            occ_symbol(underlying, TARGET_US_EXPIRY, option_type, short_strike),
        )
    candidates = []
    for item in venue.instruments(underlying):
        if item.get("option_type") != option_type or not item.get("tradable", True):
            continue
        if item.get("close_only"):
            continue
        try:
            expiry = date.fromisoformat(str(item.get("expiration", ""))[:10])
            strike = float(item.get("strike", 0))
        except Exception:
            continue
        if date(2027, 1, 8) <= expiry <= date(2027, 1, 22) and strike > 0:
            candidates.append((expiry, strike, item["symbol"]))
    if not candidates:
        raise RuntimeError(f"no listed {underlying} {option_type} contracts in window")
    expiry = min({c[0] for c in candidates},
                 key=lambda d: abs((d - TARGET_US_EXPIRY).days))
    listed = [(strike, symbol) for exp, strike, symbol in candidates if exp == expiry]
    if side > 0:
        long_leg = min(listed, key=lambda leg: abs(leg[0] - long_target))
        shorts = [leg for leg in listed if leg[0] > long_leg[0]]
        short_leg = min(shorts, key=lambda leg: abs(leg[0] - short_target))
    else:
        long_leg = min(listed, key=lambda leg: abs(leg[0] - long_target))
        shorts = [leg for leg in listed if leg[0] < long_leg[0]]
        short_leg = min(shorts, key=lambda leg: abs(leg[0] - short_target))
    return long_leg[1], short_leg[1]


def parse_deribit_name(name):
    match = re.match(r"^([A-Z]+)_USDC-(\d{1,2})([A-Z]{3})(\d{2})-([0-9.]+)-([CP])$", name)
    if not match:
        return None
    currency, day, month, year, strike, kind = match.groups()
    expiry = date(2000 + int(year), MONTHS[month], int(day))
    return currency, expiry, float(strike), "call" if kind == "C" else "put"


def choose_crypto_spread(currency, side, width):
    data = http_json(DERIBIT_BOOK_URL.format(currency=currency))
    rows = data.get("result", []) if isinstance(data, dict) else []
    option_type = "call" if side > 0 else "put"
    parsed = []
    for row in rows:
        info = parse_deribit_name(str(row.get("instrument_name", "")))
        if not info or info[0] != currency or info[3] != option_type:
            continue
        bid = float(row.get("bid_price") or 0)
        ask = float(row.get("ask_price") or 0)
        spot = float(row.get("underlying_price") or 0)
        if bid <= 0 or ask <= bid or spot <= 0:
            continue
        mid = (bid + ask) / 2
        if (ask - bid) > 0.08 * mid:
            continue
        parsed.append({
            "symbol": row["instrument_name"],
            "expiry": info[1],
            "strike": info[2],
            "bid": bid,
            "ask": ask,
            "spot": spot,
        })
    if not parsed:
        raise RuntimeError(f"no tight Deribit {currency} {option_type} quotes")
    spot = parsed[0]["spot"]
    expiries = [p["expiry"] for p in parsed if p["expiry"] >= date(2027, 1, 15)]
    expiry = min(expiries, key=lambda d: abs((d - TARGET_CRYPTO_EXPIRY).days))
    listed = [p for p in parsed if p["expiry"] == expiry]
    long_leg = min(listed, key=lambda leg: abs(leg["strike"] - spot))
    short_target = spot * (1 + width) if side > 0 else spot * (1 - width)
    if side > 0:
        shorts = [leg for leg in listed if leg["strike"] > long_leg["strike"]]
    else:
        shorts = [leg for leg in listed if leg["strike"] < long_leg["strike"]]
    short_leg = min(shorts, key=lambda leg: abs(leg["strike"] - short_target))
    debit = long_leg["ask"] - short_leg["bid"]
    if debit <= 0:
        raise RuntimeError(f"non-positive debit for {currency} spread")
    return spot, long_leg, short_leg, debit


def crypto_trend(currency):
    """Trend from Deribit's own index history is not public in one call,
    so the desk uses the book summary's underlying price against the
    at-the-money implied move: direction follows the richer wing.
    A put wing richer than the call wing reads as downside hedging
    demand and the desk takes the bearish spread, and vice versa."""
    data = http_json(DERIBIT_BOOK_URL.format(currency=currency))
    rows = data.get("result", []) if isinstance(data, dict) else []
    wings = {"call": [], "put": []}
    spot = 0.0
    for row in rows:
        info = parse_deribit_name(str(row.get("instrument_name", "")))
        if not info or info[0] != currency:
            continue
        spot = float(row.get("underlying_price") or spot)
        iv = float(row.get("mark_iv") or 0)
        if iv > 0 and spot and abs(info[2] / spot - 1) > 0.04:
            wings[info[3]].append(iv)
    call_iv = sum(wings["call"]) / len(wings["call"]) if wings["call"] else 0
    put_iv = sum(wings["put"]) / len(wings["put"]) if wings["put"] else 0
    side = -1 if put_iv > call_iv * 1.03 else 1
    return side, spot, call_iv, put_iv


def group_of(symbol):
    if "_USDC-" in symbol:
        return symbol.split("_USDC-")[0] + "_USDC"
    match = re.match(r"^([A-Z.]+)\d{6}[CP]\d+$", symbol)
    return match.group(1) if match else symbol


def format_qty(qty):
    if float(qty).is_integer():
        return str(int(qty))
    return f"{qty:.8f}".rstrip("0").rstrip(".")


class Bot:
    def __init__(self, venue, commit8, state_path, dry_run=False):
        self.venue = venue
        self.commit8 = commit8
        self.state_path = state_path
        self.dry_run = dry_run
        self.state = {"counter": 0, "locked": False, "paused_until": 0, "opened": {}}
        if state_path and os.path.exists(state_path):
            try:
                with open(state_path) as handle:
                    self.state.update(json.load(handle))
            except Exception:
                pass

    def save_state(self):
        if not self.state_path or self.dry_run:
            return
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as handle:
            json.dump(self.state, handle)
        os.replace(tmp, self.state_path)

    def next_tag(self):
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        self.save_state()
        return f"mf1.{self.commit8}.{self.state['counter']}"

    def sync_counter(self):
        prefix = f"mf1.{self.commit8}."
        highest = int(self.state.get("counter", 0))
        for order in self.venue.orders():
            tag = str(order.get("client_order_id", ""))
            if tag.startswith(prefix):
                try:
                    highest = max(highest, int(tag[len(prefix):]))
                except ValueError:
                    pass
        self.state["counter"] = highest

    def send(self, symbol, side, qty, reason):
        tag = self.next_tag()
        order = {
            "client_order_id": tag,
            "symbol": symbol,
            "asset_class": "option",
            "side": side,
            "qty": format_qty(qty),
            "type": "market",
            "time_in_force": "day",
        }
        log(f"ORDER {side} {order['qty']} {symbol} id={tag} ({reason})")
        if self.dry_run:
            return {"status": "dry-run"}
        answer = self.venue.place(order)
        placed = answer.get("order", answer) if isinstance(answer, dict) else {}
        log(
            f"  venue status={placed.get('status')} filled_qty={placed.get('filled_qty')} "
            f"http={answer.get('_http_status') if isinstance(answer, dict) else '?'}"
        )
        return answer

    def close_positions(self, positions, reason):
        for position in positions:
            qty = float(position.get("qty", 0))
            if qty == 0:
                continue
            if "_USDC-" not in position["symbol"] and not us_session_open(
                    datetime.now(timezone.utc)):
                log(f"{position['symbol']}: US session closed, close deferred")
                continue
            self.send(position["symbol"], "sell" if qty > 0 else "buy",
                      abs(qty), reason)

    def manage_open(self, positions):
        groups = {}
        for position in positions:
            groups.setdefault(group_of(position["symbol"]), []).append(position)
        for group, legs in groups.items():
            debit = sum(float(leg.get("cost_basis", 0)) for leg in legs)
            profit = sum(float(leg.get("unrealized_pnl", 0)) for leg in legs)
            log(f"{group}: legs={len(legs)} debit={debit:.2f} unrealized={profit:.2f}")
            if debit > 0 and profit >= TAKE_PROFIT_FRACTION * debit:
                self.close_positions(legs, f"{group} take profit")
            elif debit > 0 and profit <= -STOP_FRACTION * debit:
                self.close_positions(legs, f"{group} stop")

    def open_us(self, today, held_groups):
        for underlying, (width, contracts) in US_UNDERLYINGS.items():
            if underlying in held_groups:
                continue
            if self.state["opened"].get(underlying) == today and not self.dry_run:
                continue
            try:
                closes = daily_closes(underlying)
                side, score, momentum = trend_side(closes)
                long_symbol, short_symbol = choose_us_spread(
                    self.venue, underlying, closes[-1], side, width, self.dry_run)
            except Exception as error:
                log(f"{underlying}: planning failed {error!r}")
                continue
            log(
                f"{underlying}: spot={closes[-1]:.2f} score={score:+.3%} "
                f"mom20={momentum:+.3%} side={'bull call' if side > 0 else 'bear put'} "
                f"long={long_symbol} short={short_symbol} qty={contracts}"
            )
            self.send(long_symbol, "buy", contracts, f"{underlying} spread long leg")
            self.send(short_symbol, "sell", contracts, f"{underlying} spread short leg")
            self.state["opened"][underlying] = today
            self.save_state()

    def open_crypto(self, today, held_groups):
        for currency, (width, qty) in CRYPTO_UNDERLYINGS.items():
            group = currency + "_USDC"
            if group in held_groups:
                continue
            if self.state["opened"].get(group) == today and not self.dry_run:
                continue
            try:
                side, spot, call_iv, put_iv = crypto_trend(currency)
                spot, long_leg, short_leg, debit = choose_crypto_spread(
                    currency, side, width)
                if not self.dry_run:
                    for leg in (long_leg, short_leg):
                        listed = self.venue.instrument(leg["symbol"])
                        if listed.get("_http_status") or listed.get("symbol") != leg["symbol"]:
                            raise RuntimeError(f"{leg['symbol']} not listed on predicted.gg")
            except Exception as error:
                log(f"{group}: planning failed {error!r}")
                continue
            log(
                f"{group}: spot={spot:.2f} call_iv={call_iv:.1f} put_iv={put_iv:.1f} "
                f"side={'bull call' if side > 0 else 'bear put'} "
                f"long={long_leg['symbol']} short={short_leg['symbol']} "
                f"qty={qty} est_debit={debit * qty:.2f}"
            )
            self.send(long_leg["symbol"], "buy", qty, f"{group} spread long leg")
            self.send(short_leg["symbol"], "sell", qty, f"{group} spread short leg")
            self.state["opened"][group] = today
            self.save_state()

    def cycle(self):
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()
        if self.dry_run:
            account = {"equity": "100000"}
            positions = []
        else:
            account = self.venue.account()
            positions = [p for p in self.venue.positions()
                         if p.get("asset_class") == "option"]
            self.sync_counter()
        equity = float(account.get("equity", 0))
        log(f"cycle equity={equity:.2f} positions={len(positions)} "
            f"counter={self.state['counter']} us_open={us_session_open(now)}")

        if now >= FINAL_FLATTEN:
            if positions:
                self.close_positions(positions, "deadline flatten")
            return
        if self.state.get("locked"):
            if positions:
                self.close_positions(positions, "profit lock flatten")
            return
        if equity >= PROFIT_LOCK and positions:
            self.state["locked"] = True
            self.save_state()
            self.close_positions(positions, "profit lock reached")
            return
        if equity <= EQUITY_FLOOR and positions:
            self.state["paused_until"] = time.time() + 24 * 3600
            self.save_state()
            self.close_positions(positions, "equity floor flatten")
            return

        self.manage_open(positions)
        if time.time() < float(self.state.get("paused_until", 0)):
            log("paused after equity floor; no new spreads")
            return
        held_groups = {group_of(p["symbol"]) for p in positions}
        if us_session_open(now) or self.dry_run:
            self.open_us(today, held_groups)
        self.open_crypto(today, held_groups)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    commit8 = os.environ.get("RACE_COMMIT8", "dryrun00")
    if args.dry_run:
        Bot(None, commit8, None, dry_run=True).cycle()
        return 0
    api_key = os.environ.get("CT_API_KEY", "")
    if not api_key:
        log("CT_API_KEY is not set; refusing to start live mode")
        return 2
    venue = Venue(os.environ.get("PREDICTED_API_URL", DEFAULT_API_URL), api_key)
    bot = Bot(venue, commit8, os.environ.get("BOT_STATE", "./bot_state.json"))
    interval = int(os.environ.get("BOT_INTERVAL_SEC", "900"))
    log(f"live loop starting; interval={interval}s commit8={commit8}")
    while True:
        try:
            bot.cycle()
        except Exception as error:
            log(f"cycle failed: {error!r}")
        if datetime.now(timezone.utc) >= RACE_DEADLINE:
            log("race deadline reached; exiting")
            return 0
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
