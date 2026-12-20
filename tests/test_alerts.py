import urllib.error
from unittest.mock import MagicMock, patch

from dockline.observability.alerts import _build_payload, send_alert


def test_build_payload_discord_e_generico() -> None:
    assert _build_payload("https://discord.com/api/webhooks/1/abc", "ok") == {
        "content": "ok"
    }
    assert _build_payload("https://hooks.slack.com/services/a/b/c", "ok") == {
        "text": "ok"
    }


def test_send_alert_sem_url_retorna_false() -> None:
    assert send_alert("", "mensagem") is False
    assert send_alert("   ", "mensagem") is False


def test_send_alert_sucesso_e_falha_de_rede() -> None:
    mock_resp = MagicMock()
    mock_resp.status = 204
    mock_resp.__enter__.return_value = mock_resp

    with patch("urllib.request.urlopen", return_value=mock_resp):
        assert send_alert("https://discord.com/api/webhooks/1/abc", "ok") is True

    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
        assert send_alert("https://discord.com/api/webhooks/1/abc", "ok") is False