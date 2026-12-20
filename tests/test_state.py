from pathlib import Path

from dockline.core.state import (
    AppState,
    DeploymentRecord,
    load_state,
    now_iso,
    save_state,
)


def _record(slot: str, tag: str) -> DeploymentRecord:
    return DeploymentRecord(
        slot=slot,  # type: ignore[arg-type]
        container_name=f"minha-api-{slot}",
        image_tag=tag,
        port=8000,
        deployed_at=now_iso(),
    )


def test_next_slot_alterna_blue_green() -> None:
    state = AppState(app_name="minha-api")
    assert state.next_slot() == "blue"

    state.record_deploy(_record("blue", "minha-api:v1"))
    assert state.next_slot() == "green"

    state.record_deploy(_record("green", "minha-api:v2"))
    assert state.next_slot() == "blue"


def test_history_guarda_versao_anterior_e_limita_em_10() -> None:
    state = AppState(app_name="minha-api")
    assert state.previous_deploy() is None

    for i in range(15):
        slot = state.next_slot()
        state.record_deploy(_record(slot, f"minha-api:v{i}"))

    assert state.active is not None
    assert state.active.image_tag == "minha-api:v14"
    assert state.previous_deploy() is not None
    assert state.previous_deploy().image_tag == "minha-api:v13"
    assert len(state.history) == 10


def test_save_e_load_state(tmp_path: Path) -> None:
    empty = load_state(tmp_path, "minha-api")
    assert empty.active is None

    empty.record_deploy(_record("blue", "minha-api:v1"))
    save_state(tmp_path, empty)

    reloaded = load_state(tmp_path, "minha-api")
    assert reloaded.active is not None
    assert reloaded.active.container_name == "minha-api-blue"
    assert reloaded.active.image_tag == "minha-api:v1"