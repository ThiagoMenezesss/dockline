import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

Slot = Literal["blue", "green"]

_STATE_DIR = ".dockline"
_STATE_FILE = "state.json"
_MAX_HISTORY = 10


class DeploymentRecord(BaseModel):
    slot: Slot
    container_name: str
    image_tag: str
    port: int
    deployed_at: str


class AppState(BaseModel):
    app_name: str
    active: DeploymentRecord | None = None
    history: list[DeploymentRecord] = Field(default_factory=list)

    def next_slot(self) -> Slot:
        if self.active is None or self.active.slot == "green":
            return "blue"
        return "green"

    def record_deploy(self, record: DeploymentRecord) -> None:
        if self.active is not None:
            self.history.insert(0, self.active)
            # Mantém apenas os últimos deploys para evitar crescimento infinito
            del self.history[_MAX_HISTORY:]
        self.active = record

    def previous_deploy(self) -> DeploymentRecord | None:
        if not self.history:
            return None
        return self.history[0]


def _state_path(base_dir: Path) -> Path:
    return base_dir / _STATE_DIR / _STATE_FILE


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_state(base_dir: Path, app_name: str) -> AppState:
    path = _state_path(base_dir)
    if not path.exists():
        return AppState(app_name=app_name)

    data = json.loads(path.read_text(encoding="utf-8"))
    return AppState.model_validate(data)


def save_state(base_dir: Path, state: AppState) -> Path:
    path = _state_path(base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(state.model_dump_json(indent=2), encoding="utf-8")
    return path