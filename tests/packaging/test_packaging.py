"""Tests de empaquetado, licencias, entry points y CI workflow."""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_license_gate_passes_clean() -> None:
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "check-licenses.py")],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_package_check_passes() -> None:
    res = subprocess.run(
        ["bash", str(REPO_ROOT / "scripts" / "package.sh"), "--check"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_ci_workflow_and_entry_points_present() -> None:
    ci = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert ci.is_file()
    ci_text = ci.read_text(encoding="utf-8")
    expected = (
        "ruff check",
        "mypy",
        "pytest",
        "check-licenses.py",
        "package.sh --check",
        "pip-audit",
    )
    for token in expected:
        assert token in ci_text

    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        data = tomllib.load(handle)
    scripts = data["project"]["scripts"]
    assert scripts["babelpipe-client"] == "client.main:main"
    assert scripts["babelpipe-server"] == "server.main:main"
