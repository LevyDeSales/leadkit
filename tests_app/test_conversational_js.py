"""Exercita a navegação conversacional no DOM sintético, sem acessar navegador ou instalação."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

HARNESS = Path(__file__).parent / "js" / "conversational_harness.cjs"
LINKEDOM = HARNESS.parent / "node_modules" / "linkedom"


@pytest.mark.parametrize("position", ["before_submit", "first_step"])
def test_conversational_navigation(position: str) -> None:
    node = shutil.which("node")
    if node is None or not LINKEDOM.exists():
        if os.environ.get("CI"):
            pytest.fail("CI precisa de node e npm ci em tests_app/js")
        pytest.skip("instale dependências de teste: npm ci --prefix tests_app/js")
    done = subprocess.run(
        [node, str(HARNESS), position],
        cwd=HARNESS.parents[2],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert "conversational smoke passed" in done.stdout
