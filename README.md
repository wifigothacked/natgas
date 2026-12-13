# MCX Natural Gas / Natural Gas Mini Pair Arbitrage

## Features
- FYERS v3 OAuth login from the Streamlit dashboard.
- Auth code state verification using a local persistent state file (survives Streamlit session resets) and server-side token exchange.
- Access token saved locally to `.env` (never commit/share this file).
- FYERS v3 Data WebSocket live feed.
- Spread = Natural Gas LTP - Natural Gas Mini LTP.
- Entry at spread >= +₹0.30 (sell NG / buy Mini) or <= -₹0.30 (buy NG / sell Mini).
- Exit when spread converges to zero or crosses zero; configurable adverse-spread stop remains enabled by default.
- Equal contract quantity via LCM: 1 NG lot (1,250 units) vs 5 Mini lots (250 units each).
- Per-leg entry/exit prices, P&L, estimated charges, trade history and CSV export.

## Requirements
- Python 3.10+
- FYERS individual API app credentials: App ID and App Secret.
- Redirect URI configured in the FYERS API Dashboard.

## Setup
```bash
python3 -m venv .venv
source .venv/bin/activate      # Windows
pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`:
- `FYERS_APP_ID`
- `FYERS_APP_SECRET`
- `FYERS_REDIRECT_URI`

The default redirect URI is `http://localhost:8501`. Register exactly the same URI in your FYERS API app settings. If you use another URI, change it in both places. Start the app at the same local URL:
```bash
streamlit run app.py
```

Open the dashboard, enter credentials in the sidebar if they are not already in `.env`, then click **Login with FYERS**. Complete FYERS login and 2FA in the browser. FYERS redirects back to the Streamlit app; the app checks the OAuth `state`, exchanges the one-time auth code, and saves the access token in local `.env`. Then click **Connect / reconnect FYERS live feed**.

## Token validity
FYERS states that access tokens expire daily at 6:30 AM. A new login and 2FA is required each trading day. This app does not attempt refresh-token renewal; continuous refresh sessions are not supported in the current FYERS flow.

## Security
- Keep `FYERS_APP_SECRET` and `FYERS_ACCESS_TOKEN` private.
- `.env` is included in `.gitignore`.
- Run this app on your own computer / trusted machine. Do not expose the Streamlit port publicly.
- The auth code is received by the local Streamlit callback and exchanged server-side; it is not displayed in the UI.

## Trading safety / limitations
- Paper trading only. The app does not place live orders.
- It uses bid for sells and ask for buys, falling back to LTP when bid/ask is unavailable.
- Both legs are simulated as filled together. Real partial fills, latency, liquidity, slippage, brokerage, taxes and exchange charges can change results.
- The trade ledger is held in Streamlit session memory and resets when the session restarts.
- Verify exact active contract symbols and same expiry month in FYERS Symbol Master.
\n## WebSocket connection note\nThe app explicitly calls `socket.connect()` before `socket.keep_running()`, following the FYERS Python SDK connection sequence. The dashboard reports callback errors and close events in the Feed status field.\n# natgas
