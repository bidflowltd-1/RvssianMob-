"""Fail closed before a desktop restart; called while holding the engine lock."""
def blocker(server, now):
    if (server.state.get("armed") or server.state.get("live") or
            getattr(server, "demo_arm", {}) or getattr(server, "scalp_control", {})):
        return "Disarm order controls first."
    arm = getattr(server, "instant_demo_arm", {})
    if arm and (not arm.get("persistent") or arm.get("link_paused") or arm.get("resume_pending")):
        return "Wait for Instant batch verification or disarm first."
    if any(group.get("outstanding") or group.get("pending_send") or group.get("status","complete")!="complete"
           for book in server.state.get("instant_demo_ledger", {}).values()
           for group in book.get("groups", [])):
        return "Wait for Instant demo exposure to be reconciled."
    lease = getattr(server, "member_lease", {})
    if lease.get("main") or lease.get("scalp"):
        return "Pause member execution first."
    if server.training_status.get("status") in ("queued", "running"):
        return "Wait for training to finish."
    observer = getattr(server, "instant_observer", None)
    if observer is not None:
        report = observer.read()
        if report.get("enabled") or report.get("batch"):
            return "Pause Instant Scalp and wait for its paper group to close."
    account = server.snapshot.get("account") or {}
    if server.snapshot.get("connection") != "connected" or not account.get("connected"):
        return "MT5 connection is not confirmed."
    feed = server.live_feed.read() if server.live_feed else {}
    trades = server.account_trades
    identity = (account.get("account"), account.get("server"))
    if arm and (identity != arm.get("account") or not account.get("is_demo") or not account.get("trade_allowed")):
        return "Verify the original Instant demo account before updating."
    if (not all(identity) or not feed.get("reader_running") or feed.get("stale") or feed.get("error") or
            trades.get("error") or not 0 <= now - trades.get("updated_at", 0) <= 20 or
            (feed.get("account"), feed.get("server")) != identity or
            (trades.get("account"), trades.get("server")) != identity):
        return "Fresh matching account data is required."
    if (feed.get("positions") != [] or trades.get("positions") != [] or trades.get("orders") != [] or
            trades.get("total_positions") != 0 or trades.get("total_orders") != 0):
        return "Open positions or pending orders must be cleared first."
    return None
