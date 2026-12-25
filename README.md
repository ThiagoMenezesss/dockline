# dockline

Orquestrador self-hosted de deploys zero-downtime e observabilidade para apps containerizados no Linux.

Versão: v1.4.0

## Recursos
- Deploy local blue-green com rollback, healthcheck HTTP e limpeza de imagens (prune)

- Cofre de segredos criptografados (Fernet), alertas via webhook, proxy reverso Caddy e deploy remoto via SSH

- Logs ao vivo, métricas de container e agente coletor em Go (agent/)

- Registro multi-app (~/.dockline/apps.json)

- Interfaces nativas: CLI, TUI (Textual) e Desktop (CustomTkinter)

## Instalação Desktop (Ubuntu/Debian)
```bash
sudo dpkg -i dockline_1.4.0_amd64.deb
``` 

## Desenvolvimento
```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,tui,desktop]"
```
## Comandos principais
```bash
dockline --version
dockline init
dockline validate examples/app.yaml
dockline deploy examples/hello/app.yaml
dockline deploy examples/hello/app.yaml --ssh usuario@servidor
dockline proxy examples/hello/app.yaml --reload
dockline status examples/hello/app.yaml
dockline logs examples/hello/app.yaml --follow
dockline rollback examples/hello/app.yaml
dockline prune examples/hello/app.yaml
dockline secret set DB_PASSWORD -f examples/hello/app.yaml
dockline down examples/hello/app.yaml
dockline tui
dockline desktop
```
## Testes
```bash
ruff check .
pytest -v
cd agent && go vet ./... && go build ./...
```