"""Opt-in, read-only Aurum prospective scorecard export. Never imports MT5."""
import argparse
from contextlib import closing
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import urllib.error
import urllib.request

from prospective import MARKETS, summary

SCHEMA = "aurum-forward-monitor-v1"
DESTINATION = "bidflowltd-1/aurum-monitoring"
REPORT_PATH = "scorecards/latest.json"


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat() if seconds is not None else None


def select_account(db, account=None, server=None):
    if (account is None) != (server is None):
        raise ValueError("Specify both --account and --server, or neither.")
    pairs = db.execute("SELECT DISTINCT account, server FROM coverage_minutes "
                       "WHERE account IS NOT NULL AND server IS NOT NULL").fetchall()
    keys = [(row[0], row[1]) for row in pairs]
    if account is not None:
        if (account, server) not in keys:
            raise ValueError("Selected account has no coverage records.")
        return account, server
    if len(keys) != 1:
        raise ValueError("Expected one observed account; select the account and server explicitly.")
    return keys[0]


def counts(src, names):
    return {name: int(src.get(name, 0)) for name in names}


def export(db_path, account=None, server=None, now=None):
    now = time.time() if now is None else now
    # No open_db(): it would initialize or mutate the original research ledger.
    path = Path(db_path).resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        account, server = select_account(db, account, server)
        markets = {}
        for symbol in MARKETS:
            key = (account, server, symbol)
            latest = db.execute("SELECT MAX(minute) FROM coverage_minutes WHERE account=? AND server=? AND symbol=?", key).fetchone()[0]
            fresh = db.execute("SELECT MAX(minute) FROM coverage_minutes WHERE account=? AND server=? AND symbol=? AND status='fresh'", key).fetchone()[0]
            s = summary(db, *key, now)
            v, c = s["validation"], s["coverage"]
            scenarios = {}
            for fee in ("0", "2", "5", "10"):
                sc = v["scenarios"][fee]
                scenarios[fee] = {
                    label: {k: sc[label][k] for k in ("net_r", "known_opportunities", "max_drawdown_r", "mean_per_known_opportunity")}
                    for label in ("baseline", "filtered", "paired_difference")
                }
                scenarios[fee]["filtered_resolved_mean"] = sc["filtered_resolved_mean"]
            # Explicit scalar allowlists: do not export account IDs, server names, raw events,
            # prices, fill details, positions, credentials, free-text errors or the database.
            market = {
                "last_monitored_at": utc(latest * 60 if latest is not None else None),
                "last_fresh_quote_at": utc(fresh * 60 if fresh is not None else None),
                "last_observed_at": utc(s["last_observed"]),
                "stale_coverage": latest is None or now - latest * 60 > 36 * 3600,
                "protocol": v["protocol"],
                "first_observed_at": utc(v["first_observed"]),
                "milestones": {k: v["milestones"][k] for k in ("days", "min_days", "filtered_resolved", "min_filtered_resolved", "censored_fraction", "max_censored_fraction")},
                "review_ready": v["review_ready"],
                "states": counts(v["states"], ("scheduled", "no aligned setup", "overlap skipped", "incomplete setup list", "missing observation")),
                "outcomes": counts(v["outcomes"], ("open", "resolved", "censored", "rejected", "missing")),
                "filtered_outcomes": counts(v["filtered_outcomes"], ("open", "resolved", "censored", "rejected", "missing")),
                "known_pairs": v["known_pairs"],
                "scenarios": scenarios,
                "weekly": [{k: w[k] for k in ("week", "scheduled", "known", "filtered_resolved", "baseline_net", "filtered_net")} for w in v["weekly"]],
                "coverage": {
                    "monitored_minutes": c["monitored_minutes"],
                    "fresh_minutes": c["minutes"].get("fresh", 0),
                    "unmonitored_minutes": c["unmonitored_minutes"],
                    "observed_decisions": c["decisions"].get("observed", 0),
                    "recorded_missed_decisions": sum(n for k, n in c["decisions"].items() if k != "observed"),
                    "median_decision_delay_seconds": c["median_decision_delay_seconds"],
                },
            }
            markets[symbol] = market
    return {"schema": SCHEMA, "generated_at": utc(now), "markets": markets,
            "notes": "Shadow research only; common known pairs, observed spread included; extra cost scenarios are not actual commissions or swap. Missing/censored outcomes are unknown. Coverage is sampled and recorded missed decisions may undercount unobserved candles. Manual review only."}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def api(token, path, method="GET", payload=None):
    data = json.dumps(payload, allow_nan=False).encode() if payload is not None else None
    request = urllib.request.Request("https://api.github.com" + path, data=data, method=method,
        headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                 "User-Agent": "Aurum-Scorecard-Exporter", "Content-Type": "application/json"})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=20) as response:
        return json.load(response)


def publish(report, token):
    if not token:
        raise ValueError("AURUM_MONITOR_TOKEN must be supplied securely on the local PC.")
    root = "/repos/" + DESTINATION
    repo = api(token, root)
    # Fail closed; never upload to the trading source repo or a public destination.
    if repo.get("private") is not True or repo.get("visibility") != "private" or repo.get("full_name", "").lower() != DESTINATION.lower():
        raise ValueError("Monitoring repository is not the expected private repository.")
    branch = repo["default_branch"]
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", branch):
        raise ValueError("Unexpected destination branch.")
    path = root + "/contents/" + REPORT_PATH
    payload = {"message": "Update aggregate forward scorecards", "branch": branch,
               "content": base64.b64encode(json.dumps(report, indent=2, allow_nan=False).encode()).decode()}
    try:
        existing = api(token, path + "?ref=" + branch)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
    else:
        payload["sha"] = existing["sha"]
    # Repeat the visibility check immediately before write.
    if api(token, root).get("visibility") != "private":
        raise ValueError("Destination visibility changed.")
    api(token, path, "PUT", payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("AURUM_DATA_DIR", Path(__file__).resolve().parent / "private")) / "prospective-v1.sqlite")
    parser.add_argument("--account", type=int)
    parser.add_argument("--server")
    parser.add_argument("--publish", action="store_true", help="Explicitly send aggregate results to the private monitoring repository.")
    args = parser.parse_args()
    try:
        report = export(args.db, args.account, args.server)
        if args.publish:
            publish(report, os.environ.get("AURUM_MONITOR_TOKEN"))
            print("Private monitoring scorecard updated.")
        else:
            print(json.dumps(report, indent=2, allow_nan=False))
    except (OSError, ValueError, sqlite3.Error, KeyError) as exc:
        # Do not print secrets or raw broker errors in a scheduled task log.
        parser.exit(1, "Monitoring export failed: " + type(exc).__name__ + "\n")


if __name__ == "__main__":
    main()
