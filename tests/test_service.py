import json
import subprocess
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from docker.errors import DockerException, NotFound
from typer.testing import CliRunner

from dockline import __version__
from dockline.cli import app
from dockline.core import service
from dockline.core.state import DeploymentRecord, load_state, now_iso, save_state

runner = CliRunner()

_SAMPLE_YAML = """version: 1
app:
  name: minha-api
  image: minha-api:v1
  port: 8000
routing:
  domain: api.exemplo.com
  tls: auto
alerts:
  webhook_url: https://example.com/hook
"""


def _write_config(tmp_path: Path, content: str = _SAMPLE_YAML) -> Path:
    cfg = tmp_path / "app.yaml"
    cfg.write_text(content, encoding="utf-8")
    return cfg


def test_get_status_sem_deploy_e_com_docker_offline(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)

    info = service.get_status(cfg)
    assert info.state.active is None
    assert info.running is None
    assert info.docker_error is None

    state = info.state
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:v1",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    with patch.object(service, "get_client", side_effect=DockerException("daemon off")):
        offline = service.get_status(cfg)
    assert offline.running is None
    assert offline.docker_error is not None

    with (
        patch.object(service, "get_client", return_value=MagicMock()),
        patch.object(service, "container_is_running", return_value=True),
    ):
        online = service.get_status(cfg)
    assert online.running is True
    assert online.docker_error is None


def test_deploy_app_sucesso_e_falha_healthcheck(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    progress: list[str] = []

    with (
        patch.object(service, "get_client", return_value=MagicMock()),
        patch.object(service, "prepare_image", return_value="minha-api:v2"),
        patch.object(service, "run_slot"),
        patch.object(service, "stop_container", return_value=True),
        patch.object(service, "wait_for_healthcheck", return_value=True),
        patch.object(service, "send_alert") as mock_alert,
    ):
        record = service.deploy_app(cfg, on_progress=progress.append)

    assert record.slot == "blue"
    assert record.container_name == "minha-api-blue"
    assert record.image_tag == "minha-api:v2"
    assert load_state(tmp_path, "minha-api").active == record
    assert progress
    mock_alert.assert_called_once()

    with (
        patch.object(service, "get_client", return_value=MagicMock()),
        patch.object(service, "prepare_image", return_value="minha-api:v3"),
        patch.object(service, "run_slot"),
        patch.object(service, "stop_container", return_value=True),
        patch.object(service, "wait_for_healthcheck", return_value=False),
        patch.object(service, "send_alert") as mock_fail_alert,
        pytest.raises(service.DeployError, match="Healthcheck falhou"),
    ):
        service.deploy_app(cfg)

    mock_fail_alert.assert_called_once()
    # Deploy com falha não deve substituir o slot ativo
    assert load_state(tmp_path, "minha-api").active == record


def test_rollback_app_sem_historico_e_com_historico(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)

    with pytest.raises(service.DeployError, match="Nenhuma versão anterior"):
        service.rollback_app(cfg)

    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:v1",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    state.record_deploy(
        DeploymentRecord(
            slot="green",
            container_name="minha-api-green",
            image_tag="minha-api:v2",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    with (
        patch.object(service, "get_client", return_value=MagicMock()),
        patch.object(service, "run_slot"),
        patch.object(service, "stop_container", return_value=True),
        patch.object(service, "wait_for_healthcheck", return_value=True),
        patch.object(service, "send_alert") as mock_alert,
    ):
        record = service.rollback_app(cfg)

    assert record.image_tag == "minha-api:v1"
    assert record.slot == "blue"
    mock_alert.assert_called_once()


def test_down_app_remove_container(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:v1",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    with (
        patch.object(service, "get_client", return_value=MagicMock()),
        patch.object(service, "stop_container", side_effect=[True, False]),
    ):
        app_name, removed = service.down_app(cfg)

    assert app_name == "minha-api"
    assert removed is True


def test_secrets_nao_expoe_valores(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    assert service.list_secret_names(cfg) == []

    with pytest.raises(ValueError):
        service.add_secret(cfg, "   ", "valor")

    service.add_secret(cfg, "DB_PASS", "super-secreto")
    service.add_secret(cfg, "API_KEY", "tok-123")

    names = service.list_secret_names(cfg)
    assert names == ["API_KEY", "DB_PASS"]
    assert "super-secreto" not in names
    assert "tok-123" not in names

    assert service.remove_secret(cfg, "DB_PASS") is True
    assert service.remove_secret(cfg, "NAO_EXISTE") is False
    assert service.list_secret_names(cfg) == ["API_KEY"]


def test_preview_caddyfile(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    preview = service.preview_caddyfile(cfg)
    assert "api.exemplo.com" in preview
    assert "reverse_proxy 127.0.0.1:8000" in preview

    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:v1",
            port=8088,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    preview_active = service.preview_caddyfile(cfg)
    assert "reverse_proxy 127.0.0.1:8088" in preview_active


def test_fetch_agent_metrics_online_e_offline() -> None:
    payload = {
        "hostname": "vps-1",
        "num_cpu": 4,
        "load_1m": 0.25,
        "load_5m": 0.20,
        "load_15m": 0.15,
        "mem_total_mb": 8192,
        "mem_used_mb": 2048,
        "uptime_seconds": 3600.5,
        "collected_at": "2026-12-21T21:00:00Z",
    }
    resp = MagicMock()
    resp.__enter__.return_value = resp
    resp.read.return_value = json.dumps(payload).encode("utf-8")

    with patch.object(service.urllib.request, "urlopen", return_value=resp):
        metrics = service.fetch_agent_metrics()

    assert metrics.online is True
    assert metrics.hostname == "vps-1"
    assert metrics.num_cpu == 4
    assert metrics.mem_used_mb == 2048

    with patch.object(
        service.urllib.request,
        "urlopen",
        side_effect=urllib.error.URLError("connection refused"),
    ):
        offline = service.fetch_agent_metrics()

    assert offline.online is False
    assert offline.error is not None


def test_cli_extras_ausentes_mostram_instrucao(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "textual", None)
    res_tui = runner.invoke(app, ["tui"])
    assert res_tui.exit_code == 1
    assert 'pip install -e ".[tui]"' in res_tui.stdout

    monkeypatch.setitem(sys.modules, "customtkinter", None)
    res_desktop = runner.invoke(app, ["desktop"])
    assert res_desktop.exit_code == 1
    assert 'pip install -e ".[desktop]"' in res_desktop.stdout


def test_cli_version() -> None:
    res = runner.invoke(app, ["--version"])
    assert res.exit_code == 0
    assert f"dockline {__version__}" in res.stdout


def test_fetch_e_stream_container_logs(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    empty = service.fetch_container_logs(cfg)
    assert empty.error is not None
    assert "Nenhum deploy" in empty.error

    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:v1",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    container = MagicMock()
    container.logs.side_effect = [
        b"linha 1\nlinha 2\n",
        iter([b"stream 1\n", b"stream 2\n"]),
    ]
    client = MagicMock()
    client.containers.get.return_value = container

    with patch.object(service, "get_client", return_value=client):
        result = service.fetch_container_logs(cfg, tail=20)
        streamed = list(service.stream_container_logs(cfg, tail=5))

    assert result.error is None
    assert result.lines == ["linha 1", "linha 2"]
    assert streamed == ["stream 1", "stream 2"]

    client.containers.get.side_effect = NotFound("gone")
    with patch.object(service, "get_client", return_value=client):
        missing = service.fetch_container_logs(cfg)
    assert missing.error is not None

    with patch.object(service, "get_client", side_effect=DockerException("off")):
        offline = service.fetch_container_logs(cfg)
    assert offline.error is not None


def test_fetch_container_stats(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:v1",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    container = MagicMock()
    container.status = "running"
    container.stats.return_value = {
        "cpu_stats": {
            "cpu_usage": {"total_usage": 200_000_000},
            "system_cpu_usage": 1_000_000_000,
            "online_cpus": 2,
        },
        "precpu_stats": {
            "cpu_usage": {"total_usage": 100_000_000},
            "system_cpu_usage": 600_000_000,
        },
        "memory_stats": {
            "usage": 128 * 1024 * 1024,
            "limit": 512 * 1024 * 1024,
        },
    }
    client = MagicMock()
    client.containers.get.return_value = container

    with patch.object(service, "get_client", return_value=client):
        stats = service.fetch_container_stats(cfg)

    assert stats.available is True
    assert stats.container_name == "minha-api-blue"
    assert stats.cpu_percent == pytest.approx(50.0)
    assert stats.mem_used_mb == pytest.approx(128.0)
    assert stats.mem_limit_mb == pytest.approx(512.0)
    assert stats.mem_percent == pytest.approx(25.0)

    container.status = "exited"
    with patch.object(service, "get_client", return_value=client):
        stopped = service.fetch_container_stats(cfg)
    assert stopped.available is False

    with patch.object(service, "get_client", side_effect=DockerException("off")):
        offline = service.fetch_container_stats(cfg)
    assert offline.available is False


def test_prune_old_images_protege_ativa_e_historico(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="blue",
            container_name="minha-api-blue",
            image_tag="minha-api:20260101000001",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    state.record_deploy(
        DeploymentRecord(
            slot="green",
            container_name="minha-api-green",
            image_tag="minha-api:20260101000002",
            port=8000,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    def _img(tag: str) -> MagicMock:
        m = MagicMock()
        m.tags = [tag]
        return m

    client = MagicMock()
    client.images.list.return_value = [
        _img("minha-api:20260101000004"),
        _img("minha-api:20260101000003"),
        _img("minha-api:20260101000002"),  # ativa
        _img("minha-api:20260101000001"),  # histórico
        _img("minha-api:20260101000000"),  # antiga -> remover
        _img("minha-api:20251231235959"),  # antiga -> erro simulado
        _img("outro-app:20250101000000"),  # outro app -> ignorar
    ]

    def _remove(image: str) -> None:
        if image == "minha-api:20251231235959":
            raise DockerException("image in use")

    client.images.remove.side_effect = _remove

    with patch.object(service, "get_client", return_value=client):
        result = service.prune_old_images(cfg, keep=1)

    assert result.removed == ["minha-api:20260101000003", "minha-api:20260101000000"]
    assert len(result.warnings) == 1
    assert "minha-api:20251231235959" in result.warnings[0]

    removed_calls = [call.kwargs["image"] for call in client.images.remove.call_args_list]
    assert "minha-api:20260101000004" not in removed_calls
    assert "minha-api:20260101000002" not in removed_calls
    assert "minha-api:20260101000001" not in removed_calls
    assert "outro-app:20250101000000" not in removed_calls


def test_write_app_caddyfile(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)

    default_out = service.write_app_caddyfile(cfg)
    assert default_out == tmp_path / ".dockline" / "Caddyfile"
    assert "reverse_proxy 127.0.0.1:8000" in default_out.read_text(encoding="utf-8")

    state = load_state(tmp_path, "minha-api")
    state.record_deploy(
        DeploymentRecord(
            slot="green",
            container_name="minha-api-green",
            image_tag="minha-api:v2",
            port=8091,
            deployed_at=now_iso(),
        )
    )
    save_state(tmp_path, state)

    active_out = service.write_app_caddyfile(cfg)
    assert "reverse_proxy 127.0.0.1:8091" in active_out.read_text(encoding="utf-8")

    custom_path = tmp_path / "custom" / "Caddyfile"
    custom_out = service.write_app_caddyfile(
        cfg, output_path=custom_path, upstream_port=9999
    )
    assert custom_out == custom_path
    assert "reverse_proxy 127.0.0.1:9999" in custom_out.read_text(encoding="utf-8")


def test_reload_caddy_com_e_sem_binario(tmp_path: Path) -> None:
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text("api.exemplo.com {\n}\n", encoding="utf-8")

    with patch.object(service.shutil, "which", return_value=None):
        missing = service.reload_caddy(caddyfile)
    assert missing.ok is False
    assert missing.available is False
    assert "caddy" in missing.message.lower()

    ok_proc = subprocess.CompletedProcess(
        args=["caddy", "reload"], returncode=0, stdout="", stderr=""
    )
    with (
        patch.object(service.shutil, "which", return_value="/usr/bin/caddy"),
        patch.object(service.subprocess, "run", return_value=ok_proc) as mock_run,
    ):
        ok_res = service.reload_caddy(caddyfile)
    assert ok_res.ok is True
    assert ok_res.available is True
    mock_run.assert_called_once()
    assert mock_run.call_args.args[0] == [
        "/usr/bin/caddy",
        "reload",
        "--config",
        str(caddyfile),
    ]

    fail_proc = subprocess.CompletedProcess(
        args=["caddy", "reload"],
        returncode=1,
        stdout="",
        stderr="admin endpoint unreachable",
    )
    with (
        patch.object(service.shutil, "which", return_value="/usr/bin/caddy"),
        patch.object(service.subprocess, "run", return_value=fail_proc),
    ):
        fail_res = service.reload_caddy(caddyfile)
    assert fail_res.ok is False
    assert fail_res.available is True
    assert "admin endpoint unreachable" in fail_res.message

    with (
        patch.object(service.shutil, "which", return_value="/usr/bin/caddy"),
        patch.object(
            service.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="caddy", timeout=15),
        ),
    ):
        timeout_res = service.reload_caddy(caddyfile)
    assert timeout_res.ok is False
    assert timeout_res.available is True
    assert "timeout" in timeout_res.message.lower()


def test_deploy_remote_parsing_sucesso_e_erro(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    progress: list[str] = []

    with pytest.raises(service.DeployError, match="Destino SSH inválido"):
        service.deploy_remote(cfg, "   ")
    with pytest.raises(service.DeployError, match="Destino SSH inválido"):
        service.deploy_remote(cfg, "@host")
    with pytest.raises(service.DeployError, match="Destino SSH inválido"):
        service.deploy_remote(cfg, "user@")
    with pytest.raises(service.DeployError, match="Porta SSH inválida"):
        service.deploy_remote(cfg, "ubuntu@10.0.0.1", ssh_port=70000)

    ok_proc = subprocess.CompletedProcess(
        args=["ssh"], returncode=0, stdout="cid123\n", stderr=""
    )
    with patch.object(service, "run_remote", return_value=ok_proc) as mock_ssh:
        res = service.deploy_remote(
            cfg,
            "ubuntu@192.168.1.10",
            ssh_port=2222,
            remote_dir="/srv/app",
            on_progress=progress.append,
        )

    assert res.target == "ubuntu@192.168.1.10:2222"
    assert res.image_tag == "minha-api:v1"
    assert res.container_name == "minha-api"
    assert res.port == 8000
    assert res.output == "cid123"
    assert progress
    target_arg, cmd_arg = mock_ssh.call_args.args
    assert target_arg.user == "ubuntu"
    assert target_arg.host == "192.168.1.10"
    assert target_arg.port == 2222
    assert cmd_arg.startswith("cd /srv/app && ")
    assert "docker pull minha-api:v1" in cmd_arg

    with patch.object(service, "run_remote", return_value=ok_proc) as mock_root:
        service.deploy_remote(cfg, "192.168.1.20")
    assert mock_root.call_args.args[0].user == "root"
    assert mock_root.call_args.args[0].host == "192.168.1.20"

    err = subprocess.CalledProcessError(
        returncode=255, cmd=["ssh"], stderr="Connection refused"
    )
    with (
        patch.object(service, "run_remote", side_effect=err),
        pytest.raises(service.DeployError, match="Connection refused"),
    ):
        service.deploy_remote(cfg, "ubuntu@192.168.1.10")

    with (
        patch.object(service, "run_remote", side_effect=FileNotFoundError()),
        pytest.raises(service.DeployError, match="ssh"),
    ):
        service.deploy_remote(cfg, "ubuntu@192.168.1.10")


def test_cli_proxy(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)

    res_print = runner.invoke(app, ["proxy", str(cfg), "--print"])
    assert res_print.exit_code == 0
    assert "api.exemplo.com" in res_print.stdout
    assert "reverse_proxy 127.0.0.1:8000" in res_print.stdout
    assert not (tmp_path / ".dockline" / "Caddyfile").exists()

    custom_out = tmp_path / "out" / "Caddyfile"
    with patch.object(
        service.shutil, "which", return_value=None
    ):
        res_save = runner.invoke(
            app, ["proxy", str(cfg), "--output", str(custom_out), "--reload"]
        )
    assert res_save.exit_code == 0
    assert custom_out.exists()
    assert "Aviso:" in res_save.stdout

    fail_res = service.CaddyReloadResult(
        ok=False, available=True, message="Falha ao recarregar Caddy: erro"
    )
    with patch("dockline.cli.reload_caddy", return_value=fail_res):
        res_fail = runner.invoke(app, ["proxy", str(cfg), "--reload"])
    assert res_fail.exit_code == 1
    assert "Falha ao recarregar Caddy" in res_fail.stdout


def test_cli_deploy_ssh(tmp_path: Path) -> None:
    cfg = _write_config(tmp_path)
    remote_ok = service.RemoteDeployResult(
        target="ubuntu@192.168.1.10:2222",
        image_tag="minha-api:v1",
        container_name="minha-api",
        port=8000,
    )

    with patch("dockline.cli.deploy_remote", return_value=remote_ok) as mock_remote:
        res_ok = runner.invoke(
            app,
            ["deploy", str(cfg), "--ssh", "ubuntu@192.168.1.10", "--ssh-port", "2222"],
        )
    assert res_ok.exit_code == 0
    assert "Deploy remoto concluído" in res_ok.stdout
    assert mock_remote.call_args.kwargs["target_spec"] == "ubuntu@192.168.1.10"
    assert mock_remote.call_args.kwargs["ssh_port"] == 2222

    with patch(
        "dockline.cli.deploy_remote",
        side_effect=service.DeployError("Connection refused"),
    ):
        res_err = runner.invoke(
            app, ["deploy", str(cfg), "--ssh", "ubuntu@192.168.1.10"]
        )
    assert res_err.exit_code == 1
    assert "Connection refused" in res_err.stdout
