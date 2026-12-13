import os, json, time, threading, queue, secrets, hashlib
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh
import requests
from dotenv import load_dotenv, set_key

load_dotenv()

st.set_page_config(page_title="MCX NatGas Pair Arbitrage", layout="wide")
st.title("MCX Natural Gas ↔ Natural Gas Mini Arbitrage")
st.caption("FYERS v3 market data • Paper trading only • Equal underlying quantity • LTP display only; bid/ask drives signals and simulated fills")

# ---------- Configuration ----------
DEFAULT_NG = os.getenv("NG_SYMBOL", "MCX:NATURALGAS26DECFUT")
DEFAULT_MINI = os.getenv("NGMINI_SYMBOL", "MCX:NATGASMINI26DECFUT")
APP_ID = os.getenv("FYERS_APP_ID", "")
APP_SECRET = os.getenv("FYERS_APP_SECRET", "")
ACCESS_TOKEN = os.getenv("FYERS_ACCESS_TOKEN", "")
REDIRECT_URI = os.getenv("FYERS_REDIRECT_URI", "http://localhost:8501")
FYERS_AUTH_URL = "https://api-t1.fyers.in/api/v3/generate-authcode"
FYERS_TOKEN_URL = "https://api-t1.fyers.in/api/v3/validate-authcode"

if "fyers_access_token" not in st.session_state:
    st.session_state.fyers_access_token = ACCESS_TOKEN

# Persist OAuth state outside Streamlit session_state. The browser redirect can
# create a fresh Streamlit session, so session-only state is not reliable.
OAUTH_STATE_FILE = Path(".fyers_oauth_state")
def load_or_create_oauth_state() -> str:
    try:
        existing = OAUTH_STATE_FILE.read_text(encoding="utf-8").strip()
        if existing:
            return existing
    except OSError:
        pass
    value = secrets.token_urlsafe(32)
    OAUTH_STATE_FILE.write_text(value, encoding="utf-8")
    return value

def rotate_oauth_state() -> str:
    value = secrets.token_urlsafe(32)
    OAUTH_STATE_FILE.write_text(value, encoding="utf-8")
    return value

if "fyers_oauth_state" not in st.session_state:
    st.session_state.fyers_oauth_state = load_or_create_oauth_state()

def exchange_auth_code(auth_code: str) -> str:
    """Exchange the one-time FYERS auth code for today's access token."""
    app_id_hash = hashlib.sha256(f"{APP_ID}:{APP_SECRET}".encode("utf-8")).hexdigest()
    response = requests.post(
        FYERS_TOKEN_URL,
        json={
            "grant_type": "authorization_code",
            "appIdHash": app_id_hash,
            "code": auth_code,
        },
        headers={"Content-Type": "application/json"},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("s") != "ok" or not payload.get("access_token"):
        raise RuntimeError(payload.get("message") or f"FYERS token exchange failed: {payload}")
    return payload["access_token"]

def persist_fyers_token(token: str):
    """Save the token locally in .env; do not commit this file."""
    env_path = Path(".env")
    if not env_path.exists():
        env_path.write_text("", encoding="utf-8")
    set_key(str(env_path), "FYERS_ACCESS_TOKEN", token)
    load_dotenv(override=True)

with st.sidebar:
    st.header("Strategy settings")
    ng_symbol = st.text_input("Natural Gas symbol", DEFAULT_NG)
    mini_symbol = st.text_input("Natural Gas Mini symbol", DEFAULT_MINI)
    ng_lot = st.number_input("NG lot size (units)", min_value=1, value=1250, step=1)
    mini_lot = st.number_input("Mini lot size (units)", min_value=1, value=250, step=1)
    entry_threshold = st.number_input("Entry threshold (₹)", min_value=0.01, value=0.30, step=0.01, format="%.2f")
    st.caption("Mean reversion: positive spread → SELL NG / BUY Mini; negative spread → BUY NG / SELL Mini. Exit ONLY when the executable liquidation spread reaches or crosses zero. No stop-loss or time-based exit.")
    max_quote_age_ms = st.number_input("Maximum quote age (ms)", min_value=250, max_value=10000, value=3000, step=250)
    max_quote_skew_ms = st.number_input("Maximum NG/Mini quote timestamp skew (ms)", min_value=50, max_value=5000, value=1000, step=50)
    fees_per_unit_roundtrip = st.number_input("Estimated all-in charges per unit, both legs (₹)", min_value=0.0, value=0.0, step=0.01,
                                              help="Enter your estimated combined brokerage, exchange charges, taxes and slippage per matched unit.")
    st.divider()
    st.header("FYERS OAuth login")
    st.caption("Enter your App ID, App Secret and the exact redirect URI registered in the FYERS API dashboard. Keep the secret private.")
    app_id_input = st.text_input("FYERS App ID", value=APP_ID)
    app_secret_input = st.text_input("FYERS App Secret", value=APP_SECRET, type="password")
    redirect_uri_input = st.text_input("Registered redirect URI", value=REDIRECT_URI)
    # Use the configured credentials for the callback exchange in this run.
    APP_ID = app_id_input.strip()
    APP_SECRET = app_secret_input.strip()
    REDIRECT_URI = redirect_uri_input.strip()

    if APP_ID and APP_SECRET and REDIRECT_URI:
        auth_params = {
            "client_id": APP_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "state": st.session_state.fyers_oauth_state,
        }
        login_url = FYERS_AUTH_URL + "?" + urlencode(auth_params)
        st.link_button("Login with FYERS", login_url, use_container_width=True)
    else:
        st.info("Enter App ID, App Secret and redirect URI to enable OAuth login.")

    # FYERS redirects back to this Streamlit URL with auth_code and state.
    callback_params = st.query_params
    returned_code = callback_params.get("auth_code")
    returned_state = callback_params.get("state")
    if returned_code:
        expected_state = load_or_create_oauth_state()
        if not returned_state or not secrets.compare_digest(str(returned_state), str(expected_state)):
            st.error(
                "OAuth state validation failed. The pending login state did not match. "
                "Start a fresh login from this same app URL; also verify the redirect URI."
            )
        elif not APP_ID or not APP_SECRET:
            st.error("App ID / App Secret are missing; configure them and retry.")
        else:
            try:
                new_token = exchange_auth_code(returned_code)
                st.session_state.fyers_access_token = new_token
                persist_fyers_token(new_token)
                st.session_state.fyers_oauth_state = rotate_oauth_state()
                st.query_params.clear()
                st.success("FYERS authentication successful. Access token saved locally.")
                st.rerun()
            except Exception as exc:
                st.error(f"FYERS authentication failed: {exc}")

    if st.session_state.fyers_access_token:
        st.success("Access token loaded")
    else:
        st.warning("Not authenticated. Complete FYERS login before connecting the feed.")
    st.caption("FYERS access tokens expire daily at 6:30 AM. Complete login and 2FA again each trading day. Do not share .env or commit it to Git.")

if ng_lot % mini_lot != 0 and mini_lot % ng_lot != 0:
    st.error("Lot sizes do not divide evenly. Cannot create exact equal quantities with whole lots.")
    st.stop()

# Find smallest exact equal unit quantity using whole contracts.
import math
matched_units = math.lcm(int(ng_lot), int(mini_lot))
ng_lots = matched_units // int(ng_lot)
mini_lots = matched_units // int(mini_lot)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Matched quantity", f"{matched_units:,} units")
c2.metric("NG contracts", f"{ng_lots} lot(s)")
c3.metric("Mini contracts", f"{mini_lots} lot(s)")
c4.metric("Entry threshold", f"±₹{entry_threshold:.2f}")

# ---------- Shared live feed ----------
if "feed_queue" not in st.session_state:
    st.session_state.feed_queue = queue.Queue()
if "prices" not in st.session_state:
    st.session_state.prices = {}
if "feed_thread_started" not in st.session_state:
    st.session_state.feed_thread_started = False
if "feed_status" not in st.session_state:
    st.session_state.feed_status = "Not connected"
if "trades" not in st.session_state:
    st.session_state.trades = []
if "position" not in st.session_state:
    st.session_state.position = None
if "last_signal" not in st.session_state:
    st.session_state.last_signal = "Waiting for prices"
if "last_update" not in st.session_state:
    st.session_state.last_update = None

def extract_quote(msg):
    """Normalize common FYERS SymbolUpdate payloads."""
    found = []
    items = msg if isinstance(msg, list) else [msg]
    for item in items:
        if not isinstance(item, dict):
            continue
        symbol = item.get("symbol") or item.get("n")
        if not symbol:
            continue
        # FYERS SymbolUpdate commonly exposes best prices as bid_price / ask_price.
        # Keep alternate names for SDK/feed-version compatibility.
        def num(*keys):
            for key in keys:
                value = item.get(key)
                if value is not None:
                    try:
                        parsed = float(value)
                        if parsed > 0:
                            return parsed
                    except (TypeError, ValueError):
                        pass
            return None

        found.append({
            "symbol": symbol,
            "ltp": num("ltp", "lp", "last_price"),
            "bid": num("bid_price", "bid", "bid_price1", "bp"),
            "ask": num("ask_price", "ask", "ask_price1", "sp"),
            "volume": num("vol_traded_today", "volume", "v"),
            "received_at": time.time(),
            # Retain field names for diagnosis without exposing credentials.
            "raw_keys": sorted(str(k) for k in item.keys()),
        })
    return found

def start_fyers_socket(app_id, access_token, symbols, out_queue):
    try:
        from fyers_apiv3.FyersWebsocket import data_ws
        def on_message(message):
            # FYERS sends connection/subscription acknowledgements as well as ticks.
            if isinstance(message, dict) and message.get("s") == "error":
                out_queue.put(("status", f"FYERS feed message error: {message}"))
            for q in extract_quote(message):
                out_queue.put(("quote", q))
        def on_error(message):
            out_queue.put(("status", f"Socket error: {message}"))
        def on_close(message):
            out_queue.put(("status", f"Socket closed: {message}"))
        def on_connect():
            out_queue.put(("status", "Connected"))
            socket.subscribe(symbols=symbols, data_type="SymbolUpdate")
        socket = data_ws.FyersDataSocket(
            access_token=f"{app_id}:{access_token}",
            log_path="",
            litemode=False,
            write_to_file=False,
            reconnect=True,
            on_connect=on_connect,
            on_close=on_close,
            on_error=on_error,
            on_message=on_message,
            reconnect_retry=10
        )
        # FYERS SDK requires connect() to establish the WebSocket.
        # keep_running() alone does not initiate the connection.
        out_queue.put(("status", "Starting WebSocket connection..."))
        socket.connect()
        socket.keep_running()
    except Exception as exc:
        out_queue.put(("status", f"WebSocket startup failed: {type(exc).__name__}: {exc}"))

def mark_price(symbol):
    q = st.session_state.prices.get(symbol, {})
    return q.get("ltp")


def quote_pair_status():
    """Require fresh two-sided quotes for both legs and limited receive-time skew."""
    now = time.time()
    ng_q = st.session_state.prices.get(ng_symbol, {})
    mini_q = st.session_state.prices.get(mini_symbol, {})
    for name, q in (("Natural Gas", ng_q), ("Natural Gas Mini", mini_q)):
        if not q.get("bid") or not q.get("ask") or q["bid"] <= 0 or q["ask"] <= 0:
            return False, f"Waiting for valid bid/ask on {name}"
        received = q.get("received_at")
        if received is None or (now - received) * 1000 > max_quote_age_ms:
            return False, f"{name} quote is stale"
    skew_ms = abs(ng_q["received_at"] - mini_q["received_at"]) * 1000
    if skew_ms > max_quote_skew_ms:
        return False, f"NG/Mini quote skew is {skew_ms:.0f} ms (limit {max_quote_skew_ms:.0f} ms)"
    return True, f"Quotes valid • skew {skew_ms:.0f} ms"


def executable_price(symbol, side):
    """Strict executable-side quote; never substitute LTP."""
    q = st.session_state.prices.get(symbol, {})
    received = q.get("received_at")
    if received is None or (time.time() - received) * 1000 > max_quote_age_ms:
        return None, "stale/missing quote"
    px = q.get("ask") if side == "BUY" else q.get("bid")
    if px is not None and px > 0:
        return float(px), "bid/ask"
    return None, "missing bid/ask"


def entry_midpoint_spread():
    """Signal from synchronized quote midpoints; fills still use executable bid/ask."""
    ng_q = st.session_state.prices.get(ng_symbol, {})
    mini_q = st.session_state.prices.get(mini_symbol, {})
    valid, _ = quote_pair_status()
    if not valid:
        return None, None
    ng_mid = (ng_q["bid"] + ng_q["ask"]) / 2
    mini_mid = (mini_q["bid"] + mini_q["ask"]) / 2
    return ng_mid - mini_mid


def entry_signal():
    """Mean-reversion entries using executable bid/ask prices."""
    ng_q = st.session_state.prices.get(ng_symbol, {})
    mini_q = st.session_state.prices.get(mini_symbol, {})
    valid, _ = quote_pair_status()
    if not valid:
        return None, None

    # Positive executable spread: NG is rich versus Mini.
    # Mean-reversion position: SELL NG / BUY Mini.
    short_edge = float(ng_q["bid"]) - float(mini_q["ask"])
    if short_edge >= entry_threshold - 1e-9:
        return "SHORT_SPREAD", short_edge

    # Negative executable spread: NG is cheap versus Mini.
    # Mean-reversion position: BUY NG / SELL Mini.
    long_edge = float(ng_q["ask"]) - float(mini_q["bid"])
    if long_edge <= -entry_threshold + 1e-9:
        return "LONG_SPREAD", long_edge

    return None, {"long_edge": long_edge, "short_edge": short_edge}


def liquidation_spread(direction):
    ng_q = st.session_state.prices.get(ng_symbol, {})
    mini_q = st.session_state.prices.get(mini_symbol, {})
    valid, _ = quote_pair_status()
    if not valid:
        return None
    if direction == "SHORT_SPREAD":
        return ng_q["ask"] - mini_q["bid"]
    return ng_q["bid"] - mini_q["ask"]


def close_position(reason):
    pos = st.session_state.position
    if not pos:
        return
    quotes_valid, quote_status = quote_pair_status()
    if not quotes_valid:
        st.session_state.last_signal = f"Close pending: {quote_status}"
        return
    # Reverse the opening sides to close. Exit prices use executable side.
    ng_exit_side = "SELL" if pos["ng_side"] == "BUY" else "BUY"
    mini_exit_side = "SELL" if pos["mini_side"] == "BUY" else "BUY"
    ng_exit, ng_basis = executable_price(ng_symbol, ng_exit_side)
    mini_exit, mini_basis = executable_price(mini_symbol, mini_exit_side)
    if ng_exit is None or mini_exit is None:
        st.session_state.last_signal = "Exit pending: waiting for both exit prices"
        return
    qty = pos["matched_units"]
    ng_pnl = qty * (ng_exit - pos["ng_entry"]) if pos["ng_side"] == "BUY" else qty * (pos["ng_entry"] - ng_exit)
    mini_pnl = qty * (mini_exit - pos["mini_entry"]) if pos["mini_side"] == "BUY" else qty * (pos["mini_entry"] - mini_exit)
    gross = ng_pnl + mini_pnl
    estimated_fees = qty * fees_per_unit_roundtrip
    net = gross - estimated_fees
    st.session_state.trades.append({
        "Entry time": pos["entry_time"], "Exit time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "Direction": pos["direction"], "NG entry": pos["ng_entry"], "NG exit": ng_exit,
        "Mini entry": pos["mini_entry"], "Mini exit": mini_exit,
        "Matched units": qty, "NG P&L": ng_pnl, "Mini P&L": mini_pnl,
        "Gross P&L": gross, "Est. charges": estimated_fees, "Net P&L": net,
        "Exit reason": reason, "Fill basis": f"NG {pos['ng_basis']}/{ng_basis}; Mini {pos['mini_basis']}/{mini_basis}"
    })
    st.session_state.position = None
    st.session_state.last_signal = f"Closed position: {reason}"

def open_position(direction, signal_edge=None):
    # Paper fills use executable bid/ask prices; never substitute LTP.
    if st.session_state.position is not None:
        st.session_state.last_signal = "Entry skipped: a paper position is already open"
        return False

    quotes_valid, quote_status = quote_pair_status()
    if not quotes_valid:
        st.session_state.last_signal = f"Entry blocked: {quote_status}"
        return False

    if direction == "SHORT_SPREAD":
        ng_side, mini_side = "SELL", "BUY"
    elif direction == "LONG_SPREAD":
        ng_side, mini_side = "BUY", "SELL"
    else:
        st.session_state.last_signal = f"Entry blocked: unknown direction {direction}"
        return False

    ng_entry, ng_basis = executable_price(ng_symbol, ng_side)
    mini_entry, mini_basis = executable_price(mini_symbol, mini_side)
    if ng_entry is None or mini_entry is None:
        st.session_state.last_signal = (
            f"Entry blocked: NG={ng_entry} ({ng_basis}); Mini={mini_entry} ({mini_basis})"
        )
        return False

    st.session_state.position = {
        "direction": direction, "ng_side": ng_side, "mini_side": mini_side,
        "ng_entry": ng_entry, "mini_entry": mini_entry,
        "ng_basis": ng_basis, "mini_basis": mini_basis,
        "matched_units": matched_units,
        "entry_spread": ng_entry - mini_entry,
        "signal_edge": signal_edge,
        "entry_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ng_lots": ng_lots, "mini_lots": mini_lots
    }
    st.session_state.last_signal = (
        f"PAPER POSITION OPEN: {direction} | NG {ng_side} @ {ng_entry:.2f}; "
        f"Mini {mini_side} @ {mini_entry:.2f}"
    )
    return True

# Start feed only after explicit click.
if st.button("Connect / reconnect FYERS live feed", type="primary", use_container_width=True):
    active_token = st.session_state.fyers_access_token
    if not APP_ID or not active_token:
        st.error("Complete FYERS OAuth login first.")
    else:
        t = threading.Thread(target=start_fyers_socket,
                             args=(APP_ID, active_token, [ng_symbol, mini_symbol], st.session_state.feed_queue),
                             daemon=True)
        t.start()
        st.session_state.feed_thread_started = True
        st.session_state.feed_status = "Connecting..."

# Drain websocket queue on Streamlit's main thread.
while True:
    try:
        kind, payload = st.session_state.feed_queue.get_nowait()
    except queue.Empty:
        break
    if kind == "status":
        st.session_state.feed_status = str(payload)
    elif kind == "quote":
        st.session_state.prices[payload["symbol"]] = payload
        st.session_state.last_update = datetime.now().strftime("%H:%M:%S")

ng_ltp = mark_price(ng_symbol)
mini_ltp = mark_price(mini_symbol)
spread = (ng_ltp - mini_ltp) if ng_ltp is not None and mini_ltp is not None else None

# ---------- Strategy engine (paper only; executable bid/ask spreads) ----------
quotes_valid, quote_status = quote_pair_status()
pos = st.session_state.position

if pos:
    close_spread = liquidation_spread(pos["direction"])
    if close_spread is None:
        st.session_state.last_signal = f"Position open; exit checks paused: {quote_status}"
    else:
        ng_q = st.session_state.prices.get(ng_symbol, {})
        mini_q = st.session_state.prices.get(mini_symbol, {})
        # IMPORTANT: use the EXECUTABLE liquidation spread, not midpoint/LTP.
        # SHORT_SPREAD = SELL NG / BUY Mini. To close profitably, buy NG at ask
        # and sell Mini at bid; convergence is reached when NG ask - Mini bid <= 0.
        # LONG_SPREAD = BUY NG / SELL Mini. To close, sell NG at bid and buy Mini
        # at ask; convergence is reached when NG bid - Mini ask >= 0.
        if pos["direction"] == "SHORT_SPREAD":
            converged = close_spread <= 0.0
            exit_test = "NG ask − Mini bid ≤ 0"
        else:  # LONG_SPREAD
            converged = close_spread >= 0.0
            exit_test = "NG bid − Mini ask ≥ 0"

        if converged:
            close_position(f"Executable spread converged / crossed zero ({exit_test}; close spread ₹{close_spread:.2f})")
        else:
            st.session_state.last_signal = (
                f"Position open • executable close spread ₹{close_spread:.2f} "
                f"• waiting for {'≤ 0' if pos['direction'] == 'SHORT_SPREAD' else '≥ 0'}"
            )
else:
    if not quotes_valid:
        st.session_state.last_signal = f"Entry scanner waiting: {quote_status}"
    else:
        candidate_direction, candidate_edge = entry_signal()
        if candidate_direction:
            open_position(candidate_direction, candidate_edge)
        else:
            edges = candidate_edge
            if isinstance(edges, dict):
                st.session_state.last_signal = (
                    f"No entry • short edge (NG Bid − Mini Ask) ₹{edges['short_edge']:.2f} "
                    f"(needs ≥ +₹{entry_threshold:.2f}); long edge "
                    f"(NG Ask − Mini Bid) ₹{edges['long_edge']:.2f} "
                    f"(needs ≤ -₹{entry_threshold:.2f})"
                )
            else:
                st.session_state.last_signal = f"Entry scanner waiting: {quote_status}"

# Rerun once per second so queued WebSocket ticks update the dashboard.
st_autorefresh(interval=1000, key="natgas_live_refresh")

# ---------- Dashboard ----------
status_col, update_col, spread_col = st.columns(3)
status_col.metric("Feed status", st.session_state.feed_status)
update_col.metric("Last tick received", st.session_state.last_update or "—")
spread_col.metric("Live spread (NG − Mini)", f"₹{spread:.2f}" if spread is not None else "Waiting")

p1, p2 = st.columns(2)
with p1:
    st.subheader("Natural Gas")
    st.metric("LTP", f"₹{ng_ltp:.2f}" if ng_ltp is not None else "—")
    q = st.session_state.prices.get(ng_symbol, {})
    st.write(f"Bid: {q.get('bid', '—')}  |  Ask: {q.get('ask', '—')}")
with p2:
    st.subheader("Natural Gas Mini")
    st.metric("LTP", f"₹{mini_ltp:.2f}" if mini_ltp is not None else "—")
    q = st.session_state.prices.get(mini_symbol, {})
    st.write(f"Bid: {q.get('bid', '—')}  |  Ask: {q.get('ask', '—')}")

with st.expander("Feed diagnostics (use if scanner is paused)"):
    for label, symbol in (("Natural Gas", ng_symbol), ("Natural Gas Mini", mini_symbol)):
        q = st.session_state.prices.get(symbol, {})
        received = q.get("received_at")
        age_ms = (time.time() - received) * 1000 if received else None
        st.write(
            f"**{label}** — bid={q.get('bid')}, ask={q.get('ask')}, "
            f"quote age={age_ms:.0f} ms" if age_ms is not None else
            f"**{label}** — no quote received yet"
        )
        if q.get("raw_keys"):
            st.caption("FYERS fields received: " + ", ".join(q["raw_keys"]))
    st.caption("MEAN REVERSION — Positive spread: NG Bid − Mini Ask ≥ threshold → SELL NG / BUY Mini. Negative spread: NG Ask − Mini Bid ≤ −threshold → BUY NG / SELL Mini. Exit ONLY on executable liquidation-spread convergence/crossing of zero. No stop-loss or time-based exit. LTP is display-only.")

if spread is not None:
    st.caption(f"Indicative LTP spread (display only): ₹{spread:.2f}")
    valid, status_text = quote_pair_status()
    if valid:
        q_ng = st.session_state.prices[ng_symbol]
        q_mini = st.session_state.prices[mini_symbol]
        short_edge = q_ng["bid"] - q_mini["ask"]
        long_edge = q_ng["ask"] - q_mini["bid"]
        d1, d2 = st.columns(2)
        d1.metric("Executable short-spread edge", f"₹{short_edge:.2f}",
                  "Sell NG bid / Buy Mini ask")
        d2.metric("Executable long-spread (signed)", f"₹{long_edge:.2f}",
                  "NG ask − Mini bid • Buy NG / Sell Mini")
        if st.session_state.position:
            st.info(st.session_state.last_signal)
        elif short_edge >= entry_threshold - 1e-9:
            st.success(f"Mean-reversion entry: SELL {ng_lots} NG lot(s) / BUY {mini_lots} Mini lot(s)")
        elif long_edge <= -entry_threshold + 1e-9:
            st.success(f"Mean-reversion entry: BUY {ng_lots} NG lot(s) / SELL {mini_lots} Mini lot(s)")
        else:
            st.info("No entry: positive spread must be ≥ +threshold or negative spread must be ≤ −threshold.")
    else:
        st.warning(f"Scanner paused: {status_text}")
else:
    st.info("Waiting for LTP updates.")
    valid, status_text = quote_pair_status()
    st.warning(f"Scanner paused: {status_text}")

st.subheader("Strategy engine status")
st.info(st.session_state.last_signal)

st.subheader("Open paper position")
pos = st.session_state.position
if pos:
    ng_exit_side = "SELL" if pos["ng_side"] == "BUY" else "BUY"
    mini_exit_side = "SELL" if pos["mini_side"] == "BUY" else "BUY"
    ng_now, _ = executable_price(ng_symbol, ng_exit_side)
    mini_now, _ = executable_price(mini_symbol, mini_exit_side)
    qty = pos["matched_units"]
    if ng_now is not None and mini_now is not None:
        ng_unreal = (qty * (ng_now - pos["ng_entry"])) if pos["ng_side"] == "BUY" else (qty * (pos["ng_entry"] - ng_now))
        mini_unreal = (qty * (mini_now - pos["mini_entry"])) if pos["mini_side"] == "BUY" else (qty * (pos["mini_entry"] - mini_now))
        unreal_label = f"₹{ng_unreal + mini_unreal:,.2f}"
    else:
        unreal_label = "Waiting for fresh bid/ask"
    st.write(f"**{pos['direction']}** | Executable entry spread: ₹{pos['entry_spread']:.2f} | Entry time: {pos['entry_time']}")
    a,b,c = st.columns(3)
    a.metric("NG entry", f"₹{pos['ng_entry']:.2f}", f"{pos['ng_side']} • {pos['ng_lots']} lot")
    b.metric("Mini entry", f"₹{pos['mini_entry']:.2f}", f"{pos['mini_side']} • {pos['mini_lots']} lots")
    c.metric("Estimated liquidation P&L", unreal_label)
    st.caption("Unrealized P&L marks both legs at executable liquidation-side bid/ask; it excludes charges.")
    if st.button("Close paper position now"):
        close_position("Manual close")
        st.rerun()
else:
    st.write("No open paper position.")

st.subheader("Closed trades / P&L ledger")
trades = pd.DataFrame(st.session_state.trades)
if not trades.empty:
    total = trades["Net P&L"].sum()
    wins = int((trades["Net P&L"] > 0).sum())
    x,y,z = st.columns(3)
    x.metric("Closed trades", len(trades))
    y.metric("Net realized P&L", f"₹{total:,.2f}")
    z.metric("Winning trades", f"{wins}/{len(trades)}")
    st.dataframe(trades.iloc[::-1], use_container_width=True, hide_index=True)
    st.download_button("Download trade ledger CSV", trades.to_csv(index=False).encode("utf-8"),
                       "natgas_pair_trades.csv", "text/csv")
else:
    st.write("No closed trades yet.")

st.subheader("How the P&L is calculated")
st.code(
"""MEAN-REVERSION ENTRY RULES
Positive spread: NG bid − Mini ask >= threshold
    SELL NG / BUY Mini
Negative spread: NG ask − Mini bid <= -threshold
    BUY NG / SELL Mini
EXIT RULES (NO STOP-LOSS / NO TIME EXIT)
SHORT_SPREAD: exit only when NG ask − Mini bid <= 0
LONG_SPREAD: exit only when NG bid − Mini ask >= 0
Exit checks use executable reverse-side bid/ask quotes, never midpoint or LTP.
Matched quantity = LCM(NG lot size, Mini lot size)
Net realized P&L = both leg P&L at executable exit prices − estimated charges
LTP is display-only and is never used as a simulated fill.""", language="text")

st.warning("Paper trading only: no orders are sent to FYERS. Entry and exit triggers use executable bid/ask spreads; simulated fills require fresh two-sided quotes for both legs and never fall back to LTP. This remains a top-of-book fill assumption: partial fills, queue position, latency, market impact, slippage, brokerage, exchange charges, GST and taxes can change real results. Use the same expiry month on both contracts and verify symbols from FYERS Symbol Master.")
