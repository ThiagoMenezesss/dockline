import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SSHTarget:
    host: str
    user: str = "root"
    port: int = 22
    key_path: Path | None = None

    def destination(self) -> str:
        return f"{self.user}@{self.host}"


def build_ssh_command(target: SSHTarget, remote_command: str) -> list[str]:
    cmd = [
        "ssh",
        "-p",
        str(target.port),
        # BatchMode impede o deploy de travar esperando senha interativa
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
    ]
    if target.key_path is not None:
        cmd.extend(["-i", str(target.key_path)])

    cmd.extend([target.destination(), remote_command])
    return cmd


def run_remote(
    target: SSHTarget,
    remote_command: str,
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    cmd = build_ssh_command(target, remote_command)
    return subprocess.run(cmd, text=True, capture_output=True, check=check)


def build_remote_deploy_command(
    image_tag: str,
    container_name: str,
    host_port: int,
    app_port: int,
) -> str:
    # shlex.quote protege contra injeção de comandos ao montar a string remota
    img = shlex.quote(image_tag)
    name = shlex.quote(container_name)
    mapping = shlex.quote(f"{host_port}:{app_port}")

    return (
        f"docker pull {img} && "
        f"(docker rm -f {name} || true) && "
        f"docker run -d --name {name} --restart unless-stopped -p {mapping} {img}"
    )