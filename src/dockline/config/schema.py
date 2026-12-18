from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

# Padrão seguro para nomes de containers e DNS interno no Docker/Linux
_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class AppConfig(BaseModel):
    name: str
    image: str = "./"
    port: int = Field(ge=1, le=65535)

    @field_validator("name")
    @classmethod
    def validar_nome(cls, value: str) -> str:
        if not _NAME_PATTERN.fullmatch(value):
            raise ValueError(
                "deve conter apenas letras minúsculas, números e hífen "
                "(ex.: 'minha-api')."
            )
        return value


class HealthCheckConfig(BaseModel):
    path: str = "/health"
    timeout_seconds: int = Field(default=10, ge=1, le=300)
    retries: int = Field(default=3, ge=1, le=20)

    @field_validator("path")
    @classmethod
    def validar_path(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("deve começar com '/' (ex.: '/health').")
        return value


class DeployConfig(BaseModel):
    strategy: Literal["blue-green", "rolling"] = "blue-green"
    replicas: int = Field(default=1, ge=1, le=50)
    healthcheck: HealthCheckConfig = Field(default_factory=HealthCheckConfig)
    rollback_on_fail: bool = True


class RoutingConfig(BaseModel):
    domain: str
    tls: Literal["auto", "off"] = "auto"


class AlertsConfig(BaseModel):
    webhook_url: str = ""


class DocklineConfig(BaseModel):
    version: Literal[1] = 1
    app: AppConfig
    deploy: DeployConfig = Field(default_factory=DeployConfig)
    routing: RoutingConfig
    env: dict[str, str] = Field(default_factory=dict)
    alerts: AlertsConfig = Field(default_factory=AlertsConfig)


def load_config(path: Path) -> DocklineConfig:
    if not path.exists():
        raise FileNotFoundError(f"Arquivo de configuração não encontrado: {path}")

    try:
        raw_data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Erro de sintaxe no YAML ({path}): {exc}") from exc

    if not isinstance(raw_data, dict):
        raise TypeError(
            f"O arquivo {path} precisa ter um objeto YAML na raiz (chave: valor)."
        )

    return DocklineConfig.model_validate(raw_data)