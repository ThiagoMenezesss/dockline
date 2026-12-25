import sys
from pathlib import Path

from dockline.core.registry import list_apps
from dockline.desktop.app import run_desktop


def main() -> None:
    if len(sys.argv) > 1:
        config_path: Path | None = Path(sys.argv[1])
    else:
        registered = list_apps()
        config_path = registered[0] if registered else None

    run_desktop(config_path)


if __name__ == "__main__":
    main()
