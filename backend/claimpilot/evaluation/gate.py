"""Eval gate: run the evals, check every metric against its threshold and the baseline.

    python -m claimpilot.evaluation.gate run   --profile offline     # run suites, then check
    python -m claimpilot.evaluation.gate check --profile offline     # check existing reports
    python -m claimpilot.evaluation.gate baseline --profile offline  # accept current reports

Thresholds live in eval/gate.toml. A check fails when its metric is below
`min` or above `max`, and *regresses* when it got worse than the committed
baseline (eval/baseline/) by more than its `tolerance`. Either fails the gate.

Writes eval/reports/gate-<profile>.json (read by the eval center) and .md
(posted as the CI job summary). Exits 1 when the gate fails.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import tomllib
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

Status = Literal["pass", "fail", "regressed", "missing"]
DEFAULT_CONFIG = Path("eval/gate.toml")
DEFAULT_REPORTS = Path("eval/reports")
DEFAULT_BASELINE = Path("eval/baseline")


@dataclass(frozen=True)
class Check:
    metric: str
    label: str
    min: float | None = None
    max: float | None = None
    tolerance: float | None = None
    aggregate: Literal["value", "sum"] = "value"

    def __post_init__(self) -> None:
        if (self.min is None) == (self.max is None):
            raise ValueError(f"{self.metric}: give exactly one of min or max")

    @property
    def higher_is_better(self) -> bool:
        return self.min is not None


@dataclass(frozen=True)
class Suite:
    name: str
    module: str
    args: tuple[str, ...]
    report: str
    checks: tuple[Check, ...]


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    suites: tuple[Suite, ...]


@dataclass
class CheckResult:
    label: str
    metric: str
    value: float | None
    threshold: float
    direction: Literal["min", "max"]
    baseline: float | None
    tolerance: float | None
    status: Status
    note: str = ""


@dataclass
class SuiteResult:
    name: str
    report: str
    seconds: float | None
    exit_code: int | None
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.exit_code in (None, 0) and all(c.status == "pass" for c in self.checks)


@dataclass
class GateResult:
    profile: str
    description: str
    finished_at: str
    suites: list[SuiteResult]

    @property
    def passed(self) -> bool:
        return all(s.passed for s in self.suites)

    def to_json(self) -> dict[str, Any]:
        out = asdict(self)
        out["passed"] = self.passed
        for s, raw in zip(self.suites, out["suites"], strict=True):
            raw["passed"] = s.passed
        return out


# ------------------------------------------------------------------ config
def load_profile(path: Path, name: str) -> Profile:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    try:
        raw = data["profiles"][name]
    except KeyError:
        known = ", ".join(data.get("profiles", {}))
        raise SystemExit(f"no profile {name!r} in {path} (have: {known})") from None
    suites = tuple(
        Suite(
            name=s["name"],
            module=s["module"],
            args=tuple(s.get("args", ())),
            report=s["report"],
            checks=tuple(Check(**c) for c in s["checks"]),
        )
        for s in raw["suites"]
    )
    return Profile(name=name, description=raw.get("description", ""), suites=suites)


# ------------------------------------------------------------------ metrics
def metric(report: dict[str, Any], check: Check) -> float | None:
    """Follow a dotted path; `aggregate = "sum"` adds up a dict of counts."""
    value: Any = report
    for key in check.metric.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    if check.aggregate == "sum":
        if not isinstance(value, dict):
            return None
        value = sum(float(v) for v in value.values())
    try:
        return float(value)  # money is a decimal string in the reports
    except (TypeError, ValueError):
        return None


def evaluate(
    check: Check, report: dict[str, Any] | None, baseline: dict[str, Any] | None
) -> CheckResult:
    direction: Literal["min", "max"] = "min" if check.higher_is_better else "max"
    threshold = float(check.min if check.min is not None else check.max)  # type: ignore[arg-type]
    value = metric(report, check) if report is not None else None
    base = metric(baseline, check) if baseline is not None else None
    result = CheckResult(
        label=check.label,
        metric=check.metric,
        value=value,
        threshold=threshold,
        direction=direction,
        baseline=base,
        tolerance=check.tolerance,
        status="pass",
    )
    if value is None:
        result.status, result.note = "missing", "metric not in the report"
        return result
    eps = 1e-9
    if (check.higher_is_better and value < threshold - eps) or (
        not check.higher_is_better and value > threshold + eps
    ):
        result.status = "fail"
        result.note = (
            f"{'below' if check.higher_is_better else 'above'} the {direction} of {_fmt(threshold)}"
        )
        return result
    if check.tolerance is not None and base is not None:
        worse = (base - value) if check.higher_is_better else (value - base)
        if worse > check.tolerance + eps:
            result.status = "regressed"
            result.note = (
                f"{_fmt(worse)} worse than the baseline {_fmt(base)} "
                f"(tolerance {_fmt(check.tolerance)})"
            )
    return result


def _fmt(v: float) -> str:
    return f"{v:.4f}".rstrip("0").rstrip(".") if v != int(v) else str(int(v))


def _read(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


# ------------------------------------------------------------------ running
def run_suite(suite: Suite, reports_dir: Path) -> tuple[int, float]:
    cmd = [sys.executable, "-m", suite.module, *suite.args, "--out-dir", str(reports_dir)]
    sys.stderr.write(f"\n=== {suite.name}: {' '.join(cmd[2:])}\n")
    sys.stderr.flush()
    t0 = time.perf_counter()
    # Modules and arguments come from the committed eval/gate.toml, not from input.
    code = subprocess.call(cmd, env=os.environ.copy())  # noqa: S603
    return code, time.perf_counter() - t0


def check_profile(
    profile: Profile,
    reports_dir: Path,
    baseline_dir: Path,
    runs: dict[str, tuple[int, float]] | None = None,
) -> GateResult:
    suites = []
    for suite in profile.suites:
        code, seconds = (runs or {}).get(suite.name, (None, None))
        report = _read(reports_dir / f"{suite.report}.json")
        baseline = _read(baseline_dir / f"{suite.report}.json")
        result = SuiteResult(suite.name, suite.report, seconds, code)
        result.checks = [evaluate(c, report, baseline) for c in suite.checks]
        suites.append(result)
    return GateResult(
        profile=profile.name,
        description=profile.description,
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
        suites=suites,
    )


# ------------------------------------------------------------------ output
_ICON = {"pass": "✅", "fail": "❌", "regressed": "📉", "missing": "❔"}


def to_markdown(result: GateResult) -> str:
    head = "✅ Eval gate passed" if result.passed else "❌ Eval gate failed"
    lines = [f"## {head} ({result.profile})", "", result.description, ""]
    for s in result.suites:
        timing = f", {s.seconds:.0f} s" if s.seconds is not None else ""
        crashed = (
            f" — **eval exited with code {s.exit_code}**" if s.exit_code not in (None, 0) else ""
        )
        lines += [f"### {'✅' if s.passed else '❌'} {s.name} (`{s.report}`{timing}){crashed}", ""]
        lines += ["| | Check | Value | Limit | Baseline | Note |", "|---|---|---|---|---|---|"]
        for c in s.checks:
            value = "—" if c.value is None else _fmt(c.value)
            base = "—" if c.baseline is None else _fmt(c.baseline)
            limit = f"{'≥' if c.direction == 'min' else '≤'} {_fmt(c.threshold)}"
            lines.append(
                f"| {_ICON[c.status]} | {c.label} | {value} | {limit} | {base} | {c.note} |"
            )
        lines.append("")
    return "\n".join(lines)


def write(result: GateResult, reports_dir: Path) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    stem = reports_dir / f"gate-{result.profile}"
    stem.with_suffix(".json").write_text(json.dumps(result.to_json(), indent=2) + "\n")
    md = to_markdown(result)
    stem.with_suffix(".md").write_text(md + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with Path(summary).open("a", encoding="utf-8") as f:
            f.write(md + "\n")
    return stem


def update_baseline(profile: Profile, reports_dir: Path, baseline_dir: Path) -> list[str]:
    baseline_dir.mkdir(parents=True, exist_ok=True)
    copied = []
    for suite in profile.suites:
        src = reports_dir / f"{suite.report}.json"
        if not src.is_file():
            raise SystemExit(f"no report {src}; run the gate first")
        shutil.copyfile(src, baseline_dir / src.name)
        copied.append(src.name)
    return copied


# ------------------------------------------------------------------ cli
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("command", choices=["run", "check", "baseline"])
    parser.add_argument("--profile", default="offline")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS)
    parser.add_argument("--baseline-dir", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--only", action="append", help="run only these suites (repeatable)")
    args = parser.parse_args(argv)

    profile = load_profile(args.config, args.profile)
    if args.only:
        unknown = set(args.only) - {s.name for s in profile.suites}
        if unknown:
            raise SystemExit(f"unknown suite(s): {', '.join(sorted(unknown))}")
        profile = Profile(
            profile.name,
            profile.description,
            tuple(s for s in profile.suites if s.name in args.only),
        )

    if args.command == "baseline":
        for name in update_baseline(profile, args.reports_dir, args.baseline_dir):
            sys.stdout.write(f"baseline <- {name}\n")
        return 0

    runs = (
        {s.name: run_suite(s, args.reports_dir) for s in profile.suites}
        if args.command == "run"
        else None
    )
    result = check_profile(profile, args.reports_dir, args.baseline_dir, runs)
    stem = write(result, args.reports_dir)
    sys.stdout.write(to_markdown(result) + "\n")
    sys.stderr.write(f"\nGate report: {stem}.md\n")
    return 0 if result.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
