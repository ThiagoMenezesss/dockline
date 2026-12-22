# dockline

Orquestrador self-hosted de deploys zero-downtime e observabilidade para aplicações containerizadas em servidores Linux.

Status: v1.2 — validação declarativa, estado persistente, deploy local blue-green, rollback, cofre de segredos, alertas via webhook, gerador de Caddyfile, executor remoto via SSH, agente coletor em Go, registro multi-app, logs ao vivo, métricas por container, limpeza de imagens antigas e duas interfaces nativas (TUI com Textual e Desktop com CustomTkinter).

## O que já funciona (v1.2)
- Versão centralizada (dockline --version) exibida na CLI, TUI e Desktop

- Validação completa do arquivo declarativo app.yaml via Pydantic

- Camada de serviço compartilhada (src/dockline/core/service.py) reutilizada por CLI, TUI e Desktop

- Comandos CLI dockline init, dockline validate, dockline deploy, dockline status, dockline rollback, dockline down, dockline logs, dockline prune, dockline tui e dockline desktop

- Registro multi-app persistido em ~/.dockline/apps.json com seletor de projetos nas interfaces

- Build de imagem local com tags versionadas (ou pull de imagem pronta) e injeção de variáveis de ambiente

- Estado persistente local (.dockline/state.json) com histórico dos últimos deploys para rollback real

- Estratégia blue-green local: testa o healthcheck HTTP da versão nova em porta temporária antes de trocar o container ativo

- Logs do container ao vivo (--tail e --follow) e métricas de CPU/RAM do container ativo via Docker SDK

- Limpeza segura de imagens antigas (dockline prune), preservando a imagem ativa e o histórico de rollback

- Cofre de segredos criptografados com Fernet (.dockline/secrets.enc + master.key ou DOCKLINE_MASTER_KEY), comandos dockline secret set, list e rm e injeção automática no deploy

- Alertas automáticos via webhook (Discord, Slack ou genérico) em deploy concluído, falha de healthcheck e rollback

- Gerador de Caddyfile para proxy reverso com TLS automático ou HTTP explícito

- Executor remoto via OpenSSH nativo com BatchMode e proteção de argumentos (shlex.quote)

- Interface de terminal (TUI) com Textual: abas de Status, Ações, Logs, Segredos, Métricas e Preview do Caddyfile, com atalhos d, r e q

- App Desktop nativo com CustomTkinter: tema escuro, abas equivalentes e operações longas em threads separadas

- Agente coletor leve em Go (agent/) usando apenas standard library, expondo GET /health e GET /metrics (CPU/load, RAM e uptime lidos de /proc)

- CI multi-linguagem no GitHub Actions validando Python (ruff + pytest) e Go (go vet + go build)

## Pré-requisitos
- Python 3.11+

- Docker Engine (necessário para deploy, status, logs, métricas do container, rollback, prune e down)

- Tkinter (sudo apt install -y python3-tk no Ubuntu/Debian, apenas para o app Desktop)

- OpenSSH (para execução remota em servidores Linux)

- Go 1.26+ (apenas para compilar e rodar o agente em agent/)

## Instalação local (desenvolvimento)
```bash
python -m venv .venv
source .venv/bin/activate
```
# Base + ferramentas de desenvolvimento
```bash
pip install -e ".[dev]"

# Extras opcionais para as interfaces visuais
pip install -e ".[tui]"
pip install -e ".[desktop]"
# ou os dois de uma vez:
pip install -e ".[tui,desktop]"
```
## Uso rápido
```bash
# Mostra a versão instalada
dockline --version

# Gera um app.yaml inicial na pasta atual
dockline init

# Valida o arquivo e exibe um resumo da configuração
dockline validate examples/app.yaml

# Faz build, testa o /health e promove o slot (blue/green)
dockline deploy examples/hello/app.yaml

# Mostra slot ativo, container, estado, imagem e histórico
dockline status examples/hello/app.yaml

# Exibe ou acompanha os logs do container ativo
dockline logs examples/hello/app.yaml --tail 50
dockline logs examples/hello/app.yaml --follow

# Volta para a versão anterior registrada no histórico
dockline rollback examples/hello/app.yaml

# Remove tags antigas mantendo a imagem ativa, o histórico e as N mais recentes
dockline prune examples/hello/app.yaml --keep 3

# Gerencia segredos criptografados (injetados automaticamente no deploy)
dockline secret set DB_PASSWORD -f examples/hello/app.yaml
dockline secret list -f examples/hello/app.yaml
dockline secret rm DB_PASSWORD -f examples/hello/app.yaml

# Para e remove o container ativo
dockline down examples/hello/app.yaml

# Abre a interface no terminal (caminho opcional se já houver app registrado)
dockline tui examples/hello/app.yaml

# Abre a interface Desktop nativa (caminho opcional se já houver app registrado)
dockline desktop examples/hello/app.yaml
```
# Agente em Go (métricas do servidor)
```bash
cd agent
go build -o dockline-agent .
./dockline-agent
```
# Em outro terminal, para testar o agente Go:
```bash
curl http://127.0.0.1:9100/health
curl http://127.0.0.1:9100/metrics
```
## Testes e qualidade
```bash
ruff check .
pytest -v
cd agent && go vet ./... && go build ./...
```