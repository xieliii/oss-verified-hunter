"""Create a disposable checkout without changing any upstream branch or working tree."""

import os
import shutil
import subprocess
from pathlib import Path

from .execution import Results, Trace
from .plan import GateError, Plan


def git(root: Path, *args: str, statuses: tuple[int, ...] = (0,)) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=120)
    if result.returncode not in statuses:
        raise GateError(result.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return result.stdout


class Workspace:
    def __init__(self, plan: Plan, trace: Trace, tree: Path, offline: bool):
        self.plan = plan
        self.trace = trace
        self.tree = tree.resolve()
        self.venv = trace.folder / "venv"
        self.bin = self.venv / ("Scripts" if os.name == "nt" else "bin")
        self.python = str(self.bin / ("python.exe" if os.name == "nt" else "python"))
        self.env = {
            k: v
            for k, v in os.environ.items()
            if k
            in {
                "PATH",
                "HOME",
                "SYSTEMROOT",
                "TMPDIR",
                "TEMP",
                "TMP",
                "LANG",
                "LC_ALL",
                "UV_CACHE_DIR",
                "UV_PYTHON_INSTALL_DIR",
                "SSL_CERT_FILE",
                "XDG_CACHE_HOME",
            }
        }
        self.env.update(
            PYTHONNOUSERSITE="1",
            PYTHONUTF8="1",
            PYTHONDONTWRITEBYTECODE="1",
            GIT_TERMINAL_PROMPT="0",
            UV_LINK_MODE="copy",
            NO_COLOR="1",
            LOGFIRE_SEND_TO_LOGFIRE="false",
            OTEL_SDK_DISABLED="true",
        )
        if offline:
            self.env["UV_OFFLINE"] = "1"

    def setup(self, source: Path | None) -> None:
        self.plan.unchanged()
        run = self.trace.folder
        if source is None:
            if self.env.get("UV_OFFLINE"):
                raise GateError("Supply --source for an offline run")
            source = run / "upstream.git"
            self.trace.command("init", ["git", "init", "--bare", str(source)], run, self.env)
            self.trace.command(
                "fetch",
                [
                    "git",
                    "fetch",
                    "--no-tags",
                    "--depth=1",
                    f"https://github.com/{self.plan.repo}.git",
                    self.plan.base,
                ],
                source,
                self.env,
            )
        source = source.resolve()
        if self.tree.exists():
            raise GateError("The worktree path already exists, use a fresh path")
        self.tree.parent.mkdir(parents=True, exist_ok=True)
        if (
            git(source, "rev-parse", f"{self.plan.base}^{{commit}}").decode().strip()
            != self.plan.base
        ):
            raise GateError("Baseline commit mismatch")
        self.trace.command(
            "worktree",
            ["git", "worktree", "add", "--detach", str(self.tree), self.plan.base],
            source,
            self.env,
        )
        self.clean()
        for target in (*self.plan.regression, *self.plan.sources):
            name = target.split("::")[0]
            path = self.tree / name
            if not path.exists() or not path.resolve().is_relative_to(self.tree):
                raise GateError(f"Missing baseline path {name}")
            git(self.tree, "ls-files", "--error-unmatch", "--", name)
        self.trace.command(
            "venv", ["uv", "venv", "--python", self.plan.python, str(self.venv)], run, self.env
        )
        self.env["VIRTUAL_ENV"] = str(self.venv)
        self.env["PATH"] = str(self.bin) + os.pathsep + self.env["PATH"]
        if self.plan.frozen:
            git(self.tree, "ls-files", "--error-unmatch", "--", "uv.lock")
            self.env.update(
                UV_PROJECT_ENVIRONMENT=str(self.venv),
                UV_PYTHON=self.python,
                UV_FROZEN="1",
                PYTHONWARNDEFAULTENCODING="1",
                PYRIGHT_PYTHON_USE_BUNDLED_PYRIGHT="1",
            )
        for i, command in enumerate(self.plan.install, 1):
            params = [
                arg.replace("{python}", self.python).replace("{case}", str(self.plan.folder))
                for arg in command
            ]
            self.trace.command(f"install-{i}", params, self.tree, self.env)
        self.env["UV_OFFLINE"] = "1"
        self.clean()
        test = self.tree / self.plan.test
        if not test.resolve().is_relative_to(self.tree) or test.is_symlink():
            raise GateError("Invalid test destination")
        test.parent.mkdir(parents=True, exist_ok=True)
        with test.open("xb") as out:
            out.write(self.plan.repro)
        self.trace.event("prepared", base=self.plan.base, tree=str(self.tree))
        self.trace.command("python", [self.python, "--version"], self.tree, self.env)
        self.trace.command(
            "packages", ["uv", "pip", "freeze", "--python", self.python], self.tree, self.env
        )

    def clean(self, *, repro: bool = False, expected: bytes = b"") -> None:
        self.plan.unchanged()
        if git(self.tree, "rev-parse", "HEAD").decode().strip() != self.plan.base:
            raise GateError("Baseline commit changed")
        if git(self.tree, "diff", "--cached", "--name-only"):
            raise GateError("Unexpected staged changes")
        if git(self.tree, "diff", "--binary", "HEAD") != expected:
            raise GateError("Tracked files changed outside the proposed patch")
        extra = set(
            git(self.tree, "ls-files", "--others", "--exclude-standard", "-z").decode().split("\0")
        ) - {""}
        if repro:
            test = self.tree / self.plan.test
            if test.is_symlink() or test.read_bytes() != self.plan.repro:
                raise GateError("Reproducer changed during validation")
            extra.discard(self.plan.test)
        if extra:
            raise GateError(f"Unexpected files in worktree: {sorted(extra)[:5]}")

    def pytest(self, step: str, *, regression: bool = False) -> tuple[int, Results]:
        xml = self.trace.logs / f"{step}.xml"
        targets = (
            [*self.plan.regression, "--ignore=" + self.plan.test]
            if regression
            else [self.plan.test]
        )
        args = [
            self.python,
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            "--color=no",
            f"--junitxml={xml}",
            *targets,
        ]
        if self.plan.frozen:
            args = ["uv", "run", "--frozen", "--no-sync", *args]
        code = self.trace.command(step, args, self.tree, self.env, check=False)
        results = Results.from_xml(xml, self.plan.failure)
        self.trace.event("tests", step=step, **results.summary())
        return code, results

    def quality(self, label: str) -> None:
        for i, command in enumerate(self.plan.checks, 1):
            tool = shutil.which(command[0], path=str(self.bin))
            if not tool:
                raise GateError(f"Check tool not installed in virtual environment: {command[0]}")
            args = [tool, *command[1:]]
            if self.plan.frozen:
                args = ["uv", "run", "--frozen", "--no-sync", *args]
            self.trace.command(f"{label}-check-{i}", args, self.tree, self.env)
