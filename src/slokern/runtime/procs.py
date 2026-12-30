"""
Purpose: Process-group lifecycle supervision so Ctrl+C stops all child processes cleanly.
Owner: Rajdeep
"""

from __future__ import annotations

import os
import signal
import subprocess
import time
from typing import Mapping, Sequence


def _is_zombie(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as fh:
            data = fh.read()
        end = data.rfind(")")
        if end != -1 and end + 2 < len(data):
            return data[end + 2] == "Z"
    except OSError:
        return False
    return False


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _is_zombie(pid)


def _pgid_alive(pgid: int) -> bool:
    if pgid <= 0:
        return False
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # On Linux, os.killpg(pgid, 0) also matches zombie grandchildren waiting for PID 1 reap.
    if os.path.isdir("/proc"):
        found_live = False
        try:
            for entry in os.listdir("/proc"):
                if not entry.isdigit():
                    continue
                pid = int(entry)
                try:
                    if os.getpgid(pid) == pgid and not _is_zombie(pid):
                        found_live = True
                        break
                except OSError:
                    continue
        except OSError:
            return True
        return found_live
    return True


class ManagedProcessGroup:
    """Launch a subprocess in its own POSIX session and tear down the entire group on exit."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | None = None,
        stdout=None,
        stderr=None,
    ) -> None:
        self.command = list(command)
        self.env = dict(env) if env is not None else None
        self.cwd = cwd
        self.stdout = stdout
        self.stderr = stderr
        self.process: subprocess.Popen[bytes] | None = None
        self.pgid: int | None = None

    def start(self) -> subprocess.Popen[bytes]:
        if self.process is not None:
            raise RuntimeError("Process group already started")
        kwargs: dict = {
            "env": self.env,
            "cwd": self.cwd,
            "stdout": self.stdout,
            "stderr": self.stderr,
        }
        if os.name == "posix":
            kwargs["start_new_session"] = True
        self.process = subprocess.Popen(self.command, **kwargs)
        if os.name == "posix":
            self.pgid = self.process.pid
        return self.process

    def poll(self) -> int | None:
        return None if self.process is None else self.process.poll()

    def terminate(self, *, grace_seconds: float = 10.0) -> dict[str, object]:
        """Send SIGTERM to the full process group, escalating to SIGKILL if anything survives."""
        if self.process is None:
            return {"started": False, "signal": None, "escalated": False, "alive": False, "returncode": None}

        escalated = False
        sent_signal: str | None = None
        proc = self.process
        pgid = self.pgid

        def group_active() -> bool:
            if proc.poll() is None:
                return True
            if os.name == "posix" and pgid is not None:
                return _pgid_alive(pgid)
            return False

        if group_active():
            sent_signal = "SIGTERM"
            try:
                if os.name == "posix" and pgid is not None:
                    os.killpg(pgid, signal.SIGTERM)
                else:
                    proc.terminate()
            except ProcessLookupError:
                pass

            deadline = time.monotonic() + max(0.2, grace_seconds)
            while time.monotonic() < deadline:
                if not group_active():
                    break
                time.sleep(0.1)

        if group_active():
            escalated = True
            sent_signal = "SIGKILL"
            try:
                if os.name == "posix" and pgid is not None:
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            kill_deadline = time.monotonic() + 5.0
            while time.monotonic() < kill_deadline:
                if not group_active():
                    break
                time.sleep(0.05)

        try:
            rc = proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            rc = proc.poll()

        alive_after = group_active() or (_pid_alive(proc.pid) and proc.poll() is None)
        return {
            "started": True,
            "pid": proc.pid,
            "pgid": pgid,
            "signal": sent_signal,
            "escalated": escalated,
            "alive": alive_after,
            "returncode": rc,
        }

    def __enter__(self) -> "ManagedProcessGroup":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.terminate()
