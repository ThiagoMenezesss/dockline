# dockline

Orquestrador self-hosted de deploys zero-downtime e observabilidade para aplicações containerizadas em servidores Linux.

Status: v1.0 — validação declarativa, estado persistente, deploy local blue-green, rollback, cofre de segredos, alertas via webhook, gerador de Caddyfile, executor remoto via SSH e agente coletor em Go.

## O que já funciona (v1.0)
- Validação completa do arquivo declarativo app.yaml via Pydantic

- Comandos CLI dockline init, dockline validate, dockline deploy, dockline status, dockline rollback e dockline down

- Build de imagem local com tags versionadas (ou pull de imagem pronta) e injeção de variáveis de ambiente

- Estado persistente local (.dockline/state.json) com histórico dos últimos deploys para rollback real

- Estratégia blue-green local: testa o healthcheck HTTP da versão nova em porta temporária antes de trocar o container ativo

- Cofre de segredos criptografados com Fernet (.dockline/secrets.enc + master.key ou DOCKLINE_MASTER_KEY), comandos dockline secret set, list e rm e injeção automática no deploy

- Alertas automáticos via webhook (Discord, Slack ou genérico) em deploy concluído, falha de healthcheck e rollback

- Gerador de Caddyfile para proxy reverso com TLS automático ou HTTP explícito

- Executor remoto via OpenSSH nativo com BatchMode e proteção de argumentos (shlex.quote)

- Agente coletor leve em Go (agent/) usando apenas standard library, expondo GET /health e GET /metrics (CPU/load, RAM e uptime lidos de /proc)

- CI multi-linguagem no GitHub Actions validando Python (ruff + pytest) e Go (go vet + go build)

## Pré-requisitos
- Python 3.11+

- Docker Engine (necessário para os comandos deploy, status, rollback e down)

- OpenSSH (para execução remota em servidores Linux)

- Go 1.26+ (apenas para compilar e rodar o agente em agent/)

## Instalação local (desenvolvimento)
```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```
## Uso rápido
```bash
# Gera um app.yaml inicial na pasta atual
dockline init

# Valida o arquivo e exibe um resumo da configuração
dockline validate examples/app.yaml

# Faz build, testa o /health e promove o slot (blue/green)
dockline deploy examples/hello/app.yaml

# Mostra slot ativo, container, estado, imagem e histórico
dockline status examples/hello/app.yaml

# Volta para a versão anterior registrada no histórico
dockline rollback examples/hello/app.yaml

# Gerencia segredos criptografados (injetados automaticamente no deploy)
dockline secret set DB_PASSWORD -f examples/hello/app.yaml
dockline secret list -f examples/hello/app.yaml
dockline secret rm DB_PASSWORD -f examples/hello/app.yaml

# Para e remove o container ativo
dockline down examples/hello/app.yaml

# Agente em Go (métricas do servidor)
cd agent
go build -o dockline-agent .
./dockline-agent

# Em outro terminal:
curl http://127.0.0.1:9100/health
curl http://127.0.0.1:9100/metrics
```
## Testes e qualidade
```bash
ruff check .
pytest -v
cd agent && go vet ./... && go build ./...
```