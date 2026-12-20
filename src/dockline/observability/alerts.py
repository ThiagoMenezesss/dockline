import json
import urllib.error
import urllib.request


def _build_payload(webhook_url: str, message: str) -> dict[str, str]:
    # Discord espera "content"; Slack e webhooks genéricos usam "text"
    if "discord.com/api/webhooks" in webhook_url:
        return {"content": message}
    return {"text": message}


def send_alert(webhook_url: str, message: str, timeout: int = 5) -> bool:
    if not webhook_url.strip():
        return False

    payload = json.dumps(_build_payload(webhook_url, message)).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        # Falha no alerta não deve derrubar um deploy que já funcionou
        return False