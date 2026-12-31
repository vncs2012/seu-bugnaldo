"""Compare test commands on HEAD and on the tracked working tree."""

from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import unicodedata
from contextlib import ExitStack
from pathlib import Path, PurePosixPath

from . import evidence
from .workspace import SECRET

_MAX_COMMANDS = 32
_MAX_ARGUMENTS = 128
_MAX_ARGUMENT_LENGTH = 4096
_MAX_PATHS = 4096
_MAX_FILE_SIZE = 4 * 1024 * 1024
_MAX_TREE_SIZE = 32 * 1024 * 1024
_GIT_OUTPUT_LIMIT = 8 * 1024 * 1024
_TEST_OUTPUT_LIMIT = 128 * 1024
_PATH = "/usr/local/bin:/usr/bin:/bin"
_SENSITIVE_PATH = re.compile(
    r"(?i)(?:^|/)(?:\.env(?:\.[^/]*)?|\.netrc|\.npmrc|\.pypirc|"
    r"[^/]*(?:^|[._-])(?:passwords?|credentials?|secrets?|tokens?|id_rsa|id_ed25519|private[._-]?key)"
    r"(?:$|[._-])[^/]*)$"
)
_COMMIT = re.compile(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})\n?")


def _error(reason: str) -> dict:
    side = {"status": "error", "reason": reason, "commands": [], "counts": _empty_counts()}
    return {
        "status": "error",
        "base": dict(side),
        "candidate": dict(side),
        "differences": {"status": "inconclusive", "commands": [], "counts": _empty_counts()},
    }


def _empty_counts() -> dict:
    return {"total": None, "passed": None, "failed": None, "skipped": None}


def _git(repo: Path, argv: list[str], *, limit: int = _GIT_OUTPUT_LIMIT, ids: bytes = b"") -> bytes:
    command = [
        "git",
        "--no-pager",
        "--no-optional-locks",
        "--no-replace-objects",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "color.ui=false",
        "-C",
        os.fspath(repo),
        *argv,
    ]
    env = dict(evidence._GIT_ENV)
    env.update(
        {
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_ATTR_NOSYSTEM": "1",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_ALLOW_PROTOCOL": "",
        }
    )
    try:
        if ids:
            # A entrada em arquivo impede bloqueio entre os pipes de entrada e saída.
            with tempfile.TemporaryFile() as source:
                source.write(ids)
                source.seek(0)
                code, output, truncated = evidence._capture(command, repo, env, 15, limit=limit, stdin=source)
        else:
            code, output, truncated = evidence._capture(command, repo, env, 5, limit=limit)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("git_failed") from None
    if code != 0 or truncated:
        raise ValueError("git_failed")
    return output


def _path(raw: bytes) -> str:
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("unsafe_path") from None
    parts = name.split("/")
    if (
        not name
        or PurePosixPath(name).is_absolute()
        or any(part in ("", ".", "..") or part.casefold() == ".git" for part in parts)
        or len(name) > 1024
        or any(unicodedata.category(char) in ("Cc", "Cf") for char in name)
        or any(_SENSITIVE_PATH.fullmatch(part) for part in parts)
    ):
        raise ValueError("unsafe_path")
    return name


def _head_entries(repo: Path, commit: str) -> dict[str, tuple[str, str]]:
    raw = _git(repo, ["ls-tree", "-r", "-z", "--full-tree", commit])
    entries: dict[str, tuple[str, str]] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        header, separator, path = record.partition(b"\t")
        if not separator:
            raise ValueError("invalid_tree")
        fields = header.split(b" ")
        if len(fields) != 3 or fields[1] != b"blob" or fields[0] not in (b"100644", b"100755"):
            raise ValueError("unsupported_tree_entry")
        name = _path(path)
        if name in entries:
            raise ValueError("duplicate_path")
        entries[name] = (fields[0].decode("ascii"), fields[2].decode("ascii"))
        if len(entries) > _MAX_PATHS:
            raise ValueError("tree_too_large")
    return entries


def _index_entries(repo: Path) -> dict[str, str]:
    raw = _git(repo, ["ls-files", "--stage", "-z"])
    entries: dict[str, str] = {}
    for record in raw.split(b"\0"):
        if not record:
            continue
        header, separator, path = record.partition(b"\t")
        fields = header.split(b" ")
        if not separator or len(fields) != 3 or fields[2] != b"0":
            raise ValueError("invalid_index")
        if fields[0] not in (b"100644", b"100755"):
            raise ValueError("unsupported_tree_entry")
        name = _path(path)
        if name in entries:
            raise ValueError("duplicate_path")
        entries[name] = fields[0].decode("ascii")
        if len(entries) > _MAX_PATHS:
            raise ValueError("tree_too_large")
    return entries


def _read_worktree(repo: Path, name: str) -> bytes | None:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as stack:
            directory = os.open(repo, flags)
            stack.callback(os.close, directory)
            parts = PurePosixPath(name).parts
            for part in parts[:-1]:
                directory = os.open(part, flags, dir_fd=directory)
                stack.callback(os.close, directory)
            try:
                fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            except FileNotFoundError:
                return None
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError("unsafe_file")
                if info.st_size > _MAX_FILE_SIZE:
                    raise ValueError("file_too_large")
                data = stream.read(_MAX_FILE_SIZE + 1)
                current = os.fstat(stream.fileno())
                if len(data) > _MAX_FILE_SIZE:
                    raise ValueError("file_too_large")
                if (
                    current.st_dev,
                    current.st_ino,
                    current.st_size,
                    current.st_mtime_ns,
                    current.st_ctime_ns,
                ) != (
                    info.st_dev,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                ):
                    raise ValueError("file_changed")
                return data
    except OSError as exc:
        if exc.errno == 2:
            return None
        raise ValueError("unsafe_file") from None


def _base_blobs(repo: Path, entries: dict[str, tuple[str, str]]):
    """Duas consultas locais por árvore. Valide os limites antes de solicitar o conteúdo."""
    if not entries:
        return
    objects = [oid.encode("ascii") for _, oid in entries.values()]
    if any(not re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", oid) for oid in objects):
        raise ValueError("invalid_tree")
    ids = b"".join(oid + b"\n" for oid in objects)
    headers = _git(repo, ["cat-file", "--batch-check"], ids=ids).splitlines(keepends=True)
    if len(headers) != len(objects):
        raise ValueError("invalid_tree")
    sizes = []
    total = 0
    for oid, header in zip(objects, headers, strict=True):
        prefix = oid + b" blob "
        if not header.startswith(prefix) or not re.fullmatch(rb"[0-9]{1,20}\n", header[len(prefix):]):
            raise ValueError("invalid_tree")
        size = int(header[len(prefix):])
        if size > _MAX_FILE_SIZE:
            raise ValueError("file_too_large")
        total += size
        if total > _MAX_TREE_SIZE:
            raise ValueError("tree_too_large")
        sizes.append(size)
    expected = total + sum(map(len, headers)) + len(headers)
    raw = _git(repo, ["cat-file", "--batch"], limit=expected, ids=ids)
    if len(raw) != expected:
        raise ValueError("invalid_tree")
    pos = 0
    for header, size in zip(headers, sizes, strict=True):
        if not raw.startswith(header, pos):
            raise ValueError("invalid_tree")
        pos += len(header)
        if raw[pos + size] != 10:
            raise ValueError("invalid_tree")
        yield raw[pos:pos + size]
        pos += size + 1


def _safe_content(name: str, data: bytes) -> None:
    if SECRET.search(data.decode("utf-8", errors="ignore")):
        raise ValueError("possible_secret")


def _put(root: Path, name: str, data: bytes, mode: str) -> None:
    target = root.joinpath(*PurePosixPath(name).parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with target.open("xb") as stream:
            stream.write(data)
        target.chmod(0o755 if mode == "100755" else 0o644)
    except OSError:
        raise ValueError("copy_failed") from None


def _copy_base(repo: Path, root: Path, entries: dict[str, tuple[str, str]]) -> None:
    for (name, (mode, _)), data in zip(entries.items(), _base_blobs(repo, entries), strict=True):
        _safe_content(name, data)
        _put(root, name, data, mode)


def _copy_candidate(repo: Path, root: Path, entries: dict[str, str]) -> None:
    total = 0
    for name, mode in entries.items():
        data = _read_worktree(repo, name)
        if data is None:
            continue
        total += len(data)
        if total > _MAX_TREE_SIZE:
            raise ValueError("tree_too_large")
        _safe_content(name, data)
        _put(root, name, data, mode)


def _unittest_counts(text: str) -> dict | None:
    match = re.search(r"^Ran ([0-9]+) tests? in [^\r\n]*$", text, re.MULTILINE)
    if match is None:
        return None
    total = int(match.group(1))
    summary = re.search(r"^(?:OK|FAILED)(?: \(([^\r\n]*)\))?$", text, re.MULTILINE)
    details = summary.group(1) if summary and summary.group(1) else ""

    def number(label: str) -> int:
        found = re.search(rf"(?:^|, )\s*{re.escape(label)}=([0-9]+)", details)
        return int(found.group(1)) if found else 0

    skipped = number("skipped") + number("expected failures")
    failed = number("failures") + number("errors") + number("unexpected successes")
    return {"total": total, "passed": max(0, total - failed - skipped), "failed": failed, "skipped": skipped}


def _node_counts(text: str) -> dict | None:
    values: dict[str, int] = {}
    for match in re.finditer(
        r"^(?:#|ℹ)\s*(tests|pass|fail|cancelled|skipped|todo)\s+([0-9]+)\s*$", text, re.MULTILINE
    ):
        values[match.group(1)] = int(match.group(2))
    if "tests" in values:
        total = values["tests"]
        failed = values.get("fail", 0)
        skipped = values.get("skipped", 0) + values.get("cancelled", 0) + values.get("todo", 0)
        passed = values.get("pass", max(0, total - failed - skipped))
        return {"total": total, "passed": passed, "failed": failed, "skipped": skipped}

    plan = re.search(r"^1\.\.([0-9]+)\s*$", text, re.MULTILINE)
    if plan is None:
        return None
    total = int(plan.group(1))
    failed = skipped = todo = 0
    for line in text.splitlines():
        match = re.match(r"^(not )?ok\s+[0-9]+\b.*?(?:#\s*(SKIP|TODO)\b)?", line, re.IGNORECASE)
        if match is None:
            continue
        directive = (match.group(2) or "").upper()
        if directive == "SKIP":
            skipped += 1
        elif directive == "TODO":
            todo += 1
        elif match.group(1):
            failed += 1
    skipped += todo
    return {"total": total, "passed": max(0, total - failed - skipped), "failed": failed, "skipped": skipped}


def _counts(raw: bytes) -> dict:
    text = raw.decode("utf-8", errors="replace")
    return _unittest_counts(text) or _node_counts(text) or _empty_counts()


def _command(argv: list[str], root: Path, timeout: int) -> dict:
    env = {
        "HOME": os.fspath(root / "home"),
        "TMPDIR": os.fspath(root / "tmp"),
        "PATH": _PATH,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "NODE_DISABLE_COLORS": "1",
        "NO_COLOR": "1",
    }
    try:
        code, output, truncated = evidence._capture(
            argv, root / "work", env, timeout, limit=_TEST_OUTPUT_LIMIT
        )
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "exit_code": None, "counts": _empty_counts()}
    except OSError:
        return {"status": "error", "exit_code": None, "counts": _empty_counts()}
    if truncated:
        return {"status": "error", "reason": "output_limit", "exit_code": code, "counts": _empty_counts()}
    counts = _counts(output)
    if counts["total"] is None:
        return {"status": "error", "reason": "counts_unavailable", "exit_code": code, "counts": counts}
    if counts["total"] == 0:
        return {"status": "error", "reason": "no_tests_detected", "exit_code": code, "counts": counts}
    if code == 0 and (counts["failed"] or counts["passed"] == 0):
        return {"status": "error", "reason": "inconsistent_result", "exit_code": code, "counts": counts}
    if code < 0:
        status = "error"
    else:
        status = "passed" if code == 0 else "failed"
    return {"status": status, "exit_code": code, "counts": counts}


def _aggregate(commands: list[dict]) -> dict:
    fields = ("total", "passed", "failed", "skipped")
    if not commands or any(any(item["counts"][key] is None for key in fields) for item in commands):
        return _empty_counts()
    return {key: sum(item["counts"][key] for item in commands) for key in fields}


def _side(commands: list[list[str]], root: Path, timeout: int) -> dict:
    (root / "home").mkdir()
    (root / "tmp").mkdir()
    results = []
    for argv in commands:
        results.append(_command(argv, root, timeout))
    statuses = [item["status"] for item in results]
    status = (
        "error"
        if "error" in statuses
        else "timeout"
        if "timeout" in statuses
        else "failed"
        if "failed" in statuses
        else "passed"
    )
    side = {"status": status, "commands": results, "counts": _aggregate(results)}
    if reason := next((item.get("reason") for item in results if item.get("reason")), None):
        side["reason"] = reason
    return side


def _difference(base: dict, candidate: dict) -> dict:
    left = base["commands"]
    right = candidate["commands"]
    results = []
    for before, after in zip(left, right, strict=True):
        before_status, after_status = before["status"], after["status"]
        if before_status not in ("passed", "failed") or after_status not in ("passed", "failed"):
            state = "inconclusive"
        elif before_status == "failed" and after_status == "passed":
            state = "fixed"
        elif before_status == "passed" and after_status == "failed":
            state = "regression"
        elif before_status == after_status and before["counts"] == after["counts"]:
            state = "unchanged"
        else:
            state = "changed"
        deltas = {}
        for key in ("total", "passed", "failed", "skipped"):
            before_count, after_count = before["counts"][key], after["counts"][key]
            deltas[key] = None if before_count is None or after_count is None else after_count - before_count
        results.append({"status": state, "counts": deltas})
    if base["status"] not in ("passed", "failed") or candidate["status"] not in ("passed", "failed"):
        status = "inconclusive"
    elif base["status"] == "failed" and candidate["status"] == "passed":
        status = "fixed"
    elif base["status"] == "passed" and candidate["status"] == "failed":
        status = "regression"
    elif all(item["status"] == "unchanged" for item in results):
        status = "unchanged"
    else:
        status = "changed"
    aggregate = {}
    for key in ("total", "passed", "failed", "skipped"):
        before_count, after_count = base["counts"][key], candidate["counts"][key]
        aggregate[key] = None if before_count is None or after_count is None else after_count - before_count
    return {"status": status, "commands": results, "counts": aggregate}


def probe(repo: Path, commands: list[list[str]], *, timeout: int = 60) -> dict:
    """Run literal commands in copies of HEAD and of tracked working files.

    Test output is parsed only for test counts and is never returned. Untracked
    files and Git metadata are omitted from both disposable trees.
    """
    if (
        not isinstance(repo, (str, os.PathLike))
        or not isinstance(commands, list)
        or not commands
        or len(commands) > _MAX_COMMANDS
        or type(timeout) is not int
        or not 1 <= timeout <= 300
    ):
        return _error("invalid_arguments")
    for argv in commands:
        if (
            not isinstance(argv, list)
            or not argv
            or len(argv) > _MAX_ARGUMENTS
            or not isinstance(argv[0], str)
            or not argv[0]
            or any(not isinstance(arg, str) or "\0" in arg or len(arg) > _MAX_ARGUMENT_LENGTH for arg in argv)
        ):
            return _error("invalid_arguments")
    try:
        source = Path(repo).expanduser().resolve(strict=True)
        if not source.is_dir() or not (source / ".git").exists() or (source / ".git").is_symlink():
            raise ValueError("invalid_repo")
        top = _git(source, ["rev-parse", "--show-toplevel"]).removesuffix(b"\n")
        if os.fsdecode(top) != os.fspath(source):
            raise ValueError("invalid_repo")
        commit_raw = _git(source, ["rev-parse", "--verify", "HEAD^{commit}"])
        if not _COMMIT.fullmatch(commit_raw):
            raise ValueError("invalid_head")
        commit = commit_raw.decode("ascii").strip()
        head_entries = _head_entries(source, commit)
        index_entries = _index_entries(source)
        with tempfile.TemporaryDirectory(prefix="bugnaldo-probe-", dir="/tmp") as directory:
            temporary = Path(directory)
            base_root, candidate_root = temporary / "base", temporary / "candidate"
            base_root.mkdir(mode=0o700)
            candidate_root.mkdir(mode=0o700)
            (base_root / "work").mkdir(mode=0o700)
            (candidate_root / "work").mkdir(mode=0o700)
            _copy_base(source, base_root / "work", head_entries)
            _copy_candidate(source, candidate_root / "work", index_entries)
            base = _side(commands, base_root, timeout)
            candidate = _side(commands, candidate_root, timeout)
            differences = _difference(base, candidate)
    except (OSError, RuntimeError, UnicodeError, ValueError) as exc:
        reason = (
            str(exc)
            if isinstance(exc, ValueError)
            and str(exc)
            in {
                "invalid_repo",
                "invalid_head",
                "unsafe_path",
                "invalid_tree",
                "unsupported_tree_entry",
                "duplicate_path",
                "tree_too_large",
                "file_too_large",
                "possible_secret",
                "invalid_index",
                "unsafe_file",
                "file_changed",
                "copy_failed",
                "git_failed",
            }
            else "comparison_unavailable"
        )
        return _error(reason)
    status = candidate["status"]
    if status == "passed" and base["status"] not in ("passed", "failed"):
        status = "error"
    return {"status": status, "base": base, "candidate": candidate, "differences": differences}
