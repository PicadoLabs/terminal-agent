"""Docker container sandbox runner with volume isolation and network disablement."""

import atexit
import logging
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from threading import RLock
from typing import Dict, Optional, Tuple

from terminal_agent.sandbox.base import ExecutionResult, Sandbox
from terminal_agent.security.secrets import SecretGuard

logger = logging.getLogger(__name__)


class DockerSandbox(Sandbox):
    """Executes commands inside an isolated Docker container with mounted workspace."""

    def __init__(
        self,
        working_dir: Optional[Path] = None,
        image: str = "python:3.12-slim",
        network: str = "disabled",
        default_timeout: int = 60,
        secret_guard: Optional[SecretGuard] = None,
        max_memory_mb: int = 1024
    ):
        self.working_dir = (working_dir or Path.cwd()).resolve()
        self.image = image
        self.network = network
        self.default_timeout = default_timeout
        self.secret_guard = secret_guard or SecretGuard(working_dir=self.working_dir)
        self.max_memory_mb = max_memory_mb
        self._container: Optional[str] = None
        self._stale_containers: list[str] = []
        self._lock = RLock()

    @classmethod
    def is_docker_available(cls) -> bool:
        """Check if Docker CLI is installed and daemon is reachable."""
        if not shutil.which("docker"):
            return False
        try:
            res = subprocess.run(
                ["docker", "info"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5
            )
            return res.returncode == 0
        except (subprocess.SubprocessError, OSError) as exc:
            logger.debug("Docker availability check failed: %s", exc)
            return False

    def _start(self, deadline: float) -> None:
        name = f"terminal-agent-{uuid.uuid4().hex}"
        args = [
            "docker", "create", "--name", name,
            "-v", f"{self.working_dir}:/workspace", "-w", "/workspace",
            f"--memory={self.max_memory_mb}m",
        ]
        if self.network == "disabled":
            args.extend(["--network", "none"])
        # Keep the name before launching so a timeout or interrupt can clean up.
        self._container = name
        atexit.register(self._cleanup_on_exit)
        try:
            subprocess.run(
                [*args, self.image, "tail", "-f", "/dev/null"],
                check=True, capture_output=True, text=True,
                timeout=max(0, deadline - time.perf_counter())
            )
        except (FileNotFoundError, subprocess.CalledProcessError):
            # A rejected create has no session container to start or remove.
            self._container = None
            if not self._stale_containers:
                atexit.unregister(self._cleanup_on_exit)
            raise
        except BaseException:
            self._safe_cleanup()
            raise

        try:
            subprocess.run(
                ["docker", "start", name], check=True, capture_output=True, text=True,
                timeout=max(0, deadline - time.perf_counter())
            )
        except BaseException:
            self._safe_cleanup()
            raise

    def _is_container_running(self, deadline: float) -> Tuple[Optional[bool], str]:
        """Inspect container state: (True, '') running, (False, '') stopped/missing, (None, err) transient failure."""
        if self._container is None:
            return False, ""
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", self._container],
            capture_output=True, text=True,
            timeout=max(0, deadline - time.perf_counter()),
        )
        if result.returncode == 0:
            state = result.stdout.strip().lower()
            if state == "true":
                return True, ""
            if state == "false":
                return False, ""
            return None, f"Unexpected docker inspect output: {result.stdout.strip()!r}"
        stderr_lower = result.stderr.lower()
        if "no such container" in stderr_lower or "no such object" in stderr_lower:
            return False, ""
        return None, result.stderr.strip() or f"docker inspect failed with exit code {result.returncode}"

    def execute(
        self,
        command: str,
        cwd: Optional[Path] = None,
        timeout: Optional[int] = None,
        env: Optional[Dict[str, str]] = None
    ) -> ExecutionResult:
        """Run a command in this session's container and its workspace."""
        with self._lock:
            started = time.perf_counter()
            limit = timeout or self.default_timeout
            try:
                relative = (self.working_dir / (cwd or ".")).resolve().relative_to(self.working_dir)
                if self._container is not None:
                    running, inspect_err = self._is_container_running(started + limit)
                    if running is None:
                        return ExecutionResult(
                            command, 1, "", inspect_err,
                            int((time.perf_counter() - started) * 1000),
                        )
                    if not running:
                        self._safe_cleanup()
                if self._container is None:
                    self._start(started + limit)
                args = ["docker", "exec", "-w", (Path("/workspace") / relative).as_posix()]
                for key, value in self.secret_guard.sanitize_env(env).items():
                    if key not in ("PATH", "HOME", "USER", "LANG"):
                        args.extend(["-e", f"{key}={value}"])
                result = subprocess.run(
                    [*args, self._container, "sh", "-c", command],
                    capture_output=True, encoding="utf-8", errors="replace",
                    timeout=max(0, limit - (time.perf_counter() - started))
                )
                stdout, stderr, code = result.stdout, result.stderr, result.returncode
            except subprocess.TimeoutExpired:
                # Killing the local Docker client alone leaves its child in the container.
                self._safe_cleanup()
                return ExecutionResult(
                    command, 124, "", f"Docker command timed out after {limit} seconds.",
                    int((time.perf_counter() - started) * 1000), timed_out=True,
                )
            except subprocess.CalledProcessError as exc:
                stdout, stderr, code = "", exc.stderr or str(exc), exc.returncode
            except (OSError, ValueError) as exc:
                stdout, stderr, code = "", str(exc), 1
            except KeyboardInterrupt:
                self._safe_cleanup()
                raise
            return ExecutionResult(command, code, stdout, stderr, int((time.perf_counter() - started) * 1000))

    def _safe_cleanup(self) -> None:
        """Attempt cleanup and log failures without masking the caller's result or exception."""
        try:
            self.cleanup()
        except Exception as exc:
            logger.warning("Docker sandbox cleanup failed: %s", exc)

    def cleanup(self) -> None:
        """Remove the session container, including commands still running in it."""
        with self._lock:
            if self._container is not None:
                if self._container not in self._stale_containers:
                    self._stale_containers.append(self._container)
                self._container = None
            targets = list(self._stale_containers)
            if not targets:
                return
            errors: list[str] = []
            for name in targets:
                try:
                    result = subprocess.run(
                        ["docker", "rm", "-f", name], capture_output=True, text=True, timeout=60
                    )
                except Exception as exc:
                    errors.append(str(exc))
                    continue
                if result.returncode and "no such container" not in result.stderr.lower():
                    errors.append(result.stderr.strip() or f"Could not remove sandbox container {name}")
                    continue
                if name in self._stale_containers:
                    self._stale_containers.remove(name)
            if not self._stale_containers:
                atexit.unregister(self._cleanup_on_exit)
            if errors:
                raise RuntimeError("; ".join(errors))

    def _cleanup_on_exit(self) -> None:
        """Best-effort cleanup invoked by atexit without raising during shutdown."""
        try:
            self.cleanup()
        except Exception as exc:
            logger.debug("Best-effort Docker sandbox cleanup failed on exit: %s", exc)
