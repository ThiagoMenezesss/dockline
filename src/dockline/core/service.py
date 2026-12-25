from __future__ import annotations

import json
import shlex
import shutil
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from docker.errors import DockerException, NotFound

from dockline.config.schema import DocklineConfig, load_config
from dockline.core.state import (
    AppState,
    DeploymentRecord,
    load_state,
    now_iso,
    save_state,
)
from dockline.observability.alerts import send_alert
from dockline.proxy.caddy import render_caddyfile, write_caddyfile
from dockline.runtime.docker import (
    container_is_running,
    get_client,
    prepare_image,
    run_slot,
    stop_container,
    wait_for_healthcheck,
)
from dockline.runtime.ssh import SSHTarget, build_remote_deploy_command, run_remote
from dockline.secrets.vault import delete_secret, load_secrets, set_secret

CANDIDATE_PORT_OFFSET = 10000
DEFAULT_AGENT_METRICS_URL = "http://127.0.0.1:9100/metrics"

ProgressCallback = Callable[[str], None]


class DeployError(RuntimeError):
    """Erro de negócio durante deploy ou rollback."""


@dataclass(slots=True)
class AppStatus:
    config: DocklineConfig
    state: AppState
    running: bool | None = None
    docker_error: str | None = None


@dataclass(slots=True)
class AgentMetrics:
    online: bool
    hostname: str = ""
    num_cpu: int = 0
    load_1m: float = 0.0
    load_5m: float = 0.0
    load_15m: float = 0.0
    mem_total_mb: int = 0
    mem_used_mb: int = 0
    uptime_seconds: float = 0.0
    collected_at: str = ""
    error: str | None = None


@dataclass(slots=True)
class ContainerLogs:
    lines: list[str] = field(default_factory=list)
    container_name: str | None = None
    error: str | None = None


@dataclass(slots=True)
class ContainerStats:
    available: bool
    container_name: str | None = None
    cpu_percent: float = 0.0
    mem_used_mb: float = 0.0
    mem_limit_mb: float = 0.0
    mem_percent: float = 0.0
    error: str | None = None


@dataclass(slots=True)
class PruneResult:
    removed: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class CaddyReloadResult:
    ok: bool
    available: bool
    message: str


@dataclass(slots=True)
class RemoteDeployResult:
    target: str
    image_tag: str
    container_name: str
    port: int
    output: str = ""


def _emit(on_progress: ProgressCallback | None, message: str) -> None:
    if on_progress is not None:
        on_progress(message)


def load_app_config(path: Path) -> DocklineConfig:
    return load_config(path)


def get_status(path: Path, check_docker: bool = True) -> AppStatus:
    config = load_config(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)

    if state.active is None or not check_docker:
        return AppStatus(config=config, state=state, running=None)

    try:
        running = container_is_running(get_client(), state.active.container_name)
    except DockerException as exc:
        # Interfaces visuais continuam exibindo o estado local mesmo sem Docker
        return AppStatus(
            config=config, state=state, running=None, docker_error=str(exc)
        )

    return AppStatus(config=config, state=state, running=running)


def _deploy_and_switch(
    config: DocklineConfig,
    base_dir: Path,
    image_tag: str,
    on_progress: ProgressCallback | None = None,
) -> DeploymentRecord:
    client = get_client()
    state = load_state(base_dir, config.app.name)
    secrets = load_secrets(base_dir)
    # Injeta segredos apenas em memória durante o deploy; não grava no app.yaml
    runtime_config = config.model_copy(update={"env": {**config.env, **secrets}})

    next_slot = state.next_slot()
    container_name = f"{config.app.name}-{next_slot}"
    candidate_name = f"{container_name}-check"
    candidate_port = config.app.port + CANDIDATE_PORT_OFFSET

    # Valida a versão nova em porta temporária sem derrubar o container ativo
    _emit(
        on_progress,
        f"Testando {image_tag} em http://127.0.0.1:{candidate_port}"
        f"{config.deploy.healthcheck.path}...",
    )
    run_slot(client, runtime_config, image_tag, candidate_name, candidate_port)
    healthy = wait_for_healthcheck(runtime_config, host_port=candidate_port)
    stop_container(client, candidate_name)

    if not healthy:
        send_alert(
            config.alerts.webhook_url,
            f"[dockline] Falha no healthcheck de {config.app.name} ({image_tag}).",
        )
        msg = "Healthcheck falhou."
        if state.active is not None:
            msg += f" Versão ativa ({state.active.container_name}) mantida no ar."
        raise DeployError(msg)

    if state.active is not None:
        stop_container(client, state.active.container_name)
    # Limpa container antigo sem sufixo de slot (legado da v0.2)
    stop_container(client, config.app.name)

    _emit(on_progress, f"Promovendo slot {next_slot} ({container_name})...")
    run_slot(client, runtime_config, image_tag, container_name, config.app.port)
    if not wait_for_healthcheck(runtime_config):
        stop_container(client, container_name)
        send_alert(
            config.alerts.webhook_url,
            f"[dockline] Falha ao promover {container_name} ({image_tag}).",
        )
        raise DeployError("Falha ao promover o novo container.")

    record = DeploymentRecord(
        slot=next_slot,
        container_name=container_name,
        image_tag=image_tag,
        port=config.app.port,
        deployed_at=now_iso(),
    )
    state.record_deploy(record)
    save_state(base_dir, state)
    return record


def deploy_app(
    path: Path,
    on_progress: ProgressCallback | None = None,
) -> DeploymentRecord:
    config = load_config(path)
    base_dir = path.resolve().parent

    try:
        client = get_client()
        _emit(on_progress, f"Preparando imagem ({config.app.image})...")
        image_tag = prepare_image(client, config, base_dir)
        record = _deploy_and_switch(
            config, base_dir, image_tag, on_progress=on_progress
        )
    except DockerException as exc:
        send_alert(
            config.alerts.webhook_url,
            f"[dockline] Erro no Docker em {config.app.name}: {exc}",
        )
        raise

    send_alert(
        config.alerts.webhook_url,
        f"[dockline] Deploy concluído: {record.container_name} ({record.image_tag}).",
    )
    return record


def rollback_app(
    path: Path,
    on_progress: ProgressCallback | None = None,
) -> DeploymentRecord:
    config = load_config(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)
    previous = state.previous_deploy()

    if previous is None:
        raise DeployError("Nenhuma versão anterior no histórico.")

    try:
        _emit(on_progress, f"Voltando para {previous.image_tag}...")
        record = _deploy_and_switch(
            config, base_dir, previous.image_tag, on_progress=on_progress
        )
    except DockerException as exc:
        send_alert(
            config.alerts.webhook_url,
            f"[dockline] Erro no rollback de {config.app.name}: {exc}",
        )
        raise

    send_alert(
        config.alerts.webhook_url,
        f"[dockline] Rollback concluído: {record.container_name} ({record.image_tag}).",
    )
    return record


def down_app(path: Path) -> tuple[str, bool]:
    config = load_config(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)

    client = get_client()
    removed = False
    if state.active is not None:
        removed = stop_container(client, state.active.container_name)
    removed = stop_container(client, config.app.name) or removed
    return config.app.name, removed


def list_secret_names(path: Path) -> list[str]:
    secrets = load_secrets(path.resolve().parent)
    return sorted(secrets.keys())


def add_secret(path: Path, name: str, value: str) -> None:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("O nome do segredo não pode ser vazio.")
    set_secret(path.resolve().parent, clean_name, value)


def remove_secret(path: Path, name: str) -> bool:
    return delete_secret(path.resolve().parent, name)


def preview_caddyfile(path: Path) -> str:
    config = load_config(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)
    upstream_port = state.active.port if state.active is not None else config.app.port
    return render_caddyfile(config, upstream_port=upstream_port)


def write_app_caddyfile(
    path: Path,
    output_path: Path | None = None,
    upstream_port: int | None = None,
) -> Path:
    config = load_config(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)
    port = (
        upstream_port
        if upstream_port is not None
        else (state.active.port if state.active is not None else config.app.port)
    )
    target_path = (
        output_path if output_path is not None else base_dir / ".dockline" / "Caddyfile"
    )
    return write_caddyfile(config, target_path, upstream_port=port)


def reload_caddy(caddyfile_path: Path, timeout: float = 15.0) -> CaddyReloadResult:
    caddy_bin = shutil.which("caddy")
    if caddy_bin is None:
        return CaddyReloadResult(
            ok=False,
            available=False,
            message="Binário 'caddy' não encontrado no PATH; reload ignorado.",
        )

    try:
        proc = subprocess.run(
            [caddy_bin, "reload", "--config", str(caddyfile_path)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CaddyReloadResult(
            ok=False,
            available=True,
            message=f"Timeout ao recarregar Caddy ({timeout:.0f}s).",
        )
    except OSError as exc:
        return CaddyReloadResult(
            ok=False,
            available=True,
            message=f"Falha ao executar Caddy: {exc}",
        )

    if proc.returncode == 0:
        return CaddyReloadResult(
            ok=True,
            available=True,
            message=f"Caddy recarregado com {caddyfile_path}.",
        )

    detail = (proc.stderr or proc.stdout).strip() or f"código de saída {proc.returncode}"
    return CaddyReloadResult(
        ok=False,
        available=True,
        message=f"Falha ao recarregar Caddy: {detail}",
    )


def _parse_ssh_target(target_spec: str, ssh_port: int = 22) -> SSHTarget:
    if not 1 <= ssh_port <= 65535:
        raise DeployError(f"Porta SSH inválida: {ssh_port} (use 1-65535).")

    spec = target_spec.strip()
    if not spec or any(ch.isspace() for ch in spec):
        raise DeployError("Destino SSH inválido. Use usuario@host ou host.")

    if "@" in spec:
        parts = spec.split("@")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            raise DeployError("Destino SSH inválido. Use usuario@host ou host.")
        user, host = parts
    else:
        user, host = "root", spec

    return SSHTarget(host=host, user=user, port=ssh_port)


def deploy_remote(
    path: Path,
    target_spec: str,
    ssh_port: int = 22,
    remote_dir: str | None = None,
    on_progress: ProgressCallback | None = None,
) -> RemoteDeployResult:
    target = _parse_ssh_target(target_spec, ssh_port=ssh_port)
    config = load_config(path)

    remote_cmd = build_remote_deploy_command(
        image_tag=config.app.image,
        container_name=config.app.name,
        host_port=config.app.port,
        app_port=config.app.port,
    )
    if remote_dir is not None and remote_dir.strip():
        remote_cmd = f"cd {shlex.quote(remote_dir.strip())} && {remote_cmd}"

    destination = target.destination()
    _emit(on_progress, f"Conectando via SSH em {destination}:{target.port}...")
    _emit(on_progress, f"Executando deploy remoto de {config.app.image}...")

    try:
        proc = run_remote(target, remote_cmd, check=True)
    except FileNotFoundError as exc:
        raise DeployError("Cliente 'ssh' não encontrado no sistema.") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip()
        msg = f"Falha no deploy SSH em {destination}:{target.port}"
        if detail:
            msg += f": {detail}"
        raise DeployError(msg) from exc
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise DeployError(
            f"Erro de conexão SSH com {destination}:{target.port}: {exc}"
        ) from exc

    return RemoteDeployResult(
        target=f"{destination}:{target.port}",
        image_tag=config.app.image,
        container_name=config.app.name,
        port=config.app.port,
        output=(proc.stdout or "").strip(),
    )


def fetch_agent_metrics(
    url: str = DEFAULT_AGENT_METRICS_URL,
    timeout: float = 2.0,
) -> AgentMetrics:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, OSError) as exc:
        return AgentMetrics(online=False, error=str(exc))

    if not isinstance(payload, dict):
        return AgentMetrics(online=False, error="Resposta inválida do agente.")

    return AgentMetrics(
        online=True,
        hostname=str(payload.get("hostname", "")),
        num_cpu=int(payload.get("num_cpu", 0)),
        load_1m=float(payload.get("load_1m", 0.0)),
        load_5m=float(payload.get("load_5m", 0.0)),
        load_15m=float(payload.get("load_15m", 0.0)),
        mem_total_mb=int(payload.get("mem_total_mb", 0)),
        mem_used_mb=int(payload.get("mem_used_mb", 0)),
        uptime_seconds=float(payload.get("uptime_seconds", 0.0)),
        collected_at=str(payload.get("collected_at", "")),
    )


def _active_container_name(path: Path) -> str | None:
    config = load_config(path)
    state = load_state(path.resolve().parent, config.app.name)
    if state.active is None:
        return None
    return state.active.container_name


def _calc_cpu_percent(stats: dict[str, Any]) -> float:
    cpu_stats = stats.get("cpu_stats") or {}
    precpu_stats = stats.get("precpu_stats") or {}
    cpu_usage = cpu_stats.get("cpu_usage") or {}
    precpu_usage = precpu_stats.get("cpu_usage") or {}

    cpu_delta = float(cpu_usage.get("total_usage", 0)) - float(
        precpu_usage.get("total_usage", 0)
    )
    system_delta = float(cpu_stats.get("system_cpu_usage", 0)) - float(
        precpu_stats.get("system_cpu_usage", 0)
    )
    online_cpus = int(
        cpu_stats.get("online_cpus") or len(cpu_usage.get("percpu_usage") or [1])
    )
    if cpu_delta > 0 and system_delta > 0:
        return (cpu_delta / system_delta) * online_cpus * 100.0
    return 0.0


def fetch_container_logs(path: Path, tail: int = 100) -> ContainerLogs:
    container_name = _active_container_name(path)
    if container_name is None:
        return ContainerLogs(error="Nenhum deploy registrado.")

    try:
        container = get_client().containers.get(container_name)
        raw = container.logs(tail=tail, timestamps=False)
    except NotFound:
        return ContainerLogs(
            container_name=container_name,
            error=f"Container {container_name} não encontrado (parado/removido).",
        )
    except DockerException as exc:
        return ContainerLogs(
            container_name=container_name,
            error=f"Docker indisponível: {exc}",
        )

    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    lines = text.splitlines()
    return ContainerLogs(lines=lines, container_name=container_name)


def stream_container_logs(path: Path, tail: int = 100) -> Iterator[str]:
    container_name = _active_container_name(path)
    if container_name is None:
        yield "Nenhum deploy registrado."
        return

    try:
        container = get_client().containers.get(container_name)
        stream = container.logs(stream=True, follow=True, tail=tail)
        for chunk in stream:
            if isinstance(chunk, bytes):
                yield chunk.decode("utf-8", errors="replace").rstrip("\n")
            else:
                yield str(chunk).rstrip("\n")
    except NotFound:
        yield f"Container {container_name} não encontrado (parado/removido)."
    except DockerException as exc:
        yield f"Docker indisponível: {exc}"


def fetch_container_stats(path: Path) -> ContainerStats:
    container_name = _active_container_name(path)
    if container_name is None:
        return ContainerStats(available=False, error="Nenhum deploy registrado.")

    try:
        container = get_client().containers.get(container_name)
        if getattr(container, "status", None) != "running":
            return ContainerStats(
                available=False,
                container_name=container_name,
                error=f"Container {container_name} não está em execução.",
            )
        raw_stats = container.stats(stream=False)
    except NotFound:
        return ContainerStats(
            available=False,
            container_name=container_name,
            error=f"Container {container_name} não encontrado.",
        )
    except DockerException as exc:
        return ContainerStats(
            available=False,
            container_name=container_name,
            error=f"Docker indisponível: {exc}",
        )

    if not isinstance(raw_stats, dict):
        return ContainerStats(
            available=False,
            container_name=container_name,
            error="Resposta de estatísticas inválida.",
        )

    mem_stats = raw_stats.get("memory_stats") or {}
    mem_used = float(mem_stats.get("usage", 0))
    mem_limit = float(mem_stats.get("limit", 0))
    mem_percent = (mem_used / mem_limit * 100.0) if mem_limit > 0 else 0.0

    return ContainerStats(
        available=True,
        container_name=container_name,
        cpu_percent=_calc_cpu_percent(raw_stats),
        mem_used_mb=mem_used / (1024 * 1024),
        mem_limit_mb=mem_limit / (1024 * 1024),
        mem_percent=mem_percent,
    )


def prune_old_images(path: Path, keep: int = 3) -> PruneResult:
    config = load_config(path)
    state = load_state(path.resolve().parent, config.app.name)

    # Nunca remove a imagem ativa nem as imagens salvas no histórico de rollback
    protected: set[str] = {rec.image_tag for rec in state.history}
    if state.active is not None:
        protected.add(state.active.image_tag)

    prefix = f"{config.app.name}:"
    try:
        client = get_client()
        images = client.images.list(name=config.app.name)
    except DockerException as exc:
        return PruneResult(warnings=[f"Docker indisponível: {exc}"])

    tag_set: set[str] = set()
    for image in images:
        for tag in getattr(image, "tags", None) or []:
            if tag.startswith(prefix):
                tag_set.add(tag)

    # Tags geradas por timestamp ordenam corretamente da mais nova para a mais antiga
    ordered_tags = sorted(tag_set, reverse=True)
    recent_tags = set(ordered_tags[: max(0, keep)])

    removed: list[str] = []
    warnings: list[str] = []
    for tag in ordered_tags:
        if tag in protected or tag in recent_tags:
            continue
        try:
            client.images.remove(image=tag)
            removed.append(tag)
        except DockerException as exc:
            warnings.append(f"Não foi possível remover {tag}: {exc}")

    return PruneResult(removed=removed, warnings=warnings)
