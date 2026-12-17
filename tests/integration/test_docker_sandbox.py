"""Exercise session container reuse and cleanup against a real Docker daemon."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from terminal_agent.sandbox.docker import DockerSandbox


pytestmark = pytest.mark.skipif(
    not DockerSandbox.is_docker_available(), reason="requires Docker"
)


@pytest.fixture
def sandbox(tmp_path):
    with DockerSandbox(
        working_dir=tmp_path, image=os.environ.get("TEST_SANDBOX_IMAGE", "python:3.12-slim")
    ) as session:
        yield session


def running_container(sandbox):
    result = sandbox.execute("cat /etc/hostname", env={})
    assert result.is_success, result.stderr
    return result.stdout.strip()


def assert_removed(container):
    result = subprocess.run(
        ["docker", "inspect", "--type", "container", container], capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "no such" in result.stderr.lower()


def test_commands_share_container_and_honor_workspace(sandbox, tmp_path):
    (tmp_path / "subdir").mkdir()
    container = running_container(sandbox)
    result = sandbox.execute('echo "$LABEL" > /tmp/session-state; pwd', cwd=tmp_path / "subdir",
                             env={"LABEL": "first"})
    assert result.is_success, result.stderr
    assert result.stdout.strip() == "/workspace/subdir"
    result = sandbox.execute('cat /tmp/session-state; echo "${LABEL-unset}"', env={})
    assert result.is_success, result.stderr
    assert result.stdout.splitlines() == ["first", "unset"]
    assert running_container(sandbox) == container
    with pytest.raises(KeyboardInterrupt):
        with sandbox:
            raise KeyboardInterrupt
    assert_removed(container)


def test_timeout_removes_container_and_allows_fresh_execution(sandbox):
    container = running_container(sandbox)
    result = sandbox.execute("sleep 60", timeout=1, env={})
    assert result.timed_out
    assert result.exit_code == 124
    assert_removed(container)
    assert running_container(sandbox) != container
    sandbox.close()
    sandbox.close()

def test_interpreter_exit_removes_container(tmp_path):
    # Run outside pytest so the real atexit handler is responsible for cleanup.
    script = """
from pathlib import Path
import sys
from terminal_agent.sandbox.docker import DockerSandbox
session = DockerSandbox(Path(sys.argv[1]), image=sys.argv[2])
result = session.execute("cat /etc/hostname", env={})
assert result.is_success, result.stderr
print(result.stdout.strip())
"""
    container = subprocess.check_output(
        [sys.executable, "-c", script, str(tmp_path),
         os.environ.get("TEST_SANDBOX_IMAGE", "python:3.12-slim")],
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "src")},
        text=True,
    ).strip()
    assert container
    assert_removed(container)
