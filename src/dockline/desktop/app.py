from __future__ import annotations

import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from docker.errors import DockerException
from pydantic import ValidationError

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


class DocklineDesktop(ctk.CTk):
    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.config_path = config_path.resolve() if config_path is not None else None
        self._busy = False
        self._metrics_job: str | None = None
        self._follow_stop = threading.Event()
        self._following = False
        self._app_map: dict[str, Path] = {}

        self._update_title()
        self.geometry("980x680")
        self.minsize(780, 520)

        self._build_app_selector()

        self.tabs = ctk.CTkTabview(self)
        self.tabs.pack(fill="both", expand=True, padx=14, pady=(6, 14))

        self._build_status_tab(self.tabs.add("Status"))
        self._build_actions_tab(self.tabs.add("Ações"))
        self._build_logs_tab(self.tabs.add("Logs"))
        self._build_secrets_tab(self.tabs.add("Segredos"))
        self._build_metrics_tab(self.tabs.add("Métricas"))
        self._build_caddy_tab(self.tabs.add("Caddyfile"))

        self._reload_registry()
        self._refresh_all()
        self._schedule_metrics()

    def _update_title(self) -> None:
        label = str(self.config_path) if self.config_path is not None else "sem app"
        self.title(f"Dockline v{__version__} — {label}")

    def _build_app_selector(self) -> None:
        bar = ctk.CTkFrame(self)
        bar.pack(fill="x", padx=14, pady=(12, 4))

        ctk.CTkLabel(bar, text="App:").pack(side="left", padx=(10, 6), pady=8)
        self.app_menu = ctk.CTkOptionMenu(
            bar, values=["(nenhum)"], command=self._on_app_selected, width=320
        )
        self.app_menu.pack(side="left", fill="x", expand=True, padx=4, pady=8)

        ctk.CTkButton(bar, text="Adicionar...", width=110, command=self._add_app).pack(
            side="left", padx=4, pady=8
        )
        ctk.CTkButton(
            bar,
            text="Remover",
            width=90,
            fg_color="#c62828",
            hover_color="#8e0000",
            command=self._remove_current_app,
        ).pack(side="left", padx=(4, 10), pady=8)

    def _reload_registry(self) -> None:
        apps = list_apps()
        if self.config_path is not None and self.config_path not in apps:
            apps.insert(0, self.config_path)

        self._app_map = {f"{p.parent.name} — {p}": p for p in apps}
        if not self._app_map:
            self.app_menu.configure(values=["(nenhum)"])
            self.app_menu.set("(nenhum)")
            return

        labels = list(self._app_map.keys())
        self.app_menu.configure(values=labels)
        if self.config_path is not None:
            current_label = next(
                (lbl for lbl, p in self._app_map.items() if p == self.config_path),
                labels[0],
            )
            self.app_menu.set(current_label)
        else:
            self.app_menu.set(labels[0])

    def _on_app_selected(self, label: str) -> None:
        path = self._app_map.get(label)
        if path is not None:
            self._switch_app(path)

    def _switch_app(self, path: Path | None) -> None:
        self._stop_follow()
        self.config_path = path.resolve() if path is not None else None
        self._update_title()
        self._refresh_all()

    def _add_app(self) -> None:
        selected = filedialog.askopenfilename(
            title="Selecionar app.yaml",
            filetypes=[("YAML", "*.yaml *.yml"), ("Todos", "*.*")],
        )
        if not selected:
            return
        try:
            added = add_app(Path(selected))
        except (FileNotFoundError, ValueError) as exc:
            messagebox.showerror("Erro ao adicionar app", str(exc))
            return
        self._switch_app(added)
        self._reload_registry()

    def _remove_current_app(self) -> None:
        if self.config_path is None:
            return
        remove_app(self.config_path)
        remaining = list_apps()
        self._switch_app(remaining[0] if remaining else None)
        self._reload_registry()

    def _refresh_all(self) -> None:
        self.refresh_status()
        self.refresh_logs()
        self.refresh_secrets()
        self.refresh_metrics()
        self.refresh_caddy()

    def _build_status_tab(self, parent: ctk.CTkFrame) -> None:
        top = ctk.CTkFrame(parent)
        top.pack(fill="x", padx=10, pady=(10, 8))

        self.status_label = ctk.CTkLabel(
            top,
            text="Carregando status...",
            justify="left",
            anchor="w",
            font=ctk.CTkFont(size=14),
        )
        self.status_label.pack(side="left", fill="x", expand=True, padx=12, pady=12)

        ctk.CTkButton(top, text="Atualizar", command=self.refresh_status).pack(
            side="right", padx=12, pady=12
        )

        ctk.CTkLabel(parent, text="Histórico de deploys", anchor="w").pack(
            fill="x", padx=12, pady=(6, 2)
        )
        self.history_box = ctk.CTkTextbox(parent, font=ctk.CTkFont(family="monospace"))
        self.history_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.history_box.configure(state="disabled")

    def _build_actions_tab(self, parent: ctk.CTkFrame) -> None:
        buttons = ctk.CTkFrame(parent)
        buttons.pack(fill="x", padx=10, pady=10)

        self.btn_deploy = ctk.CTkButton(
            buttons,
            text="Deploy",
            fg_color="#2e7d32",
            hover_color="#1b5e20",
            command=self.start_deploy,
        )
        self.btn_deploy.pack(side="left", padx=8, pady=10)

        self.btn_rollback = ctk.CTkButton(
            buttons,
            text="Rollback",
            fg_color="#ed6c02",
            hover_color="#e65100",
            command=self.start_rollback,
        )
        self.btn_rollback.pack(side="left", padx=8, pady=10)

        self.btn_down = ctk.CTkButton(
            buttons,
            text="Down",
            fg_color="#c62828",
            hover_color="#8e0000",
            command=self.start_down,
        )
        self.btn_down.pack(side="left", padx=8, pady=10)

        self.btn_prune = ctk.CTkButton(
            buttons,
            text="Limpar imagens antigas",
            command=self.start_prune,
        )
        self.btn_prune.pack(side="left", padx=8, pady=10)

        ssh_frame = ctk.CTkFrame(parent)
        ssh_frame.pack(fill="x", padx=10, pady=(0, 8))
        ctk.CTkLabel(ssh_frame, text="Deploy remoto (SSH):").pack(
            side="left", padx=(10, 6), pady=8
        )
        self.ssh_target_entry = ctk.CTkEntry(
            ssh_frame, placeholder_text="usuario@servidor (ex.: ubuntu@192.168.1.10)"
        )
        self.ssh_target_entry.pack(
            side="left", fill="x", expand=True, padx=6, pady=8
        )
        self.ssh_port_entry = ctk.CTkEntry(
            ssh_frame, placeholder_text="Porta (22)", width=95
        )
        self.ssh_port_entry.pack(side="left", padx=6, pady=8)
        self.btn_deploy_ssh = ctk.CTkButton(
            ssh_frame,
            text="Deploy SSH",
            width=120,
            command=self.start_deploy_ssh,
        )
        self.btn_deploy_ssh.pack(side="left", padx=(6, 10), pady=8)

        self.actions_log = ctk.CTkTextbox(parent, font=ctk.CTkFont(family="monospace"))
        self.actions_log.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.actions_log.configure(state="disabled")

    def _build_logs_tab(self, parent: ctk.CTkFrame) -> None:
        bar = ctk.CTkFrame(parent)
        bar.pack(fill="x", padx=10, pady=(10, 6))

        ctk.CTkButton(bar, text="Atualizar", command=self.refresh_logs).pack(
            side="left", padx=8, pady=8
        )
        self.btn_logs_follow = ctk.CTkButton(
            bar,
            text="Acompanhar ao vivo",
            fg_color="#2e7d32",
            hover_color="#1b5e20",
            command=self._toggle_follow_logs,
        )
        self.btn_logs_follow.pack(side="left", padx=8, pady=8)
        ctk.CTkButton(bar, text="Limpar", command=self._clear_logs).pack(
            side="left", padx=8, pady=8
        )

        self.logs_box = ctk.CTkTextbox(parent, font=ctk.CTkFont(family="monospace"))
        self.logs_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.logs_box.configure(state="disabled")

    def _build_secrets_tab(self, parent: ctk.CTkFrame) -> None:
        ctk.CTkLabel(
            parent,
            text="Valores são armazenados criptografados e nunca exibidos.",
            anchor="w",
        ).pack(fill="x", padx=12, pady=(10, 4))

        form = ctk.CTkFrame(parent)
        form.pack(fill="x", padx=10, pady=6)

        self.secret_name_entry = ctk.CTkEntry(form, placeholder_text="Nome (ex.: API_TOKEN)")
        self.secret_name_entry.pack(side="left", fill="x", expand=True, padx=(10, 6), pady=10)

        self.secret_value_entry = ctk.CTkEntry(
            form, placeholder_text="Valor (oculto)", show="*"
        )
        self.secret_value_entry.pack(side="left", fill="x", expand=True, padx=6, pady=10)

        ctk.CTkButton(form, text="Salvar", command=self._save_secret).pack(
            side="left", padx=(6, 10), pady=10
        )

        self.secrets_frame = ctk.CTkScrollableFrame(parent, label_text="Segredos salvos")
        self.secrets_frame.pack(fill="both", expand=True, padx=10, pady=(6, 10))

    def _build_metrics_tab(self, parent: ctk.CTkFrame) -> None:
        header = ctk.CTkFrame(parent)
        header.pack(fill="x", padx=10, pady=10)

        self.metrics_label = ctk.CTkLabel(
            header,
            text="Consultando agente Go...",
            justify="left",
            anchor="w",
            font=ctk.CTkFont(size=14),
        )
        self.metrics_label.pack(side="left", fill="x", expand=True, padx=12, pady=12)

        ctk.CTkButton(header, text="Atualizar", command=self.refresh_metrics).pack(
            side="right", padx=12, pady=12
        )

        container_frame = ctk.CTkFrame(parent)
        container_frame.pack(fill="x", padx=10, pady=(0, 10))
        self.container_stats_label = ctk.CTkLabel(
            container_frame,
            text="Consultando container ativo...",
            justify="left",
            anchor="w",
            font=ctk.CTkFont(size=14),
        )
        self.container_stats_label.pack(fill="x", padx=12, pady=12)

    def _build_caddy_tab(self, parent: ctk.CTkFrame) -> None:
        bar = ctk.CTkFrame(parent)
        bar.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkButton(
            bar,
            text="Salvar Caddyfile",
            fg_color="#2e7d32",
            hover_color="#1b5e20",
            command=self.save_caddy,
        ).pack(side="left", padx=(10, 6), pady=8)
        ctk.CTkButton(
            bar,
            text="Recarregar Caddy",
            fg_color="#ed6c02",
            hover_color="#e65100",
            command=self.reload_caddy_action,
        ).pack(side="left", padx=6, pady=8)
        ctk.CTkButton(bar, text="Atualizar preview", command=self.refresh_caddy).pack(
            side="right", padx=10, pady=8
        )

        self.caddy_status_label = ctk.CTkLabel(
            parent, text="", anchor="w", justify="left"
        )
        self.caddy_status_label.pack(fill="x", padx=14, pady=(0, 4))

        self.caddy_box = ctk.CTkTextbox(parent, font=ctk.CTkFont(family="monospace"))
        self.caddy_box.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.caddy_box.configure(state="disabled")

    def _set_textbox(self, box: ctk.CTkTextbox, content: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", content)
        box.configure(state="disabled")

    def _append_box(self, box: ctk.CTkTextbox, line: str) -> None:
        box.configure(state="normal")
        box.insert("end", line + "\n")
        box.see("end")
        box.configure(state="disabled")

    def _append_log(self, line: str) -> None:
        self._append_box(self.actions_log, line)

    def _clear_logs(self) -> None:
        self._set_textbox(self.logs_box, "")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.btn_deploy.configure(state=state)
        self.btn_deploy_ssh.configure(state=state)
        self.btn_rollback.configure(state=state)
        self.btn_down.configure(state=state)
        self.btn_prune.configure(state=state)

    def _require_app(self) -> Path | None:
        if self.config_path is None:
            messagebox.showwarning(
                "Nenhum app", "Adicione ou selecione um app.yaml primeiro."
            )
            return None
        return self.config_path

    def refresh_status(self) -> None:
        path = self.config_path
        if path is None:
            self.status_label.configure(
                text="Nenhum app registrado.\nClique em 'Adicionar...' para selecionar um app.yaml."
            )
            self._set_textbox(self.history_box, "")
            return

        def _worker() -> None:
            try:
                info = get_status(path)
            except (ValidationError, FileNotFoundError, TypeError, ValueError) as exc:
                self.after(0, self.status_label.configure, {"text": f"Erro: {exc}"})
                return

            if info.state.active is None:
                text = f"{info.config.app.name} — Nenhum deploy registrado."
            else:
                active = info.state.active
                if info.docker_error is not None:
                    estado = f"Docker indisponível ({info.docker_error})"
                elif info.running:
                    estado = "running"
                else:
                    estado = "parado"
                text = (
                    f"App: {info.config.app.name}\n"
                    f"Slot ativo: {active.slot}   Container: {active.container_name}\n"
                    f"Estado: {estado}   Porta: {active.port}\n"
                    f"Imagem: {active.image_tag}\n"
                    f"Deploy em: {active.deployed_at}"
                )

            history_lines = [
                f"{rec.slot:5} | {rec.container_name} | {rec.image_tag} "
                f"| :{rec.port} | {rec.deployed_at}"
                for rec in info.state.history
            ]
            history_text = (
                "\n".join(history_lines) if history_lines else "Sem histórico anterior."
            )

            self.after(0, lambda: self.status_label.configure(text=text))
            self.after(0, self._set_textbox, self.history_box, history_text)

        threading.Thread(target=_worker, daemon=True).start()

    def refresh_logs(self) -> None:
        path = self.config_path
        if path is None:
            self._set_textbox(self.logs_box, "Selecione um app para visualizar os logs.")
            return

        def _worker() -> None:
            result = fetch_container_logs(path, tail=100)
            content = result.error if result.error is not None else "\n".join(result.lines)
            self.after(0, self._set_textbox, self.logs_box, content)

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_follow(self) -> None:
        self._follow_stop.set()
        self._following = False
        self.btn_logs_follow.configure(text="Acompanhar ao vivo")

    def _toggle_follow_logs(self) -> None:
        if self._following:
            self._stop_follow()
            return
        path = self._require_app()
        if path is None:
            return
        self._follow_stop.clear()
        self._following = True
        self.btn_logs_follow.configure(text="Parar ao vivo")

        def _worker() -> None:
            for line in stream_container_logs(path, tail=50):
                if self._follow_stop.is_set():
                    break
                self.after(0, self._append_box, self.logs_box, line)
            if not self._follow_stop.is_set():
                self.after(0, self._stop_follow)

        threading.Thread(target=_worker, daemon=True).start()

    def _run_action(self, label: str, fn: callable) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self._append_log(f"--- {label} ---")

        def _worker() -> None:
            try:
                message = fn()
            except (
                DeployError,
                DockerException,
                ValidationError,
                FileNotFoundError,
                TypeError,
                ValueError,
            ) as exc:
                self.after(0, self._append_log, f"ERRO: {exc}")
            else:
                self.after(0, self._append_log, message)
                self.after(0, self.refresh_status)
                self.after(0, self.refresh_caddy)
            finally:
                self.after(0, self._set_busy, False)

        threading.Thread(target=_worker, daemon=True).start()

    def start_deploy(self) -> None:
        path = self._require_app()
        if path is None:
            return

        def _task() -> str:
            record = deploy_app(
                path,
                on_progress=lambda msg: self.after(0, self._append_log, msg),
            )
            return (
                f"Deploy concluído: {record.container_name} "
                f"({record.image_tag}) em http://127.0.0.1:{record.port}"
            )

        self._run_action("Deploy", _task)

    def start_deploy_ssh(self) -> None:
        path = self._require_app()
        if path is None:
            return
        target_spec = self.ssh_target_entry.get().strip()
        raw_port = self.ssh_port_entry.get().strip()
        if not target_spec:
            messagebox.showwarning(
                "Destino SSH", "Informe usuario@servidor ou host."
            )
            return
        try:
            ssh_port = int(raw_port) if raw_port else 22
        except ValueError:
            messagebox.showerror("Porta SSH inválida", "Informe um número entre 1 e 65535.")
            return

        def _task() -> str:
            res = deploy_remote(
                path,
                target_spec=target_spec,
                ssh_port=ssh_port,
                on_progress=lambda msg: self.after(0, self._append_log, msg),
            )
            return (
                f"Deploy remoto concluído: {res.container_name} "
                f"({res.image_tag}) em {res.target} (porta {res.port})"
            )

        self._run_action(f"Deploy SSH ({target_spec})", _task)

    def start_rollback(self) -> None:
        path = self._require_app()
        if path is None:
            return

        def _task() -> str:
            record = rollback_app(
                path,
                on_progress=lambda msg: self.after(0, self._append_log, msg),
            )
            return (
                f"Rollback concluído: {record.container_name} "
                f"({record.image_tag}) em http://127.0.0.1:{record.port}"
            )

        self._run_action("Rollback", _task)

    def start_down(self) -> None:
        path = self._require_app()
        if path is None or self._busy:
            return
        confirmed = messagebox.askyesno(
            "Confirmar Down",
            "Parar e remover os containers ativos desta aplicação?",
        )
        if not confirmed:
            return

        def _task() -> str:
            app_name, removed = down_app(path)
            if removed:
                return f"Parado e removido: {app_name}"
            return f"Nenhum container ativo: {app_name}"

        self._run_action("Down", _task)

    def start_prune(self) -> None:
        path = self._require_app()
        if path is None or self._busy:
            return
        confirmed = messagebox.askyesno(
            "Limpar imagens antigas",
            "Remover imagens antigas fora da ativa e do histórico de rollback?",
        )
        if not confirmed:
            return

        def _task() -> str:
            result = prune_old_images(path)
            parts: list[str] = []
            if result.removed:
                parts.append(
                    f"Removidas ({len(result.removed)}): " + ", ".join(result.removed)
                )
            else:
                parts.append("Nenhuma imagem antiga para remover.")
            for warning in result.warnings:
                parts.append(f"Aviso: {warning}")
            return "\n".join(parts)

        self._run_action("Prune", _task)

    def refresh_secrets(self) -> None:
        for child in self.secrets_frame.winfo_children():
            child.destroy()

        if self.config_path is None:
            ctk.CTkLabel(self.secrets_frame, text="Nenhum app selecionado.").pack(
                anchor="w", padx=8, pady=4
            )
            return

        try:
            names = list_secret_names(self.config_path)
        except (FileNotFoundError, TypeError, ValueError) as exc:
            ctk.CTkLabel(self.secrets_frame, text=f"Erro no cofre: {exc}").pack(
                anchor="w", padx=8, pady=4
            )
            return

        if not names:
            ctk.CTkLabel(self.secrets_frame, text="Nenhum segredo salvo.").pack(
                anchor="w", padx=8, pady=4
            )
            return

        for name in names:
            row = ctk.CTkFrame(self.secrets_frame)
            row.pack(fill="x", padx=6, pady=3)
            ctk.CTkLabel(row, text=name, anchor="w").pack(
                side="left", fill="x", expand=True, padx=10, pady=6
            )
            ctk.CTkButton(
                row,
                text="Remover",
                width=90,
                fg_color="#c62828",
                hover_color="#8e0000",
                command=lambda n=name: self._delete_secret(n),
            ).pack(side="right", padx=8, pady=6)

    def _save_secret(self) -> None:
        path = self._require_app()
        if path is None:
            return
        name = self.secret_name_entry.get().strip()
        value = self.secret_value_entry.get()
        try:
            add_secret(path, name, value)
        except (FileNotFoundError, TypeError, ValueError) as exc:
            messagebox.showerror("Erro ao salvar segredo", str(exc))
            return

        self.secret_name_entry.delete(0, "end")
        self.secret_value_entry.delete(0, "end")
        self.refresh_secrets()

    def _delete_secret(self, name: str) -> None:
        path = self._require_app()
        if path is None:
            return
        try:
            remove_secret(path, name)
        except (FileNotFoundError, TypeError, ValueError) as exc:
            messagebox.showerror("Erro ao remover segredo", str(exc))
            return
        self.refresh_secrets()

    def refresh_metrics(self) -> None:
        path = self.config_path

        def _worker() -> None:
            metrics = fetch_agent_metrics()
            if not metrics.online:
                host_text = (
                    "Host (agente Go) offline (http://127.0.0.1:9100/metrics)\n"
                    f"Detalhe: {metrics.error}"
                )
            else:
                host_text = (
                    f"Host (agente Go) online — {metrics.hostname}\n"
                    f"CPUs: {metrics.num_cpu}\n"
                    f"Load (1m / 5m / 15m): {metrics.load_1m:.2f} / "
                    f"{metrics.load_5m:.2f} / {metrics.load_15m:.2f}\n"
                    f"Memória host: {metrics.mem_used_mb} MB / {metrics.mem_total_mb} MB\n"
                    f"Uptime: {metrics.uptime_seconds:.0f}s\n"
                    f"Coletado em: {metrics.collected_at}"
                )

            if path is None:
                c_text = "Container: nenhum app selecionado."
            else:
                cstats = fetch_container_stats(path)
                if not cstats.available:
                    c_text = f"Container indisponível: {cstats.error}"
                else:
                    c_text = (
                        f"Container ativo: {cstats.container_name}\n"
                        f"CPU: {cstats.cpu_percent:.2f}%\n"
                        f"Memória: {cstats.mem_used_mb:.1f} MB / "
                        f"{cstats.mem_limit_mb:.1f} MB ({cstats.mem_percent:.1f}%)"
                    )

            self.after(0, lambda: self.metrics_label.configure(text=host_text))
            self.after(0, lambda: self.container_stats_label.configure(text=c_text))

        threading.Thread(target=_worker, daemon=True).start()

    def _schedule_metrics(self) -> None:
        self.refresh_metrics()
        self._metrics_job = self.after(3000, self._schedule_metrics)

    def refresh_caddy(self) -> None:
        if self.config_path is None:
            self._set_textbox(
                self.caddy_box, "Selecione um app para visualizar o Caddyfile."
            )
            return
        try:
            content = preview_caddyfile(self.config_path)
        except (ValidationError, FileNotFoundError, TypeError, ValueError) as exc:
            content = f"Erro ao gerar Caddyfile: {exc}"
        self._set_textbox(self.caddy_box, content)

    def save_caddy(self) -> None:
        path = self._require_app()
        if path is None:
            return

        def _worker() -> None:
            try:
                saved_path = write_app_caddyfile(path)
            except (ValidationError, FileNotFoundError, TypeError, ValueError, OSError) as exc:
                msg = f"Erro ao salvar Caddyfile: {exc}"
                self.after(
                    0,
                    lambda m=msg: self.caddy_status_label.configure(text=m),
                )
                return
            ok_msg = f"Caddyfile salvo em: {saved_path}"
            self.after(
                0,
                lambda m=ok_msg: self.caddy_status_label.configure(text=m),
            )

        threading.Thread(target=_worker, daemon=True).start()

    def reload_caddy_action(self) -> None:
        path = self._require_app()
        if path is None:
            return

        def _worker() -> None:
            try:
                saved_path = write_app_caddyfile(path)
            except (ValidationError, FileNotFoundError, TypeError, ValueError, OSError) as exc:
                msg = f"Erro ao preparar Caddyfile: {exc}"
                self.after(
                    0,
                    lambda m=msg: self.caddy_status_label.configure(text=m),
                )
                return
            result = reload_caddy(saved_path)
            prefix = "" if result.ok else ("Aviso: " if not result.available else "Erro: ")
            text = f"{prefix}{result.message}"
            self.after(0, lambda m=text: self.caddy_status_label.configure(text=m))
            if not result.available:
                self.after(0, messagebox.showwarning, "Caddy não encontrado", result.message)
            elif not result.ok:
                self.after(0, messagebox.showerror, "Falha ao recarregar Caddy", result.message)

        threading.Thread(target=_worker, daemon=True).start()

    def destroy(self) -> None:
        self._follow_stop.set()
        if self._metrics_job is not None:
            self.after_cancel(self._metrics_job)
        super().destroy()


def run_desktop(config_path: Path | None = None) -> None:
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("blue")
    DocklineDesktop(config_path).mainloop()
