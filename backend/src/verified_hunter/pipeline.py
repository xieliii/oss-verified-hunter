"""Reproduce twice, evaluate at most four corrections and export a verified patch."""

import os
import subprocess
from dataclasses import asdict
from pathlib import Path
from typing import Any
from uuid import uuid4

from .adapters import Adapters
from .critic import review, scope
from .execution import Results, Trace
from .harvest import save_json, utc_now
from .plan import GateError, Plan, digest, object_at
from .workspace import Workspace, git


def reproduce(ws: Workspace) -> Results:
    baseline = None
    for index in (1, 2):
        ws.clean(repro=True)
        code, observed = ws.pytest(f"red-{index}")
        ws.clean(repro=True)
        if (
            code == 0
            and not observed.failures
            and not observed.errors
            and not observed.skipped
            and observed.passed
        ):
            if baseline is not None:
                raise GateError("Unstable failure, second baseline passed")
            ws.trace.event("not_reproduced", **observed.summary())
            return observed
        observed.require_red(code)
        if baseline is not None and baseline != observed:
            raise GateError("Unstable failure, baseline outcomes differ")
        baseline = observed
    if baseline is None:
        raise GateError("Missing baseline")
    ws.trace.event("reproduced", **baseline.summary())
    return baseline


def candidate_bytes(ws: Workspace, expected: bytes) -> bytes:
    ws.clean(repro=True, expected=expected)
    new_test = git(ws.tree, "diff", "--no-index", "--", "/dev/null", ws.plan.test, statuses=(1,))
    bundle = expected + new_test
    pending = ws.trace.folder / "proposal.diff"
    pending.write_bytes(bundle)
    git(ws.tree, "apply", "--reverse", "--check", str(pending))
    return bundle


def solve(ws: Workspace, red: Results, adapters: Adapters) -> dict[str, Any]:
    plan = ws.plan
    reason = "No proposal"
    attempts = 0
    for attempt in range(1, 5):
        ws.clean(repro=True)
        patch = adapters.ask(
            ws,
            "solver",
            attempt,
            red=red.summary(),
            previous_rejection=reason if attempts else None,
        )
        ws.clean(repro=True)
        if not patch.exists():
            if attempt == 1:
                return {"status": "reproduced", "reason": "No proposed fix", "attempts": 0}
            break
        attempts = attempt
        label = f"try-{attempt}"
        proposal = patch.read_bytes()
        frozen = ws.trace.folder / f"{label}.diff"
        frozen.write_bytes(proposal)
        ws.trace.event(
            "proposal",
            attempt=attempt,
            sha256=digest(proposal),
            fingerprint=plan.fingerprint(proposal),
        )
        ws.clean(repro=True)
        applied = False
        keep = False
        try:
            stats = scope(plan, ws.tree, frozen)
            ws.trace.command(f"{label}-apply", ["git", "apply", str(frozen)], ws.tree, ws.env)
            applied = True
            expected = git(ws.tree, "diff", "--binary", "HEAD")
            changed = git(ws.tree, "diff", "--name-only", "-z", "HEAD").decode().split("\0")
            if tuple(sorted(filter(None, changed))) != stats[0]:
                raise GateError("Applied diff does not match the declared source scope")
            ws.clean(repro=True, expected=expected)
            code, green = ws.pytest(f"{label}-green")
            green.require_green(code, red)
            ws.clean(repro=True, expected=expected)
            code, regression = ws.pytest(f"{label}-regression", regression=True)
            regression.require_green(code)
            ws.clean(repro=True, expected=expected)
            ws.quality(label)
            ws.clean(repro=True, expected=expected)
            git(ws.tree, "diff", "--check", "HEAD")
            review_path = adapters.ask(
                ws,
                "critic",
                attempt,
                patch=str(frozen),
                fingerprint=plan.fingerprint(proposal),
                red=red.summary(),
                green=green.summary(),
                regression=regression.summary(),
            )
            ws.clean(repro=True, expected=expected)
            if frozen.read_bytes() != proposal:
                raise GateError("The proposal changed during validation")
            if review_path.is_file():
                snapshot = ws.trace.folder / f"{label}-review.json"
                snapshot.write_bytes(review_path.read_bytes())
                review_path = snapshot
            verdict = review(plan, proposal, review_path, stats, red, green, regression)
            ws.trace.event("critic", attempt=attempt, **asdict(verdict))
            if not verdict.accepted:
                raise GateError(" | ".join(verdict.reasons))
            bundle = candidate_bytes(ws, expected)
            target = ws.trace.folder / f"{plan.slug}.patch"
            os.replace(ws.trace.folder / "proposal.diff", target)
            keep = True
            card = {
                "status": "accepted",
                "attempts": attempt,
                "green": green.summary(),
                "regression": regression.summary(),
                "checks": [list(c) for c in plan.checks],
                "critic": asdict(verdict),
                "review": object_at(review_path),
                "patch": target.name,
                "sha256": digest(bundle),
            }
            save_json(
                ws.trace.folder / "card.json",
                {"url": plan.url, "base": plan.base, "red": red.summary(), **card},
            )
            return card
        except GateError as exc:
            reason = str(exc)
            ws.trace.event("rejected", attempt=attempt, reason=reason)
        finally:
            if applied and not keep:
                # Only undo the exact proposal on our own detached checkout.
                git(ws.tree, "apply", "--reverse", str(frozen))
                ws.clean(repro=True)
    return {"status": "rejected", "reason": reason, "attempts": attempts}


def run(
    plan: Plan,
    output: Path,
    *,
    source: Path | None = None,
    worktree_root: Path | None = None,
    offline: bool = False,
    timeout: int = 300,
    baseline_only: bool = False,
    adapters: Adapters | None = None,
) -> tuple[Path, dict[str, Any]]:
    if timeout < 1:
        raise GateError("Specify a positive timeout")
    identifier = f"{plan.slug}-{uuid4().hex[:10]}"
    folder = output.resolve() / identifier
    tree = (
        worktree_root.resolve() / identifier / plan.repo.split("/")[1]
        if worktree_root
        else folder / "checkout"
    )
    trace = Trace(folder, timeout)
    result: dict[str, Any] = dict(
        case=plan.slug,
        url=plan.url,
        base=plan.base,
        started=utc_now(),
        worktree=str(tree),
        status="interrupted",
        inputs=plan.inputs,
    )
    trace.event("case", **result)
    ws = Workspace(plan, trace, tree, offline)
    try:
        ws.setup(source)
        red = reproduce(ws)
        if not red.failures:
            result.update(
                status="not_reproduced",
                baseline=red.summary(),
                reason="Baseline already passes the new test",
                attempts=0,
            )
            return folder, result
        result["red"] = red.summary()
        if baseline_only:
            result.update(
                status="reproduced", reason="Stopped after baseline by request", attempts=0
            )
        else:
            result.update(solve(ws, red, adapters or Adapters()))
    except (GateError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        result.update(status="blocked", reason=str(exc))
    finally:
        result["finished"] = utc_now()
        trace.event("result", **result)
        save_json(folder / "result.json", result)
    return folder, result
