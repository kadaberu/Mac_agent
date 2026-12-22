"""Run deterministic regressions, sandboxed live tasks or native checks."""

import argparse
import json
import math
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import ROOT, report


def _csv(value):
    items = [s.strip() for s in value.split(",") if s.strip()]
    if not items:
        raise argparse.ArgumentTypeError("Expected a comma-separated list")
    return items


def arguments(argv):
    parser = argparse.ArgumentParser(
        prog="python3 -m benchmarks", description=__doc__,
        epilog="Default: offline only. Live and all may incur API charges. "
               "Use --compare BASELINE CURRENT to compare saved reports without any provider calls.")
    parser.add_argument("--suite", choices=("offline", "live", "native", "all"))
    parser.add_argument("--live", action="store_true", help="Run real provider calls, possibly billable")
    parser.add_argument("--native", action="store_true", help="Run macOS native checks in a temporary directory")
    parser.add_argument("--live-net", action="store_true", help="Include opt-in public web cases in Live")
    parser.add_argument("--profile", default="ollama")
    parser.add_argument("--model")
    parser.add_argument("--backend", choices=("ollama", "openai", "anthropic"))
    parser.add_argument("--base-url")
    parser.add_argument("--tool-routing", choices=("auto", "full", "packs"), default="auto")
    parser.add_argument("--category", type=_csv, default=[],
                        help="Live: chat,fast_path,files,documents,web_mock,multi_step,safety,live_net")
    parser.add_argument("--case", type=_csv, default=[], help="Live case IDs, comma separated")
    parser.add_argument("--limit", type=int, help="Maximum Live cases")
    parser.add_argument("--timeout", type=float, default=120, help="Seconds per Live case, including startup")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--save", action="store_true", help="Archive JSON under benchmarks/results")
    parser.add_argument("--md", type=Path)
    parser.add_argument("--compare", type=Path, nargs="+", metavar="REPORT",
                        help="Baseline JSON and optionally an existing current report (no run)")
    parser.add_argument("--fail-on-regression", action="store_true", help="Exit 1 on violations or regressions")
    args = parser.parse_args(argv)
    if args.compare and len(args.compare) > 2:
        parser.error("--compare takes one or two reports")
    outputs = [p.resolve() for p in (args.json, args.md) if p]
    if len(outputs) != len(set(outputs)) or any(p.resolve() in outputs for p in args.compare or []):
        parser.error("Use separate paths for input reports and outputs")
    if not math.isfinite(args.timeout) or args.timeout <= 0 or (args.limit is not None and args.limit < 1):
        parser.error("--timeout and --limit must be positive")
    tracks = {"offline", "native", "live"} if args.suite == "all" else ({args.suite} if args.suite else set())
    if args.live or args.live_net:
        tracks.add("live")
    if args.native:
        tracks.add("native")
    args.tracks = tracks or {"offline"}
    if "live" not in args.tracks and (args.case or args.category or args.limit):
        parser.error("Live case filters require --live or --suite live|all")
    return args


def evaluate(args):
    from . import offline

    tracks = {}
    snapshot = offline.footprint()
    if "offline" in args.tracks:
        tracks["offline"] = offline.run()
    if "live" in args.tracks:
        from . import live
        tracks["live"] = live.run(args)
    if "native" in args.tracks:
        from . import native
        tracks["native"] = native.run()
    return report.build(tracks, snapshot)


def main(argv=None):
    args = arguments(argv)
    try:
        baseline = report.load(args.compare[0]) if args.compare else None
        data = report.load(args.compare[1]) if args.compare and len(args.compare) == 2 else evaluate(args)
        print(report.render(data, baseline), end="")
        if args.json or args.save:
            payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
            if args.json:
                report.write(args.json, payload)
            if args.save:
                suite = "all" if len(data["tracks"]) == 3 else "_".join(data["tracks"])
                stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H%M%S.%fZ")
                path = ROOT / "benchmarks" / "results" / f"{stamp}_{suite}.json"
                report.write(path, payload)
                print(f"Saved {path}")
        if args.md:
            report.write(args.md, report.render(data, baseline, markdown=True))
        return int(args.fail_on_regression and bool(report.compare(data, baseline)["regressions"]))
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(f"Benchmark error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
