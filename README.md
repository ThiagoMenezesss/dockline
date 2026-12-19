# dockline

Orquestrador self-hosted de deploys zero-downtime e observabilidade para aplicações containerizadas em servidores Linux.

Status: em desenvolvimento ativo (v0.2 — validação declarativa, build e deploy local via Docker Engine).

## O que já funciona (v0.2)
- Validação completa do arquivo declarativo app.yaml via Pydantic

- Comandos CLI dockline init, dockline validate, dockline deploy e dockline down

- Build de imagem local (ou pull de imagem pronta), subida de container com variáveis de ambiente e healthcheck HTTP

- Remoção automática do container se o healthcheck falhar (rollback_on_fail: true)

- Suíte de testes automatizados (pytest) e lint (ruff) rodando via GitHub Actions

## Pré-requisitos
- Python 3.11+

- Docker Engine (necessário para os comandos deploy e down)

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

# Faz build, sobe o container de exemplo e valida o /health
dockline deploy examples/hello/app.yaml

# Para e remove o container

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

- [ ] v0.3 — Deploy remoto via SSH, estratégia blue-green, health check e rollback automático

- [ ] v0.4 — Proxy reverso com TLS automático, gestão de secrets e alertas via webhook

- [ ] v1.0 — Agente coletor leve em Go (agent/) para métricas e streaming de logs