"""Consolidate a fixed set of experiments without publishing raw developer logs."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

from .execution import Results
from .plan import GateError, Plan, digest, object_at


def snapshot(data: dict[str, Any]) -> dict[str, Any]:
    """Keep public issue references and decisions, excluding bodies, labels and errors."""
    if data.get("errors"):
        raise GateError("Resolve or explicitly separate failed searches before reporting")
    kept = (
        "url",
        "state",
        "updated_at",
        "checked_at",
        "status",
        "reason",
        "score",
        "pr_check",
        "open_prs",
    )
    rows = [{key: row[key] for key in kept} for row in data["issues"]]
    if len({row["url"].lower() for row in rows}) != len(rows):
        raise GateError("Duplicate issue in input snapshot")
    return {
        "schema_version": 1,
        "run": data["run"],
        "finished_at": data["finished_at"],
        "searches": data["searches"],
        "issues": rows,
    }


def evidence(folder: Path, plan: Plan) -> dict[str, Any]:
    """Check raw logs and JUnit files before producing a compact public run record."""
    result = object_at(folder / "result.json")
    if (result["base"], result["url"], result.get("inputs")) != (plan.base, plan.url, plan.inputs):
        raise GateError(f"Outdated run for {plan.slug}")
    trace = (folder / "trajectory.jsonl").read_bytes()
    events = [json.loads(line) for line in trace.splitlines()]
    if (
        not events
        or events[-1]["phase"] != "result"
        or any(events[-1].get(k) != v for k, v in result.items())
        or [e["sequence"] for e in events] != list(range(1, len(events) + 1))
    ):
        raise GateError("Incomplete trajectory or mismatched result")
    record = {
        k: result[k] for k in ("case", "url", "base", "started", "finished", "status", "inputs")
    }
    record.update(trace_sha256=digest(trace), attempts=result.get("attempts", 0))
    steps: dict[str, dict] = {}
    suites = {}
    proposals = {}
    reviews = []
    for e in events:
        phase = e["phase"]
        if phase == "finish":
            step = e["step"]
            if not step.replace("-", "").isalnum() or step in steps:
                raise GateError("Invalid or duplicate step name")
            log = folder / "logs" / f"{step}.log"
            if digest(log.read_bytes()) != e["sha256"]:
                raise GateError(f"Changed log for {step}")
            steps[step] = {k: e[k] for k in ("returncode", "sha256", "seconds")}
        elif phase == "tests":
            step = e["step"]
            xml = folder / "logs" / f"{step}.xml"
            counts = Results.from_xml(xml, plan.failure)
            suites[step] = counts
            if json.loads(json.dumps(counts.summary())) != {k: e[k] for k in counts.summary()}:
                raise GateError(f"Test outcome changed for {step}")
            steps[step].update(
                tests=len(counts.collected),
                passed=counts.passed,
                failed=len(counts.failures),
                skipped=counts.skipped,
                errors=len(counts.errors),
                matched=len(counts.matched),
                junit_sha256=digest(xml.read_bytes()),
            )
        elif phase == "proposal":
            proposal = (folder / f"try-{e['attempt']}.diff").read_bytes()
            if digest(proposal) != e["sha256"] or plan.fingerprint(proposal) != e["fingerprint"]:
                raise GateError("Proposal no longer matches the run")
            proposals[str(e["attempt"])] = e["fingerprint"]
        elif phase == "critic":
            reviews.append({k: e[k] for k in ("attempt", "score", "added", "removed", "files")})
    record.update(steps=steps, proposals=proposals, reviews=reviews)
    if result["status"] == "accepted":
        patch = folder / (plan.slug + ".patch")
        card = object_at(folder / "card.json")
        attempt = str(result["attempts"])
        prefix = f"try-{attempt}"
        for step in ("red-1", "red-2"):
            suites[step].require_red(steps[step]["returncode"])
        if suites["red-1"] != suites["red-2"]:
            raise GateError("Baseline proof is unstable")
        suites[prefix + "-green"].require_green(
            steps[prefix + "-green"]["returncode"], suites["red-1"]
        )
        suites[prefix + "-regression"].require_green(steps[prefix + "-regression"]["returncode"])
        for i in range(1, len(plan.checks) + 1):
            if steps[f"{prefix}-check-{i}"]["returncode"]:
                raise GateError("Required quality check failed")
        if (
            not reviews
            or reviews[-1]["score"] < 90
            or reviews[-1]["attempt"] != result["attempts"]
            or card["base"] != plan.base
            or card["url"] != plan.url
            or card["review"] != object_at(folder / f"{prefix}-review.json")
            or card["sha256"] != result["sha256"]
            or result["sha256"] != digest(patch.read_bytes())
            or card["review"] != result["review"]
            or card["review"]["decision"] != "accept"
            or card["review"]["fingerprint"] != proposals[attempt]
        ):
            raise GateError("Candidate, review and result do not agree")
        record["patch_sha256"] = result["sha256"]
    return record


def report(scan: dict[str, Any], runs: Path, cases: Path) -> dict[str, Any]:
    data = snapshot(scan)
    rows = {r["url"]: r for r in data["issues"]}
    chosen: dict[str, dict] = {}
    if any(not (file.parent / "result.json").exists() for file in runs.glob("*/trajectory.jsonl")):
        raise GateError("Incomplete run in the selected directory")
    for path in sorted(runs.glob("*/result.json")):
        slug = object_at(path)["case"]
        if not slug or Path(slug).name != slug or slug in (".", ".."):
            raise GateError("Invalid case name")
        plan = Plan.read(cases / slug)
        if plan.url not in rows or slug != plan.slug:
            raise GateError(f"Case {slug} not found in the input snapshot")
        if plan.url in chosen:
            raise GateError("Select one run per issue to avoid double counting")
        record = evidence(path.parent, plan)
        record["triage"] = rows[plan.url]["status"]
        chosen[plan.url] = record
    if not chosen:
        raise GateError("No experiments found")
    accepted = [c for c in chosen.values() if c["status"] == "accepted"]
    totals = Counter(r["status"] for r in rows.values())

    def passed(stage: str) -> int:
        return sum(c["steps"][f"try-{c['attempts']}-{stage}"]["passed"] for c in accepted)

    return {
        "schema_version": 1,
        "scan": data["run"],
        "evaluated": len(rows),
        "triage": dict(sorted(totals.items())),
        "reasons": dict(sorted(Counter(r["reason"] for r in rows.values()).items())),
        "attempted": len(chosen),
        "selection": dict(sorted(Counter(c["triage"] for c in chosen.values()).items())),
        "reproduced": sum(
            c["status"] in {"reproduced", "accepted", "rejected"} for c in chosen.values()
        ),
        "proposed": sum(bool(c["proposals"]) for c in chosen.values()),
        "reviewed": sum(bool(c["reviews"]) for c in chosen.values()),
        "outcomes": dict(sorted(Counter(c["status"] for c in chosen.values()).items())),
        "accepted_tests": {"new": passed("green"), "upstream": passed("regression")},
        "experiments": list(chosen.values()),
    }
