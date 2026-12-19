from pathlib import Path
from typing import Annotated

import typer
from docker.errors import DockerException
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from dockline.config.schema import DocklineConfig, load_config
from dockline.runtime.docker import (
    deploy_container,
    get_client,
    prepare_image,
    stop_container,
    wait_for_healthcheck,
)

app = typer.Typer(no_args_is_help=True)
console = Console()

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
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except ValidationError as exc:
        console.print(f"[red]Configuração inválida em {path}:[/red]")
        for err in exc.errors():
            campo = ".".join(str(part) for part in err["loc"])
            console.print(f"  - [yellow]{campo}[/yellow]: {err['msg']}")
        raise typer.Exit(code=1) from exc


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

    try:
        client = get_client()
        console.print(f"[cyan]Preparando imagem[/cyan] ({config.app.image})...")
        image_tag = prepare_image(client, config, path.resolve().parent)

        console.print(f"[cyan]Subindo container[/cyan] {config.app.name}...")
        container = deploy_container(client, config, image_tag)
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[cyan]Testando healthcheck[/cyan] "
        f"http://127.0.0.1:{config.app.port}{config.deploy.healthcheck.path}..."
    )
    if wait_for_healthcheck(config):
        console.print(
            f"[green]Deploy concluído:[/green] {config.app.name} "
            f"({container.short_id}) em http://127.0.0.1:{config.app.port}"
        )
        return

    console.print("[red]Healthcheck falhou.[/red]")
    if config.deploy.rollback_on_fail:
        stop_container(client, config.app.name)
        console.print("[yellow]Container removido (rollback automático).[/yellow]")
    raise typer.Exit(code=1)


@app.command()
def down(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    config = _load_or_exit(path)

    try:
        client = get_client()
        removed = stop_container(client, config.app.name)
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if removed:
        console.print(f"[green]Parado e removido:[/green] {config.app.name}")
    else:
        console.print(f"[yellow]Nenhum container ativo:[/yellow] {config.app.name}")