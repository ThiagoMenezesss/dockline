import json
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
