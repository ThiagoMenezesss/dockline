from pathlib import Path

from dockline.config.schema import DocklineConfig
from dockline.proxy.caddy import render_caddyfile, write_caddyfile


def _config(tls: str = "auto") -> DocklineConfig:
    return DocklineConfig.model_validate(
        {
            "version": 1,
            "app": {"name": "minha-api", "image": "./", "port": 8000},
            "routing": {"domain": "api.exemplo.com", "tls": tls},
        }
    )


def test_render_caddyfile_tls_auto_e_off() -> None:
    auto_cfg = render_caddyfile(_config("auto"))
    assert auto_cfg.startswith("api.exemplo.com {")
    assert "reverse_proxy 127.0.0.1:8000" in auto_cfg
    assert "encode gzip" in auto_cfg

    http_cfg = render_caddyfile(_config("off"), upstream_port=18000)
    assert http_cfg.startswith("http://api.exemplo.com {")
    assert "reverse_proxy 127.0.0.1:18000" in http_cfg


def test_write_caddyfile(tmp_path: Path) -> None:
    output = tmp_path / "proxy" / "Caddyfile"
    write_caddyfile(_config("auto"), output)

    assert output.exists()
    assert "api.exemplo.com" in output.read_text(encoding="utf-8")