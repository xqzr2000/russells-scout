"""Tests for the phone labelling page (Phase 4, task 4.3): `ops/label-app.sh` with a stand-in
`docker`, and that `notebooks/label_app.py` only calls label functions that exist. The page
itself was tried by hand against a test database (marimo isn't in the dev requirements)."""

from __future__ import annotations

import ast
import os
import stat
import subprocess
from pathlib import Path

from scout import label

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "ops" / "label-app.sh"
NOTEBOOK = REPO / "notebooks" / "label_app.py"


def fake_bin(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    if bin_dir.exists():
        return bin_dir
    bin_dir.mkdir()
    calls = tmp_path / "calls"
    for name, body in {
        "docker": f'echo "docker $*" >> {calls}',
        "curl": "exit 0",
        "ip": 'echo "1.1.1.1 via 10.0.0.1 dev eth0 src 10.0.0.181 uid 1000"',
    }.items():
        path = bin_dir / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
    return bin_dir


def run(tmp_path: Path, *args: str) -> subprocess.CompletedProcess:
    (tmp_path / "secrets").mkdir(exist_ok=True)
    env = {
        **os.environ,
        "SCOUT_HOME": str(tmp_path),
        "PATH": f"{fake_bin(tmp_path)}:{os.environ['PATH']}",
    }
    return subprocess.run(
        ["bash", str(SCRIPT), *args], env=env, capture_output=True, text=True, check=False
    )


def test_start_makes_a_password_and_prints_the_address(tmp_path):
    done = run(tmp_path, "start")
    assert done.returncode == 0, done.stderr
    secret = tmp_path / "secrets" / "label-app.env"
    assert stat.S_IMODE(secret.stat().st_mode) == 0o600
    pw = secret.read_text().strip().removeprefix("LABEL_APP_PASSWORD=")
    assert len(pw) == 30 and pw.isalnum()
    assert f"http://10.0.0.181:2718/?access_token={pw}" in done.stdout
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls == [
        "docker compose --profile scout --profile label build label-app",
        "docker compose --profile scout --profile label up -d --no-deps label-app",
    ]
    # A second start keeps the password.
    run(tmp_path, "start")
    assert secret.read_text().strip() == f"LABEL_APP_PASSWORD={pw}"


def test_stop_status_and_usage(tmp_path):
    assert run(tmp_path, "stop").returncode == 0
    assert run(tmp_path, "status").returncode == 0
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls[0].endswith("rm -sf label-app") and calls[1].endswith("ps label-app")
    bad = run(tmp_path)
    assert bad.returncode == 2 and "usage" in bad.stderr


def test_notebook_parses_and_uses_existing_label_functions():
    tree = ast.parse(NOTEBOOK.read_text())
    used = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "label"
    }
    assert used == {"queue", "record", "undo", "stats", "GROUPS"}
    assert all(hasattr(label, name) for name in used)
