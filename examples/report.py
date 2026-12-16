# SPDX-FileCopyrightText: 2026 RoboParty
# SPDX-License-Identifier: GPL-3.0-only

"""Summarise all episodes, including incomplete ones, under one output directory."""

import csv
import json
import sys
from pathlib import Path

import numpy as np


def summarize(root):
    samples = []
    waits = []
    totals = []
    items = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        path = folder / "events.jsonl"
        if not path.exists():
            continue
        rows = [json.loads(s) for s in path.read_text(encoding="utf8").splitlines() if s.strip()]

        def select(event, rows=rows):
            return [x for x in rows if x["event"] == event]

        result = folder / "result.json"
        r = json.loads(result.read_text(encoding="utf8")) if result.is_file() else {}
        d = {x["id"]: x for x in select("decision")}
        dispatch = {x["id"]: x["t"] for x in select("dispatch")}
        ack = {x["id"]: x for x in select("receipt")}
        origin = None
        gaps = {}
        for event in rows:
            if event["event"] == "connected" and origin is None:
                origin = event["t"]
            if event["event"] == "receipt":
                origin = event["t"]
            if event["event"] == "dispatch" and origin is not None:
                gaps[event["id"]] = round(1000 * (event["t"] - origin), 2)
        valid = []
        for i, v in d.items():
            if i in dispatch and v["name"] != "done":
                valid.append(v["delay_ms"])
                if i in gaps:
                    waits.append(gaps[i])
            receipt = ack.get(i, {})
            items.append(
                {
                    "run": folder.name,
                    "id": i,
                    "action": v["name"],
                    "source_frame": v["frame"],
                    "camera": v["camera"],
                    "xy": v["xy"],
                    "cue_click_ms": v["delay_ms"],
                    "anchor_age_ms": v["age_ms"],
                    "dispatch_s": dispatch.get(i),
                    "wait_before_dispatch_ms": gaps.get(i),
                    "result": receipt.get(
                        "result", "undispatched" if i not in dispatch else "missing"
                    ),
                    "ack_s": receipt.get("t"),
                    "detail": receipt.get("detail"),
                }
            )
        samples += valid
        times = [e["t"] for e in select("connected")]
        totals.append(
            {
                "run": folder.name,
                "seed": r.get("seed"),
                "passed": r.get("passed"),
                "end_ack": any(
                    d.get(i, {}).get("name") == "done"
                    and a["result"] == "completed"
                    and not a.get("revoked")
                    for i, a in ack.items()
                ),
                "presses": ",".join(e["key"] for e in r.get("contacts", [])),
                "sim_s": round(r["sim"], 3) if r else None,
                "wall_s": round(r["elapsed"], 3) if r else None,
                "sessions": len(times),
                "startup_s": times[0] if times else None,
                "cues": len(select("invite")),
                "decisions": len(d),
                "dispatched": len(dispatch),
                "receipts": len(ack),
                "dropped": len(select("discard")),
                "moves": len(valid),
                "p50_ms": round(float(np.median(valid)), 1) if valid else None,
                "p95_ms": round(float(np.percentile(valid, 95)), 1) if valid else None,
                "limit": ",".join(e["why"] for e in select("limit")),
            }
        )
    for name, data in [("episodes", totals), ("actions", items)]:
        if data:
            with (root / (name + ".csv")).open(
                "w", encoding="utf-8-sig", newline=""
            ) as f:
                w = csv.DictWriter(f, list(data[0]))
                w.writeheader()
                w.writerows(data)
    if waits:
        print(
            "waits / p50 / p95 / max", len(waits), np.percentile(waits, [50, 95, 100])
        )
    if samples:
        print("N movements / p50 / p95", len(samples), np.percentile(samples, [50, 95]))


if __name__ == "__main__":
    summarize(Path(sys.argv[1] if len(sys.argv) > 1 else "runs"))
