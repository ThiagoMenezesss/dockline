from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from dockline.cli import app
from dockline.config.schema import load_config

runner = CliRunner()

VALID_YAML = """version: 1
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
"""


def _write_yaml(tmp_path: Path, content: str) -> Path:
    file_path = tmp_path / "app.yaml"
    file_path.write_text(content, encoding="utf-8")
    return file_path


def test_load_config_valido(tmp_path: Path) -> None:
    config = load_config(_write_yaml(tmp_path, VALID_YAML))

    assert config.app.name == "minha-api"
    assert config.app.port == 8000
    assert config.deploy.strategy == "blue-green"
    assert config.routing.tls == "auto"


@pytest.mark.parametrize("nome_invalido", ["Minha API", "api_teste", "-api", ""])
def test_nome_invalido(tmp_path: Path, nome_invalido: str) -> None:
    yaml_text = VALID_YAML.replace("minha-api", nome_invalido)
    with pytest.raises(ValidationError):
        load_config(_write_yaml(tmp_path, yaml_text))


@pytest.mark.parametrize("porta_invalida", ["0", "70000"])
def test_porta_invalida(tmp_path: Path, porta_invalida: str) -> None:
    yaml_text = VALID_YAML.replace("port: 8000", f"port: {porta_invalida}")
    with pytest.raises(ValidationError):
        load_config(_write_yaml(tmp_path, yaml_text))


def test_healthcheck_sem_barra(tmp_path: Path) -> None:
    yaml_text = VALID_YAML.replace("path: /health", "path: health")
    with pytest.raises(ValidationError):
        load_config(_write_yaml(tmp_path, yaml_text))


def test_arquivo_inexistente(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "nao-existe.yaml")


def test_yaml_malformado(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        load_config(_write_yaml(tmp_path, "app: [unclosed"))


def test_cli_validate_exit_codes(tmp_path: Path) -> None:
    valid_file = _write_yaml(tmp_path, VALID_YAML)
    assert runner.invoke(app, ["validate", str(valid_file)]).exit_code == 0
    assert runner.invoke(app, ["validate", str(tmp_path / "falta.yaml")]).exit_code == 1