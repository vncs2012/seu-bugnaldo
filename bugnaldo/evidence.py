"""Coleta limitada de evidências locais solicitadas."""

import argparse
import os
import selectors
import signal
import stat
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path

from .revision import validate_scope
from .workspace import SECRET

_MAX_FILES = 16
_FILE_SCAN = 128 * 1024
_FILE_LIMIT = 4 * 1024
_OUTPUT_LIMIT = 8 * 1024
_GIT_ENV = {
    "PATH": os.defpath,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "LC_ALL": "C",
}


def add_parser(actions, command):
    parser = command(actions, "evidence", "Reunir evidências do Git e dos arquivos solicitados")
    parser.add_argument("--compact", action="store_true", help="agrupar verificações sem saída no JSON")
    parser.add_argument("--file", action="append", default=[], help="arquivo relativo, repetível")
    parser.add_argument("--timeout", type=int, default=60, help="prazo do teste, em segundos")
    parser.add_argument(
        "test_command",
        nargs=argparse.REMAINDER,
        metavar="-- COMANDO [ARGUMENTOS]",
        help="executar somente o comando de teste informado após --",
    )


def _visible(text):
    return "".join(char if char.isprintable() or char in "\n\t" else "�" for char in text)


def _report(status, code=None, output="", *, truncated=False):
    return {"status": status, "exit_code": code, "output": output, "truncated": truncated}


def _capture(argv, repo, env, timeout, limit=_OUTPUT_LIMIT, *, stdin=subprocess.DEVNULL):
    with (
        subprocess.Popen(
            argv,
            cwd=repo,
            env=env,
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        ) as process,
        selectors.DefaultSelector() as selector,
    ):
        selector.register(process.stdout, selectors.EVENT_READ)
        deadline = time.monotonic() + timeout
        output = bytearray()
        truncated = False
        try:
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise subprocess.TimeoutExpired(argv, timeout)
                chunk = os.read(process.stdout.fileno(), 16384)
                if not chunk:
                    selector.unregister(process.stdout)
                    continue
                space = limit - len(output)
                output.extend(chunk[:space])
                truncated |= len(chunk) > space
            process.wait(timeout=max(0, deadline - time.monotonic()))
            return process.returncode, bytes(output), truncated
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def _execute(argv, repo, env, timeout, *, diff_check=False):
    try:
        code, raw, truncated = _capture(argv, repo, env, timeout)
    except subprocess.TimeoutExpired:
        return _report("timeout")
    except OSError:
        return _report("error")
    if truncated:
        # Não mostrar uma linha parcial que possa ter um marcador de credencial cortado.
        raw = raw[: raw.rfind(b"\n") + 1]
    output = raw.decode(errors="replace")
    if diff_check:
        output = "\n".join(line for line in output.splitlines() if not line.startswith("+"))
    if SECRET.search(output):
        output = "[saída omitida por conter possível credencial]"
    status = "passed" if code == 0 else "failed"
    if env is _GIT_ENV and (code < 0 or code >= 128):
        status = "error"
    return _report(status, code, _visible(output).rstrip(), truncated=truncated)


def _git_options(repo):
    git = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "color.ui=false"]
    code, raw, truncated = _capture(
        [
            *git,
            "config",
            "--includes",
            "--null",
            "--name-only",
            "--get-regexp",
            r"^filter\..*\.(clean|process|required)$",
        ],
        repo,
        _GIT_ENV,
        5,
    )
    if code not in (0, 1) or truncated:
        raise ValueError("Não foi possível conferir os filtros locais do Git.")
    roots = {key.rpartition(b".")[0].decode() for key in raw.split(b"\0") if key}
    for root in sorted(roots):
        git.extend(("-c", f"{root}.clean=", "-c", f"{root}.process=", "-c", f"{root}.required=false"))
    return git


def _read_file(repo, name):
    flags = os.O_RDONLY | os.O_NOFOLLOW
    with ExitStack() as stack:
        directory = os.open(repo, flags | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        *parents, basename = Path(name).parts
        for part in parents:
            directory = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)
        fd = os.open(basename, flags | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            meta = os.fstat(stream.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
                raise ValueError("A leitura aceita apenas arquivos regulares sem links.")
            raw = stream.read(_FILE_SCAN + 1)
            current = os.fstat(stream.fileno())
            if (current.st_size, current.st_mtime_ns, current.st_ctime_ns) != (
                meta.st_size,
                meta.st_mtime_ns,
                meta.st_ctime_ns,
            ):
                raise ValueError("O arquivo mudou durante a leitura.")
    if len(raw) > _FILE_SCAN:
        raise ValueError("Arquivo acima de 128 KiB.")
    content = raw.decode()
    if "\0" in content:
        raise ValueError("Arquivo binário.")
    if SECRET.search(content):
        raise ValueError("Arquivo com possível credencial.")
    return {
        "content": _visible(raw[:_FILE_LIMIT].decode(errors="ignore")),
        "truncated": len(raw) > _FILE_LIMIT,
    }


def _file(repo, name):
    try:
        validate_scope(repo, [name])
    except ValueError:
        return {"error": "Caminho sensível ou inválido, ou arquivo com link."}
    result = {"path": name}
    try:
        result.update(_read_file(repo, name))
    except (OSError, UnicodeError):
        result["error"] = "Não foi possível ler o arquivo regular em UTF-8."
    except ValueError as error:
        result["error"] = str(error)
    return result


def run(args):
    argv = args.test_command
    if argv and (argv[0] != "--" or len(argv) == 1 or not argv[1]):
        raise ValueError("Informe o comando de teste após --.")
    if not 1 <= args.timeout <= 300:
        raise ValueError("Use um prazo de 1 a 300 segundos.")
    if len(args.file) > _MAX_FILES:
        raise ValueError(f"Use até {_MAX_FILES} arquivos.")
    if os.name != "posix":
        raise ValueError("A coleta local requer um sistema POSIX.")
    repo = args.repo.expanduser().resolve(strict=True)
    if not repo.is_dir() or not (repo / ".git").exists() or (repo / ".git").is_symlink():
        raise ValueError("Informe a raiz de um checkout Git.")
    try:
        git = _git_options(repo)
    except subprocess.TimeoutExpired:
        raise ValueError("O Git excedeu o prazo ao verificar seus filtros.") from None
    diff = [*git, "diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all"]
    result = {
        "git_status": _execute([*git, "status", "--porcelain", "--ignore-submodules=all"], repo, _GIT_ENV, 5),
        "diff_check": {
            scope: _execute([*diff, *options, "--check", "--"], repo, _GIT_ENV, 5, diff_check=True)
            for scope, options in (("unstaged", []), ("staged", ["--cached"]))
        },
        "diff_stat": {
            scope: _execute([*diff, *options, "--stat", "--"], repo, _GIT_ENV, 5)
            for scope, options in (("unstaged", []), ("staged", ["--cached"]))
        },
        "files": [_file(repo, name) for name in dict.fromkeys(args.file)],
        "test": None,
    }
    if argv:
        env = {name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR", "LANG") if name in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result["test"] = _execute(argv[1:], repo, env, args.timeout)
    return result


def failed(data):
    checks = [data["git_status"], data["test"], *data["diff_check"].values(), *data["diff_stat"].values()]
    return any(r and r["status"] != "passed" for r in checks) or any("error" in r for r in data["files"])


def compact(data):
    result = {"failed": failed(data), "files": data["files"], "test": data["test"]}
    checks = {"status": data["git_status"]}
    for group in ("diff_check", "diff_stat"):
        for key, item in data[group].items():
            checks[f"{group}_{key}"] = item
    result["git"] = {
        key: item
        for key, item in checks.items()
        if item["output"] or item["status"] != "passed" or item["truncated"]
    }
    return result


def human(data):
    def show(label, report):
        print(f"{label} · {report['status']}")
        if report["output"]:
            print(report["output"])
        if report["truncated"]:
            print("Saída truncada.")

    show("Git status", data["git_status"])
    for key, label in (("diff_check", "Git diff --check"), ("diff_stat", "Git diff --stat")):
        for scope, suffix in (("unstaged", "árvore de trabalho"), ("staged", "índice")):
            show(f"{label} ({suffix})", data[key][scope])
    for report in data["files"]:
        print(report.get("path", "Arquivo solicitado"))
        print(report.get("error", report.get("content", "")))
        if report.get("truncated"):
            print("Conteúdo truncado.")
    if data["test"] is not None:
        show("Teste", data["test"])
