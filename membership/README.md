# Aurum membership service

Run the member website on its own machine or process. The Windows trading dashboard and its admin token belong to each terminal owner. The public site should only expose the membership service through HTTPS. The member service binds to loopback for a reverse proxy.

## UK Stripe Checkout sandbox

Run the portal on a trusted test host with `AURUM_PAYMENTS=demo`. Set `STRIPE_TEST_SECRET_KEY` privately in the portal process environment and restart the host. Use a sandbox secret with Checkout Session create and read access. Never embed a merchant key in the installer, client JavaScript or repository. Set `AURUM_PUBLIC_ORIGIN` to the portal address reachable by the test browser. Use HTTPS for hosted tests. Desktop builds supply the loopback origin.

The default test price is £19 for 30 days as a one-time purchase. Set `AURUM_STRIPE_TEST_PENCE` in integer pence to change it for new invoices. Open Membership, choose Test Stripe checkout, then Continue to Stripe Checkout. Use [Stripe test cards](https://docs.stripe.com/testing). Follow the return link to verify or reopen the invoice and choose Verify Stripe payment. Payment requires server verification of the original test session, reference, GBP amount, completion and paid status. Repeated confirmations credit once.

For automatic reconciliation, forward sandbox checkout.session.completed, checkout.session.async_payment_succeeded and checkout.session.expired events to `/stripe/webhook` and configure `STRIPE_TEST_WEBHOOK_SECRET` on the server. Manual verification also works without webhook forwarding.

With no key, local demo simulation remains available. A configured key disables the simulation buttons. Keep demo data and hosts isolated from paying customers. Live checkout remains USDC on Solana only. This build does not accept live Stripe payments.

Premium members can view Aurum Trendline research and arm Instant Scalp separately on their paired MT5 demo terminal. Loss of entitlement blocks new Instant entries and keeps management of existing trades running. A local test membership is only for evaluation. Use a trusted hosted portal for production entitlement decisions.

## Hosted preview

Open the [Aurum member portal](https://aurum-member-portal.onrender.com/) in a browser to create an account or sign in. Checkout is disabled in this preview. Readers testing Premium or payment confirmation can use the local demo below.

The portal runs separately from the private Windows trading dashboard. Each member installs Aurum and MT5 on their own Windows PC. Member sign-in and outbound terminal pairing do not require Tailscale.

Use the [`render-member-portal` branch](https://github.com/bidflowltd-1/RvssianMob-/tree/render-member-portal) for the Render Blueprint and hosted configuration.

## Local preview

Run **Start-Member-Portal.cmd**, then open http://127.0.0.1:8790. Create a member account, open **Membership** and choose **Create test invoice**, and select **Simulate payment confirmation** on the test invoice. The simulation credits the same 30-day entitlement as a verified payment. Demo mode uses a separate database from live mode. Main and Scalp selections start off. Use **Overview** to compare saved choices with the latest connector report.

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
2. In the member dashboard, create a one-time pairing code. In the installed Aurum launcher, click **Pair member account** and enter the pairing code for the hosted portal. From a source checkout, run **Pair-Member-Terminal.cmd** and enter the portal origin and code. Pairing binds one connector to the member and the exact MT5 server/login. Pairing a replacement resets bot selections and revokes the prior credential.
3. Select Main, Scalp, or both in **My bots**. The connector only initiates outbound HTTPS (HTTP loopback for local testing). The local admin token stays on the Windows machine. Successful sync grants a 45-second paper-control lease. Disconnecting, subscription expiry, a terminal switch, or loss of connectivity ends new delegated activity on lease expiry or sooner. Main uses the existing risk checks in paper mode. Scalp enables gold signals on the paired Windows dashboard. Online indicates a check-in within 70 seconds. It does not guarantee an active control lease.
4. On later starts, run `.venv-mt5\Scripts\python.exe membership\connector.py run` locally. On the terminal dashboard, manual arming, disarming or changing the live toggle cancels remote permission. Restart the connector locally to resume after disarming. Use **Disconnect terminal** in the portal to revoke the credential. No subscription or browser control authorizes real-money orders.

## Free market overview

Set a strong random `AURUM_MARKET_KEY` on the member service and on a single operator-owned Aurum machine. On that machine run `python membership/connector.py publish --portal https://members.your-domain.example`. The free overview receives only each market's last M15 close timestamp and reaction. Member connector credentials cannot publish market data. Check your market data redistribution rights before publishing broker data to customers.

## Checks

Run `python -m unittest discover -s membership` for checkout, access control and pairing tests. Production deployment, merchant credentials, real-chain settlement and order execution are separate from the local preview.
