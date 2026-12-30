"""Docker container sandbox runner with volume isolation and network disablement."""

import atexit
import logging
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from threading import RLock
from typing import Dict, Optional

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
        except Exception:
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
            atexit.unregister(self._cleanup_on_exit)
            raise
        except BaseException:
            self.cleanup()
            raise

        try:
            subprocess.run(
                ["docker", "start", name], check=True, capture_output=True, text=True,
                timeout=max(0, deadline - time.perf_counter())
            )
        except BaseException:
            self.cleanup()
            raise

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
                self.cleanup()
                return ExecutionResult(
                    command, 124, "", f"Docker command timed out after {limit} seconds.",
                    int((time.perf_counter() - started) * 1000), timed_out=True,
                )
            except subprocess.CalledProcessError as exc:
                stdout, stderr, code = "", exc.stderr or str(exc), exc.returncode
            except (OSError, ValueError) as exc:
                stdout, stderr, code = "", str(exc), 1
            except KeyboardInterrupt:
                self.cleanup()
                raise
            return ExecutionResult(command, code, stdout, stderr, int((time.perf_counter() - started) * 1000))

    def cleanup(self) -> None:
        """Remove the session container, including commands still running in it."""
        with self._lock:
            if self._container is None:
                return
            result = subprocess.run(
                ["docker", "rm", "-f", self._container], capture_output=True, text=True, timeout=60
            )
            if result.returncode and "no such container" not in result.stderr.lower():
                raise RuntimeError(result.stderr.strip() or "Could not remove sandbox container")
            self._container = None
            atexit.unregister(self._cleanup_on_exit)

    def _cleanup_on_exit(self) -> None:
        """Best-effort cleanup invoked by atexit without raising during shutdown."""
        try:
            self.cleanup()
        except Exception as exc:
            logger.debug("Best-effort Docker sandbox cleanup failed on exit: %s", exc)
