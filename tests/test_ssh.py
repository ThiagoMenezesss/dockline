from pathlib import Path

from dockline.runtime.ssh import (
    SSHTarget,
    build_remote_deploy_command,
    build_ssh_command,
)


def test_build_ssh_command_basico_e_com_chave() -> None:
    target = SSHTarget(host="203.0.113.10", user="ubuntu", port=2222)
    cmd = build_ssh_command(target, "docker ps")

    assert cmd[:3] == ["ssh", "-p", "2222"]
    assert "BatchMode=yes" in cmd
    assert cmd[-2:] == ["ubuntu@203.0.113.10", "docker ps"]

    with_key = SSHTarget(
        host="203.0.113.10", user="ubuntu", key_path=Path("/home/user/.ssh/id_ed25519")
    )
    cmd_key = build_ssh_command(with_key, "uname -a")
    assert "-i" in cmd_key
    assert "/home/user/.ssh/id_ed25519" in cmd_key


def test_build_remote_deploy_command_protege_argumentos() -> None:
    cmd = build_remote_deploy_command("ghcr.io/user/api:v1", "hello-api", 8000, 8000)

    assert "docker pull ghcr.io/user/api:v1" in cmd
    assert "docker rm -f hello-api" in cmd
    assert "-p 8000:8000" in cmd