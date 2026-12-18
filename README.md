# dockline

Orquestrador *self-hosted* de deploys zero-downtime e observabilidade para aplicações containerizadas em servidores Linux.

> **Status:** em desenvolvimento ativo (**v0.1** — validação declarativa do `app.yaml` e CLI inicial).

## O que já funciona (v0.1)

- Validação completa do arquivo declarativo app.yaml via Pydantic
- Comandos CLI dockline init e dockline validate com saída formatada no terminal
- Suíte de testes automatizados (pytest) e lint (ruff) rodando via GitHub Actions

## Instalação local (desenvolvimento)

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Uso Rápido

```bash
dockline init

# Valida o arquivo e exibe um resumo da configuração

dockline validate examples/app.yaml
```

## Testes e qualidade

```bash
ruff check .
pytest -v
```
## Roadmap
- [x] v0.1 — Schema e validação do app.yaml, CLI (init/validate), testes e CI

- [ ] v0.2 — Build e deploy de containers locais via Docker Engine

- [ ] v0.3 — Deploy remoto via SSH, estratégia blue-green, health check e rollback automático

- [ ] v0.4 — Proxy reverso com TLS automático, gestão de secrets e alertas via webhook

- [ ] v1.0 — Agente coletor leve em Go (agent/) para métricas e streaming de logs