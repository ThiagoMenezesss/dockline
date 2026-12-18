from pathlib import Path
from typing import Annotated

import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from dockline.config.schema import load_config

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
    try:
        config = load_config(path)
    except (FileNotFoundError, TypeError,ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except ValidationError as exc:
        console.print(f"[red]Configuração inválida em {path}:[/red]")
        for err in exc.errors():
            campo = ".".join(str(part) for part in err["loc"])
            console.print(f"  - [yellow]{campo}[/yellow]: {err['msg']}")
        raise typer.Exit(code=1) from exc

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