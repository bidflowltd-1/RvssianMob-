"""Aurum Personal v1. Chronological shadow evaluation of aligned M15 entries."""

from collections import defaultdict
from dataclasses import dataclass

from outcome_model import MAX_HOLD, trade_outcome
from patterns import wilson_interval


@dataclass
class History:
    count: int = 0
    wins: int = 0
    net_r: float = 0.0

    def record(self, value):
        self.count += 1
        self.wins += value > 0
        self.net_r += value


@dataclass
class Option:
    qualifies: bool
    mean_r: float
    probability: float
    outcome_1r: dict | None
    original: dict
    aurum_probability: float | None


def estimate(group, family):
    # Pool sparse groups toward the other observations in the same setup family.
    others = family.count - group.count
    prior_win = (family.wins - group.wins + 1) / (others + 2)
    prior_net = (family.net_r - group.net_r) / (others + 2)
    n = group.count + 24
    return (group.wins + 24 * prior_win) / n, (group.net_r + 24 * prior_net) / n


def summary(values):
    n = len(values)
    wins = sum(v > 0 for v in values)
    total = peak = drawdown = 0.0
    for value in values:
        total += value
        peak = max(peak, total)
        drawdown = max(drawdown, peak - total)
    return dict(
        trades=n,
        wins=wins,
        win_rate=wins / n if n else None,
        interval=wilson_interval(wins, n) if n else None,
        net_r=total,
        mean_r=total / n if n else None,
        max_drawdown_r=drawdown,
    )


def evaluate(candles, candidates, start):
    """Candidates arrive in Aurum setup priority order, already H1/H4 aligned."""
    families, groups, pending = (
        defaultdict(History),
        defaultdict(History),
        defaultdict(list),
    )
    policies = ("personal", "all_1r", "all_2r", "aurum_qualified")
    ledger = {name: [] for name in policies}
    busy = dict.fromkeys(policies, -1)
    latest = []
    paired = {'1R': [], '2R': []}
    paired_busy = -1
    for i, bar in enumerate(candles):
        for key, value in pending.pop(i, ()):
            families[key[0]].record(value)
            groups[key].record(value)
        options = []
        for name, setup, aurum_probability in candidates.get(i, ()):
            side = setup["direction"]
            block = ((bar.time + 900) // 3600 % 24) // 8
            key = (name, side, block)
            family, group = families[name], groups[key]
            p, mean = estimate(group, family)
            qualifies = (
                family.count >= 60 and group.count >= 12 and p >= 0.55 and mean > 0
            )
            plan = dict(setup, target=bar.close + side * abs(bar.close - setup["stop"]))
            shadow = trade_outcome(candles, i, plan, len(candles))
            if shadow:
                pending[shadow["exit_index"]].append((key, shadow["net_r"]))
            options.append(Option(qualifies, mean, p, shadow, setup, aurum_probability))
            if i == len(candles) - 1:
                latest.append(
                    dict(
                        setup=name,
                        side=setup["side"],
                        observations=group.count,
                        probability=p,
                        mean_r=mean,
                        qualifies=qualifies,
                        stop=plan["stop"],
                        target=plan["target"],
                    )
                )
        if not options or i < start or i + MAX_HOLD >= len(candles):
            continue
        if i > paired_busy:
            first = options[0]
            one = first.outcome_1r
            two = trade_outcome(candles, i, first.original, len(candles))
            if one and two:
                paired['1R'].append(one['net_r'])
                paired['2R'].append(two['net_r'])
                paired_busy = max(one['exit_index'], two['exit_index'])
        for policy in policies:
            if i <= busy[policy]:
                continue
            eligible = options
            if policy == "personal":
                eligible = [o for o in options if o.qualifies]
                eligible.sort(key=lambda o: (o.mean_r, o.probability), reverse=True)
            elif policy == "aurum_qualified":
                eligible = [o for o in options if o.aurum_probability is not None]
                eligible.sort(key=lambda o: o.aurum_probability, reverse=True)
            if not eligible:
                continue
            choice = eligible[0]
            # Choose before consulting the next-bar fill or its exit.
            out = (
                choice.outcome_1r
                if policy in ("personal", "all_1r")
                else trade_outcome(candles, i, choice.original, len(candles))
            )
            if out:
                busy[policy] = out["exit_index"]
                ledger[policy].append((bar.time + 900, out["net_r"]))
    profiles = [
        dict(
            setup=k[0],
            direction=k[1],
            utc_start=k[2] * 8,
            observations=g.count,
            probability=p,
            mean_r=mean,
        )
        for k, g in sorted(groups.items())
        for p, mean in [estimate(g, families[k[0]])]
    ]
    return dict(
        version="Aurum Personal v1",
        latest=latest,
        profiles=profiles,
        resolved=sum(h.count for h in families.values()),
        first_test=candles[start].time + 900,
        last_test=candles[-1].time + 900,
        paired={name:summary(rows) for name,rows in paired.items()},
        results={name: summary([r for _, r in rows]) for name, rows in ledger.items()},
    ), ledger
