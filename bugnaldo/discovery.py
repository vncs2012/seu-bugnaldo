"""Inventário local e leitura seletiva de metadados públicos ao usuário."""

import json
import os
import re
import shutil
import sys
import tomllib
from collections import Counter
from pathlib import Path

from . import catalog
from .checks import _SETPRIV

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_@.-]{0,79}\Z")
_SECRET = re.compile(
    r"\b(?:sk[-_]|gh[pousr]_|github_pat_|xox[baprs]-|akia[A-Z0-9]{16})"
    r"|\b(?:bearer|authorization|password|senha|secret|segredo|credential|token|api[ _-]?key)\b"
    r"|[A-Za-z0-9_-]{25,}",
    re.IGNORECASE,
)
_IGNORED = {
    "__pycache__",
    "assets",
    "backup",
    "backups",
    "build",
    "dist",
    "examples",
    "fixtures",
    "node_modules",
    "target",
    "third_party",
    "vendor",
    "venv",
}
_DOC_DIRS = {"doc", "docs", "documentacao", "documentation"}
_DOC_SUFFIXES = {".md", ".rst", ".adoc"}
_MANIFESTS = {
    "Cargo.toml": "Rust",
    "Gemfile": "Ruby",
    "composer.json": "PHP",
    "go.mod": "Go",
    "package.json": "JavaScript",
    "pom.xml": "Java",
    "pyproject.toml": "Python",
    "requirements.txt": "Python",
    "setup.cfg": "Python",
    "setup.py": "Python",
    "tsconfig.json": "TypeScript",
}
_MAX_METADATA = 256 * 1024
_MAX_ITEMS = 150


def _packaged_skill_ready() -> bool:
    try:
        source = Path(__file__).resolve().with_name("skill")
        with catalog._directory(source) as source_fd:
            return all(catalog._read(source_fd, path, managed=False) for path in catalog._SKILL_FILES)
    except (OSError, RuntimeError, ValueError):
        return False


def _landlock_abi() -> int:
    """Consulta a versão da ABI sem criar ou aplicar um conjunto de regras."""
    try:
        # Nessas arquiteturas Linux, landlock_create_ruleset tem número 444.
        # O processo x32 usa uma numeração diferente.
        machine = os.uname().machine
        if machine not in {
            "aarch64",
            "i386",
            "i686",
            "ppc64",
            "ppc64le",
            "riscv64",
            "s390x",
            "x86_64",
        } or (machine == "x86_64" and sys.maxsize <= 2**31 - 1):
            return 0
        import ctypes

        syscall = ctypes.CDLL(None).syscall
        syscall.restype = ctypes.c_long
        return syscall(ctypes.c_long(444), ctypes.c_void_p(), ctypes.c_size_t(0), ctypes.c_uint(1))
    except (AttributeError, ImportError, OSError):
        return 0


def _combined_tests_issue() -> str | None:
    if sys.platform != "linux":
        return "Testes combinados exigem Linux."
    if not shutil.which(_SETPRIV):
        return "Testes combinados exigem /usr/bin/setpriv executável."
    if _landlock_abi() < 3:
        return "Não foi possível detectar Landlock ABI 3 ou superior para os testes combinados."
    return None


def doctor() -> dict:
    """Confere pré-requisitos locais sem iniciar ferramentas nem ler perfis."""
    tools = {
        name: shutil.which(name) is not None
        for name in ("codex", "git", "rg", "node", "npm", "uv", "gh", "glab", "docker", "playwright")
    }
    combined_issue = _combined_tests_issue()
    readiness = {
        "python": sys.version_info[:2] >= (3, 11),
        "skill": _packaged_skill_ready(),
        "git": tools["git"],
        "codex": tools["codex"],
        "combined_tests": combined_issue is None,
    }
    messages = {
        "python": "Bugnaldo exige Python 3.11 ou superior.",
        "skill": "Arquivos da skill pública ausentes, vazios ou ilegíveis no pacote.",
        "git": "Git ausente no PATH.",
        "codex": "Codex ausente no PATH.",
        "combined_tests": combined_issue,
    }
    return {
        "python": ".".join(str(part) for part in sys.version_info[:3]),
        "tools": tools,
        "readiness": readiness,
        "issues": [messages[name] for name, ready in readiness.items() if not ready],
    }


def _inside(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
        return resolved.is_relative_to(root) and resolved == path
    except (OSError, RuntimeError, ValueError):
        return False


def _file(path: Path, root: Path) -> bool:
    try:
        return _inside(path, root) and path.is_file() and path.stat().st_nlink == 1
    except OSError:
        return False


def _visible(name: str) -> bool:
    lowered = name.lower()
    return (
        lowered not in _IGNORED
        and not lowered.startswith((".", "backup-", "backup_"))
        and not lowered.endswith((".bak", "-backup", "_backup", "~"))
    )


def _children(directory: Path, root: Path) -> list[Path]:
    if not _inside(directory, root):
        return []
    try:
        return sorted(path for path in directory.iterdir() if _visible(path.name))
    except OSError:
        return []


def _table(data: object, key: str) -> dict:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def _data(path: Path, root: Path, warnings: set[str], label: str) -> dict:
    if not _file(path, root):
        return {}
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_METADATA + 1)
        if len(raw) > _MAX_METADATA:
            warnings.add(f"{label} excedeu o limite de leitura.")
            return {}
        parser = tomllib.loads if path.suffix == ".toml" else json.loads
        data = parser(raw.decode("utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError, RecursionError):
        pass
    warnings.add(f"Não foi possível ler um arquivo de {label}.")
    return {}


def _name(value: object) -> str | None:
    if isinstance(value, str) and re.fullmatch(
        r"bugnaldo-[a-f0-9]{12}-[a-z][a-z0-9_-]{0,31}(?:\.toml)?", value
    ):
        return value
    if isinstance(value, str) and _IDENTIFIER.fullmatch(value) and not _SECRET.search(value):
        return value
    return None


def _description(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    line = " ".join(value.split())
    if not line or _SECRET.search(line) or re.search(r"[/:\\=<>`@$]|[^\w\s.,;!?()&+-]", line):
        return None
    return line[:120].rstrip() + ("…" if len(line) > 120 else "")


def _origin(path: Path, root: Path) -> str | None:
    parts = path.relative_to(root).parts
    if any(not _name(part.removeprefix(".")) for part in parts):
        return None
    return path.relative_to(root).as_posix()


def _skill_header(path: Path, root: Path) -> dict:
    """Lê apenas os escalares simples do cabeçalho; ignora o corpo e YAML complexo."""
    if not _file(path, root):
        return {}
    fields = {}
    try:
        with path.open("rb") as stream:
            if stream.readline(1_025).strip() != b"---":
                return {}
            for _ in range(64):
                raw = stream.readline(1_025)
                if not raw or len(raw) > 1_024:
                    return {}
                line = raw.decode("utf-8").rstrip()
                if line == "---":
                    return fields
                key, _, value = line.partition(":")
                if key in {"name", "description"}:
                    value = value.strip()
                    if value and value[0] not in "|>{[&*!#":
                        fields[key] = value.strip("\"'")
    except (OSError, UnicodeError):
        pass
    return {}


def _status(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _resource(
    kind: str,
    name: str,
    source: str,
    provider: str,
    origin: str | None,
    *,
    enabled: bool | None = None,
    description: object = None,
) -> dict:
    return {
        "kind": kind,
        "name": name,
        "source": source,
        "provider": provider,
        "origin": origin,
        "description": _description(description),
        "found": True,
        "enabled": enabled,
        "available": None,
        "authorized": None,
        "verified": False,
    }


def _agent_resources(root: Path, config_dir: Path, source: str, config: dict, warnings: set[str]):
    profiles = {}
    for path in _children(config_dir / "agents", root):
        if path.suffix != ".toml":
            continue
        profile = _data(path, root, warnings, "perfil de agente")
        name = _name(profile.get("name"))
        if name:
            profiles[path.resolve()] = (
                name,
                path,
                profile.get("description"),
                _status(profile.get("enabled")),
            )

    for name, settings in _table(config, "agents").items():
        if not _name(name) or not isinstance(settings, dict):
            continue
        reference = settings.get("config_file")
        if isinstance(reference, str):
            path = config_dir / reference
            if path.suffix != ".toml" or not _file(path, root):
                continue
            profile = _data(path, root, warnings, "perfil de agente")
            if not profile:
                continue
            profiles[path.resolve()] = (
                name,
                path,
                settings.get("description", profile.get("description")),
                _status(settings.get("enabled", profile.get("enabled"))),
            )

    for name, path, description, enabled in profiles.values():
        yield _resource(
            "agent", name, source, "codex", _origin(path, root), description=description, enabled=enabled
        )


def _skill_status(path: Path, name: str, configs: tuple[dict, ...]) -> bool | None:
    enabled = None
    for config in configs:
        entries = _table(config, "skills").get("config")
        if not isinstance(entries, list):
            continue
        for item in entries:
            if not isinstance(item, dict):
                continue
            reference = item.get("path")
            by_path = isinstance(reference, str) and Path(reference).is_absolute()
            by_name = reference is None and item.get("name") == name
            if by_name or (by_path and "name" not in item and Path(reference) in (path, path.resolve())):
                enabled = _status(item.get("enabled"))
    return enabled


def _skill_resources(
    directory: Path,
    root: Path,
    source: str,
    configs: tuple[dict, ...],
    *,
    provider: str = "codex",
    plugin_enabled: bool | None = None,
    origin_root: Path | None = None,
):
    for folder in _children(directory, root):
        path = folder / "SKILL.md"
        header = _skill_header(path, root)
        name = _name(header.get("name"))
        if not name:
            continue
        enabled = _skill_status(path, name, configs)
        if provider != "codex" and plugin_enabled is not True and enabled is not False:
            enabled = plugin_enabled
        yield _resource(
            "skill",
            name,
            source,
            provider,
            _origin(path, origin_root or root),
            enabled=enabled,
            description=header.get("description"),
        )


def _mcp_resources(configs: tuple[tuple[dict, str, str], ...]):
    inherited = {}
    for config, source, origin in configs:
        for name, server in sorted(_table(config, "mcp_servers").items()):
            if _name(name) and isinstance(server, dict):
                default = True if server.get("command") or server.get("url") else None
                enabled = _status(server.get("enabled", inherited.get(name, default)))
                inherited[name] = enabled
                yield _resource("mcp", name, source, "codex", origin, enabled=enabled)


def _plugin_configs(configs: tuple[dict, ...]) -> dict:
    plugins = {}
    for config in configs:
        for key, plugin in _table(config, "plugins").items():
            if (key == "_default" or _name(key)) and isinstance(plugin, dict):
                current = plugins.setdefault(key, {})
                if "enabled" in plugin:
                    current["enabled"] = _status(plugin["enabled"])
                mcp_servers = current.setdefault("mcp_servers", {})
                for name, policy in _table(plugin, "mcp_servers").items():
                    if _name(name) and isinstance(policy, dict) and "enabled" in policy:
                        mcp_servers[name] = {"enabled": _status(policy["enabled"])}
    return plugins


def _plugin_packages(cache: Path, root: Path):
    """Busca apenas níveis conhecidos de cache, sem varrer a árvore de cada plugin."""
    for market in _children(cache, root):
        if not _name(market.name):
            continue
        for package in _children(market, root):
            if not _name(package.name):
                continue
            yield package, market.name
            for version in _children(package, root):
                if _name(version.name):
                    yield version, market.name


def _plugin_resources(
    package: Path,
    root: Path,
    market: str | None,
    configs: tuple[dict, ...],
    policies: dict,
    seen: set[str],
    warnings: set[str],
):
    for path in (package / "plugin.json", package / ".codex-plugin/plugin.json"):
        manifest = _data(path, root, warnings, "manifesto de plugin")
        if manifest:
            break
    name = _name(manifest.get("name"))
    if not name:
        return
    provider = f"{name}@{market}" if market else name
    seen.add(provider)
    policy = policies.get(provider, {})
    enabled = _status(policy.get("enabled", _table(policies, "_default").get("enabled")))
    yield _resource(
        "plugin",
        name,
        "plugin",
        provider,
        _origin(path, root),
        enabled=enabled,
        description=manifest.get("description"),
    )

    skill_path = manifest.get("skills", "./skills")
    if isinstance(skill_path, str) and skill_path.startswith("./"):
        resolved_skills = (
            (package / skill_path).resolve() if _inside(package / skill_path, package.resolve()) else None
        )
        if resolved_skills:
            yield from _skill_resources(
                resolved_skills,
                package.resolve(),
                "plugin",
                configs,
                provider=provider,
                plugin_enabled=enabled,
                origin_root=root,
            )

    default_mcp = "./mcp.json" if path.parent == package else "./.mcp.json"
    mcp_path = manifest.get("mcpServers", default_mcp)
    if not isinstance(mcp_path, str) or not mcp_path.startswith("./"):
        return
    path = package / mcp_path
    mcp_config = _data(path, package.resolve(), warnings, "configuração MCP de plugin")
    for server, settings in _table(mcp_config, "mcpServers").items():
        if _name(server) and isinstance(settings, dict):
            server_enabled = _status(_table(_table(policy, "mcp_servers"), server).get("enabled"))
            if enabled is False or server_enabled is False:
                server_enabled = False
            elif enabled is None:
                server_enabled = None
            yield _resource("mcp", server, "plugin", provider, _origin(path, root), enabled=server_enabled)


def _prioritize(resources: list[dict]) -> None:
    order = {source: index for index, source in enumerate(("project", "personal", "plugin", "system"))}
    resources.sort(key=lambda item: (order[item["source"]], item["kind"], item["name"]))
    seen = set()
    for item in resources:
        key = (item["kind"], item["name"])
        item["preferred"] = key not in seen
        seen.add(key)


def _local_configs(repo: Path, codex_home: Path, warnings: set[str]) -> tuple[dict, dict]:
    project_config = _data(repo / ".codex/config.toml", repo, warnings, "configuração Codex do projeto")
    user_config = _data(codex_home / "config.toml", codex_home, warnings, "configuração Codex pessoal")
    return user_config, project_config


def _local_agents(repo: Path, codex_home: Path, configs: tuple[dict, dict], warnings: set[str]) -> list[dict]:
    user_config, project_config = configs
    resources = list(_agent_resources(repo, repo / ".codex", "project", project_config, warnings))
    resources.extend(_agent_resources(codex_home, codex_home, "personal", user_config, warnings))
    return resources


def discover_agents(repo: Path, codex_home: Path) -> list[dict]:
    """Consulta apenas agentes do projeto e perfis pessoais."""
    repo, codex_home = repo.resolve(), codex_home.resolve()
    warnings: set[str] = set()
    resources = _local_agents(repo, codex_home, _local_configs(repo, codex_home, warnings), warnings)
    _prioritize(resources)
    return resources


def discover(repo: Path, codex_home: Path, *, kind=None, limit=_MAX_ITEMS, offset=0) -> dict:
    """Descobre definições locais sem consultar a sessão nem executar ferramentas."""
    repo, codex_home = repo.resolve(), codex_home.resolve()
    warnings: set[str] = set()
    user_config, project_config = _local_configs(repo, codex_home, warnings)
    configs = (user_config, project_config)
    resources = _local_agents(repo, codex_home, configs, warnings)
    for directory, root, source in (
        (repo / ".agents/skills", repo, "project"),
        (repo / ".codex/skills", repo, "project"),
        (codex_home / "skills", codex_home, "personal"),
        (codex_home / "skills/.system", codex_home, "system"),
    ):
        resources.extend(_skill_resources(directory, root, source, configs))
    home_skills = codex_home.parent / ".agents/skills"
    if _inside(home_skills, home_skills):
        resources.extend(_skill_resources(home_skills, home_skills, "personal", configs))

    resources.extend(
        _mcp_resources(
            (
                (user_config, "personal", "config.toml"),
                (project_config, "project", ".codex/config.toml"),
            )
        )
    )
    policies = _plugin_configs(configs)
    seen_plugins: set[str] = set()
    for package in _children(repo / ".codex/plugins", repo):
        resources.extend(_plugin_resources(package, repo, None, configs, policies, seen_plugins, warnings))
    for package, market in _plugin_packages(codex_home / "plugins/cache", codex_home):
        resources.extend(
            _plugin_resources(package, codex_home, market, configs, policies, seen_plugins, warnings)
        )
    for provider, policy in sorted(policies.items()):
        if provider != "_default" and provider not in seen_plugins:
            source = "project" if provider in _table(project_config, "plugins") else "personal"
            origin = ".codex/config.toml" if source == "project" else "config.toml"
            resources.append(
                _resource(
                    "plugin",
                    provider.split("@", 1)[0],
                    source,
                    provider,
                    origin,
                    enabled=_status(policy.get("enabled")),
                )
            )

    _prioritize(resources)
    if offset < 0 or not 1 <= limit <= _MAX_ITEMS:
        raise ValueError("Use --offset não negativo e --limit entre 1 e 150.")
    counts = dict(Counter(row["kind"] for row in resources))
    items = [r for r in resources if not kind or r["kind"] == kind]
    remaining = max(0, len(items) - offset - limit)
    return {
        "client": "codex",
        "resources": items[offset : offset + limit],
        "counts": counts,
        "omitted": remaining,
        "next_offset": offset + limit if remaining else None,
        "warnings": sorted(warnings),
    }


def _git_kind(root: Path) -> str | None:
    marker = root / ".git"
    if not _inside(marker, root):
        return None
    if marker.is_dir():
        return "repository"
    if not marker.is_file():
        return None
    try:
        with marker.open("rb") as stream:
            if stream.read(8) == b"gitdir: ":
                return "worktree"
    except OSError:
        pass
    return None


def _project_inventory(
    root: Path, warnings: set[str]
) -> tuple[list[Path], list[Path], list[Path], list[Path]]:
    manifests, docs, instructions, python_tests = [], [], [], []
    entries = 0

    def record_error(_error: OSError) -> None:
        warnings.add("Não foi possível listar parte do projeto.")

    for parent, directories, files in os.walk(root, onerror=record_error):
        directory = Path(parent)
        relative = directory.relative_to(root)
        directories[:] = (
            sorted(
                item
                for item in directories
                if _visible(item) and item not in _DOC_DIRS and not (directory / item).is_symlink()
            )
            if len(relative.parts) < 3
            else []
        )
        for doc_dir in sorted(_DOC_DIRS):
            for path in _children(directory / doc_dir, root):
                if path.suffix.lower() in _DOC_SUFFIXES and _file(path, root):
                    docs.append(path)
        for name in sorted(files):
            entries += 1
            if entries > 4_000:
                warnings.add("Inspeção limitada aos primeiros 4.000 arquivos dos três níveis de módulos.")
                return manifests, docs, instructions, python_tests
            path = directory / name
            if not _file(path, root):
                continue
            if name in _MANIFESTS or name in {"pytest.ini", "tox.ini"}:
                manifests.append(path)
            elif name in {"AGENTS.md", "AGENTS.override.md"}:
                instructions.append(path)
            elif _visible(name) and (path.suffix.lower() in _DOC_SUFFIXES or name.lower() == "readme"):
                docs.append(path)
            elif name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py")):
                python_tests.append(path)
    return manifests, docs, instructions, python_tests


def _module_metadata(
    directory: Path, root: Path, paths: list[Path], has_python_tests: bool, warnings: set[str]
) -> dict:
    stack = {_MANIFESTS[path.name] for path in paths if path.name in _MANIFESTS}
    tests = set()
    by_name = {path.name: path for path in paths}
    if "package.json" in by_name:
        package = _data(by_name["package.json"], root, warnings, "manifesto JavaScript")
        if isinstance(_table(package, "scripts").get("test"), str):
            tests.add("npm test")
        for field in ("dependencies", "devDependencies"):
            dependencies = _table(package, field)
            if "react" in dependencies:
                stack.add("React")
            if "typescript" in dependencies:
                stack.add("TypeScript")
    if "Python" in stack or has_python_tests:
        stack.add("Python")
        pyproject = _data(directory / "pyproject.toml", root, warnings, "manifesto Python")
        dependencies = _table(pyproject, "project").get("dependencies", [])
        if isinstance(dependencies, list):
            for dependency in dependencies:
                if not isinstance(dependency, str):
                    continue
                for prefix, framework in (("fastapi", "FastAPI"), ("django", "Django"), ("flask", "Flask")):
                    if re.match(rf"^{prefix}\b", dependency, re.IGNORECASE):
                        stack.add(framework)
        if "pytest.ini" in by_name or "pytest" in _table(pyproject, "tool"):
            tests.add("python -m pytest")
        elif has_python_tests:
            tests.add(
                "python -m unittest discover -s tests"
                if (directory / "tests").is_dir()
                else "python -m unittest discover"
            )
    for manifest, command in (
        ("go.mod", "go test ./..."),
        ("Cargo.toml", "cargo test"),
        ("pom.xml", "mvn test"),
    ):
        if manifest in by_name:
            tests.add(command)
    return {"path": directory.relative_to(root).as_posix(), "stack": sorted(stack), "tests": sorted(tests)}


def _listed_paths(paths: list[Path], root: Path, warnings: set[str]) -> list[str]:
    relative = sorted(
        {
            path.relative_to(root).as_posix()
            for path in paths
            if path.name.isprintable()
            and all(part.isprintable() and not _SECRET.search(part) for part in path.relative_to(root).parts)
        }
    )
    if len(relative) > _MAX_ITEMS:
        warnings.add(f"Uma lista de arquivos da inspeção foi limitada a {_MAX_ITEMS} itens.")
    return relative[:_MAX_ITEMS]


def inspect_project(repo: Path) -> dict:
    """Inspeciona a raiz fornecida e módulos próximos sem executar comandos."""
    root = repo.resolve()
    warnings: set[str] = set()
    manifests, docs, instructions, python_tests = _project_inventory(root, warnings)
    tests_by_module = set()
    paths_by_module: dict[Path, list[Path]] = {root: []}
    for path in manifests:
        paths_by_module.setdefault(path.parent, []).append(path)
    for path in python_tests:
        module = next(parent for parent in path.parents if parent in paths_by_module)
        tests_by_module.add(module)
    modules = [
        _module_metadata(directory, root, paths_by_module[directory], directory in tests_by_module, warnings)
        for directory in sorted(paths_by_module)
    ]
    ci = [
        path
        for path in _children(root / ".github/workflows", root)
        if path.suffix in {".yml", ".yaml"} and _file(path, root)
    ]
    ci.extend(
        path
        for name in (".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile", ".circleci/config.yml")
        if _file(path := root / name, root)
    )
    git_kind = _git_kind(root)
    if len(modules) > _MAX_ITEMS:
        warnings.add(f"Lista de módulos limitada a {_MAX_ITEMS} itens.")
    return {
        "name": root.name
        if root.name and root.name.isprintable() and not _SECRET.search(root.name)
        else "projeto",
        "git": {"present": git_kind is not None, "kind": git_kind},
        "modules": modules[:_MAX_ITEMS],
        "stack": sorted({item for module in modules for item in module["stack"]}),
        "tests": sorted({item for module in modules for item in module["tests"]}),
        "manifests": _listed_paths(manifests, root, warnings),
        "docs": _listed_paths(docs, root, warnings),
        "instructions": _listed_paths(instructions, root, warnings),
        "ci": _listed_paths(ci, root, warnings),
        "warnings": sorted(warnings),
    }
