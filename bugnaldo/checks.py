"""Run one explicitly selected check in two disposable project copies."""

from __future__ import annotations

import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_SETPRIV = "/usr/bin/setpriv"
_PATH = "/usr/local/bin:/usr/bin:/bin"
_WRITE_ACCESS = (
    "write-file,truncate,remove-dir,remove-file,make-dir,make-reg,make-sock,make-fifo,make-sym,refer"
)
_DEVICE_ACCESS = "make-char,make-block"
_OUTPUT_LIMIT = 64 * 1024
_TRACEBACK_LOCATION = re.compile(r'^[ \t]*File "([^"\r\n]+)", line ([1-9][0-9]{0,8})(?:,|$)', re.MULTILINE)

# Runs only after setpriv applies the restrictions. The descriptor closes on exec,
# so the caller can distinguish an exit from a setup error without parsing logs.
_EXEC = """\
import os
import sys

fd = int(sys.argv[1])
os.set_inheritable(fd, False)
os.write(fd, b"R")
try:
    os.execv(sys.argv[2], sys.argv[3:])
except (OSError, ValueError):
    os.write(fd, b"E")
    sys.exit(125)
"""


class _UnsupportedTreeEntry(Exception):
    pass


def _raise_copy_error(error: OSError) -> None:
    raise error


def _copy_project(source: Path, destination: Path) -> None:
    source_fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for directory, subdirs, names, dir_fd in os.fwalk(dir_fd=source_fd, onerror=_raise_copy_error):
            if directory == ".":
                if ".git" in subdirs:
                    subdirs.remove(".git")
                if ".git" in names:
                    names.remove(".git")
            current = destination / directory
            current.mkdir(exist_ok=True)
            for name in subdirs:
                info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                if not stat.S_ISDIR(info.st_mode):
                    raise _UnsupportedTreeEntry
            for name in names:
                info = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    raise _UnsupportedTreeEntry
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
                with os.fdopen(fd, "rb") as original:
                    info = os.fstat(original.fileno())
                    if not stat.S_ISREG(info.st_mode):
                        raise OSError("Source file changed during copy")
                    target = current / name
                    with target.open("xb") as copied:
                        shutil.copyfileobj(original, copied)
                    target.chmod(info.st_mode & 0o777)
    finally:
        os.close(source_fd)


def _locations(output: bytearray, work: Path, source: Path) -> list[dict]:
    locations = []
    seen = set()
    for match in _TRACEBACK_LOCATION.finditer(output.decode("utf-8", errors="replace")):
        raw_path, line_text = match.groups()
        if not raw_path.isprintable() or len(raw_path) > 1024:
            continue
        try:
            path = Path(os.path.abspath(work / raw_path))
            relative = path.relative_to(work)
            if relative.suffix != ".py" or ".git" in relative.parts:
                continue
            if path.resolve() != path or not path.is_file():
                continue
            original = source / relative
            if original.resolve() != original or not original.is_file():
                continue
        except (OSError, ValueError, RuntimeError):
            continue
        location = (relative.as_posix(), int(line_text))
        if location in seen:
            continue
        seen.add(location)
        locations.append({"path": location[0], "line": location[1]})
        if len(locations) == 20:
            break
    return locations


def _result(status: str, exit_code: int | None = None, *, reason: str | None = None) -> dict:
    result = {"status": status, "exit_code": exit_code, "locations": []}
    if reason is not None:
        result["reason"] = reason
    return result


def _read_available(descriptor: int, buffer: bytearray) -> bool:
    try:
        chunk = os.read(descriptor, 16 * 1024)
    except BlockingIOError:
        return True
    if not chunk:
        return False
    buffer.extend(chunk)
    if len(buffer) > _OUTPUT_LIMIT:
        del buffer[:-_OUTPUT_LIMIT]
    return True


def _collect(process: subprocess.Popen, timeout: int) -> tuple[bool, bytearray]:
    with process.stdout as stream, selectors.DefaultSelector() as selector:
        descriptor = stream.fileno()
        os.set_blocking(descriptor, False)
        selector.register(descriptor, selectors.EVENT_READ)
        output = bytearray()
        deadline = time.monotonic() + timeout
        while process.poll() is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True, output
            if selector.select(min(remaining, 0.05)) and not _read_available(descriptor, output):
                selector.unregister(descriptor)
        while selector.get_map() and selector.select(0):
            if not _read_available(descriptor, output) or time.monotonic() >= deadline:
                break
        return False, output


def _stop(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def _run_copy(source: Path, argv: list[str], timeout: int) -> dict:
    try:
        with tempfile.TemporaryDirectory(prefix="bugnaldo-check-", dir="/tmp") as directory:
            root = Path(directory)
            work, home, tmp = (root / name for name in ("work", "home", "tmp"))
            work.mkdir()
            home.mkdir()
            tmp.mkdir()
            source = Path(os.path.abspath(source))
            _copy_project(source, work)
            env = {
                "HOME": str(home),
                "TMPDIR": str(tmp),
                "PATH": _PATH,
                "LANG": "C.UTF-8",
                "LC_ALL": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            executable = argv[0] if "/" in argv[0] else shutil.which(argv[0], path=_PATH)
            if executable is None:
                return _result("error", reason="executable_unavailable")
            return _launch(root, work, source, argv, executable, env, timeout)
    except _UnsupportedTreeEntry:
        return _result("error", reason="unsupported_tree_entry")
    except OSError:
        return _result("error", reason="copy_unavailable")


def _launch(
    root: Path, work: Path, source: Path, argv: list[str], executable: str, env: dict, timeout: int
) -> dict:
    status_read, status_write = os.pipe()
    try:
        command = [
            _SETPRIV,
            "--no-new-privs",
            "--landlock-access",
            f"fs:{_WRITE_ACCESS},{_DEVICE_ACCESS}",
            "--landlock-rule",
            f"path-beneath:{_WRITE_ACCESS}:{root}",
            sys.executable,
            "-I",
            "-S",
            "-B",
            "-c",
            _EXEC,
            str(status_write),
            executable,
            *argv,
        ]
        try:
            process = subprocess.Popen(
                command,
                cwd=work,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                pass_fds=(status_write,),
            )
        except OSError:
            return _result("error", reason="write_protection_unavailable")
        finally:
            os.close(status_write)

        try:
            timed_out, output = _collect(process, timeout)
        finally:
            _stop(process)
        if timed_out:
            return _result("timeout")
        os.set_blocking(status_read, False)
        try:
            status = os.read(status_read, 2)
        except BlockingIOError:
            status = b""
        if not status:
            return _result("error", reason="write_protection_unavailable")
        if status == b"RE":
            return _result("error", reason="executable_unavailable")
        if _empty_suite(argv, output):
            return _result("error", process.returncode, reason="no_tests_detected")
        if process.returncode == 0:
            return _result("passed", 0)
        result = _result("failed", process.returncode)
        result["locations"] = _locations(output, work, source)
        return result
    finally:
        os.close(status_read)


def _empty_suite(argv: list[str], output: bytearray) -> bool:
    program = Path(argv[0]).name
    if program.startswith("python") and "-m" in argv[1:]:
        module_position = argv.index("-m", 1) + 1
        program = argv[module_position] if module_position < len(argv) else ""
    if program == "unittest":
        return re.search(rb"^Ran 0 tests in [^\r\n]+", output, re.MULTILINE) is not None
    if program in {"pytest", "py.test"}:
        return re.search(rb"^(?:=+ )?no tests ran in [^\r\n]+", output, re.MULTILINE) is not None
    return False


def run_once(tree: Path, argv: list[str], timeout: int) -> dict:
    """Run a literal argv in a disposable copy, with a time limit in seconds.

    Landlock restricts supported file and directory writes, and the child gets a
    fresh environment, HOME and TMPDIR. This is not read, network or process
    isolation. Raw output is never returned. Python file locations are hints.
    """
    if (
        not isinstance(argv, list)
        or not argv
        or any(not isinstance(argument, str) or "\0" in argument for argument in argv)
        or not argv[0]
        or type(timeout) is not int
        or timeout < 1
    ):
        return _result("error", reason="invalid_check")
    if sys.platform != "linux" or not os.access(_SETPRIV, os.X_OK):
        return _result("error", reason="write_protection_unavailable")
    return _run_copy(tree, argv, timeout)


def compare(base: Path, candidate: Path, argv: list[str], timeout: int) -> dict:
    """Compare independent executions under the same argv and per-run time limit."""
    before = run_once(base, argv, timeout)
    after = run_once(candidate, argv, timeout)
    classification = {
        ("passed", "passed"): "passed",
        ("failed", "passed"): "fixed",
        ("passed", "failed"): "regression",
    }.get((before["status"], after["status"]), "inconclusive")
    return {"base": before, "candidate": after, "classification": classification}
