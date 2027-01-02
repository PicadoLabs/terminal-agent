"""Unit tests verifying narrowed exception handlers and debug logging."""

import logging
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import psutil

from terminal_agent.agent.loop import AgentLoop
from terminal_agent.checkpoints.manager import CheckpointManager
from terminal_agent.git.adapter import GitAdapter
from terminal_agent.sandbox.docker import DockerSandbox
from terminal_agent.sandbox.local import LocalSandbox
from terminal_agent.session.manager import SessionManager


def test_agent_loop_notify_noop_when_callback_is_none(caplog):
    loop = AgentLoop.__new__(AgentLoop)
    loop.step_callback = None

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.agent.loop"):
        loop._notify("step", {"ok": True})

    assert caplog.records == []


def test_agent_loop_notify_logs_debug_when_callback_raises(caplog):
    loop = AgentLoop.__new__(AgentLoop)

    def broken_callback(event_type, data):
        raise RuntimeError("ui exploded")

    loop.step_callback = broken_callback

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.agent.loop"):
        loop._notify("agent_thought", "hello")

    assert any(
        "Step callback failed for event agent_thought" in rec.message and "ui exploded" in rec.message
        for rec in caplog.records
    )


def test_checkpoint_list_logs_and_skips_corrupt_metadata(tmp_path: Path, caplog):
    mgr = CheckpointManager(working_dir=tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    valid = mgr.create_checkpoint(name="good", step_number=1)

    bad_json_dir = mgr.checkpoints_dir / "chk_corrupt_json"
    bad_json_dir.mkdir(parents=True)
    (bad_json_dir / "metadata.json").write_text("{not valid json", encoding="utf-8")

    bad_schema_dir = mgr.checkpoints_dir / "chk_bad_schema"
    bad_schema_dir.mkdir(parents=True)
    (bad_schema_dir / "metadata.json").write_text("{}", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.checkpoints.manager"):
        checkpoints = mgr.list_checkpoints()

    assert [c.checkpoint_id for c in checkpoints] == [valid.checkpoint_id]
    assert sum("Skipping invalid checkpoint metadata" in r.message for r in caplog.records) == 2


def test_checkpoint_create_logs_when_target_outside_working_dir(tmp_path: Path, caplog):
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    mgr = CheckpointManager(working_dir=work_dir)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.checkpoints.manager"):
        snap = mgr.create_checkpoint(name="outside_test", target_files=["../outside.txt"])

    assert snap.modified_files == []
    assert any("Skipping checkpoint copy" in r.message for r in caplog.records)


def test_checkpoint_create_logs_when_content_snapshot_read_fails(
    tmp_path: Path, monkeypatch, caplog
):
    mgr = CheckpointManager(working_dir=tmp_path)
    sample = tmp_path / "sample.py"
    sample.write_text("print('hi')\n", encoding="utf-8")

    orig_read_text = Path.read_text

    def fail_sample_read(self, *args, **kwargs):
        if self == sample.resolve():
            raise OSError("permission denied")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_sample_read)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.checkpoints.manager"):
        snap = mgr.create_checkpoint(name="unreadable", target_files=["sample.py"])

    assert "sample.py" in snap.modified_files
    assert "sample.py" not in snap.file_contents
    assert any("Skipping file content snapshot" in r.message for r in caplog.records)


def test_git_adapter_non_repo_and_unborn_head_log_debug(tmp_path: Path, caplog):
    non_repo = tmp_path / "plain"
    non_repo.mkdir()
    adapter = GitAdapter(non_repo)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.git.adapter"):
        assert adapter.is_git_repo() is False
        assert adapter.get_repo() is None
        assert adapter.get_head_commit() is None
        assert adapter.get_log() == []
        assert adapter.restore_working_tree() is False

    assert any("not a git repository" in r.message for r in caplog.records)

    caplog.clear()
    unborn_repo = tmp_path / "unborn"
    unborn_repo.mkdir()
    subprocess.run(["git", "init"], cwd=str(unborn_repo), check=True, stdout=subprocess.PIPE)
    unborn_adapter = GitAdapter(unborn_repo)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.git.adapter"):
        assert unborn_adapter.is_git_repo() is True
        assert unborn_adapter.get_head_commit() is None
        status = unborn_adapter.get_status()
        assert status.staged_files == []
        assert unborn_adapter.get_log() == []

    messages = [r.message for r in caplog.records]
    assert any("Failed to resolve HEAD commit" in m for m in messages)
    assert any("Staged diff unavailable" in m for m in messages)
    assert any("Failed to read git log" in m for m in messages)


def test_docker_availability_logs_debug_when_probe_fails(monkeypatch, caplog):
    monkeypatch.setattr("terminal_agent.sandbox.docker.shutil.which", lambda _: "docker")

    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(["docker", "info"], 5)

    monkeypatch.setattr("terminal_agent.sandbox.docker.subprocess.run", raise_timeout)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.sandbox.docker"):
        assert DockerSandbox.is_docker_available() is False

    assert any("Docker availability check failed" in r.message for r in caplog.records)


def test_local_sandbox_timeout_logs_drain_failure(tmp_path: Path, monkeypatch, caplog):
    sandbox = LocalSandbox(working_dir=tmp_path, default_timeout=1)

    fake_proc = MagicMock()
    fake_proc.pid = 999999
    fake_proc.poll.return_value = 0
    fake_proc.communicate.side_effect = [
        subprocess.TimeoutExpired("sleep", 1),
        OSError("broken pipe"),
    ]
    monkeypatch.setattr("terminal_agent.sandbox.local.subprocess.Popen", lambda *a, **kw: fake_proc)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.sandbox.local"):
        res = sandbox.execute("sleep 5")

    assert res.timed_out is True
    assert res.exit_code == 124
    assert any("Failed to drain timed-out subprocess output" in r.message for r in caplog.records)


def test_local_sandbox_kill_process_tree_fallback_logs_debug(tmp_path: Path, monkeypatch, caplog):
    sandbox = LocalSandbox(working_dir=tmp_path)
    fake_proc = MagicMock()
    fake_proc.pid = 424242
    fake_proc.poll.return_value = None
    fake_proc.kill.side_effect = OSError("cannot kill")

    def raise_psutil_error(pid):
        raise psutil.Error("psutil failure")

    monkeypatch.setattr("terminal_agent.sandbox.local.psutil.Process", raise_psutil_error)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.sandbox.local"):
        sandbox._kill_process_tree(fake_proc)

    messages = [r.message for r in caplog.records]
    assert any("psutil process tree kill failed" in m for m in messages)
    assert any("Fallback proc.kill() failed" in m for m in messages)


def test_session_manager_logs_debug_on_corrupt_session_and_invalid_timestamp(tmp_path: Path, caplog):
    mgr = SessionManager(working_dir=tmp_path)
    state = mgr.create_session("Valid session")

    (mgr.sessions_dir / "corrupt.json").write_text("{bad json", encoding="utf-8")
    (mgr.sessions_dir / "bad_schema.json").write_text("{}", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.session.manager"):
        assert mgr.load_session("corrupt") is None
        sessions = mgr.list_sessions()

    assert [s.session_id for s in sessions] == [state.session_id]
    assert any("Failed to load session" in r.message for r in caplog.records)
    assert any("Skipping invalid session file" in r.message for r in caplog.records)

    caplog.clear()
    state.metrics.start_time = "not-an-iso-timestamp"
    with caplog.at_level(logging.DEBUG, logger="terminal_agent.session.manager"):
        mgr.save_session(state)

    assert any("Failed to calculate execution time" in r.message for r in caplog.records)


def test_session_manager_handles_oversized_int_and_deep_json(tmp_path: Path, caplog):
    mgr = SessionManager(working_dir=tmp_path)
    valid = mgr.create_session("Healthy session")

    oversized_int = '{"x": ' + ("9" * 5000) + "}"
    deep_arrays = "[" * 1100 + "]" * 1100
    (mgr.sessions_dir / "huge_int.json").write_text(oversized_int, encoding="utf-8")
    (mgr.sessions_dir / "deep_nest.json").write_text(deep_arrays, encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.session.manager"):
        assert mgr.load_session("huge_int") is None
        assert mgr.load_session("deep_nest") is None
        sessions = mgr.list_sessions()
        latest = mgr.get_latest_session()

    assert [s.session_id for s in sessions] == [valid.session_id]
    assert latest is not None and latest.session_id == valid.session_id


def test_checkpoint_list_skips_oversized_int_and_deep_json(tmp_path: Path, caplog):
    mgr = CheckpointManager(working_dir=tmp_path)
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    valid = mgr.create_checkpoint(name="good", step_number=1)

    huge_dir = mgr.checkpoints_dir / "chk_huge_int"
    huge_dir.mkdir(parents=True)
    (huge_dir / "metadata.json").write_text('{"x": ' + ("9" * 5000) + "}", encoding="utf-8")

    deep_dir = mgr.checkpoints_dir / "chk_deep_nest"
    deep_dir.mkdir(parents=True)
    (deep_dir / "metadata.json").write_text("[" * 1100 + "]" * 1100, encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.checkpoints.manager"):
        checkpoints = mgr.list_checkpoints()

    assert [c.checkpoint_id for c in checkpoints] == [valid.checkpoint_id]


def test_docker_sandbox_returns_failed_result_on_value_error(tmp_path: Path, monkeypatch):
    sandbox = DockerSandbox(working_dir=tmp_path)
    monkeypatch.setattr(DockerSandbox, "is_docker_available", classmethod(lambda cls: True))

    def raise_value_error(*args, **kwargs):
        raise ValueError("embedded null byte")

    monkeypatch.setattr("terminal_agent.sandbox.docker.subprocess.run", raise_value_error)

    res = sandbox.execute("echo bad\x00cmd")
    assert res.exit_code == 1
    assert "embedded null byte" in res.stderr


def test_git_adapter_handles_empty_branch_ref(tmp_path: Path, caplog):
    repo_dir = tmp_path / "damaged"
    repo_dir.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=str(repo_dir), check=True, stdout=subprocess.PIPE)
    (repo_dir / "file.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "file.txt"], cwd=str(repo_dir), check=True, stdout=subprocess.PIPE)
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "init"],
        cwd=str(repo_dir),
        check=True,
        stdout=subprocess.PIPE,
    )
    (repo_dir / ".git" / "refs" / "heads" / "main").write_text("", encoding="utf-8")
    adapter = GitAdapter(repo_dir)

    with caplog.at_level(logging.DEBUG, logger="terminal_agent.git.adapter"):
        status = adapter.get_status()
        head = adapter.get_head_commit()
        log_entries = adapter.get_log()

    assert status.is_repo is True
    assert status.staged_files == []
    assert head is None
    assert log_entries == []
