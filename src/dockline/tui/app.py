from __future__ import annotations

import threading
from pathlib import Path
from typing import ClassVar

from docker.errors import DockerException
from pydantic import ValidationError
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from dockline import __version__
from dockline.core.registry import add_app, list_apps, remove_app
from dockline.core.service import (
    DeployError,
    add_secret,
    deploy_app,
    deploy_remote,
    down_app,
    fetch_agent_metrics,
    fetch_container_logs,
    fetch_container_stats,
    get_status,
    list_secret_names,
    preview_caddyfile,
    prune_old_images,
    reload_caddy,
    remove_secret,
    rollback_app,
    stream_container_logs,
    write_app_caddyfile,
)


class ConfirmScreen(ModalScreen[bool]):
    DEFAULT_CSS = """
    ConfirmScreen {
        align: center middle;
    }
    #confirm-dialog {
        width: 58;
        height: auto;
        padding: 1 2;
        border: thick $error;
        background: $surface;
    }
    #confirm-buttons {
        height: auto;
        margin-top: 1;
        align: right middle;
    }
    #confirm-buttons Button {
        margin-left: 1;
    }
    """

    def __init__(self, message: str, confirm_label: str = "Confirmar") -> None:
        super().__init__()
        self._message = message
        self._confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-dialog"):
            yield Label(self._message)
            with Horizontal(id="confirm-buttons"):
                yield Button("Cancelar", id="cancel")
                yield Button(self._confirm_label, id="confirm", variant="error")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")


class DocklineTUI(App[None]):
    TITLE = f"Dockline v{__version__}"
    BINDINGS: ClassVar[list[Binding]] = [
        Binding("d", "deploy", "Deploy"),
        Binding("r", "rollback", "Rollback"),
        Binding("q", "quit", "Sair"),
    ]
    CSS = """
    #app-bar {
        height: auto;
        padding: 0 1;
        background: $surface;
    }
    #app-bar Select {
        width: 1fr;
        margin-right: 1;
    }
    #app-bar Input {
        width: 1fr;
        margin-right: 1;
    }
    #app-bar Button {
        margin-right: 1;
    }
    .section-box {
        padding: 1 2;
        height: auto;
    }
    .actions-row {
        height: auto;
        margin-bottom: 1;
    }
    .actions-row Button {
        margin-right: 1;
    }
    #secret-form, #ssh-form {
        height: auto;
        margin-top: 1;
    }
    #secret-form Input {
        width: 1fr;
        margin-right: 1;
    }
    #ssh-target {
        width: 2fr;
        margin-right: 1;
    }
    #ssh-port {
        width: 12;
        margin-right: 1;
    }
    #ssh-section-label {
        margin-top: 1;
        text-style: bold;
    }
    #caddy-status {
        margin-top: 1;
        height: auto;
    }
    #history-table, #secrets-table {
        height: 1fr;
        margin-top: 1;
    }
    #actions-log, #logs-view {
        height: 1fr;
        border: solid $primary;
    }
    #caddy-preview {
        padding: 1 2;
        border: solid $primary;
        height: auto;
        margin-top: 1;
    }
    """

    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.config_path = config_path.resolve() if config_path is not None else None
        self.sub_title = (
            str(self.config_path) if self.config_path is not None else "Nenhum app selecionado"
        )
        self._busy = False
        self._follow_stop = threading.Event()
        self._following = False
        self._updating_select = False

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal(id="app-bar"):
            yield Select([], prompt="Selecione um app", id="app-select")
            yield Input(placeholder="Caminho do app.yaml", id="app-add-input")
            yield Button("Adicionar", id="btn-app-add", variant="primary")
            yield Button("Remover", id="btn-app-rm", variant="error")
        with TabbedContent(initial="tab-status"):
            with TabPane("Status", id="tab-status"):
                with Vertical(classes="section-box"):
                    yield Static("Carregando status...", id="status-summary")
                    yield Button("Atualizar", id="btn-refresh-status", variant="primary")
                yield DataTable(id="history-table")

            with TabPane("Ações", id="tab-actions"):
                with Vertical(classes="section-box"):
                    with Horizontal(classes="actions-row"):
                        yield Button("Deploy (d)", id="btn-deploy", variant="success")
                        yield Button("Rollback (r)", id="btn-rollback", variant="warning")
                        yield Button("Down", id="btn-down", variant="error")
                        yield Button(
                            "Limpar imagens antigas", id="btn-prune", variant="default"
                        )
                    yield Static("Deploy remoto (SSH)", id="ssh-section-label")
                    with Horizontal(id="ssh-form"):
                        yield Input(
                            placeholder="usuario@servidor (ex.: ubuntu@192.168.1.10)",
                            id="ssh-target",
                        )
                        yield Input(placeholder="Porta (22)", id="ssh-port")
                        yield Button(
                            "Deploy SSH", id="btn-deploy-ssh", variant="primary"
                        )
                yield RichLog(id="actions-log", wrap=True, markup=True)

            with TabPane("Logs", id="tab-logs"):
                with (
                    Vertical(classes="section-box"),
                    Horizontal(classes="actions-row"),
                ):
                    yield Button("Atualizar", id="btn-logs-refresh", variant="primary")
                    yield Button("Acompanhar ao vivo", id="btn-logs-follow", variant="success")
                    yield Button("Limpar", id="btn-logs-clear")
                yield RichLog(id="logs-view", wrap=True, markup=False)

            with TabPane("Segredos", id="tab-secrets"):
                with Vertical(classes="section-box"):
                    yield Static("Valores são mantidos criptografados e nunca exibidos.")
                    with Horizontal(id="secret-form"):
                        yield Input(placeholder="Nome (ex.: API_TOKEN)", id="secret-name")
                        yield Input(
                            placeholder="Valor (oculto)",
                            password=True,
                            id="secret-value",
                        )
                        yield Button("Salvar", id="btn-secret-save", variant="success")
                        yield Button(
                            "Remover selecionado", id="btn-secret-rm", variant="error"
                        )
                yield DataTable(id="secrets-table", cursor_type="row")

            with (
                TabPane("Métricas", id="tab-metrics"),
                Vertical(classes="section-box"),
            ):
                yield Static("Consultando agente Go...", id="metrics-summary")
                yield Static("Consultando container ativo...", id="container-stats")
                yield Button(
                    "Atualizar métricas", id="btn-refresh-metrics", variant="primary"
                )

            with (
                TabPane("Caddyfile", id="tab-caddy"),
                Vertical(classes="section-box"),
            ):
                with Horizontal(classes="actions-row"):
                    yield Button(
                        "Atualizar preview", id="btn-refresh-caddy", variant="primary"
                    )
                    yield Button(
                        "Salvar Caddyfile", id="btn-save-caddy", variant="success"
                    )
                    yield Button(
                        "Recarregar Caddy", id="btn-reload-caddy", variant="warning"
                    )
                yield Static("", id="caddy-status")
                yield Static("", id="caddy-preview")
        yield Footer()

    def on_mount(self) -> None:
        history_table = self.query_one("#history-table", DataTable)
        history_table.add_columns("Slot", "Container", "Imagem", "Porta", "Deploy em")

        secrets_table = self.query_one("#secrets-table", DataTable)
        secrets_table.add_columns("Segredo")

        self._reload_registry()
        self._refresh_all()
        self.set_interval(3.0, self._refresh_metrics)

    def _reload_registry(self) -> None:
        apps = list_apps()
        if self.config_path is not None and self.config_path not in apps:
            apps.insert(0, self.config_path)

        options = [(f"{p.parent.name} ({p.name})", str(p)) for p in apps]
        select = self.query_one("#app-select", Select)
        self._updating_select = True
        try:
            select.set_options(options)
            if self.config_path is not None:
                select.value = str(self.config_path)
            else:
                select.clear()
        finally:
            self._updating_select = False

    def _switch_app(self, path: Path | None) -> None:
        self._stop_follow()
        self.config_path = path.resolve() if path is not None else None
        self.sub_title = (
            str(self.config_path) if self.config_path is not None else "Nenhum app selecionado"
        )
        self._refresh_all()

    def _refresh_all(self) -> None:
        self._refresh_status()
        self._refresh_secrets()
        self._refresh_metrics()
        self._refresh_caddy()
        self._refresh_logs()

    def _log(self, message: str) -> None:
        self.query_one("#actions-log", RichLog).write(message)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for btn_id in (
            "#btn-deploy",
            "#btn-deploy-ssh",
            "#btn-rollback",
            "#btn-down",
            "#btn-prune",
        ):
            self.query_one(btn_id, Button).disabled = busy

    def _has_app(self) -> bool:
        if self.config_path is None:
            self.notify("Adicione ou selecione um app.yaml primeiro.", severity="warning")
            return False
        return True

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "app-select" or self._updating_select:
            return
        if isinstance(event.value, str):
            self._switch_app(Path(event.value))

    def _add_app_from_input(self) -> None:
        inp = self.query_one("#app-add-input", Input)
        raw = inp.value.strip()
        if not raw:
            self.notify("Informe o caminho do app.yaml.", severity="warning")
            return
        try:
            added = add_app(Path(raw))
        except (FileNotFoundError, ValueError) as exc:
            self.notify(f"Erro: {exc}", severity="error")
            return
        inp.value = ""
        self._switch_app(added)
        self._reload_registry()
        self.notify(f"App adicionado: {added.name}")

    def _remove_current_app(self) -> None:
        if self.config_path is None:
            return
        removed_path = self.config_path
        remove_app(removed_path)
        remaining = list_apps()
        self._switch_app(remaining[0] if remaining else None)
        self._reload_registry()
        self.notify(f"App removido da lista: {removed_path.name}")

    @work(thread=True)
    def _refresh_status(self) -> None:
        path = self.config_path
        if path is None:

            def _empty() -> None:
                self.query_one("#status-summary", Static).update(
                    "Nenhum app registrado.\nAdicione o caminho de um [bold]app.yaml[/bold] "
                    "na barra acima para começar."
                )
                self.query_one("#history-table", DataTable).clear()

            self.call_from_thread(_empty)
            return

        try:
            info = get_status(path)
        except (ValidationError, FileNotFoundError, TypeError, ValueError) as exc:
            self.call_from_thread(
                self.query_one("#status-summary", Static).update,
                f"[red]Erro ao carregar status:[/red] {exc}",
            )
            return

        def _apply() -> None:
            summary = self.query_one("#status-summary", Static)
            table = self.query_one("#history-table", DataTable)
            table.clear()

            if info.state.active is None:
                summary.update(
                    f"[bold]{info.config.app.name}[/bold] — Nenhum deploy registrado."
                )
            else:
                active = info.state.active
                if info.docker_error is not None:
                    estado = f"[yellow]Docker indisponível[/yellow] ({info.docker_error})"
                elif info.running:
                    estado = "[green]running[/green]"
                else:
                    estado = "[red]parado[/red]"
                slot_color = "cyan" if active.slot == "blue" else "green"
                summary.update(
                    f"[bold]{info.config.app.name}[/bold]\n"
                    f"Slot ativo: [{slot_color}]{active.slot}[/{slot_color}]  "
                    f"Container: {active.container_name}  Estado: {estado}\n"
                    f"Imagem: {active.image_tag}  Porta: {active.port}\n"
                    f"Deploy em: {active.deployed_at}"
                )

            for rec in info.state.history:
                table.add_row(
                    rec.slot,
                    rec.container_name,
                    rec.image_tag,
                    str(rec.port),
                    rec.deployed_at,
                )

        self.call_from_thread(_apply)

    def _refresh_secrets(self) -> None:
        table = self.query_one("#secrets-table", DataTable)
        table.clear()
        if self.config_path is None:
            return
        try:
            names = list_secret_names(self.config_path)
        except (FileNotFoundError, TypeError, ValueError) as exc:
            self._log(f"[red]Erro no cofre de segredos:[/red] {exc}")
            return

        for name in names:
            table.add_row(name)

    @work(thread=True)
    def _refresh_metrics(self) -> None:
        metrics = fetch_agent_metrics()
        cstats = (
            fetch_container_stats(self.config_path)
            if self.config_path is not None
            else None
        )

        def _apply() -> None:
            host_widget = self.query_one("#metrics-summary", Static)
            if not metrics.online:
                host_widget.update(
                    "[yellow]Host (agente Go) offline[/yellow] "
                    f"(http://127.0.0.1:9100/metrics)\nDetalhe: {metrics.error}"
                )
            else:
                host_widget.update(
                    f"[green]Host (agente Go) online[/green] — {metrics.hostname}\n"
                    f"CPUs: {metrics.num_cpu}\n"
                    f"Load (1m / 5m / 15m): "
                    f"{metrics.load_1m:.2f} / {metrics.load_5m:.2f} / {metrics.load_15m:.2f}\n"
                    f"Memória host: {metrics.mem_used_mb} MB / {metrics.mem_total_mb} MB\n"
                    f"Uptime: {metrics.uptime_seconds:.0f}s\n"
                    f"Coletado em: {metrics.collected_at}"
                )

            c_widget = self.query_one("#container-stats", Static)
            if cstats is None:
                c_widget.update("\nContainer: nenhum app selecionado.")
            elif not cstats.available:
                c_widget.update(f"\n[yellow]Container indisponível:[/yellow] {cstats.error}")
            else:
                c_widget.update(
                    f"\n[green]Container ativo:[/green] {cstats.container_name}\n"
                    f"CPU: {cstats.cpu_percent:.2f}%\n"
                    f"Memória: {cstats.mem_used_mb:.1f} MB / {cstats.mem_limit_mb:.1f} MB "
                    f"({cstats.mem_percent:.1f}%)"
                )

        self.call_from_thread(_apply)

    def _refresh_caddy(self) -> None:
        widget = self.query_one("#caddy-preview", Static)
        if self.config_path is None:
            widget.update("Selecione um app para visualizar o Caddyfile.")
            return
        try:
            content = preview_caddyfile(self.config_path)
        except (ValidationError, FileNotFoundError, TypeError, ValueError) as exc:
            widget.update(f"[red]Erro ao gerar Caddyfile:[/red] {exc}")
            return
        widget.update(content)

    def _set_caddy_status(self, message: str) -> None:
        self.query_one("#caddy-status", Static).update(message)

    @work(thread=True)
    def _save_caddy_worker(self) -> None:
        path = self.config_path
        if path is None:
            self.call_from_thread(
                self.notify, "Adicione ou selecione um app.yaml primeiro.", severity="warning"
            )
            return
        try:
            saved_path = write_app_caddyfile(path)
        except (ValidationError, FileNotFoundError, TypeError, ValueError, OSError) as exc:
            self.call_from_thread(
                self._set_caddy_status, f"[red]Erro ao salvar Caddyfile:[/red] {exc}"
            )
            return
        self.call_from_thread(
            self._set_caddy_status, f"[green]Caddyfile salvo em:[/green] {saved_path}"
        )
        self.call_from_thread(self.notify, f"Caddyfile salvo: {saved_path.name}")

    @work(thread=True)
    def _reload_caddy_worker(self) -> None:
        path = self.config_path
        if path is None:
            self.call_from_thread(
                self.notify, "Adicione ou selecione um app.yaml primeiro.", severity="warning"
            )
            return
        try:
            saved_path = write_app_caddyfile(path)
        except (ValidationError, FileNotFoundError, TypeError, ValueError, OSError) as exc:
            self.call_from_thread(
                self._set_caddy_status, f"[red]Erro ao preparar Caddyfile:[/red] {exc}"
            )
            return

        result = reload_caddy(saved_path)
        if result.ok:
            self.call_from_thread(
                self._set_caddy_status, f"[green]{result.message}[/green]"
            )
            self.call_from_thread(self.notify, "Caddy recarregado com sucesso.")
        elif not result.available:
            self.call_from_thread(
                self._set_caddy_status, f"[yellow]Aviso:[/yellow] {result.message}"
            )
            self.call_from_thread(
                self.notify, result.message, severity="warning"
            )
        else:
            self.call_from_thread(
                self._set_caddy_status, f"[red]{result.message}[/red]"
            )
            self.call_from_thread(self.notify, result.message, severity="error")

    @work(thread=True)
    def _refresh_logs(self) -> None:
        path = self.config_path
        if path is None:
            self.call_from_thread(self._clear_logs)
            return
        result = fetch_container_logs(path, tail=100)

        def _apply() -> None:
            view = self.query_one("#logs-view", RichLog)
            view.clear()
            if result.error is not None:
                view.write(result.error)
                return
            for line in result.lines:
                view.write(line)

        self.call_from_thread(_apply)

    def _clear_logs(self) -> None:
        self.query_one("#logs-view", RichLog).clear()

    def _stop_follow(self) -> None:
        self._follow_stop.set()
        self._following = False
        self.query_one("#btn-logs-follow", Button).label = "Acompanhar ao vivo"

    def _toggle_follow_logs(self) -> None:
        if self._following:
            self._stop_follow()
            return
        if not self._has_app():
            return
        self._follow_stop.clear()
        self._following = True
        self.query_one("#btn-logs-follow", Button).label = "Parar ao vivo"
        self._stream_logs_worker()

    @work(thread=True)
    def _stream_logs_worker(self) -> None:
        path = self.config_path
        if path is None:
            return
        for line in stream_container_logs(path, tail=50):
            if self._follow_stop.is_set():
                break
            self.call_from_thread(self.query_one("#logs-view", RichLog).write, line)
        if not self._follow_stop.is_set():
            self.call_from_thread(self._stop_follow)

    def action_deploy(self) -> None:
        if self._busy or not self._has_app():
            return
        self.query_one(TabbedContent).active = "tab-actions"
        self._run_deploy()

    def action_rollback(self) -> None:
        if self._busy or not self._has_app():
            return
        self.query_one(TabbedContent).active = "tab-actions"
        self._run_rollback()

    def _confirm_down(self) -> None:
        if self._busy or not self._has_app():
            return
        assert self.config_path is not None
        label = self.config_path.parent.name or str(self.config_path)
        self.push_screen(
            ConfirmScreen(
                f"Parar e remover os containers de '{label}'?",
                confirm_label="Confirmar Down",
            ),
            self._on_down_confirmed,
        )

    def _on_down_confirmed(self, confirmed: bool | None) -> None:
        if confirmed:
            self._run_down()

    def _confirm_prune(self) -> None:
        if self._busy or not self._has_app():
            return
        self.push_screen(
            ConfirmScreen(
                "Remover imagens antigas fora da ativa e do histórico de rollback?",
                confirm_label="Limpar imagens",
            ),
            self._on_prune_confirmed,
        )

    def _on_prune_confirmed(self, confirmed: bool | None) -> None:
        if confirmed:
            self._run_prune()

    @work(thread=True)
    def _run_deploy(self) -> None:
        path = self.config_path
        if path is None:
            return
        self.call_from_thread(self._set_busy, True)
        self.call_from_thread(self._log, "[bold cyan]Iniciando deploy...[/bold cyan]")
        try:
            record = deploy_app(
                path,
                on_progress=lambda msg: self.call_from_thread(self._log, msg),
            )
        except (
            DeployError,
            DockerException,
            ValidationError,
            FileNotFoundError,
            TypeError,
            ValueError,
        ) as exc:
            self.call_from_thread(self._log, f"[red]Erro no deploy:[/red] {exc}")
        else:
            self.call_from_thread(
                self._log,
                f"[green]Deploy concluído:[/green] {record.container_name} "
                f"({record.image_tag}) em http://127.0.0.1:{record.port}",
            )
            self._refresh_status()
            self.call_from_thread(self._refresh_caddy)
        finally:
            self.call_from_thread(self._set_busy, False)

    def _start_deploy_ssh(self) -> None:
        if self._busy or not self._has_app():
            return
        target_spec = self.query_one("#ssh-target", Input).value.strip()
        raw_port = self.query_one("#ssh-port", Input).value.strip()
        if not target_spec:
            self.notify("Informe usuario@servidor ou host.", severity="warning")
            return
        try:
            ssh_port = int(raw_port) if raw_port else 22
        except ValueError:
            self.notify("Porta SSH inválida.", severity="error")
            return
        self._run_deploy_ssh(target_spec, ssh_port)

    @work(thread=True)
    def _run_deploy_ssh(self, target_spec: str, ssh_port: int) -> None:
        path = self.config_path
        if path is None:
            return
        self.call_from_thread(self._set_busy, True)
        self.call_from_thread(
            self._log, f"[bold cyan]Iniciando deploy SSH em {target_spec}...[/bold cyan]"
        )
        try:
            res = deploy_remote(
                path,
                target_spec=target_spec,
                ssh_port=ssh_port,
                on_progress=lambda msg: self.call_from_thread(self._log, msg),
            )
        except (
            DeployError,
            ValidationError,
            FileNotFoundError,
            TypeError,
            ValueError,
        ) as exc:
            self.call_from_thread(self._log, f"[red]Erro no deploy SSH:[/red] {exc}")
        else:
            self.call_from_thread(
                self._log,
                f"[green]Deploy remoto concluído:[/green] {res.container_name} "
                f"({res.image_tag}) em {res.target} (porta {res.port})",
            )
        finally:
            self.call_from_thread(self._set_busy, False)

    @work(thread=True)
    def _run_rollback(self) -> None:
        path = self.config_path
        if path is None:
            return
        self.call_from_thread(self._set_busy, True)
        self.call_from_thread(
            self._log, "[bold yellow]Iniciando rollback...[/bold yellow]"
        )
        try:
            record = rollback_app(
                path,
                on_progress=lambda msg: self.call_from_thread(self._log, msg),
            )
        except (
            DeployError,
            DockerException,
            ValidationError,
            FileNotFoundError,
            TypeError,
            ValueError,
        ) as exc:
            self.call_from_thread(self._log, f"[red]Erro no rollback:[/red] {exc}")
        else:
            self.call_from_thread(
                self._log,
                f"[green]Rollback concluído:[/green] {record.container_name} "
                f"({record.image_tag}) em http://127.0.0.1:{record.port}",
            )
            self._refresh_status()
            self.call_from_thread(self._refresh_caddy)
        finally:
            self.call_from_thread(self._set_busy, False)

    @work(thread=True)
    def _run_down(self) -> None:
        path = self.config_path
        if path is None:
            return
        self.call_from_thread(self._set_busy, True)
        self.call_from_thread(self._log, "[bold red]Executando down...[/bold red]")
        try:
            app_name, removed = down_app(path)
        except (
            DockerException,
            ValidationError,
            FileNotFoundError,
            TypeError,
            ValueError,
        ) as exc:
            self.call_from_thread(self._log, f"[red]Erro no down:[/red] {exc}")
        else:
            if removed:
                self.call_from_thread(
                    self._log, f"[green]Parado e removido:[/green] {app_name}"
                )
            else:
                self.call_from_thread(
                    self._log, f"[yellow]Nenhum container ativo:[/yellow] {app_name}"
                )
            self._refresh_status()
        finally:
            self.call_from_thread(self._set_busy, False)

    @work(thread=True)
    def _run_prune(self) -> None:
        path = self.config_path
        if path is None:
            return
        self.call_from_thread(self._set_busy, True)
        self.call_from_thread(
            self._log, "[bold cyan]Limpando imagens antigas...[/bold cyan]"
        )
        try:
            result = prune_old_images(path)
        except (ValidationError, FileNotFoundError, TypeError, ValueError) as exc:
            self.call_from_thread(self._log, f"[red]Erro no prune:[/red] {exc}")
        else:
            if result.removed:
                self.call_from_thread(
                    self._log,
                    f"[green]Removidas ({len(result.removed)}):[/green] "
                    + ", ".join(result.removed),
                )
            else:
                self.call_from_thread(
                    self._log, "[yellow]Nenhuma imagem antiga para remover.[/yellow]"
                )
            for warning in result.warnings:
                self.call_from_thread(self._log, f"[yellow]Aviso:[/yellow] {warning}")
        finally:
            self.call_from_thread(self._set_busy, False)

    def _save_secret(self) -> None:
        if not self._has_app():
            return
        assert self.config_path is not None
        name_input = self.query_one("#secret-name", Input)
        value_input = self.query_one("#secret-value", Input)
        name = name_input.value.strip()
        value = value_input.value

        try:
            add_secret(self.config_path, name, value)
        except (FileNotFoundError, TypeError, ValueError) as exc:
            self.notify(f"Erro: {exc}", severity="error")
            return

        name_input.value = ""
        value_input.value = ""
        self._refresh_secrets()
        self.notify(f"Segredo salvo: {name}")

    def _remove_selected_secret(self) -> None:
        if not self._has_app():
            return
        assert self.config_path is not None
        table = self.query_one("#secrets-table", DataTable)
        if table.row_count == 0:
            return
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        name = str(table.get_row(row_key)[0])
        try:
            removed = remove_secret(self.config_path, name)
        except (FileNotFoundError, TypeError, ValueError) as exc:
            self.notify(f"Erro: {exc}", severity="error")
            return

        if removed:
            self._refresh_secrets()
            self.notify(f"Segredo removido: {name}")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        handlers = {
            "btn-app-add": self._add_app_from_input,
            "btn-app-rm": self._remove_current_app,
            "btn-refresh-status": self._refresh_status,
            "btn-deploy": self.action_deploy,
            "btn-deploy-ssh": self._start_deploy_ssh,
            "btn-rollback": self.action_rollback,
            "btn-down": self._confirm_down,
            "btn-prune": self._confirm_prune,
            "btn-logs-refresh": self._refresh_logs,
            "btn-logs-follow": self._toggle_follow_logs,
            "btn-logs-clear": self._clear_logs,
            "btn-secret-save": self._save_secret,
            "btn-secret-rm": self._remove_selected_secret,
            "btn-refresh-metrics": self._refresh_metrics,
            "btn-refresh-caddy": self._refresh_caddy,
            "btn-save-caddy": self._save_caddy_worker,
            "btn-reload-caddy": self._reload_caddy_worker,
        }
        handler = handlers.get(event.button.id or "")
        if handler is not None:
            handler()

    def on_unmount(self) -> None:
        self._follow_stop.set()


def run_tui(config_path: Path | None = None) -> None:
    DocklineTUI(config_path).run()
