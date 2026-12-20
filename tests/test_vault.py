from pathlib import Path

import pytest

from dockline.secrets.vault import delete_secret, load_secrets, set_secret


def test_set_load_e_delete_secret(tmp_path: Path) -> None:
    assert load_secrets(tmp_path) == {}

    set_secret(tmp_path, "DB_PASSWORD", "segredo123")
    set_secret(tmp_path, "API_TOKEN", "tok_abc")

    # Confirma que o arquivo em disco não guarda o valor em texto puro
    raw = (tmp_path / ".dockline" / "secrets.enc").read_text(encoding="utf-8")
    assert "segredo123" not in raw
    assert "tok_abc" not in raw

    secrets = load_secrets(tmp_path)
    assert secrets == {"DB_PASSWORD": "segredo123", "API_TOKEN": "tok_abc"}

    assert delete_secret(tmp_path, "DB_PASSWORD") is True
    assert delete_secret(tmp_path, "INEXISTENTE") is False
    assert load_secrets(tmp_path) == {"API_TOKEN": "tok_abc"}


def test_chave_errada_rejeita_leitura(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_secret(tmp_path, "DB_PASSWORD", "segredo123")
    monkeypatch.setenv(
        "DOCKLINE_MASTER_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    )

    with pytest.raises(ValueError):
        load_secrets(tmp_path)


def test_sem_chave_lanca_erro(tmp_path: Path) -> None:
    set_secret(tmp_path, "DB_PASSWORD", "segredo123")
    (tmp_path / ".dockline" / "master.key").unlink()

    with pytest.raises(FileNotFoundError):
        load_secrets(tmp_path)