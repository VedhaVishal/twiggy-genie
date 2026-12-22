"""Run `claude -p` and stream its stdout lines to async code. Owner: genie (D41).

Why threads: the app forces the Selector event loop on Windows (psycopg needs it), and
`asyncio.create_subprocess_exec` doesn't work on that loop on Windows. So the process is a
plain `subprocess.Popen`, read by a thread, which hands lines to the loop through a queue.
"""

import asyncio
import contextlib
import os
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field

_DONE = object()


class CliUnavailable(Exception):
    """`claude` isn't installed or can't be started."""


class CliTimeout(Exception):
    """No output for the idle limit (D37): the process was killed."""


@dataclass
class CliProc:
    """Handle to a running process: lets the caller kill it and read its stderr afterwards."""

    popen: subprocess.Popen
    stderr: list[str] = field(default_factory=list)

    def kill(self) -> None:
        with contextlib.suppress(Exception):
            self.popen.kill()

    @property
    def returncode(self) -> int | None:
        return self.popen.poll()


def _feed_stdin(p: subprocess.Popen, text: str) -> None:
    try:
        p.stdin.write(text)
    except OSError:  # the process exited before reading its prompt
        pass
    finally:
        with contextlib.suppress(OSError):
            p.stdin.close()


def start(
    argv: list[str], cwd: str, env: dict[str, str] | None = None, stdin_text: str = ""
) -> CliProc:
    """Start the process. The prompt goes in through stdin, not argv: no command-line length
    limit, and the user's words don't show up in the process list."""
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        p = subprocess.Popen(
            argv,
            cwd=cwd,
            env=env if env is not None else os.environ.copy(),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
    except (FileNotFoundError, PermissionError, OSError) as exc:
        raise CliUnavailable(str(exc)) from exc
    threading.Thread(target=_feed_stdin, args=(p, stdin_text), daemon=True).start()
    return CliProc(p)


async def stream_lines(
    proc: CliProc,
    idle_timeout_s: float,
    should_stop: Callable[[], bool] = lambda: False,
) -> AsyncIterator[str]:
    """Yield stdout lines as they arrive. Raises CliTimeout after `idle_timeout_s` of silence
    (and kills the process). Stops early, killing the process, once `should_stop()` is true."""
    loop = asyncio.get_running_loop()
    lines: asyncio.Queue = asyncio.Queue()

    def pump_stdout() -> None:
        try:
            for line in proc.popen.stdout:
                loop.call_soon_threadsafe(lines.put_nowait, line)
        finally:
            loop.call_soon_threadsafe(lines.put_nowait, _DONE)

    def pump_stderr() -> None:  # drained so a full pipe can't stall the process
        for line in proc.popen.stderr:
            proc.stderr.append(line)

    threading.Thread(target=pump_stdout, daemon=True).start()
    threading.Thread(target=pump_stderr, daemon=True).start()
    try:
        while True:
            try:
                item = await asyncio.wait_for(lines.get(), timeout=idle_timeout_s)
            except TimeoutError:
                proc.kill()
                raise CliTimeout(f"no output for {idle_timeout_s:.0f}s") from None
            if item is _DONE:
                return
            yield item
            if should_stop():
                proc.kill()
                return
    finally:
        proc.kill()  # a no-op if it already exited; stops it if the consumer went away
        with contextlib.suppress(Exception):
            await asyncio.to_thread(proc.popen.wait, 5)
