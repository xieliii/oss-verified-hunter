"""Review a bounded diff and bind the independent maintainer notes to its exact inputs."""

from dataclasses import dataclass
from pathlib import Path

from .execution import Results
from .plan import GateError, Plan, object_at
from .workspace import git


@dataclass(frozen=True)
class Verdict:
    score: int
    reasons: tuple[str, ...]
    added: int
    removed: int
    files: tuple[str, ...]

    @property
    def accepted(self) -> bool:
        return self.score >= 90 and not self.reasons


def scope(plan: Plan, root: Path, patch: Path) -> tuple[tuple[str, ...], int, int]:
    """Only modifications to predeclared source are permitted. No test edits or renames."""
    git(root, "apply", "--check", "--whitespace=error", str(patch))
    stats = git(root, "apply", "--numstat", "-z", str(patch)).decode().split("\0")
    files = []
    added = removed = 0
    for line in filter(None, stats):
        plus, minus, path = line.split("\t", 2)
        if path not in plan.sources or not plus.isdigit() or not minus.isdigit():
            raise GateError(f"Outside declared source files: {path}")
        if not (root / path).is_file() or (root / path).is_symlink():
            raise GateError("Only existing ordinary source files may change")
        files.append(path)
        added += int(plus)
        removed += int(minus)
    if not files or added + removed == 0 or git(root, "apply", "--summary", str(patch)).strip():
        raise GateError("Expected a nonempty text edit without file or mode changes")
    return tuple(sorted(files)), added, removed


def review(
    plan: Plan,
    patch: bytes,
    review_path: Path,
    stats: tuple[tuple[str, ...], int, int],
    red: Results,
    green: Results,
    regression: Results,
) -> Verdict:
    files, added, removed = stats
    reasons = []
    if (
        not red.matched
        or red.errors
        or red.skipped
        or red.collected != green.collected
        or any(not r.passed or r.errors or r.skipped or r.failures for r in (green, regression))
    ):
        reasons.append("Incomplete fail-to-pass or regression evidence")
    if added + removed > 100:
        reasons.append("Over 100 source lines changed, split or narrow the patch")
    if not review_path.is_file():
        reasons.append("Independent review is missing")
    else:
        note = object_at(review_path)
        if note.get("fingerprint") != plan.fingerprint(patch):
            reasons.append("Review is stale for these inputs")
        if note.get("decision") != "accept":
            reasons.append("Reviewer requested changes")
        for key in ("reviewer", "root_cause", "compatibility", "boundaries", "residual_risk"):
            value = note.get(key)
            if not isinstance(value, str) or len(value.strip()) < 3:
                reasons.append(f"Missing review field {key}")
        if not plan.checks and not note.get("checks_not_applicable"):
            reasons.append("No repository checks or explanation")
    return Verdict(max(0, 100 - 20 * len(reasons)), tuple(reasons), added, removed, files)
