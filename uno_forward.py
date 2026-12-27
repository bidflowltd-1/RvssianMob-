"""BTCUSDm Uno Reverse forward paper monitor for deeper Fibonacci entries."""
import json
import msvcrt
import os
import time
from threading import Event
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5
from analyzer import structure_context
from fib_replay import load
from market_clock import read_candle_clock
from market_observation import fib_watch
from outcome_model import EXTRA_COST_R, MAX_HOLD

SYMBOL = "BTCUSDm"
ROOT = Path(os.environ.get("AURUM_DATA_DIR") or Path(__file__).resolve().parent / "private")
STATE = ROOT / "uno-deeper-forward.json"
ORIGINAL_STATE = ROOT / "uno-forward.json"
POLICY = "deeper_close"


def save(state):
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(temp, STATE)


def enter(state, name, plan, tick, at):
    side = plan["side"]
    price = tick.ask if side == 1 else tick.bid
    if tick.time - at > 10 or name in state["open"] or not plan["low"] <= price <= plan["high"]:
        return False
    state["open"][name] = dict(plan, entry=price, entry_ms=tick.time_msc,
                               deadline=at + 900*MAX_HOLD, cursor=tick.time_msc)
    return True


def exits(state, tick):
    for name, pos in list(state["open"].items()):
        since = datetime.fromtimestamp(pos["cursor"]/1000, timezone.utc)
        until = datetime.fromtimestamp(min(tick.time, since.timestamp()+600)+1, timezone.utc)
        rows = mt5.copy_ticks_range(SYMBOL, since, until, mt5.COPY_TICKS_ALL)
        if rows is None:
            raise RuntimeError("Waiting for MT5 exit quote history")
        side = pos["side"]
        for row in rows:
            ms = int(row["time_msc"])
            if ms <= pos["entry_ms"] or ms < pos["cursor"] or row["bid"] <= 0 or row["ask"] < row["bid"]:
                continue
            price = float(row["bid"] if side == 1 else row["ask"])
            stop = side*(price-pos["stop"]) <= 0
            target = side*(price-pos["target"]) >= 0
            if stop or target or ms >= pos["deadline"]*1000:
                risk = abs(pos["entry"]-pos["stop"])
                state["closed"].append(dict(policy=name, entry_ms=pos["entry_ms"], exit_ms=ms,
                    net_r=side*(price-pos["entry"])/risk-EXTRA_COST_R,
                    reason="stop" if stop else "target" if target else "timeout"))
                del state["open"][name]
                break
            pos["cursor"] = ms
        else:
            if until.timestamp()*1000 < tick.time_msc:
                pos["cursor"] = max(pos["cursor"], int(until.timestamp()*1000)-1)


def check_pullback(state, bar, at, h1, h4, tick):
    plan = state["pending"]
    side = plan["side"]
    canceled = None
    if at != plan["last_close"] + 900 or at > plan["due"]:
        canceled = "Missed candle or one-hour window expired"
    elif side != h1 or side != h4:
        canceled = "H1/H4 structure changed"
    elif (bar.low <= plan["stop"] if side == 1 else bar.high >= plan["stop"]):
        canceled = "100% Fib touched"
    elif (bar.high >= plan["target"] if side == 1 else bar.low <= plan["target"]):
        canceled = "Target reached before pullback"
    if canceled:
        state["pending"] = None
        return canceled
    if plan["low"] <= bar.close <= plan["high"] and side * (plan["signal_close"] - bar.close) > 0:
        state["pending"] = None
        if enter(state, POLICY, plan, tick, at):
            return "Deeper pullback paper fill"
        return "Missed deeper entry at the next quote"
    if at == plan["due"]:
        state["pending"] = None
        return "One-hour window expired"
    plan["last_close"] = at
    return "Waiting for a deeper M15 close"


def decide(state, at, point):
    bars = load(SYMBOL, mt5.TIMEFRAME_M15, 3, point)
    hours = [b for b in load(SYMBOL, mt5.TIMEFRAME_H1, 43848, point) if b.time+3600 <= at]
    four = [b for b in load(SYMBOL, mt5.TIMEFRAME_H4, 11040, point) if b.time+14400 <= at]
    prev, bar = bars[-2:]
    if bar.time+900 != at or prev.time+900 != bar.time or not hours:
        raise ValueError("Waiting for contiguous closed candles")
    side = structure_context(hours, 3600, [at])[0]
    long_side = structure_context(four, 14400, [at])[0]
    tick = mt5.symbol_info_tick(SYMBOL)
    if not tick or tick.bid <= 0 or tick.ask < tick.bid or abs(time.time()-tick.time)>10 or not at <= tick.time < at+900:
        raise ValueError("Waiting for a fresh quote")
    notes = []
    was_waiting = state["pending"] is not None
    if was_waiting:
        notes.append(check_pullback(state, bar, at, side, long_side, tick))
    zone = fib_watch(hours[-120:], side, bar) if side else None
    detail = "No aligned Fibonacci swing"
    if zone:
        key = f"{side}/{zone['origin_time']}/{zone['end_time']}"
        detail = zone["status"]
        if state["swing"] != key:
            state.update(swing=key, used=False)
        # Check all available M15 bars since the pivot became knowable, including after restarts.
        if not state["used"] and side == long_side and detail.startswith("Confirmed"):
            since = datetime.fromtimestamp(zone["end_time"]+3*3600, timezone.utc)
            until = datetime.fromtimestamp(bar.time, timezone.utc)
            rows = mt5.copy_rates_range(SYMBOL, mt5.TIMEFRAME_M15, since, until) if since <= until else []
            if rows is None:
                raise RuntimeError("Waiting for swing invalidation history")
            if any((r["low"] <= zone["origin"] if side == 1 else r["high"] >= zone["origin"]) for r in rows):
                state["used"] = True
                detail = "Swing previously touched 100%"
        if detail.startswith("Invalidated"):
            state["used"] = True
        trigger = prev.high if side == 1 else prev.low
        if side == long_side and not state["used"] and detail.startswith("Confirmed") and side*(bar.close-trigger)>0:
            state["used"] = True
            if not was_waiting and POLICY not in state["open"]:
                low, high = sorted((zone["levels"]["61.8%"], zone["levels"]["78.6%"]))
                state["pending"] = dict(side=side, stop=zone["origin"], target=zone["end"],
                    low=low if side == 1 else max(low, bar.close),
                    high=min(high, bar.close) if side == 1 else high,
                    signal_close=bar.close, last_close=at, due=at+3600)
                notes.append("Confirmed; waiting up to one hour for a deeper M15 close")
    return dict(close_time=at, h1=side, h4=long_side, fib=detail,
                decision="; ".join(notes) if notes else "Wait")


def main(stop=None):
    if stop is None:
        stop = Event()
    ROOT.mkdir(exist_ok=True)
    with STATE.with_suffix(".lock").open("a+b") as lock:
        while not stop.is_set():
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except PermissionError:
                # An existing monitor owns this ledger. Resume when it exits.
                stop.wait(10)
        if stop.is_set():
            return
        state = json.loads(STATE.read_text()) if STATE.exists() else dict(
            account=json.loads(ORIGINAL_STATE.read_text())["account"] if ORIGINAL_STATE.exists() else None,
            open={}, closed=[], pending=None, swing=None, used=False, decisions=[])
        connected = False
        while not stop.is_set():
            state["feed_ready"] = False
            try:
                if not connected:
                    from terminal_guard import attach
                    connected = attach(mt5) and mt5.symbol_select(SYMBOL, True)
                    if not connected:
                        raise ValueError("Waiting for MT5 and BTCUSDm")
                info = mt5.account_info()
                if not info:
                    connected = False
                    raise ValueError("Waiting for MT5 account")
                from terminal_guard import verify_current
                try:
                    verify_current(info,mt5.terminal_info())
                except RuntimeError:
                    mt5.shutdown()
                    connected = False
                    raise
                if state["account"] is None:
                    state["account"] = [info.server, info.login]
                if [info.server,info.login] != state["account"]:
                    raise ValueError("Waiting for original MT5 account")
                clock = read_candle_clock(mt5,SYMBOL)
                tick = mt5.symbol_info_tick(SYMBOL)
                if tick:
                    exits(state,tick)
                state["status"] = clock["reason"]
                at = clock["current_open"]
                if clock["ready"] and (not state["decisions"] or at > state["decisions"][-1]["close_time"]):
                    staged = dict(state, open=state["open"].copy(),
                                  pending=state["pending"].copy() if state["pending"] else None)
                    decision = decide(staged, at, mt5.symbol_info(SYMBOL).point)
                    staged["decisions"].append(decision)
                    state = staged
                state["feed_ready"] = clock["ready"]
            except Exception as exc:
                state["status"] = str(exc)
            state["heartbeat"] = time.time()
            save(state)
            stop.wait(4)


if __name__ == "__main__":
    try:
        main()
    finally:
        mt5.shutdown()
