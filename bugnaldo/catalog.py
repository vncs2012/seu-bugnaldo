"""Catálogo local de perfis e skill para uma equipe Codex."""

import errno
import fcntl
import hashlib
import json
import os
import pwd
import re
import secrets
import stat
import tomllib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

_MANIFEST = ".seu-bugnaldo-publico.json"
_SKILL_DIRECTORY = "skills/seu-bugnaldo-publico"
_BASE_SKILL_FILES = ("SKILL.md", "references/interview.md")
_SKILL_FILES = (
    *_BASE_SKILL_FILES,
    "references/run.md",
    "references/batch.md",
    "references/integration.md",
    "references/delivery.md",
    "references/models.md",
    "references/queue.md",
)
_MANAGED_DIRECTORIES = ("agents", "skills", _SKILL_DIRECTORY, f"{_SKILL_DIRECTORY}/references")
_PROJECT_ID = re.compile(r"[0-9a-f]{12}")
_ROLE_ID_PATTERN = r"[a-z][a-z0-9_-]{0,31}"
_ROLE_ID = re.compile(_ROLE_ID_PATTERN)
_HASH = re.compile(r"[0-9a-f]{64}")
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_MAX_FILE_BYTES = 1024 * 1024
_SENSITIVE = re.compile(
    r"(?i)(?:"
    r"\b(?:https?|ssh|ftp|file)://|"
    r"(?:^|[\s`'\"(=])(?:~[/\\]|\.{1,2}[/\\]|[/\\]|[a-z]:[/\\])|"
    r"[\w.-]+[/\\][\w.-]+|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"\b(?:bearer\s+[\w.+/=-]{8,}|(?:sk-|ghp_|glpat-|github_pat_|xox[baprs]-|AKIA)[\w-]{8,})|"
    r"\b(?:[\w-]*(?:token|secret|password|senha|api[_ -]?key)|"
    r"chave[_ -]?(?:api|secreta))\b[\"']?\s*[:=]\s*\S"
    r")"
)


@dataclass(frozen=True)
class _Change:
    path: str
    before: bytes | None
    after: bytes | None

    def describe(self) -> dict:
        if self.before == self.after:
            action = "unchanged"
        elif self.before is None:
            action = "create"
        elif self.after is None:
            action = "remove"
        else:
            action = "update"
        return {"path": self.path, "action": action}


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _public_text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f"Texto inválido em {field}.")
    if _SENSITIVE.search(value) or any(
        (ord(char) < 32 and char not in "\n\t") or 0xD800 <= ord(char) <= 0xDFFF for char in value
    ):
        raise ValueError(f"Remova caminhos, endereços ou segredos de {field}.")
    return value.strip()


def _public_list(value: object, field: str, limit: int) -> list[str]:
    if not isinstance(value, list) or len(value) > 32:
        raise ValueError(f"Lista inválida em {field}.")
    return [_public_text(item, field, limit) for item in value]


def _profile(name: str, role: dict) -> bytes:
    mission = _public_text(role.get("mission"), "mission", 500)
    capabilities = _public_list(role.get("capabilities"), "capabilities", 100)
    instructions = _public_list(role.get("instructions"), "instructions", 1000)
    body = [
        f"Missão: {mission}",
        (
            "Edite somente o código no escopo de uma implementação autorizada. Em análise, trabalhe em leitura."
            if role.get("code_access") == "scoped-edit"
            else "Mantenha o código do projeto em modo de leitura."
        ),
        "Respeite o escopo da tarefa e as autorizações aplicadas pelo cliente.",
        "Use somente as fontes e ferramentas autorizadas para a tarefa.",
        "Entregue um resumo do resultado, das evidências e das pendências.",
    ]
    if capabilities:
        body.append("Capacidades:\n" + "\n".join(f"- {item}" for item in capabilities))
    if instructions:
        body.append("Orientações do papel:\n" + "\n".join(f"- {item}" for item in instructions))
    fields = {
        "name": name,
        "description": " ".join(mission.split()),
        "developer_instructions": "\n\n".join(body),
    }
    document = "".join(
        f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in fields.items()
    ).replace("\x7f", r"\u007f")
    tomllib.loads(document)
    return document.encode()


def _agent_path(project: str, role_id: str) -> str:
    return f"agents/bugnaldo-{project}-{role_id}.toml"


def _ownership(project: str, path: str) -> bytes:
    marker = f"seu-bugnaldo-publico gerenciado por {project} em {path}"
    if path.startswith("agents/"):
        return f"# {marker}\n".encode()
    return f"<!-- {marker} -->\n".encode()


def _desired(team: dict) -> tuple[str, dict[str, bytes]]:
    if not isinstance(team, dict):
        raise ValueError("Equipe inválida para o catálogo.")
    project = team.get("project")
    roles = team.get("roles")
    if not isinstance(project, str) or not _PROJECT_ID.fullmatch(project):
        raise ValueError("Identificador de projeto inválido para o catálogo.")
    if not isinstance(roles, list) or len(roles) > 128:
        raise ValueError("Lista de papéis inválida para o catálogo.")
    files = {}
    for role in roles:
        if not isinstance(role, dict) or role.get("origin") not in ("generated", "existing", "missing"):
            raise ValueError("Origem de papel inválida para o catálogo.")
        if role["origin"] != "generated":
            continue
        role_id = role.get("id")
        if not isinstance(role_id, str) or not _ROLE_ID.fullmatch(role_id):
            raise ValueError("Identificador de papel inválido para o catálogo.")
        path = _agent_path(project, role_id)
        if path in files:
            raise ValueError("Dois papéis geram o mesmo arquivo de agente.")
        name = PurePosixPath(path).stem
        if role.get("agent") != name:
            raise ValueError("Nome de agente incompatível com o projeto e o papel.")
        files[path] = _profile(name, role) + _ownership(project, path)

    files.update(_skill_files(project))
    return project, files


def _skill_files(project: str) -> dict[str, bytes]:
    files = {}
    source = Path(__file__).resolve().parent / "skill"
    with _directory(source) as source_fd:
        for relative in _SKILL_FILES:
            content = _read(source_fd, relative, managed=False)
            if content is None:
                raise ValueError("O pacote está incompleto. Falta um arquivo da skill pública.")
            path = f"{_SKILL_DIRECTORY}/{relative}"
            files[path] = content + b"\n\n" + _ownership(project, path)
    return files


def _isolated(destination: Path) -> tuple[Path, bool]:
    if not destination.is_absolute() or ".." in destination.parts or len(destination.parts) < 2:
        raise ValueError("Informe um destino absoluto e isolado para o catálogo.")
    destination = Path("/", *destination.parts[1:])
    if ".agents" in destination.parts or ".git" in destination.parts:
        raise ValueError("O destino não pode estar em uma área de agentes ou metadados Git.")
    homes = {Path.home(), Path(pwd.getpwuid(os.getuid()).pw_dir)}
    protected = {home / dirname for home in homes for dirname in (".codex", ".agents")}
    if codex_home := os.environ.get("CODEX_HOME"):
        protected.add(Path(codex_home).expanduser().absolute())
    protected |= {path.resolve() for path in protected}
    for path in protected:
        if destination.is_relative_to(path) or path.is_relative_to(destination):
            raise ValueError("O destino se sobrepõe ao catálogo ativo ou à área pessoal de agentes.")
    laboratory_roots = {Path("/tmp"), Path("/var/tmp")}
    if destination in laboratory_roots:
        raise ValueError("Escolha um subdiretório de laboratório para o catálogo.")
    is_temporary = any(destination.is_relative_to(path) for path in laboratory_roots)
    return destination, is_temporary


@contextmanager
def _walk_directories(fd: int, parts: tuple[str, ...], *, create: bool, managed: bool):
    try:
        for part in parts:
            try:
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    yield None
                    return
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
            if managed:
                _check_directory(fd)
        yield fd
    finally:
        os.close(fd)


def _check_directory(fd: int) -> None:
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or info.st_mode & 0o022:
        raise ValueError("O catálogo exige diretórios próprios e sem gravação por terceiros.")


def _directory(path: Path, *, create: bool = False):
    return _walk_directories(os.open("/", _DIRECTORY_FLAGS), path.parts[1:], create=create, managed=False)


def _parent(root: int, path: str, *, create: bool = False, managed: bool = True):
    return _walk_directories(os.dup(root), PurePosixPath(path).parts[:-1], create=create, managed=managed)


def _read(root: int | None, path: str, *, managed: bool = True) -> bytes | None:
    if root is None:
        return None
    with _parent(root, path, managed=managed) as parent:
        if parent is None:
            return None
        name = PurePosixPath(path).name
        try:
            fd = os.open(name, _FILE_FLAGS, dir_fd=parent)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as file:
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError(f"Arquivo não regular ou com links adicionais: {path}")
            if managed and (info.st_uid != os.geteuid() or info.st_mode & 0o022):
                raise ValueError(f"Arquivo sem propriedade ou permissões adequadas: {path}")
            content = file.read(_MAX_FILE_BYTES + 1)
            if len(content) > _MAX_FILE_BYTES:
                raise ValueError(f"Arquivo excede o tamanho permitido: {path}")
            return content


def _exists(root: int | None, path: str) -> bool:
    if root is None:
        return False
    with _parent(root, path) as parent:
        if parent is None:
            return False
        try:
            os.stat(PurePosixPath(path).name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            return False
        return True


def _manifest(raw: bytes | None) -> tuple[str | None, dict[str, str], list[str]]:
    if raw is None:
        return None, {}, []
    try:
        data = json.loads(raw)
        project = data["project"]
        files = data["files"]
        directories = data["directories"]
        valid = (
            data["schema_version"] == 1
            and isinstance(project, str)
            and _PROJECT_ID.fullmatch(project)
            and isinstance(files, dict)
            and len(files) <= 130
            and isinstance(directories, list)
            and len(directories) <= len(_MANAGED_DIRECTORIES)
            and all(
                path in _MANAGED_DIRECTORIES and any(name.startswith(f"{path}/") for name in files)
                for path in directories
            )
        )
    except (ValueError, TypeError, KeyError, RecursionError):
        valid = False
    if not valid:
        raise ValueError("O manifesto existente não pertence a um catálogo compatível.")
    agent = re.compile(rf"agents/bugnaldo-{project}-{_ROLE_ID_PATTERN}\.toml")
    skills = {f"{_SKILL_DIRECTORY}/{path}" for path in _SKILL_FILES}
    # O catálogo 0.1 ainda não tinha o guia de execução.
    required = {f"{_SKILL_DIRECTORY}/{path}" for path in _BASE_SKILL_FILES}
    if not required.issubset(files) or any(
        (path not in skills and not agent.fullmatch(path))
        or not isinstance(digest, str)
        or not _HASH.fullmatch(digest)
        for path, digest in files.items()
    ):
        raise ValueError("O manifesto contém arquivos inválidos para este catálogo.")
    return project, files, directories


def _plan(root: int | None, project: str | None, desired: dict[str, bytes], *, manifest=_MANIFEST):
    old_manifest = _read(root, manifest)
    old_project, tracked, tracked_directories = _manifest(old_manifest)
    if old_project and project and old_project != project:
        raise ValueError("Este catálogo já pertence a outro projeto.")

    changes = []
    for path in sorted(tracked.keys() | desired.keys()):
        before = None
        if path in tracked:
            before = _read(root, path)
            if before is not None and (
                _digest(before) != tracked[path] or not before.endswith(_ownership(old_project, path))
            ):
                raise ValueError(f"Arquivo gerenciado alterado fora do catálogo: {path}")
        elif _exists(root, path):
            raise ValueError(f"Colisão com arquivo não gerenciado: {path}")
        changes.append(_Change(path, before, desired.get(path)))

    new_manifest = None
    new_directories = []
    retired_directories = tracked_directories
    if project is not None:
        active_directories = [
            path for path in _MANAGED_DIRECTORIES if any(name.startswith(f"{path}/") for name in desired)
        ]
        new_directories = [path for path in active_directories if not _exists(root, path)]
        retained_directories = set(tracked_directories).intersection(active_directories)
        retired_directories = [path for path in tracked_directories if path not in retained_directories]
        data = {
            "schema_version": 1,
            "project": project,
            "files": {name: _digest(content) for name, content in desired.items()},
            "directories": sorted(retained_directories | set(new_directories)),
        }
        new_manifest = (json.dumps(data, sort_keys=True, indent=2) + "\n").encode()
    if old_manifest != new_manifest:
        changes.append(_Change(manifest, old_manifest, new_manifest))
    result = {"project": project or old_project, "files": [item.describe() for item in changes]}
    return changes, result, retired_directories, new_directories


def _publish(root: int, path: str, before: bytes | None, after: bytes | None) -> None:
    changed = _exists(root, path) if before is None else _read(root, path) != before
    if changed:
        raise ValueError(f"O arquivo foi alterado durante a operação: {path}")
    with _parent(root, path, create=after is not None) as parent:
        name = PurePosixPath(path).name
        if after is None:
            os.unlink(name, dir_fd=parent)
            return
        temporary = f".bugnaldo-{secrets.token_hex(12)}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(temporary, flags, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "wb") as file:
                file.write(after)
            if before is None:
                os.link(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
            else:
                if _read(root, path) != before:
                    raise ValueError(f"O arquivo foi alterado durante a operação: {path}")
                os.replace(temporary, name, src_dir_fd=parent, dst_dir_fd=parent)
                temporary = None
        finally:
            if temporary is not None:
                os.unlink(temporary, dir_fd=parent)


def _apply_changes(root: int, changes: list[_Change]) -> None:
    applied = []
    try:
        for item in changes:
            if item.before != item.after:
                _publish(root, item.path, item.before, item.after)
                applied.append(item)
    except (OSError, ValueError, KeyboardInterrupt):
        failed = []
        for item in reversed(applied):
            try:
                _publish(root, item.path, item.after, item.before)
            except (OSError, ValueError):
                failed.append(item.path)
        if failed:
            raise ValueError("Falha ao restaurar os arquivos: " + ", ".join(failed)) from None
        raise


def _prune(root: int, directories: list[str]) -> None:
    for path in sorted(set(directories), key=lambda path: path.count("/"), reverse=True):
        with _parent(root, path) as parent:
            if parent is None:
                continue
            try:
                os.rmdir(PurePosixPath(path).name, dir_fd=parent)
            except OSError as error:
                if error.errno not in (errno.ENOENT, errno.ENOTEMPTY, errno.ENOTDIR, errno.EEXIST):
                    raise


def _run(destination: Path, team: dict | None, *, write: bool, owner: str | None = None) -> dict:
    destination, is_temporary = _isolated(destination)
    project, desired = (None, {}) if team is None else _desired(team)
    with _directory(destination, create=write and team is not None) as root:
        if root is not None:
            _check_directory(root)
            fcntl.flock(root, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
            if team is not None and not is_temporary and not _exists(root, _MANIFEST) and os.listdir(root):
                raise ValueError("Fora da área temporária, escolha um catálogo vazio ou já gerenciado.")
        changes, result, retired_dirs, new_dirs = _plan(root, project, desired)
        if team is None and result["project"] not in (None, owner):
            raise ValueError("Este catálogo pertence a outro projeto. Use o checkout de origem.")
        if write and root is not None:
            try:
                _apply_changes(root, changes)
            except (OSError, ValueError, KeyboardInterrupt):
                _prune(root, new_dirs)
                raise
            _prune(root, retired_dirs)
        return result


def preview(destination: Path, team: dict) -> dict:
    """Verifica alterações propostas sem escrever no destino."""
    return _run(destination, team, write=False)


def apply(destination: Path, team: dict) -> dict:
    """Instala ou atualiza os arquivos gerenciados da equipe."""
    return _run(destination, team, write=True)


def revert(destination: Path, project: str) -> dict:
    """Remove os arquivos gerenciados que não sofreram alterações externas."""
    return _run(destination, None, write=True, owner=project)


# O catálogo de equipe continua isolado. A instalação ativa só gerencia esta skill.
_SKILL_MANIFEST = f"{_SKILL_DIRECTORY}/.bugnaldo.json"
_SKILL_OWNER = _digest(b"seu-bugnaldo-publico/skill/v1")[:12]


def manage_skill(action: str, base: Path, *, personal: bool = False, dry_run: bool = False) -> dict:
    """Instala apenas os arquivos da skill, sem ler nem alterar perfis do Codex."""
    if action not in ("install", "update", "uninstall", "doctor"):
        raise ValueError("Operação de instalação inválida.")
    base = base.expanduser().absolute()
    if not base.is_dir() or ".." in base.parts or base == Path("/"):
        raise ValueError("Informe o diretório existente do projeto ou do usuário.")
    if not personal and base == Path.home():
        raise ValueError("Para instalar na pasta pessoal, use --global.")
    dest = base / ".agents"
    remove = action == "uninstall"
    write = not dry_run and action != "doctor"
    desired = {} if remove else _skill_files(_SKILL_OWNER)
    result = {
        "scope": "global" if personal else "project",
        "destination": str(dest / _SKILL_DIRECTORY),
        "dry_run": not write,
    }
    with _directory(dest, create=write and action == "install") as root:
        if root is not None:
            _check_directory(root)
            fcntl.flock(root, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        owner, files, _ = _manifest(_read(root, _SKILL_MANIFEST))
        if owner is None:
            if _exists(root, _SKILL_DIRECTORY):
                raise ValueError("A pasta da skill já existe e não é gerenciada pelo instalador.")
            if action == "update":
                raise ValueError("Skill ausente. Use bugnaldo install.")
            if remove or action == "doctor":
                return {**result, "status": "absent", "files": []}
        elif owner != _SKILL_OWNER or any(not path.startswith(_SKILL_DIRECTORY + "/") for path in files):
            raise ValueError("Manifesto incompatível com a skill pública.")
        changes, plan, retired, created = _plan(
            root, None if remove else _SKILL_OWNER, desired, manifest=_SKILL_MANIFEST
        )
        changed = any(item.before != item.after for item in changes)
        status = "current"
        if changed:
            if remove:
                status = "removed" if write else "remove"
            elif owner:
                status = "updated" if write else "update"
            else:
                status = "installed" if write else "install"
        if write:
            try:
                _apply_changes(root, changes)
            except (OSError, ValueError, KeyboardInterrupt):
                _prune(root, created)
                raise
            _prune(root, retired)
        return {**result, "status": status, "files": plan["files"]}


def current_skill_paths(repo: Path) -> set[bytes]:
    """Reconheça apenas a instalação local integral e idêntica ao pacote em execução."""
    try:
        with _directory(repo.resolve(strict=True) / ".agents") as root:
            if root is None:
                return set()
            _check_directory(root)
            owner, files, _ = _manifest(_read(root, _SKILL_MANIFEST))
            if owner != _SKILL_OWNER:
                return set()
            desired = _skill_files(_SKILL_OWNER)
            if files.keys() != desired.keys():
                return set()
            changes, *_ = _plan(root, owner, desired, manifest=_SKILL_MANIFEST)
            if any(item.before != item.after for item in changes):
                return set()
            return {f".agents/{name}".encode() for name in (*desired, _SKILL_MANIFEST)}
    except (ValueError, OSError):
        # Falta de prova mantém todos os arquivos no plano de revisão.
        return set()
