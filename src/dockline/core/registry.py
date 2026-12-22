from __future__ import annotations

import json
from pathlib import Path


def default_registry_path() -> Path:
    return Path.home() / ".dockline" / "apps.json"


def _resolve_registry(registry_path: Path | None) -> Path:
    return registry_path if registry_path is not None else default_registry_path()


def list_apps(registry_path: Path | None = None) -> list[Path]:
    path = _resolve_registry(registry_path)
    if not path.exists():
        return []

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return []
    return [Path(item) for item in raw if isinstance(item, str) and item.strip()]


def _save_apps(apps: list[Path], registry_path: Path | None) -> None:
    path = _resolve_registry(registry_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [str(item) for item in apps]
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def add_app(app_path: Path, registry_path: Path | None = None) -> Path:
    resolved = app_path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Arquivo não encontrado: {resolved}")
    if not resolved.is_file():
        raise ValueError(f"Caminho inválido (esperado arquivo app.yaml): {resolved}")

    apps = list_apps(registry_path)
    if resolved not in apps:
        apps.append(resolved)
        _save_apps(apps, registry_path)
    return resolved


def remove_app(app_path: Path, registry_path: Path | None = None) -> bool:
    resolved = app_path.resolve()
    apps = list_apps(registry_path)
    remaining = [item for item in apps if item != resolved]
    if len(remaining) == len(apps):
        return False

    _save_apps(remaining, registry_path)
    return True
