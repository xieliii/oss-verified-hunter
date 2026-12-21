"""Optional local adapters. Only the operator can opt in via CLI executable paths."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .harvest import save_json
from .plan import GateError
from .workspace import Workspace


@dataclass(frozen=True)
class Adapters:
    solver: Path | None = None
    critic: Path | None = None

    def __post_init__(self) -> None:
        for path in (self.solver, self.critic):
            if path is not None and not path.is_file():
                raise GateError(f"Adapter not found: {path}")
        if self.solver and self.critic and self.solver.samefile(self.critic):
            raise GateError("Supply a separate critic or a saved independent review")

    def ask(self, ws: Workspace, role: str, attempt: int, **context: Any) -> Path:
        """Read a prepared artifact, or have an adapter create a new one in the run."""
        executable = self.solver if role == "solver" else self.critic
        suffix = "" if attempt == 1 else f"-{attempt}"
        name = f"fix{suffix}.patch" if role == "solver" else f"review{suffix}.json"
        if not executable:
            return ws.plan.folder / name

        run = ws.trace.folder
        step = f"try-{attempt}-{role}"
        request = run / f"{step}.json"
        response = run / name
        if response.exists():
            raise GateError("Unexpected pre-existing adapter output")
        save_json(
            request,
            {
                "schema_version": 1,
                "role": role,
                "attempt": attempt,
                "case": str(ws.plan.folder),
                "tree": str(ws.tree),
                "base": ws.plan.base,
                "trace": str(ws.trace.path),
                "logs": str(ws.trace.logs),
                "sources": list(ws.plan.sources),
                **context,
            },
        )
        ws.trace.command(
            step, [str(executable.resolve()), str(request), str(response)], run, ws.env
        )
        if response.is_symlink() or (response.exists() and not response.is_file()):
            raise GateError("Adapter output must be an ordinary file")
        return response
