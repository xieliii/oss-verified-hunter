"""Command-line entry points for the verification pipeline."""

import argparse
import json
import sys
from pathlib import Path

from .adapters import Adapters
from .harvest import DEFAULT_REPOS, harvest
from .pipeline import run
from .plan import GateError, Plan


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="verified-hunter", description=__doc__)
    actions = p.add_subparsers(dest="action", required=True)
    collect = actions.add_parser("harvest", help="Rank public issues using read-only queries")
    collect.add_argument("repos", nargs="*")
    collect.add_argument("--limit", type=int, default=35)
    collect.add_argument(
        "--include",
        action="append",
        default=[],
        metavar="ISSUE_URL",
        help="Also check this issue, even outside the search window",
    )
    collect.add_argument("--output", type=Path, default=Path("evidence/triage.json"))
    key = actions.add_parser("fingerprint", help="Print the review digest for a specific proposal")
    key.add_argument("case", type=Path)
    key.add_argument("--attempt", type=int, choices=range(1, 5), default=1)
    verify = actions.add_parser("verify", help="Replay a trusted local plan in a fresh checkout")
    verify.add_argument("case", type=Path)
    verify.add_argument(
        "--source", type=Path, help="Existing clone or bare repo containing the pinned commit"
    )
    verify.add_argument("--output", type=Path, default=Path(".runs"))
    verify.add_argument("--worktree-root", type=Path)
    verify.add_argument(
        "--offline", action="store_true", help="Use a local repository and the uv cache"
    )
    verify.add_argument("--baseline-only", action="store_true")
    verify.add_argument(
        "--solver", type=Path, help="Trusted local executable producing source diffs"
    )
    verify.add_argument("--critic", type=Path, help="Independent local review executable")
    verify.add_argument("--timeout", type=int, default=300, help="Seconds per command")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.action == "harvest":
            repos = args.repos if args.include else args.repos or DEFAULT_REPOS
            data = harvest(repos, args.limit, args.output, include=args.include)
            print(
                json.dumps(
                    {
                        "evaluated": len(data["issues"]),
                        "eligible": sum(r["status"] == "eligible" for r in data["issues"]),
                        "errors": data["errors"],
                    },
                    ensure_ascii=False,
                )
            )
            return int(bool(data["errors"]))
        plan = Plan.read(args.case)
        if args.action == "fingerprint":
            suffix = "" if args.attempt == 1 else f"-{args.attempt}"
            print(plan.fingerprint((plan.folder / f"fix{suffix}.patch").read_bytes()))
            return 0
        folder, result = run(
            plan,
            args.output,
            source=args.source,
            offline=args.offline,
            worktree_root=args.worktree_root,
            timeout=args.timeout,
            baseline_only=args.baseline_only,
            adapters=Adapters(args.solver, args.critic),
        )
        print(json.dumps({"run": str(folder), **result}, ensure_ascii=False, indent=2))
        return int(result["status"] != ("reproduced" if args.baseline_only else "accepted"))
    except (GateError, KeyError, TypeError, ValueError, OSError) as exc:
        print(f"Cannot start experiment: {exc}", file=sys.stderr)
        return 2
