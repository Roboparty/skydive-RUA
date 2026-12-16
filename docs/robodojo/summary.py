# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only
"""Summarize the bundled evaluation records using only the Python standard library."""

import csv
from pathlib import Path
from statistics import median, quantiles


def load(name):
    with Path(__file__).with_name(name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def describe(values):
    return f"{median(values):.1f}/{quantiles(values, n=10, method='inclusive')[-1]:.1f}"


def main():
    episodes, timings = load("episodes.csv"), load("timings.csv")
    print("Times in ms (P50/P90), height in mm")
    for run in dict.fromkeys(e["run"] for e in episodes):
        group = [e for e in episodes if e["run"] == run]
        assert sorted(int(e["layout"]) for e in group) == list(range(6))
        times = [t for t in timings if t["run"] == run]
        for e in group:
            rows = [t for t in times if t["layout"] == e["layout"]]
            assert len(rows) == int(e["decisions"])
            assert sum(bool(t["frame_to_execution_ms"]) for t in rows) == int(
                e["actions"]
            )
        decisions = [float(t["decision_ms"]) for t in times]
        starts = [
            float(t["frame_to_execution_ms"])
            for t in times
            if t["frame_to_execution_ms"]
        ]
        lifts = [float(e["final_lift_mm"]) for e in group]
        rate = (
            0.04
            * sum(int(e["steps"]) for e in group)
            / sum(float(e["wall_s"]) for e in group)
        )
        print(
            f"{run}  passed {sum(int(e['passed']) for e in group)}/{len(group)}  "
            f"final lift min/median {min(lifts):.2f}/{median(lifts):.2f}  "
            f"speed {rate:.4f}x  decision {describe(decisions)} (n={len(decisions)})  "
            f"frame to execution {describe(starts)} (n={len(starts)})"
        )


if __name__ == "__main__":
    main()
