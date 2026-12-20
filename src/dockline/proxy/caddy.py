from pathlib import Path

from dockline.config.schema import DocklineConfig


def render_caddyfile(config: DocklineConfig, upstream_port: int | None = None) -> str:
    port = upstream_port if upstream_port is not None else config.app.port
    domain = config.routing.domain
    # Quando tls está desligado, força HTTP explícito para evitar erro de certificado
    site_address = domain if config.routing.tls == "auto" else f"http://{domain}"

    return (
        f"{site_address} {{\n"
        f"    reverse_proxy 127.0.0.1:{port}\n"
        f"    encode gzip\n"
        f"}}\n"
    )


def write_caddyfile(
    config: DocklineConfig,
    output_path: Path,
    upstream_port: int | None = None,
) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        render_caddyfile(config, upstream_port=upstream_port),
        encoding="utf-8",
    )
    return output_path