import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import docker
from docker.errors import NotFound
from docker.models.containers import Container

from dockline.config.schema import DocklineConfig


def get_client() -> docker.DockerClient:
    return docker.from_env()


def _is_local_path(image: str) -> bool:
    return image.startswith(("./", "../", "/")) or image == "."


def prepare_image(
    client: docker.DockerClient,
    config: DocklineConfig,
    base_dir: Path,
) -> str:
    if not _is_local_path(config.app.image):
        client.images.pull(config.app.image)
        return config.app.image

    context_path = (base_dir / config.app.image).resolve()
    # Tag por timestamp mantém imagens antigas no disco para rollback real
    version = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
    tag = f"{config.app.name}:{version}"
    client.images.build(path=str(context_path), tag=tag, rm=True)
    return tag


def stop_container(client: docker.DockerClient, name: str) -> bool:
    try:
        container = client.containers.get(name)
    except NotFound:
        return False

    container.stop(timeout=10)
    container.remove()
    return True


def container_is_running(client: docker.DockerClient, name: str) -> bool:
    try:
        container = client.containers.get(name)
    except NotFound:
        return False
    return container.status == "running"


def run_slot(
    client: docker.DockerClient,
    config: DocklineConfig,
    image_tag: str,
    container_name: str,
    host_port: int,
) -> Container:
    stop_container(client, container_name)

    app_port = config.app.port
    return client.containers.run(
        image=image_tag,
        name=container_name,
        detach=True,
        ports={f"{app_port}/tcp": host_port},
        environment=config.env,
        restart_policy={"Name": "unless-stopped"},
    )


def wait_for_healthcheck(config: DocklineConfig, host_port: int | None = None) -> bool:
    hc = config.deploy.healthcheck
    port = host_port if host_port is not None else config.app.port
    url = f"http://127.0.0.1:{port}{hc.path}"

    for attempt in range(1, hc.retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=hc.timeout_seconds) as resp:
                if 200 <= resp.status < 400:
                    return True
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass

        if attempt < hc.retries:
            time.sleep(2)

    return False