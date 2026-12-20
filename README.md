# dockline

Orquestrador self-hosted de deploys zero-downtime e observabilidade para aplicações containerizadas em servidores Linux.

Status: em desenvolvimento ativo (v0.5 — validação declarativa, estado persistente, deploy local blue-green, status, rollback, cofre de segredos, alertas via webhook, gerador de Caddyfile e executor remoto via SSH).

## O que já funciona (v0.5)
- Validação completa do arquivo declarativo app.yaml via Pydantic

- Comandos CLI dockline init, dockline validate, dockline deploy, dockline status, dockline rollback e dockline down

- Build de imagem local com tags versionadas (ou pull de imagem pronta) e injeção de variáveis de ambiente

- Estado persistente local (.dockline/state.json) com histórico dos últimos deploys para rollback real

- Estratégia blue-green local: testa o healthcheck HTTP da versão nova em porta temporária antes de trocar o container ativo

- Cofre de segredos criptografados com Fernet (.dockline/secrets.enc + master.key ou DOCKLINE_MASTER_KEY), comandos dockline secret set, list e rm e injeção automática no deploy

- Alertas automáticos via webhook (Discord, Slack ou genérico) em deploy concluído, falha de healthcheck e rollback

- Gerador de Caddyfile para proxy reverso com TLS automático ou HTTP explícito

- Executor remoto via OpenSSH nativo com BatchMode e proteção de argumentos (shlex.quote)

- Suíte de testes automatizados (pytest) e lint (ruff) rodando via GitHub Actions

## Pré-requisitos
- Python 3.11+

- Docker Engine (necessário para os comandos deploy, status, rollback e down)

- OpenSSH (para execução remota em servidores Linux)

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
```
## Testes e qualidade
```bash
ruff check .
pytest -v
```
## Roadmap
- [x] v0.1 — Schema e validação do app.yaml, CLI (init/validate), testes e CI

- [x] v0.2 — Build e deploy de containers locais via Docker Engine

- [x] v0.3 — Estado persistente, estratégia blue-green local, health check, status e rollback

- [x] v0.4 — Cofre de segredos criptografados (Fernet) e comandos dockline secret

- [x] v0.5 — Alertas via webhook, proxy reverso com TLS automático e executor remoto via SSH

- [ ] v1.0 — Agente coletor leve em Go (agent/) para métricas e streaming de logs