"""Summarize Old 3DS Lab JSON reports without combining test modes or builds."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import median
import sys


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON field")
    return result


def label(value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError("invalid label")
    return value


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("invalid number")
    return value


def load_report(path):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(data, dict) or type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("unsupported report schema")
    if data["status"] != "ok":
        raise ValueError(f"status={data['status']!r}")
    if data["errors"] != [] or data["truncated"] is not False:
        raise ValueError("errors or truncation")
    model = data["model_id"]
    if model is not None and (type(model) is not int or not 0 <= model <= 255):
        raise ValueError("invalid model_id")
    if number(data["seconds"]) < 0 or not isinstance(data["power"], list):
        raise ValueError("invalid run metadata")
    group = (label(data["build"]), label(data["mode"]), "unknown" if model is None else str(model))
    if not isinstance(data["metrics"], dict) or not data["metrics"]:
        raise ValueError("no metrics")
    # Validate the complete run before contributing any sample to the median.
    samples = {}
    for key, metric in data["metrics"].items():
        if not isinstance(metric, dict):
            raise ValueError("invalid metric")
        samples[label(key), label(metric["unit"])] = number(metric["value"])
    return group, samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?", default=Path("results"),
                        help="folder containing the console JSON files (default: ./results)")
    directory = parser.parse_args().directory
    if not directory.is_dir():
        parser.error(f"not a directory: {directory}")
    groups = defaultdict(lambda: defaultdict(list))
    for path in sorted(directory.glob("*.json")):
        try:
            group, samples = load_report(path)
        except (OSError, ValueError, KeyError, OverflowError, RecursionError) as exc:
            print(f"Skipping {path.name}: {exc}", file=sys.stderr)
            continue
        for key, value in samples.items():
            groups[group][key].append(value)
    if not groups:
        print("No successful reports found.", file=sys.stderr)
        return 1
    print("build\tmode\tmodel_id\tmetric\tunit\tn\tmedian\tmin\tmax")
    for group, metrics in sorted(groups.items()):
        for (key, unit), values in sorted(metrics.items()):
            stats = (median(values), min(values), max(values))
            print(*group, key, unit, len(values), *(f"{v:.10g}" for v in stats), sep="\t")
    return 0


if __name__ == "__main__":
    sys.exit(main())
