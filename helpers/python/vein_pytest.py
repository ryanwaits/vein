"""
Drop-in Pytest fixtures for Vein (zero-Docker, 4 ms CoW Postgres branching).

Copy into your `conftest.py` (or import directly):

    from vein_pytest import vein_server, vein_branch

    def test_users(vein_branch):
        with psycopg.connect(vein_branch) as conn:
            ...
"""

import os
import re
import secrets
import subprocess
import pytest
import psycopg


@pytest.fixture(scope="session")
def vein_server():
    """Start one ephemeral Vein server for the entire pytest session."""
    vein_bin = os.environ.get("VEIN_BIN", "vein")
    proc = subprocess.Popen(
        [vein_bin, "serve", "--memory", "--port", "0", "--quiet"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    ready_url = None
    assert proc.stdout is not None
    for line in proc.stdout:
        m = re.match(r"^READY\s+(postgresql://\S+)", line.strip())
        if m:
            ready_url = m.group(1)
            break

    if not ready_url:
        err = proc.stderr.read() if proc.stderr else ""
        proc.kill()
        raise RuntimeError(f"vein failed to start: {err}")

    try:
        yield ready_url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture
def vein_branch(vein_server):
    """Fork an isolated writable CoW branch from `main` (~4 ms) and drop on teardown."""
    branch_name = f"vein_py_{secrets.token_hex(6)}"
    with psycopg.connect(vein_server, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{branch_name}" TEMPLATE "main"')

    branch_url = vein_server.rsplit("/", 1)[0] + f"/{branch_name}"
    try:
        yield branch_url
    finally:
        with psycopg.connect(vein_server, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{branch_name}" WITH (FORCE)')
