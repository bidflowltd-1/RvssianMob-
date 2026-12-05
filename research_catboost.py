"""Reproduce the June–November 2026 Exness walk-forward study with CatBoost 1.2.10 and pandas 2.x."""

import json
import argparse
from datetime import datetime, timezone
from pathlib import Path
from catboost import CatBoostClassifier
from analyzer import (
    LOOKBACK,
    M15,
    SETUPS,
    analyze,
    retest_signals,
    signal,
    structure_context,
)
from outcome_model import features, trade_outcome
from research_retests import load_market


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbol", choices=["XAUUSDm", "BTCUSDm"])
    parser.add_argument("--archives", type=Path, default=Path("archives"))
    args = parser.parse_args()
    symbol = args.symbol
    paths = [
        args.archives / f"Exness_{symbol}_2026_{month:02}.zip" for month in range(6, 12)
    ]
    ticks, excluded, (bars, hourly, four) = load_market(paths, symbol)
    date = lambda t: datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")
    assert date(bars[0].time).startswith("2026-06") and date(bars[-1].time).startswith(
        "2026-11"
    )
    print(symbol, "loaded", ticks, date(bars[0].time), date(bars[-1].time), flush=True)
    current = analyze(bars, hourly, four)
    baseline = {
        s["name"]: dict(trained=s["outcome_model"]["resolved"], holdout=s["holdout"])
        for s in current["strategies"]
    }
    bars = [b for b in bars if b.time + M15 >= current["first"] + M15]
    decisions = [b.time + M15 for b in bars[LOOKBACK:]]
    h1 = structure_context(hourly, 3600, decisions)
    h4 = structure_context(four, 14400, decisions)

    def signals(kind):
        return [
            signal(bars[i - LOOKBACK : i], bars[i], kind)
            for i in range(LOOKBACK, len(bars))
        ]

    breakouts = signals(SETUPS[0])
    rows = []
    for kind, setups in zip(
        SETUPS, (breakouts, signals(SETUPS[1]), retest_signals(bars, breakouts))
    ):
        for j, setup in enumerate(setups):
            side = setup.get("direction")
            if not side or side != h1[j] or side != h4[j]:
                continue
            i = j + LOOKBACK
            out = trade_outcome(bars, i, setup, len(bars))
            if out:
                x = (
                    features(bars, i, setup)[1:]
                    + [side]
                    + [int(kind == k) for k in SETUPS]
                )
                rows.append((i, out["exit_index"], x, out["net_r"]))
    rows.sort(key=lambda r: r[0])

    def stats(trades):
        pnl = peak = dd = 0.0
        for r in trades:
            pnl += r
            peak = max(pnl, peak)
            dd = max(dd, peak - pnl)
        return dict(
            n=len(trades), wins=sum(r > 0 for r in trades), net_r=pnl, drawdown_r=dd
        )

    def replay(selected, last):
        pnl = []
        for i, exit_i, _, r in selected:
            if i > last:
                pnl.append(r)
                last = exit_i
        return pnl, last

    results = {}
    for cutoff in (0.0, 0.55):
        total = []
        last = -1
        folds = []
        for month in ("2026-10", "2026-11"):
            start = int(
                datetime.fromisoformat(month + "-01T00:00:00+00:00").timestamp()
            )
            train = [r for r in rows if bars[r[1]].time + M15 <= start]
            test = [r for r in rows if date(bars[r[0]].time + M15)[:7] == month]
            if cutoff:
                model = CatBoostClassifier(
                    depth=3,
                    iterations=100,
                    learning_rate=0.04,
                    l2_leaf_reg=5,
                    verbose=False,
                    random_seed=42,
                    thread_count=2,
                    allow_writing_files=False,
                )
                model.fit([r[2] for r in train], [int(r[3] > 0) for r in train])
                probs = model.predict_proba([r[2] for r in test])[:, 1]
                model.save_model(f"{symbol}-{month}.cbm")
                test = [r for r, p in zip(test, probs) if p >= cutoff]
            pnl, last = replay(test, last)
            folds.append(dict(month=month, training_labels=len(train), **stats(pnl)))
            total.extend(pnl)
        results[str(cutoff)] = dict(folds=folds, **stats(total))
    report = dict(
        symbol=symbol,
        ticks=ticks,
        excluded=excluded,
        first=date(bars[0].time),
        last=date(bars[-1].time),
        current_split=date(current["split"]),
        baseline=baseline,
        results=results,
    )
    Path(symbol + ".json").write_text(json.dumps(report, indent=2))
    print(symbol, results, flush=True)


if __name__ == "__main__":
    main()
