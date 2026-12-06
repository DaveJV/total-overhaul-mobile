"""Explicit-route ADB process runner.

Every invocation is bound to one selected device route.  There is no implicit
selection: the caller must supply either a ``transport_id`` (``adb -t``) or an
``adb_serial`` (``adb -s``), and ``ANDROID_SERIAL`` is removed from the child
environment so a stale shell variable can never retarget a command.

Command lines are measured against both process limits before execution:

* the Windows ``CreateProcess`` command-line limit (UTF-16 code units);
* the device shell budget (the whole ``adb shell`` script, UTF-8 bytes).

Output is captured under a hard byte cap.  A timeout or cancellation kills the
process tree rather than leaving an orphaned adb child.  This module only runs
the local adb client; it is the transport, not a permission to bypass Android
storage controls.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

HOST_ARGV_LIMIT = 30_000
DEVICE_SHELL_LIMIT = 4_096
DEFAULT_OUTPUT_LIMIT = 2 * 1024 * 1024
DEFAULT_TIMEOUT = 120.0
MIN_PLATFORM_TOOLS = (30, 0, 0)

_VERSION_PATTERN = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_PLATFORM_VERSION_PATTERN = re.compile(r"(?m)^Version\s+(\d+)\.(\d+)\.(\d+)")


class AdbError(RuntimeError):
    """An adb invocation failed or violated a transport limit."""


class ArgvTooLong(AdbError, ValueError):
    """A command would exceed the host command line or device shell budget."""


class AdbTimeout(AdbError):
    """A command exceeded its deadline."""


class AdbOutputTooLarge(AdbError):
    """A command produced more output than its bounded buffer allows."""


@dataclass(frozen=True)
class Completed:
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def text(self) -> str:
        return self.stdout.decode("utf-8", "replace")

    def error_text(self) -> str:
        return self.stderr.decode("utf-8", "replace").strip()


@dataclass(frozen=True)
class ArgvBudget:
    """Measured limits for one adb invocation."""

    host_chars: int = HOST_ARGV_LIMIT
    device_bytes: int = DEVICE_SHELL_LIMIT


def _utf16_units(value: str) -> int:
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def host_argv_length(argv: Sequence[str]) -> int:
    """Conservative Windows command-line length for ``argv``.

    Room is reserved for quoting and separators so the estimate can only
    overstate the real length.
    """
    return sum(_utf16_units(item) + 3 for item in argv) + 1


def device_shell_length(script: str) -> int:
    return len(script.encode("utf-8", "surrogatepass"))


def timeout_for(expected_bytes: int = 0, expected_files: int = 0) -> float:
    """A bounded deadline scaled by expected transfer or listing size."""
    scaled = 60.0 + expected_bytes / (2 * 1024 * 1024) + expected_files / 500.0
    return min(scaled, 1800.0)


def clean_environment(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return the parent environment without device-selection variables."""
    env = dict(os.environ)
    env.pop("ANDROID_SERIAL", None)
    env.pop("ADB_SERIAL", None)
    env.pop("ANDROID_DEVICE", None)
    if overrides:
        env.update(overrides)
        # Overrides may not reintroduce implicit selection.
        env.pop("ANDROID_SERIAL", None)
    return env


def _kill_tree(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if process.poll() is not None:
                return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            return
        except OSError:
            pass
    try:
        process.kill()
    except OSError:
        pass


class AdbRunner:
    """Run the adb client against one explicitly selected route.

    ``adb_command`` is a sequence of argv tokens so tests can point at a fake
    adb implemented in Python without relying on executable bit or ``.bat``
    handling.  Production passes ``("adb",)`` or an absolute adb path.
    """

    def __init__(
        self,
        adb_command: str | Sequence[str] = "adb",
        *,
        transport_id: str | None = None,
        adb_serial: str | None = None,
        budget: ArgvBudget | None = None,
        env: Mapping[str, str] | None = None,
        output_limit: int = DEFAULT_OUTPUT_LIMIT,
        popen: type[subprocess.Popen[bytes]] = subprocess.Popen,
    ) -> None:
        if isinstance(adb_command, str):
            self.adb_command: tuple[str, ...] = (adb_command,)
        else:
            self.adb_command = tuple(adb_command)
        if not self.adb_command or not all(self.adb_command):
            raise AdbError("an adb command is required")
        if transport_id and adb_serial:
            raise AdbError("a route is either a transport id or an adb serial")
        if transport_id is not None:
            if not transport_id.strip() or any(c.isspace() for c in transport_id):
                raise AdbError("transport id is not explicit")
            self.route_args: tuple[str, ...] = ("-t", transport_id)
            self.route_label = f"transport:{transport_id}"
        elif adb_serial is not None:
            serial = adb_serial.strip()
            if not serial or any(c.isspace() for c in serial):
                raise AdbError("adb serial is not explicit")
            self.route_args = ("-s", serial)
            self.route_label = f"serial:{serial}"
        else:
            # Unrouted runners are discovery-only.  Every device operation
            # requires a fresh explicit selection via rebind().
            self.route_args = ()
            self.route_label = "unrouted"
        self.budget = budget or ArgvBudget()
        self._env = dict(env) if env is not None else None
        self.output_limit = max(int(output_limit), 1024)
        self._popen = popen
        self.last_argv: tuple[str, ...] = ()

    # -- route ------------------------------------------------------------
    @property
    def route_argv(self) -> tuple[str, ...]:
        return self.adb_command + self.route_args

    def rebind(
        self, *, transport_id: str | None = None, adb_serial: str | None = None
    ) -> "AdbRunner":
        """Return a new runner for a fresh explicit selection (no auto-fallback)."""
        return AdbRunner(
            self.adb_command,
            transport_id=transport_id,
            adb_serial=adb_serial,
            budget=self.budget,
            env=self._env,
            output_limit=self.output_limit,
            popen=self._popen,
        )

    # -- limits -----------------------------------------------------------
    def check(self, args: Sequence[str]) -> None:
        argv = self.adb_command + self.route_args + tuple(args)
        if not self.route_args:
            allowed = {"devices", "version", "start-server", "kill-server", "connect"}
            if not args or args[0] not in allowed:
                raise AdbError(
                    "an explicit route is required; discover and select a device first"
                )
        host = host_argv_length(argv)
        if host > self.budget.host_chars:
            raise ArgvTooLong(
                f"adb command line is {host} UTF-16 units; "
                f"host limit is {self.budget.host_chars}"
            )
        if args and args[0] == "shell":
            if len(args) < 2:
                raise AdbError("adb shell requires a script argument")
            device = device_shell_length(str(args[1]))
            if device > self.budget.device_bytes:
                raise ArgvTooLong(
                    f"device shell script is {device} bytes; "
                    f"device limit is {self.budget.device_bytes}"
                )

    # -- execution --------------------------------------------------------
    def run(
        self,
        args: Sequence[str],
        *,
        stdin: bytes | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_output_bytes: int | None = None,
    ) -> Completed:
        args = tuple(str(item) for item in args)
        self.check(args)
        argv = self.adb_command + self.route_args + args
        self.last_argv = argv
        env = (
            clean_environment(self._env)
            if self._env is not None
            else clean_environment()
        )
        env.pop("ANDROID_SERIAL", None)
        limit = self.output_limit if max_output_bytes is None else int(max_output_bytes)
        popen_kwargs: dict[str, object] = {}
        if os.name == "nt":
            # A windowed executable must not flash a console for adb.  Keep the
            # process-group flag so a timeout can still kill the whole tree.
            popen_kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            )
        else:
            popen_kwargs["start_new_session"] = True
        try:
            process = self._popen(
                list(argv),
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                **popen_kwargs,
            )
        except OSError as exc:
            raise AdbError(f"cannot start adb: {exc}") from exc
        try:
            stdout, stderr = process.communicate(input=stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(process)
            try:
                process.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                pass
            raise AdbTimeout(f"adb command timed out after {timeout:.0f}s") from None
        except KeyboardInterrupt:
            _kill_tree(process)
            raise
        assert process.returncode is not None
        if len(stdout) > limit:
            raise AdbOutputTooLarge(
                f"adb produced {len(stdout)} bytes of stdout; limit is {limit}"
            )
        return Completed(process.returncode, stdout, stderr)

    def shell(
        self,
        script: str,
        *,
        stdin: bytes | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_output_bytes: int | None = None,
    ) -> Completed:
        return self.run(
            ["shell", script],
            stdin=stdin,
            timeout=timeout,
            max_output_bytes=max_output_bytes,
        )


@dataclass(frozen=True)
class AdbInfo:
    command: tuple[str, ...]
    path: str
    version: str
    version_output: str
    sha256: str | None

    def to_json(self) -> dict[str, object]:
        return {
            "command": list(self.command),
            "path": self.path,
            "version": self.version,
            "version_output": self.version_output,
            "sha256": self.sha256,
        }


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = _VERSION_PATTERN.search(text)
    if not match:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def parse_platform_tools_version(text: str) -> tuple[int, int, int] | None:
    match = _PLATFORM_VERSION_PATTERN.search(text)
    if match:
        return tuple(int(part) for part in match.groups())  # type: ignore[return-value]
    return parse_version(text)


def collect_adb_info(runner: AdbRunner) -> AdbInfo:
    """Record adb path, version and file hash for deploy logs.

    adb is deliberately not part of any build stage key; this is provenance.
    """
    completed = runner.run(["version"], timeout=30)
    if not completed.ok:
        raise AdbError(
            f"adb version failed: {completed.error_text() or completed.returncode}"
        )
    output = completed.text()
    version = parse_platform_tools_version(output)
    if version is None:
        raise AdbError(f"cannot parse adb version from {output.strip()!r}")
    executable = runner.adb_command[0]
    resolved = shutil.which(executable) or executable
    path = str(Path(resolved))
    digest: str | None = None
    candidate = Path(resolved)
    if candidate.is_file():
        sha = hashlib.sha256()
        with candidate.open("rb") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                sha.update(chunk)
        digest = sha.hexdigest()
    return AdbInfo(
        command=runner.adb_command,
        path=path,
        version=".".join(str(part) for part in version),
        version_output=output.strip(),
        sha256=digest,
    )


def require_minimum_version(info: AdbInfo, minimum: tuple[int, int, int] = MIN_PLATFORM_TOOLS) -> None:
    parsed = parse_version(info.version)
    if parsed is None or parsed < minimum:
        wanted = ".".join(str(part) for part in minimum)
        raise AdbError(
            f"adb {info.version} is older than the required platform-tools {wanted}"
        )


def quote_shell(*args: str) -> str:
    """POSIX-quote one device shell command."""
    return " ".join(shlex.quote(str(item)) for item in args)
