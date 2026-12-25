#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [[ -x ".venv/bin/python" ]]; then
    PYTHON_BIN=".venv/bin/python"
fi

PYINSTALLER_BIN="${PYINSTALLER_BIN:-pyinstaller}"
if [[ -x ".venv/bin/pyinstaller" ]]; then
    PYINSTALLER_BIN=".venv/bin/pyinstaller"
fi

# Lê a versão diretamente de pyproject.toml para manter o pacote alinhado ao projeto
VERSION="$("$PYTHON_BIN" -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')"
PKG_NAME="dockline_${VERSION}_amd64"
PKG_ROOT="build/deb/${PKG_NAME}"

echo "Construindo Dockline Desktop v${VERSION}..."

rm -rf build dist
mkdir -p dist

"$PYINSTALLER_BIN" \
    --noconfirm \
    --clean \
    --onedir \
    --windowed \
    --name dockline-desktop \
    --collect-all customtkinter \
    --distpath dist/pyinstaller \
    --workpath build/pyinstaller \
    --specpath build \
    scripts/desktop_entry.py

(
    cd agent
    go build -o ../dist/dockline-agent .
)

mkdir -p \
    "${PKG_ROOT}/DEBIAN" \
    "${PKG_ROOT}/opt/dockline-desktop" \
    "${PKG_ROOT}/usr/bin" \
    "${PKG_ROOT}/usr/share/applications"

cp -a dist/pyinstaller/dockline-desktop/. "${PKG_ROOT}/opt/dockline-desktop/"
install -m 0755 dist/dockline-agent "${PKG_ROOT}/usr/bin/dockline-agent"
install -m 0644 packaging/dockline.desktop "${PKG_ROOT}/usr/share/applications/dockline.desktop"

cat > "${PKG_ROOT}/usr/bin/dockline-desktop" <<'EOF'
#!/usr/bin/env bash
exec /opt/dockline-desktop/dockline-desktop "$@"
EOF
chmod 0755 "${PKG_ROOT}/usr/bin/dockline-desktop"

cat > "${PKG_ROOT}/DEBIAN/control" <<EOF
Package: dockline
Version: ${VERSION}
Section: devel
Priority: optional
Architecture: amd64
Maintainer: Dockline Maintainers <maintainers@dockline.local>
Depends: libc6
Description: Orquestrador self-hosted de deploys zero-downtime e observabilidade
 Pacote desktop nativo (CustomTkinter) e agente coletor em Go para gerenciar
 aplicações containerizadas com deploy blue-green, rollback, segredos, Caddy e SSH.
EOF

dpkg-deb --build --root-owner-group "${PKG_ROOT}" "dist/${PKG_NAME}.deb"
echo "Pacote gerado: dist/${PKG_NAME}.deb"
