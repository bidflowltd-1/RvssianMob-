# Opt-in private forward monitoring

This independent tool exports only aggregate Aurum Personal prospective-validation statistics. It does not start or connect to MT5, create orders, change strategy parameters, initialize the ledger, or alter observation history.

## One-time setup

1. Create a **private**, initialized GitHub repository named `bidflowltd-1/aurum-monitoring` (add a README). Give the ChatGPT GitHub integration read access to this repository.
2. Create a fine-grained GitHub personal access token restricted to that repository only, with Contents read/write (Metadata read is implicit). Keep it on your Windows PC; do not paste it into ChatGPT, a GitHub issue, a source file or a command line.
3. Pull this change into the Windows source checkout. It can also export results from an installed desktop edition: the data path in its local app data directory is detected when unambiguous. The checkout's Python version must be compatible with the running research schema.
4. From the source directory on Windows, open PowerShell and run `./setup-forward-monitor.ps1`. If Windows execution policy blocks it, review the script and follow your existing approved PowerShell policy; don't disable security controls. The setup asks for the account only if needed and securely prompts for the token. It stores the token locally using Windows DPAPI under your current user account. The database path and account selection remain local. Specify `-Database "C:\path\to\prospective-v1.sqlite"` or `-Python "C:\path\to\python.exe"` if needed.
5. The setup first publishes a real scorecard; only after success does it register a daily 07:00 local-time task and a sign-in catch-up trigger. The PC must be signed in, awake, and online. It uses a limited, interactive user task; it never restarts Aurum or MT5.

For a local JSON preview only, run `python export_forward_scorecard.py --db PATH` (no token, no upload). Select `--account ACCOUNT --server SERVER` if the ledger has multiple accounts. A missing database, ambiguous account, or incompatible schema is an error, not a zero-return report.

## Output

`scorecards/latest.json` in the private repository is overwritten each run (GitHub retains history). It contains per-market aggregate outcomes, common-pair 0/2/5/10 bps R results, drawdown, weekly evidence, quote/decision coverage and observation timestamps, milestones, and a stale-coverage flag. No account IDs, server names, credentials, raw quotes, live orders, positions, balances, or account-level P/L are exported. The destination is checked as private immediately before publishing; never make it public, including its history. A new file timestamp is not proof of live data: check last monitored and last fresh timestamps. Closed markets can legitimately have stale quotes. Recorded missed decisions may undercount completely unobserved candles.

The scorecard implements the existing frozen protocol; review readiness is not a promotion decision. The 30 days, 50 resolved filtered entries and maximum 10% censored fraction remain unchanged. The output's rates and returns are research diagnostics, not live profit.

To stop publication, disable or remove the `Aurum forward scorecard export` Windows scheduled task and revoke the monitoring token in GitHub. Delete the locally encrypted token and configuration from `%LOCALAPPDATA%\Aurum\monitoring` if no longer needed. The strategy and ledger are unaffected.

The scheduler will fail if the token is revoked, permissions change, the destination is unavailable, the database has no account coverage, or the schema is incompatible. Check Windows Task Scheduler's Last Run Result; do not treat an old export as new observations.
