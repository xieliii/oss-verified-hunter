"""Trusted, local case manifests. Remote issue prose is never an execution plan."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .harvest import REPO


class GateError(Exception):
    """An experiment stopped with inspectable evidence."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def object_at(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf8"))
    if not isinstance(raw, dict):
        raise GateError(f"Expected a JSON object in {path.name}")
    return raw


def relative(name: str) -> str:
    if not isinstance(name, str) or not re.fullmatch(r"[\w./-]+", name):
        raise GateError(f"Unsupported relative path {name!r}")
    if name.startswith(("/", "-", ".")) or any(
        part in {"", ".", "..", ".git"} for part in name.split("/")
    ):
        raise GateError(f"Use a normalized relative path for {name}")
    return name


def test_target(name: str) -> str:
    """Allow pytest file, directory and class/function targets, never CLI flags."""
    file, *nodes = name.split("::")
    relative(file)
    if nodes and (not file.endswith(".py") or not all(s.isidentifier() for s in nodes)):
        raise GateError(f"Invalid pytest node selection: {name}")
    return name


def inputs_at(folder: Path) -> dict[str, str]:
    return {
        name: digest((folder / name).read_bytes())
        for name in ("plan.json", "repro.py", "requirements.txt")
        if (folder / name).exists()
    }


@dataclass(frozen=True)
class Plan:
    folder: Path
    repo: str
    number: int
    base: str
    python: str
    test: str
    failure: str
    regression: tuple[str, ...]
    sources: tuple[str, ...]
    checks: tuple[tuple[str, ...], ...]
    install: tuple[tuple[str, ...], ...]
    repro: bytes
    inputs: dict[str, str]

    @property
    def frozen(self) -> bool:
        return bool(self.install and self.install[0][:2] == ("uv", "sync"))

    def unchanged(self) -> None:
        if inputs_at(self.folder) != self.inputs:
            raise GateError("Case inputs changed after the plan was loaded")

    @property
    def slug(self) -> str:
        return f"{self.repo.lower().replace('/', '-')}-{self.number}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.repo}/issues/{self.number}"

    @classmethod
    def read(cls, folder: Path) -> "Plan":
        folder = folder.resolve()
        raw = object_at(folder / "plan.json")
        if not REPO.fullmatch(raw["repo"]) or any(
            part in {".", ".."} for part in raw["repo"].split("/")
        ):
            raise GateError("Expected a GitHub owner/repository pair")
        if type(raw["number"]) is not int or raw["number"] < 1:
            raise GateError("Issue number must be a positive integer")
        if not re.fullmatch("[0-9a-f]{40}", raw["base"]):
            raise GateError("Pin the full upstream commit ID")
        if not re.fullmatch(r"3\.[0-9]{1,2}(?:\.[0-9]+)?", raw["python"]):
            raise GateError("Pin a Python 3 minor or patch release")
        if not isinstance(raw["failure"], str) or not raw["failure"].strip():
            raise GateError("The plan must name an observed failure signature")
        test = relative(raw["test_path"])
        if not test.endswith(".py"):
            raise GateError("Expected a new .py test")
        if not all(isinstance(raw.get(k), list) and raw[k] for k in ("regression", "source_files")):
            raise GateError("Name existing regression tests and source files")
        sources = tuple(map(relative, raw["source_files"]))
        regression = tuple(map(test_target, raw["regression"]))
        test_files = {name.split("::")[0] for name in regression}
        for name in sources:
            parts = Path(name).parts
            if (
                not name.endswith(".py")
                or {"tests", "test"} & set(parts)
                or parts[-1].startswith("test_")
                or parts[-1].endswith("_test.py")
                or parts[-1] == "conftest.py"
                or name in test_files
                or name == test
            ):
                raise GateError(f"Source path overlaps tests or configuration: {name}")
        if test in test_files or Path(test).name == "conftest.py":
            raise GateError("Regression must use upstream tests")
        cmds = {}
        for group in ("checks", "install"):
            entries = raw[group]
            if not isinstance(entries, list) or not all(
                isinstance(e, list) and e and all(isinstance(v, str) and v for v in e)
                for e in entries
            ):
                raise GateError(f"Expected argument lists in {group}")
            cmds[group] = tuple(tuple(e) for e in entries)
        for command in cmds["install"]:
            if command[:3] == ("uv", "sync", "--frozen"):
                if len(cmds["install"]) != 1 or not re.fullmatch(
                    r"( --no-default-groups)?( --group [\w.-]+)*",
                    "".join(f" {a}" for a in command[3:]),
                ):
                    raise GateError("Use one frozen sync with optional named dependency groups")
                continue
            if command[:4] != ("uv", "pip", "install", "--python") or command[4:5] != ("{python}",):
                raise GateError("Use uv pip install --python {python} or uv sync --frozen")
        for command in cmds["checks"]:
            if command[0] not in {
                "black",
                "mypy",
                "isort",
                "ruff",
                "flake8",
                "pyright",
                "pylint",
                "pycodestyle",
                "strict-no-cover",
            }:
                raise GateError(f"Unknown quality check {command[0]}")
        repro = (folder / "repro.py").read_bytes()
        if not repro.strip():
            raise GateError("The reproducer is empty")
        return cls(
            folder,
            raw["repo"],
            raw["number"],
            raw["base"],
            raw["python"],
            test,
            raw["failure"],
            regression,
            sources,
            cmds["checks"],
            cmds["install"],
            repro,
            inputs_at(folder),
        )

    def fingerprint(self, patch: bytes) -> str:
        self.unchanged()
        inputs = dict(self.inputs)
        inputs["patch"] = digest(patch)
        return digest(json.dumps(inputs, sort_keys=True).encode())
