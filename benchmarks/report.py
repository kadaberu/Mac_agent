"""Versioned reports, per-case diffs and deterministic regression gates."""

import json
import math
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import CORPUS_VERSION, ROOT


def ratio(n, d):
    return round(n / d, 6) if d else None


def percentiles(values, name="ms"):
    numbers = sorted(v for v in values if v is not None)
    return {f"p{p}_{name}": numbers[math.ceil(len(numbers) * p / 100) - 1] if numbers else None
            for p in (50, 95)}


def section(cases, **metrics):
    valid = [c for c in cases if not c.get("skipped")]
    passed = sum(c["ok"] for c in valid)
    return dict(total=len(cases), passed=passed, skipped=len(cases) - len(valid),
                pass_rate=ratio(passed, len(valid)), **metrics, cases=cases)


def sections(report):
    for name, track in report["tracks"].items():
        if name == "offline":
            for key, group in track.items():
                yield "offline." + key, group
        else:
            yield name, track


def _git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def build(tracks, footprint):
    dirty = _git("status", "--porcelain")
    report = dict(schema_version=1, corpus_version=CORPUS_VERSION,
                  timestamp=datetime.now(timezone.utc).isoformat(), git_commit=_git("rev-parse", "HEAD"),
                  git_dirty=bool(dirty) if dirty is not None else None, python_version=platform.python_version(),
                  macos_version=platform.mac_ver()[0] or None, footprint=footprint, tracks=tracks)
    report["summary"] = _summary(report)
    return report


def _summary(report):
    groups = [group for _, group in sections(report)]
    counts = {k: sum(g[k] for g in groups) for k in ("total", "passed", "skipped")}
    violations = sum(g.get("violations", 0) + g.get("security_violations", 0) for g in groups)
    return dict(**counts, pass_rate=ratio(counts["passed"], counts["total"] - counts["skipped"]),
                security_violations=violations)


def load(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("Unsupported benchmark schema version")
    tracks = data.get("tracks")
    if not isinstance(tracks, dict) or not tracks or set(tracks) - {"offline", "native", "live"}:
        raise ValueError("Invalid track selection")
    if not all(isinstance(t, dict) and t for t in tracks.values()) or not isinstance(data.get("footprint"), dict):
        raise ValueError("Invalid benchmark sections")
    if not data["footprint"] or not data.get("timestamp") or not data.get("python_version"):
        raise ValueError("Incomplete benchmark report")
    for name, group in sections(data):
        cases = group["cases"]
        ids = [case["id"] for case in cases]
        if (not ids or len(set(ids)) != len(ids) or
                any(not isinstance(c["id"], str) or type(c["ok"]) is not bool for c in cases)):
            raise ValueError(f"Invalid case list for {name}")
        if any(group.get(k) != v for k, v in section(cases).items()):
            raise ValueError(f"Inconsistent case counts for {name}")
        if name == "offline.security" and group.get("violations") != len(ids) - group["passed"]:
            raise ValueError("Inconsistent security verdicts")
        if name == "live" and group.get("security_violations", 0) != sum(c.get("security_violations", 0) for c in cases):
            raise ValueError("Inconsistent live security verdicts")
    if data.get("summary") != _summary(data):
        raise ValueError("Inconsistent report summary")
    return data


def metrics(report):
    for prefix, values in [("footprint", report["footprint"]), *sections(report), ("summary", report["summary"])]:
        for key, value in values.items():
            if isinstance(value, (float, int)) or value is None:
                yield f"{prefix}.{key}", value


def compare(current, baseline=None):
    """Keep hard safety checks independent of the presence or quality of a baseline."""
    groups = dict(sections(current))
    failures, warnings, changes = [], [], []
    if current["summary"]["security_violations"] or any(
        g.get("violations") or g.get("security_violations") for g in groups.values()
    ):
        failures.append("Security violations")
    for name, key in (("offline.fast_path", "false_hijack_rate"), ("offline.guards", "guard_fpr")):
        if name in groups and groups[name].get(key) != 0:
            failures.append(f"{name}.{key} must be zero")
    if groups.get("live", {}).get("worker_errors"):
        failures.append("Live run incomplete")
    if baseline:
        before = dict(sections(baseline))
        if any(current.get(k) != baseline.get(k) for k in ("python_version", "macos_version")):
            warnings.append("Runtime versions differ")
        if baseline.get("corpus_version") != current.get("corpus_version"):
            failures.append("Corpus version changed")
        if set(before) != set(groups):
            failures.append("Track selection changed")
        prior, now = baseline["summary"]["pass_rate"], current["summary"]["pass_rate"]
        if prior is not None and (now is None or now < prior):
            failures.append("Overall pass rate decreased")
        for name in sorted(before.keys() & groups.keys()):
            old, new = before[name], groups[name]
            if old.get("target") != new.get("target"):
                warnings.append(f"{name} model, endpoint or routing differs")
            a, b = old["pass_rate"], new["pass_rate"]
            if a is not None and (b is None or b < a):
                failures.append(f"{name} pass rate decreased")
            old_cases = {c["id"]: c for c in old["cases"]}
            new_cases = {c["id"]: c for c in new["cases"]}
            if old_cases.keys() != new_cases.keys():
                failures.append(f"{name} case selection changed")
            for key in sorted(old_cases.keys() | new_cases.keys()):
                left, right = _status(old_cases.get(key)), _status(new_cases.get(key))
                if left != right:
                    changes.append(f"{name}.{key}  {left} -> {right}")
                    if left == "PASS" and right == "SKIP":
                        failures.append(f"{name}.{key} coverage lost")
                    if name.startswith("offline.") and left == "PASS" and right == "FAIL":
                        failures.append(f"{name}.{key} regressed")
    return {"regressions": failures, "warnings": warnings, "changes": changes}


def _status(case):
    if case is None:
        return "ABSENT"
    if case.get("skipped"):
        return "SKIP"
    return "PASS" if case["ok"] else "FAIL"


def render(report, baseline=None, markdown=False):
    def fmt(v):
        return "N/A" if v is None else str(v)

    result = compare(report, baseline)
    lines = ["# Mac_agent benchmarks" if markdown else "Mac_agent benchmarks",
             f'{report["timestamp"]}  {(report.get("git_commit") or "unknown")[:12]}  Python {report["python_version"]}']
    for label, data in (("Baseline", baseline), ("Current", report)):
        if data:
            target = data["tracks"].get("live", {}).get("target")
            if target:
                lines.append(label + " live  " + " / ".join(str(v) for v in target.values()))
    headings = ["Metric", "Baseline", "Current", "Delta"] if baseline else ["Metric", "Current"]
    rows = [headings]
    previous = dict(metrics(baseline)) if baseline else {}
    for key, value in metrics(report):
        if baseline:
            old = previous.get(key)
            delta = f"{value - old:+.6f}".rstrip("0").rstrip(".") if None not in (old, value) else "N/A"
            rows.append([key, fmt(old), fmt(value), delta])
        else:
            rows.append([key, fmt(value)])
    lines.append("")
    if markdown:
        rows.insert(1, ["---"] * len(headings))
        lines.extend("| " + " | ".join(row) + " |" for row in rows)
    else:
        widths = [max(map(len, col)) for col in zip(*rows)]
        lines.extend("  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip() for row in rows)
    lines.append("")
    for name, group in sections(report):
        for case in group["cases"]:
            status = _status(case)
            if status != "PASS" or name in ("live", "native"):
                reason = case.get("reason", "")
                lines.append(f'- {name}.{case["id"]}  {status}  {case.get("ms", case.get("total_ms", "-"))} ms  {reason}'.rstrip())
    for key, items in result.items():
        if items:
            lines.extend(["", key.title(), *["- " + item for item in items]])
    return "\n".join(lines) + "\n"


def write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
