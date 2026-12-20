from pathlib import Path
from typing import Annotated

import typer
from docker.errors import DockerException
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from dockline.config.schema import DocklineConfig, load_config
from dockline.core.state import (
    DeploymentRecord,
    load_state,
    now_iso,
    save_state,
)
from dockline.observability.alerts import send_alert
from dockline.runtime.docker import (
    container_is_running,
    get_client,
    prepare_image,
    run_slot,
    stop_container,
    wait_for_healthcheck,
)
from dockline.secrets.vault import delete_secret, load_secrets, set_secret

app = typer.Typer(no_args_is_help=True)
secret_app = typer.Typer(no_args_is_help=True)
app.add_typer(secret_app, name="secret")

console = Console()

_CANDIDATE_PORT_OFFSET = 10000

_TEMPLATE_APP_YAML = """version: 1
app:
  name: minha-api
  image: ./
  port: 8000

deploy:
  strategy: blue-green
  replicas: 1
  healthcheck:
    path: /health
    timeout_seconds: 10
    retries: 3
  rollback_on_fail: true

routing:
  domain: api.exemplo.com
  tls: auto

env:
  APP_ENV: production

alerts:
  webhook_url: ""
"""


def _load_or_exit(path: Path) -> DocklineConfig:
    try:
        return load_config(path)
    # ValidationError herda de ValueError no Pydantic v2, então vem antes
    except ValidationError as exc:
        console.print(f"[red]Configuração inválida em {path}:[/red]")
        for err in exc.errors():
            campo = ".".join(str(part) for part in err["loc"])
            console.print(f"  - [yellow]{campo}[/yellow]: {err['msg']}")
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _load_secrets_or_exit(base_dir: Path) -> dict[str, str]:
    try:
        return load_secrets(base_dir)
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro no cofre de segredos:[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _notify(config: DocklineConfig, message: str) -> None:
    send_alert(config.alerts.webhook_url, message)


def _deploy_and_switch(
    config: DocklineConfig,
    base_dir: Path,
    image_tag: str,
) -> DeploymentRecord:
    client = get_client()
    state = load_state(base_dir, config.app.name)
    secrets = _load_secrets_or_exit(base_dir)
    # Injeta segredos apenas em memória durante o deploy; não grava no app.yaml
    runtime_config = config.model_copy(update={"env": {**config.env, **secrets}})

    next_slot = state.next_slot()
    container_name = f"{config.app.name}-{next_slot}"
    candidate_name = f"{container_name}-check"
    candidate_port = config.app.port + _CANDIDATE_PORT_OFFSET

    # Valida a versão nova em porta temporária sem derrubar o container ativo
    console.print(
        f"[cyan]Testando[/cyan] {image_tag} em http://127.0.0.1:{candidate_port}"
        f"{config.deploy.healthcheck.path}..."
    )
    run_slot(client, runtime_config, image_tag, candidate_name, candidate_port)
    healthy = wait_for_healthcheck(runtime_config, host_port=candidate_port)
    stop_container(client, candidate_name)

    if not healthy:
        console.print("[red]Healthcheck falhou.[/red]")
        _notify(
            config,
            f"[dockline] Falha no healthcheck de {config.app.name} ({image_tag}).",
        )
        if state.active is not None:
            console.print(
                f"[yellow]Versão ativa ({state.active.container_name}) mantida no ar."
                "[/yellow]"
            )
        raise typer.Exit(code=1)

    if state.active is not None:
        stop_container(client, state.active.container_name)
    # Limpa container antigo sem sufixo de slot (legado da v0.2)
    stop_container(client, config.app.name)

    console.print(f"[cyan]Promovendo slot[/cyan] {next_slot} ({container_name})...")
    run_slot(client, runtime_config, image_tag, container_name, config.app.port)
    if not wait_for_healthcheck(runtime_config):
        stop_container(client, container_name)
        console.print("[red]Falha ao promover o novo container.[/red]")
        _notify(
            config,
            f"[dockline] Falha ao promover {container_name} ({image_tag}).",
        )
        raise typer.Exit(code=1)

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


@app.command()
def init(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
    force: Annotated[bool, typer.Option("--force", "-f")] = False,
) -> None:
    if path.exists() and not force:
        console.print(
            f"[red]Erro:[/red] {path} já existe. Use --force para sobrescrever."
        )
        raise typer.Exit(code=1)

    path.write_text(_TEMPLATE_APP_YAML, encoding="utf-8")
    console.print(f"[green]Criado:[/green] {path}")


@app.command()
def validate(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    config = _load_or_exit(path)

    table = Table(title=f"Configuração válida: {path}")
    table.add_column("Seção", style="cyan")
    table.add_column("Valor", style="white")

    table.add_row("App", f"{config.app.name} (porta {config.app.port})")
    table.add_row("Origem", config.app.image)
    table.add_row(
        "Deploy", f"{config.deploy.strategy} ({config.deploy.replicas} réplica(s))"
    )
    table.add_row(
        "Healthcheck",
        f"{config.deploy.healthcheck.path} "
        f"(timeout {config.deploy.healthcheck.timeout_seconds}s, "
        f"{config.deploy.healthcheck.retries} tentativas)",
    )
    table.add_row("Rollback", "ativo" if config.deploy.rollback_on_fail else "desativado")
    table.add_row("Domínio", f"{config.routing.domain} (TLS: {config.routing.tls})")
    table.add_row("Variáveis de ambiente", str(len(config.env)))

    console.print(table)


@app.command()
def deploy(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    config = _load_or_exit(path)
    base_dir = path.resolve().parent

    try:
        client = get_client()
        console.print(f"[cyan]Preparando imagem[/cyan] ({config.app.image})...")
        image_tag = prepare_image(client, config, base_dir)
        record = _deploy_and_switch(config, base_dir, image_tag)
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        _notify(config, f"[dockline] Erro no Docker em {config.app.name}: {exc}")
        raise typer.Exit(code=1) from exc

    _notify(
        config,
        f"[dockline] Deploy concluído: {record.container_name} ({record.image_tag}).",
    )
    console.print(
        f"[green]Deploy concluído:[/green] {record.container_name} "
        f"({record.image_tag}) em http://127.0.0.1:{record.port}"
    )


@app.command()
def rollback(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    config = _load_or_exit(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)
    previous = state.previous_deploy()

    if previous is None:
        console.print("[yellow]Nenhuma versão anterior no histórico.[/yellow]")
        raise typer.Exit(code=1)

    try:
        console.print(f"[cyan]Voltando para[/cyan] {previous.image_tag}...")
        record = _deploy_and_switch(config, base_dir, previous.image_tag)
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        _notify(config, f"[dockline] Erro no rollback de {config.app.name}: {exc}")
        raise typer.Exit(code=1) from exc

    _notify(
        config,
        f"[dockline] Rollback concluído: {record.container_name} ({record.image_tag}).",
    )
    console.print(
        f"[green]Rollback concluído:[/green] {record.container_name} "
        f"({record.image_tag}) em http://127.0.0.1:{record.port}"
    )


@app.command()
def status(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    config = _load_or_exit(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)

    if state.active is None:
        console.print(f"[yellow]Nenhum deploy registrado para {config.app.name}.[/yellow]")
        return

    try:
        running = container_is_running(get_client(), state.active.container_name)
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    table = Table(title=f"Status: {config.app.name}")
    table.add_column("Campo", style="cyan")
    table.add_column("Valor", style="white")
    table.add_row("Slot ativo", state.active.slot)
    table.add_row("Container", state.active.container_name)
    table.add_row("Estado", "[green]running[/green]" if running else "[red]parado[/red]")
    table.add_row("Imagem", state.active.image_tag)
    table.add_row("Porta", str(state.active.port))
    table.add_row("Deploy em", state.active.deployed_at)
    table.add_row("Histórico salvo", str(len(state.history)))
    console.print(table)


@app.command()
def down(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    config = _load_or_exit(path)
    base_dir = path.resolve().parent
    state = load_state(base_dir, config.app.name)

    try:
        client = get_client()
        removed = False
        if state.active is not None:
            removed = stop_container(client, state.active.container_name)
        removed = stop_container(client, config.app.name) or removed
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if removed:
        console.print(f"[green]Parado e removido:[/green] {config.app.name}")
    else:
        console.print(f"[yellow]Nenhum container ativo:[/yellow] {config.app.name}")


@secret_app.command("set")
def secret_set(
    name: Annotated[str, typer.Argument()],
    value: Annotated[str | None, typer.Argument()] = None,
    path: Annotated[Path, typer.Option("--file", "-f")] = Path("app.yaml"),
) -> None:
    config_path = path.resolve()
    secret_value = value
    if secret_value is None:
        # hide_input evita que senhas fiquem no histórico do terminal
        secret_value = typer.prompt(f"Valor para {name}", hide_input=True)

    try:
        set_secret(config_path.parent, name, secret_value)
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]Segredo salvo (criptografado):[/green] {name}")


@secret_app.command("list")
def secret_list(
    path: Annotated[Path, typer.Option("--file", "-f")] = Path("app.yaml"),
) -> None:
    secrets = _load_secrets_or_exit(path.resolve().parent)
    if not secrets:
        console.print("[yellow]Nenhum segredo salvo.[/yellow]")
        return

    console.print("[cyan]Segredos salvos (valores ocultos):[/cyan]")
    for key in sorted(secrets):
        console.print(f"  - {key}")


@secret_app.command("rm")
def secret_rm(
    name: Annotated[str, typer.Argument()],
    path: Annotated[Path, typer.Option("--file", "-f")] = Path("app.yaml"),
) -> None:
    try:
        removed = delete_secret(path.resolve().parent, name)
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if removed:
        console.print(f"[green]Segredo removido:[/green] {name}")
    else:
        console.print(f"[yellow]Segredo não encontrado:[/yellow] {name}")