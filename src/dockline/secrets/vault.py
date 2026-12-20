import json
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

_SECRETS_DIR = ".dockline"
_KEY_FILE = "master.key"
_SECRETS_FILE = "secrets.enc"
_KEY_ENV_VAR = "DOCKLINE_MASTER_KEY"


def _key_path(base_dir: Path) -> Path:
    return base_dir / _SECRETS_DIR / _KEY_FILE


def _secrets_path(base_dir: Path) -> Path:
    return base_dir / _SECRETS_DIR / _SECRETS_FILE


def load_key(base_dir: Path) -> bytes | None:
    # Em CI/CD ou servidor, a chave costuma vir por variável de ambiente
    env_key = os.getenv(_KEY_ENV_VAR)
    if env_key:
        return env_key.encode("utf-8")

    path = _key_path(base_dir)
    if not path.exists():
        return None
    return path.read_bytes().strip()


def get_or_create_key(base_dir: Path) -> bytes:
    existing = load_key(base_dir)
    if existing is not None:
        return existing

    path = _key_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    path.write_bytes(key)
    # Permissão 600: apenas o usuário dono do arquivo pode ler/escrever
    path.chmod(0o600)
    return key


def load_secrets(base_dir: Path) -> dict[str, str]:
    path = _secrets_path(base_dir)
    if not path.exists():
        return {}

    key = load_key(base_dir)
    if key is None:
        raise FileNotFoundError(
            f"Chave não encontrada. Defina {_KEY_ENV_VAR} ou mantenha {_key_path(base_dir)}."
        )

    try:
        decrypted = Fernet(key).decrypt(path.read_bytes())
    except InvalidToken as exc:
        raise ValueError("Chave inválida ou arquivo de segredos corrompido.") from exc

    data = json.loads(decrypted.decode("utf-8"))
    if not isinstance(data, dict):
        raise TypeError("O cofre de segredos precisa conter um dicionário JSON.")
    return {str(k): str(v) for k, v in data.items()}


def _save_secrets(base_dir: Path, secrets: dict[str, str]) -> None:
    key = get_or_create_key(base_dir)
    payload = json.dumps(secrets, ensure_ascii=False).encode("utf-8")
    encrypted = Fernet(key).encrypt(payload)
    path = _secrets_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encrypted)


def set_secret(base_dir: Path, name: str, value: str) -> None:
    secrets = load_secrets(base_dir)
    secrets[name] = value
    _save_secrets(base_dir, secrets)


def delete_secret(base_dir: Path, name: str) -> bool:
    secrets = load_secrets(base_dir)
    if name not in secrets:
        return False

    del secrets[name]
    _save_secrets(base_dir, secrets)
    return True