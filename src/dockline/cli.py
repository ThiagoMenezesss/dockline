from pathlib import Path
from typing import Annotated

import typer
from docker.errors import DockerException
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table

from dockline import __version__
from dockline.config.schema import DocklineConfig
from dockline.core.registry import list_apps
from dockline.core.service import (
    DeployError,
    add_secret,
    deploy_app,
    deploy_remote,
    down_app,
    fetch_container_logs,
    get_status,
    list_secret_names,
    load_app_config,
    preview_caddyfile,
    prune_old_images,
    reload_caddy,
    remove_secret,
    rollback_app,
    stream_container_logs,
    write_app_caddyfile,
)

app = typer.Typer(no_args_is_help=True)
secret_app = typer.Typer(no_args_is_help=True)
app.add_typer(secret_app, name="secret")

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


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"dockline {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Exibe a versão do dockline e encerra.",
        ),
    ] = False,
) -> None:
    pass


def _print_validation_error(path: Path, exc: ValidationError) -> None:
    console.print(f"[red]Configuração inválida em {path}:[/red]")
    for err in exc.errors():
        campo = ".".join(str(part) for part in err["loc"])
        console.print(f"  - [yellow]{campo}[/yellow]: {err['msg']}")


def _load_or_exit(path: Path) -> DocklineConfig:
    try:
        return load_app_config(path)
    # ValidationError herda de ValueError no Pydantic v2, então vem antes
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc


def _print_progress(message: str) -> None:
    console.print(f"[cyan]{message}[/cyan]")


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
    ssh: Annotated[
        str | None,
        typer.Option("--ssh", help="Destino SSH (ex.: ubuntu@192.168.1.10)."),
    ] = None,
    ssh_port: Annotated[
        int,
        typer.Option("--ssh-port", min=1, max=65535, help="Porta SSH."),
    ] = 22,
) -> None:
    if ssh is not None:
        try:
            remote_res = deploy_remote(
                path,
                target_spec=ssh,
                ssh_port=ssh_port,
                on_progress=_print_progress,
            )
        except ValidationError as exc:
            _print_validation_error(path, exc)
            raise typer.Exit(code=1) from exc
        except (FileNotFoundError, TypeError, ValueError) as exc:
            console.print(f"[red]Erro:[/red] {exc}")
            raise typer.Exit(code=1) from exc
        except DeployError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc

        console.print(
            f"[green]Deploy remoto concluído:[/green] {remote_res.container_name} "
            f"({remote_res.image_tag}) em {remote_res.target} (porta {remote_res.port})"
        )
        return

    try:
        record = deploy_app(path, on_progress=_print_progress)
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except DeployError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]Deploy concluído:[/green] {record.container_name} "
        f"({record.image_tag}) em http://127.0.0.1:{record.port}"
    )


@app.command()
def rollback(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    try:
        record = rollback_app(path, on_progress=_print_progress)
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except DeployError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=1) from exc
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(
        f"[green]Rollback concluído:[/green] {record.container_name} "
        f"({record.image_tag}) em http://127.0.0.1:{record.port}"
    )


@app.command()
def status(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    try:
        info = get_status(path)
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if info.state.active is None:
        console.print(
            f"[yellow]Nenhum deploy registrado para {info.config.app.name}.[/yellow]"
        )
        return

    if info.docker_error is not None:
        console.print(f"[red]Erro no Docker:[/red] {info.docker_error}")
        raise typer.Exit(code=1)

    active = info.state.active
    table = Table(title=f"Status: {info.config.app.name}")
    table.add_column("Campo", style="cyan")
    table.add_column("Valor", style="white")
    table.add_row("Slot ativo", active.slot)
    table.add_row("Container", active.container_name)
    table.add_row(
        "Estado", "[green]running[/green]" if info.running else "[red]parado[/red]"
    )
    table.add_row("Imagem", active.image_tag)
    table.add_row("Porta", str(active.port))
    table.add_row("Deploy em", active.deployed_at)
    table.add_row("Histórico salvo", str(len(info.state.history)))
    console.print(table)


@app.command()
def down(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
) -> None:
    try:
        app_name, removed = down_app(path)
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc
    except DockerException as exc:
        console.print(f"[red]Erro no Docker:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if removed:
        console.print(f"[green]Parado e removido:[/green] {app_name}")
    else:
        console.print(f"[yellow]Nenhum container ativo:[/yellow] {app_name}")


@app.command()
def logs(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
    tail: Annotated[int, typer.Option("--tail", min=1)] = 100,
    follow: Annotated[bool, typer.Option("--follow", "-f")] = False,
) -> None:
    if follow:
        try:
            for line in stream_container_logs(path, tail=tail):
                console.print(line, markup=False)
        except KeyboardInterrupt:
            return
        except ValidationError as exc:
            _print_validation_error(path, exc)
            raise typer.Exit(code=1) from exc
        except (FileNotFoundError, TypeError, ValueError) as exc:
            console.print(f"[red]Erro:[/red] {exc}")
            raise typer.Exit(code=1) from exc
        return

    try:
        result = fetch_container_logs(path, tail=tail)
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if result.error is not None:
        console.print(f"[yellow]{result.error}[/yellow]")
        raise typer.Exit(code=1)

    for line in result.lines:
        console.print(line, markup=False)


@app.command()
def proxy(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Caminho de saída do Caddyfile."),
    ] = None,
    print_output: Annotated[
        bool,
        typer.Option("--print", help="Exibe o conteúdo do Caddyfile."),
    ] = False,
    reload: Annotated[
        bool,
        typer.Option("--reload", help="Recarrega o Caddy após salvar o arquivo."),
    ] = False,
) -> None:
    try:
        if print_output and output is None and not reload:
            console.print(preview_caddyfile(path), markup=False, end="")
            return
        saved_path = write_app_caddyfile(path, output_path=output)
        if print_output:
            console.print(preview_caddyfile(path), markup=False, end="")
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]Caddyfile salvo em:[/green] {saved_path}")

    if reload:
        result = reload_caddy(saved_path)
        if result.ok:
            console.print(f"[green]{result.message}[/green]")
        elif not result.available:
            console.print(f"[yellow]Aviso:[/yellow] {result.message}")
        else:
            console.print(f"[red]{result.message}[/red]")
            raise typer.Exit(code=1)


@app.command()
def prune(
    path: Annotated[Path, typer.Argument()] = Path("app.yaml"),
    keep: Annotated[int, typer.Option("--keep", min=0)] = 3,
) -> None:
    try:
        result = prune_old_images(path, keep=keep)
    except ValidationError as exc:
        _print_validation_error(path, exc)
        raise typer.Exit(code=1) from exc
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if result.removed:
        console.print(
            f"[green]Imagens removidas ({len(result.removed)}):[/green]"
        )
        for tag in result.removed:
            console.print(f"  - {tag}")
    else:
        console.print("[yellow]Nenhuma imagem antiga para remover.[/yellow]")

    for warning in result.warnings:
        console.print(f"[yellow]Aviso:[/yellow] {warning}")


def _resolve_initial_app(path: Path | None) -> Path | None:
    if path is not None:
        return path
    registered = list_apps()
    return registered[0] if registered else None


@app.command()
def tui(
    path: Annotated[Path | None, typer.Argument()] = None,
) -> None:
    try:
        import textual  # noqa: F401
    except ImportError as exc:
        console.print(
            "[yellow]Interface TUI requer o extra opcional 'tui'.[/yellow]"
        )
        console.print('Instale com: pip install -e ".[tui]"', markup=False)
        raise typer.Exit(code=1) from exc

    from dockline.tui.app import run_tui

    run_tui(_resolve_initial_app(path))


@app.command()
def desktop(
    path: Annotated[Path | None, typer.Argument()] = None,
) -> None:
    try:
        import customtkinter  # noqa: F401
    except ImportError as exc:
        console.print(
            "[yellow]Interface Desktop requer o extra opcional 'desktop'.[/yellow]"
        )
        console.print('Instale com: pip install -e ".[desktop]"', markup=False)
        raise typer.Exit(code=1) from exc

    from dockline.desktop.app import run_desktop

    run_desktop(_resolve_initial_app(path))


@secret_app.command("set")
def secret_set(
    name: Annotated[str, typer.Argument()],
    value: Annotated[str | None, typer.Argument()] = None,
    path: Annotated[Path, typer.Option("--file", "-f")] = Path("app.yaml"),
) -> None:
    secret_value = value
    if secret_value is None:
        # hide_input evita que senhas fiquem no histórico do terminal
        secret_value = typer.prompt(f"Valor para {name}", hide_input=True)

    try:
        add_secret(path, name, secret_value)
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]Segredo salvo (criptografado):[/green] {name}")


@secret_app.command("list")
def secret_list(
    path: Annotated[Path, typer.Option("--file", "-f")] = Path("app.yaml"),
) -> None:
    try:
        names = list_secret_names(path)
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro no cofre de segredos:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if not names:
        console.print("[yellow]Nenhum segredo salvo.[/yellow]")
        return

    console.print("[cyan]Segredos salvos (valores ocultos):[/cyan]")
    for key in names:
        console.print(f"  - {key}")


@secret_app.command("rm")
def secret_rm(
    name: Annotated[str, typer.Argument()],
    path: Annotated[Path, typer.Option("--file", "-f")] = Path("app.yaml"),
) -> None:
    try:
        removed = remove_secret(path, name)
    except (FileNotFoundError, TypeError, ValueError) as exc:
        console.print(f"[red]Erro:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    if removed:
        console.print(f"[green]Segredo removido:[/green] {name}")
    else:
        console.print(f"[yellow]Segredo não encontrado:[/yellow] {name}")
