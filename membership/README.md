# Aurum membership service

Run the member website on its own machine or process. Keep the Windows trading dashboard, its admin token and MT5 on the terminal owner's machine. The public site exposes the member service through HTTPS.

## Hosted preview

Install the dependencies with `python -m pip install -r membership/requirements.txt` and start the service with `python membership/portal.py serve`. Run one instance with persistent storage mounted for its SQLite database. Configure these variables in the host:

| Variable | Value |
| --- | --- |
| `AURUM_PAYMENTS` | `preview` to test signup and sign-in with checkout disabled |
| `AURUM_PUBLIC_ORIGIN` | The exact public HTTPS URL, with no path |
| `AURUM_MEMBER_BIND` | `0.0.0.0` if the host forwards HTTP to an app listener on all interfaces. The default is `127.0.0.1` for a local reverse proxy. |
| `AURUM_MEMBER_DB` | An absolute path on the persistent mount, such as `/var/data/membership-preview.sqlite` |

The service reads the host's `PORT` by default. Set `AURUM_MEMBER_PORT` to override it. On Render, the Blueprint in the repository root configures the preview, its persistent disk and `/healthz`. The app uses Render's generated HTTPS URL until you set `AURUM_PUBLIC_ORIGIN` for a custom domain.

Sign up with a test account, confirm you can sign out and sign back in, then restart the service and verify that the account persists. Keep checkout in preview until the live database and payment provider are configured and tested.

## Local preview

Run **Start-Member-Portal.cmd**, then open http://127.0.0.1:8790. Create a member account, choose Premium, and select **Simulate payment confirmation** on the test invoice. The simulation credits the same 30-day entitlement as a verified payment. Demo mode uses a separate database from live mode. Main and Scalp selections start off. Scalp is a selectable strategy slot awaiting rules.

For admin access, run `python membership/portal.py admin owner@example.com` from the repository. Choose a password and enter the displayed setup key into an authenticator app. Use a new email address. The command intentionally does not promote an existing member who might have registered that address. Visit /admin after signing in with the password and current authenticator code. Admins can see members, expiry dates, device activity and invoices, recheck provider payments, and record review notes. Refunds require manual review.

## Crypto checkout

The initial configurable price is USD 19 for 30 days, payable only in USDC on Solana (NOWPayments currency code `usdcsol`). No card form or automatic wallet debit is used. Successful renewals extend from the later of the current expiry and the payment time. Purchasing after expiry resets previous bot choices.

Once you have a domain and a host, install Python 3.11 or later and run `python -m pip install -r membership/requirements.txt`. Configure these environment variables in the host's secret/settings store:

- `AURUM_PAYMENTS=live` and `AURUM_PUBLIC_ORIGIN=https://members.your-domain.example`.
- `NOWPAYMENTS_API_KEY` and `NOWPAYMENTS_IPN_SECRET` from your merchant store. Configure your settlement wallet in that store. Set its callback URL to your public origin followed by `/ipn`. Verify Solana USDC availability and the provider minimum before opening sales.
- `AURUM_MONTHLY_USD` to choose the price. The invoice keeps the price at creation.
- `AURUM_MEMBER_DB` optionally selects a persistent SQLite file. Never point demo and live modes at the same database. Protect and back up the database, which includes hashed passwords and admin authenticator seeds.
- `AURUM_MEMBER_PORT` defaults to 8790. Run one service instance against local persistent storage behind a TLS reverse proxy. Rate limits use the immediate client's IP. Set suitable public rate limits at the proxy before opening registration.

Start `python membership/portal.py serve`. Test valid, incorrect-asset, underpaid, delayed and repeated provider notifications against a merchant test setup before advertising a public checkout. Only an authenticated notification followed by a provider API status lookup (or an authenticated invoice recheck) can credit a live payment. Displayed invoice QR codes encode the receiving address; the payer must use the indicated network, token and amount.

## Pair a member's Windows MT5 terminal

1. Install Aurum 0.30.0 or later beside MT5. Keep MT5 signed in and Aurum running. Disarm local execution and disable its live order setting before delegating paper control.
2. In the member dashboard, create a one-time pairing code. Run **Pair-Member-Terminal.cmd** on the Windows PC, enter the portal origin and pairing code. Pairing binds one connector to the member and the exact MT5 server/login. Pairing a replacement resets bot selections and revokes the prior credential.
3. Select Main, Scalp, or both in **My bots**. The connector only initiates outbound HTTPS (HTTP loopback for local testing). The local admin token stays on the Windows machine. Successful sync grants a 45-second paper-control lease. Disconnecting, subscription expiry, a terminal switch, or loss of connectivity ends new delegated activity on lease expiry or sooner. Main uses the existing risk checks in paper mode. Scalp records selection only until the strategy is implemented.
4. On later starts, run `.venv-mt5\Scripts\python.exe membership\connector.py run` locally. On the terminal dashboard, manual arming, disarming or changing the live toggle cancels remote permission. Restart the connector locally to resume after disarming. Use **Disconnect terminal** in the portal to revoke the credential. No subscription or browser control authorizes real-money orders.

## Free market overview

Set a strong random `AURUM_MARKET_KEY` on the member service and on a single operator-owned Aurum machine. On that machine run `python membership/connector.py publish --portal https://members.your-domain.example`. The free overview receives only each market's last M15 close timestamp and reaction. Member connector credentials cannot publish market data. Check your market data redistribution rights before publishing broker data to customers.

## Checks

Run `python -m unittest discover -s membership` for checkout, access control and pairing tests. Production deployment, merchant credentials, real-chain settlement and the Scalp entry/exit strategy are separate from the local preview.
