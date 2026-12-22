from pathlib import Path

import pytest

from dockline.core.registry import add_app, list_apps, remove_app


def test_registry_add_list_remove(tmp_path: Path) -> None:
    reg_file = tmp_path / "registry" / "apps.json"
    app_a = tmp_path / "a" / "app.yaml"
    app_b = tmp_path / "b" / "app.yaml"
    app_a.parent.mkdir(parents=True)
    app_b.parent.mkdir(parents=True)
    app_a.write_text("version: 1\n", encoding="utf-8")
    app_b.write_text("version: 1\n", encoding="utf-8")

    assert list_apps(reg_file) == []

    added_a = add_app(app_a, reg_file)
    # Adicionar o mesmo app novamente não duplica
    add_app(app_a, reg_file)
    add_app(app_b, reg_file)

    assert list_apps(reg_file) == [added_a, app_b.resolve()]

    assert remove_app(app_a, reg_file) is True
    assert remove_app(app_a, reg_file) is False
    assert list_apps(reg_file) == [app_b.resolve()]


def test_registry_valida_caminho(tmp_path: Path) -> None:
    reg_file = tmp_path / "apps.json"

    with pytest.raises(FileNotFoundError):
        add_app(tmp_path / "nao-existe.yaml", reg_file)

    with pytest.raises(ValueError):
        add_app(tmp_path, reg_file)
