#!/usr/bin/env python3
"""Summarize Old 3DS profile CSVs; optionally compare a baseline and candidate."""
import argparse
import csv
import math
import statistics
from collections import defaultdict
from pathlib import Path


def numeric_rows(path, header, width):
    with path.open(newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row or row[0] == header:
                continue
            if len(row) != width:
                raise ValueError(f"{path}:{reader.line_num}: expected {width} columns")
            try:
                values = tuple(int(v) for v in row)
            except ValueError:
                raise ValueError(f"{path}:{reader.line_num}: invalid integer") from None
            if min(values) < 0:
                raise ValueError(f"{path}:{reader.line_num}: negative counter")
            yield values


def summarize(folder):
    metrics = {}
    samples = {}
    path = folder / "o3ds-gameplay-profile.csv"
    if path.exists():
        rows = list(numeric_rows(path, "elapsed_ms", 6))
        if rows:
            elapsed, frames, *stages = map(sum, zip(*rows))
            if elapsed and frames:
                metrics["gameplay loop frames/s"] = 1000 * frames / elapsed
                for i, ms in enumerate(stages):
                    metrics[f"gameplay stage {i} ms/loop"] = ms / frames
    path = folder / "o3ds-render-profile.csv"
    if path.exists():
        rows = list(numeric_rows(path, "elapsed_ms", 9))
        if rows:
            elapsed, calls, uploads, converted, possible, conv, up, draw, draws = map(sum, zip(*rows))
            if elapsed:
                metrics["render calls/s (not display FPS)"] = 1000 * calls / elapsed
            if calls:
                for label, value in (("conversion ms/call", conv), ("upload ms/call", up),
                                     ("draw ms/call", draw), ("draw submissions/call", draws),
                                     ("counted uploads/call", uploads)):
                    metrics[label] = value / calls
            if possible:
                metrics["converted rows %"] = 100 * converted / possible
    for kind in ("load", "menu"):
        path = folder / f"o3ds-{kind}-profile.csv"
        if not path.exists():
            continue
        groups = defaultdict(list)
        with path.open(newline="") as f:
            for row in csv.reader(f):
                if not row:
                    continue
                if len(row) != 3 or int(row[2]) < 0:
                    raise ValueError(f"Invalid stage row: {path}")
                groups[(row[0], row[1])].append(int(row[2]))
        for (operation, stage), values in sorted(groups.items()):
            label = f"{kind} {operation}/{stage}"
            metrics[label + " median ms"] = statistics.median(values)
            metrics[label + " p95 ms"] = sorted(values)[math.ceil(.95 * len(values)) - 1]
            samples[label] = len(values)
    if not metrics:
        raise ValueError(f"No usable profile samples in {folder}")
    return metrics, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path, nargs="?")
    args = parser.parse_args()
    try:
        base, counts = summarize(args.baseline)
        candidate, other_counts = summarize(args.candidate) if args.candidate else ({}, {})
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")
    for key in sorted(base.keys() | candidate.keys()):
        a, b = base.get(key), candidate.get(key)
        if args.candidate:
            delta = f" ({(b/a-1)*100:+.1f}%)" if a and b is not None else ""
            print(f"{key}: {a if a is None else round(a, 3)} -> {b if b is None else round(b, 3)}{delta}")
        else:
            print(f"{key}: {a:.3f}")
    for label in sorted(counts.keys() | other_counts.keys()):
        print(f"{label} samples: {counts.get(label, 0)}" + (f" -> {other_counts.get(label, 0)}" if args.candidate else ""))
    print("Counters are interval aggregates, not frame-time percentiles. Compare equivalent scenes and fresh runs.")


if __name__ == "__main__":
    main()
