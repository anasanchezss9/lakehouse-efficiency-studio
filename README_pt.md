# Lakehouse Efficiency Studio

> *A Databricks App that customers install in their own account to find and fix waste — cost, engineering and
> governance — from the system tables, with AI explanations, step-by-step guides and safe, audited, one-click
> reversible automatic fixes. UI in Portuguese (default) and English.*

![Visão geral](docs/img/01-visao-geral.png)

Databricks App que o próprio cliente instala e opera para achar e corrigir desperdício no ambiente
Databricks. Ele lê as system tables da conta (por uma camada de views), encontra oportunidades de
custo, governança e engenharia num workspace ou em todos, explica cada achado com a Foundation Model
API do workspace e oferece dois modos de correção:

- **Passo a passo:** guia gerado de template + IA (interface, SQL, CLI/API, código). Não altera nada.
- **Aplicar automaticamente:** dry-run com diff, aprovação, execução por um service principal
  separado (SP executor), auditoria em Delta e no `system.access.audit`, e reversão em um clique.
  Só para ações de baixo risco, dentro das travas e se a instalação não tiver desligado.

Produto genérico: organização, cloud, moeda, desconto, tag de chargeback, orquestrador externo, ações
e modo automático vêm de `config/lakehouse-efficiency-studio.yaml`. Interface em português (padrão) e
inglês.

## O que os marcos 1 e 2, a revisão de 25/11, a v0.5 e a tempestividade entregam

| Item | Estado |
|---|---|
| Checks | C01 participação de all-purpose · C02 produção em all-purpose · C03 auto-termination · C04 CPU baixa (rightsizing) · C05 warehouses (auto-stop, classic) · C06 custo do near real time · C07/C08 tabelas muito escritas e pouco ou nada lidas · C09 Data Classification · C10 gasto sem tag · C12 Predictive Optimization e tabelas externas · C14 jobs que falham · C15 execuções externas (`SUBMIT_RUN`) · C16 Photon (custo × benefício) · C19 candidatos a SDP (detecção, custo único do reprocessamento e payback) · C21 pools ociosos · C22 streaming para tabela pouco lida · C24 MERGE inflando storage. Revisão de 25/11: C09 por catálogo (eventos do Unity Catalog com `workspace_id = '0'`, safras e escopo) · C13 carga só SQL em all-purpose → SQL Warehouse · C25 particionamento pequeno → Liquid Clustering · C32 streaming em all-purpose compartilhado → job contínuo · C33 guard-rails de jobs · C34 job classic → serverless (trava de rede privada) · C35 custo da ingestão (Zerobus × Lakeflow Connect) · C36 orçamento por área · C38 inventário de compute; ajustes em C02 (policy e área), C06 (média frequência cara), C12 (`SET MANAGED`) e C14 (falhas consecutivas). v0.5 (cobertura de 26/11): C18 serving de capacidade reservada sem demanda · C40 recursos que não escalam a zero (warehouse, serving, Lakebase, pools) · C41 serverless agendado em performance optimized · C42 anomalia de gasto (só alerta) · C43 workers on-demand onde spot/preemptible serve (GCP a validar no piloto) · C44 warehouse super/subdimensionado pelo `query.history`. Tempestividade (27/11): C45 cadência de atualização × leitura dos consumidores finais pela linhagem. Partida (01/12): C61 jobs curtos e frequentes em all-purpose, onde a partida de um job cluster pesa — compara pool, serverless, job compute sem pool e all-purpose dimensionado e recomenda pela regra de rede interna (serverless por padrão; pool ou all-purpose só com rede interna sem NCC); o C02 cede a esses jobs a economia e o C34 sugere pool enquanto a rede bloqueia. Storage (04/12): C46 tabelas paradas, sem escrita nem leitura na janela, com o custo de storage |
| Propósito do workspace (C39) | Produção, desenvolvimento, sandbox, BI, IA/Apps ou misto, inferido pelo nome, pelo mix de gasto, pelos jobs agendados × interativo e pelas pessoas; editável em Admin (`propositos.<id>`), mostrado no seletor e nos achados; calibra o limite do C03, a premissa do C40 e a severidade |
| Tempestividade (C45) | Grafo pela `table_lineage` do produtor (job ou pipeline) até os consumidores finais (dashboards, Genie spaces, queries, notebooks, pessoas, BI externo pelo `query.history`, jobs que leem), inclusive em outros workspaces; cadência consumida pelo p50/p90 do intervalo entre leituras distintas e horários de acesso; a necessidade de um nó é a do consumidor mais exigente em todos os caminhos abaixo dele; sugestão de cadência-padrão sem piorar ninguém, com o consumidor limitante e o caminho. Aba com a lista à esquerda e o mapa de linhagem por camada à direita (por produtor e mapa completo do workspace, no desenho do mapa de domínio), nomes de dashboards e Genie spaces pela API quando o SP tem acesso (`docs/img/03-tempestividade.png`) |
| Aplicar automaticamente | Baixo risco: auto-termination, pausar job com 100% de falha (confere dependentes `run_job`), tag de chargeback, auto-stop de warehouse, quarentena de tabela (tag + comentário, sem revogar acesso) e predictive optimization no schema. Risco médio, com aprovação obrigatória: migrar job de all-purpose para job compute e ligar Photon. v0.5: mínimo de clusters do warehouse → 1 (C40, baixo) e serverless agendado em modo standard (C41, médio; só `performance_target`). Tempestividade: ajustar agendamento do job até a cadência necessária pelos consumidores (C45, médio; só `schedule` ou `trigger.periodic`, confiança baixa bloqueia) |
| Cascata de economia | Achados sobre o mesmo custo não somam: as alavancas são aplicadas em ordem e cada uma atua sobre o que sobra (visão geral mostra somado × líquido). Desligar vem antes de redimensionar (C18/C40 antes de C44 e C05), o spot (C43) é um pote de VM à parte e o líquido nunca passa do bruto. C06, C07, C22 e C45 são a mesma alavanca no mesmo produtor (fica a maior) e a economia do C06/C07/C22 é zerada quando a cadência que eles supõem quebraria um consumidor medido pelo C45 |
| Visão geral | Matriz facilidade × ganho em SVG (esforço × economia na cascata em escala log, quadrantes com descrição, bolhas por economia com tooltip e clique, filtro por workspace e área, quadrante no CSV) e produção em all-purpose por policy e área |
| Seletor e análise | Seletor "Todos" ou um workspace, com busca por nome, id ou propósito; barra de progresso com etapa, % e tempo estimado. Tempo estimado (30/11): cada análise anterior é escalada do seu tamanho (volume de billing e audit dos workspaces, medido em segundo plano, ou nº de workspaces) para o da nova, com expoente por check aprendido do histórico (os checks do audit crescem com os workspaces, os outros quase não), as análises grandes antigas ficam no histórico, a razão real ÷ estimado das parecidas corrige o total, a gravação entra na conta e, na primeira análise real, vale a duração de referência medida por check; durante a análise, o restante acompanha o ritmo real |
| C09 em contas grandes (30/11) | Dois passos: billing primeiro (sem custo de Data Classification, o audit nem é lido) e o audit só nos workspaces e catálogos com custo, desde o início do custo, em lotes com tempo limite próprio (consulta cancelada no warehouse) e orçamento total; lote que não cabe sai como achado parcial com aviso, sem derrubar a análise |
| Exportar para análise (30/11) | Botão ao lado do CSV: ZIP com manifesto (versão, período, workspaces, cloud, moeda, desconto, limiares; sem segredos, IDs de SP nem URLs), achados (JSON e CSV, bruto e líquido, quadrante, evidências), resumo (visão geral, cascata, matriz, status dos checks, tempestividade, inventário, tabelas), catálogo técnico, relatório HTML e LEIAME. Anonimização ligada por padrão (pseudônimos estáveis com sal por exportação; o mapeamento fica fora do ZIP, 24 h no servidor para quem exportou); auditado. Importar em Admin e saúde: a análise abre na fonte "Importado", somente leitura, com todas as abas (`docs/pt-BR/OPERACAO.md`, 8.1 e 8.2) |
| Instalação (30/11) | Nome do app configurável (`app_nome` + `--var app_name`), `--config` em todos os scripts, chave do segredo reservada com o automático desligado, experimento do MLflow e application ID do executor na configuração (o `app.yaml` não tem valores da instância), `restringir_fontes` para catálogo sem dedicação, `uninstall.py --tudo` e `--conferir`, pacote para cliente (`scripts/empacotar.py`) e exemplo de configuração por cliente em `install/config-<cliente>.example.yaml` (fora do produto) |
| O que roda por trás | Catálogo técnico gerado do registro de regras: SQL de cada check, system tables, APIs, limiares, o que grava, ação e risco e duração média por fonte |
| Custo de rodar o app | Custo medido (Apps, warehouse pelo `query.history` do SP do app, IA, jobs do bundle) e projeção por cenário de uso |
| Preços | Desconto efetivo do contrato (`account_prices`) e VM medida (`cloud_infra_cost`) quando a conta tiver; senão `desconto` e `preco_vm` |
| Aba Compute | Inventário de clusters (tamanho, nós, runtime, policy, horas, CPU, memória, jobs, custo) com exportação CSV |
| Fontes | Sintético, Real (system tables reais do workspace, só leitura) ou Misto, com selo de origem em cada achado. Achados reais de recursos que não são do demo ficam só com o passo a passo. `system.serving.served_entities` e `endpoint_usage` são opcionais: sem elas, C18 e C40 rodam só pelo billing |
| Estado atual | Jobs, Clusters, Warehouses e Unity Catalog pela API: o achado aparece na hora e vira "Resolvido" no re-scan; o custo continua vindo do billing, com horas de atraso |
| Admin e saúde | Ajustes em tempo de execução (modo automático por ação, aprovação, câmbio, desconto, limiares) gravados em `controle.configuracao` com quem, quando e por quê; verificação de fontes, LLM, executor, gravação e tracing |
| IA | Explicação e guia com a Foundation Model API (só metadados), com MLflow Tracing opcional |
| Aba Arquitetura | Diagrama SVG gerado de `docs/arquitetura.yml`, PT e EN |
| Documentação | `docs/pt-BR/` (INSTALACAO, OPERACAO, SEGURANCA, REGRAS) e `docs/en/` (INSTALLATION, OPERATIONS, SECURITY, RULES) |

## Instalar

Pré-requisitos: Databricks CLI, Python 3.11 com `databricks-sdk`, `pyyaml` e `requests`, admin do workspace hub e
dono do catálogo do app. Parta de `config/exemplo-producao.yaml` (ou do exemplo do cliente em
`install/config-<cliente>.example.yaml`), copie para `config/lakehouse-efficiency-studio.yaml`, ajuste (catálogo,
schemas, warehouse, endpoint de LLM, grupos, `app_nome`, modo automático) e rode:

```bash
export BUNDLE_VAR_warehouse_id=<id> BUNDLE_VAR_app_name=<app_nome> BUNDLE_VAR_executor_secret_scope=<scope>
python install/prereqs.py --profile <perfil>                # confere system tables, warehouse, LLM e Apps; cria schemas,
                                                            # grupos, views de fontes, secret scope e experimento do MLflow
python install/executor.py --profile <perfil>               # só com o modo automático: SP executor sem admin
databricks bundle deploy -t prod -p <perfil>
python install/prereqs.py --profile <perfil> --pos-deploy   # grants mínimos do SP do app, CAN_USE só para o grupo
                                                            # e relatório de permissões (install/relatorio-permissoes-*.md)
databricks bundle run lakehouse_efficiency_studio -t prod -p <perfil>
```

Depois, no app: **Saúde → Rodar verificação** (fontes, colunas, modelo, token do executor, gravação).
Detalhes do SP executor e da rotação do segredo: `install/executor.md`. Desinstalar:
`python install/uninstall.py` + `databricks bundle destroy` (a auditoria é mantida por padrão; `--tudo` remove
também schemas, grupos, secret scope, SP executor e experimento, e `--conferir` confere que nada ficou). Tempo de
máquina de uma instalação do zero: ~15 min (ensaio de 30/11/2026; detalhes em `docs/pt-BR/INSTALACAO.md`).
Atualizar uma instalação no ar sem perder o que está gravado: `docs/pt-BR/ATUALIZAR.md`.

## Telas

| | |
|---|---|
| ![Achado com explicação da IA](docs/img/02-achado-explicacao-ia.png) | ![Tempestividade](docs/img/03-tempestividade.png) |
| Achado com evidência e explicação da IA | Tempestividade: do produtor aos consumidores finais |
| ![Matriz facilidade × ganho](docs/img/04-matriz-facilidade-ganho.png) | |
| Matriz facilidade × ganho | |

Todas as telas usam dados sintéticos da Aurora Varejo, empresa fictícia.

## Rodar o demo

O modo demo gera dados sintéticos de uma empresa fictícia (Aurora Varejo) num catálogo seu e cria um cluster e um
job reais com a tag `les_demo=true`, para mostrar a correção automática e a reversão. Ajuste
`config/lakehouse-efficiency-studio.yaml` (catálogo, warehouse e host do workspace) e rode:

```bash
export BUNDLE_VAR_warehouse_id=<id>
python install/prereqs.py --profile <perfil> --yes --adicionar-me   # schemas les_demo*, grupos e scope
python demo/recursos_reais.py --profile <perfil> --disparar-falhas 5 # cluster e job reais, tag les_demo=true
python demo/gerar_sintetico.py --profile <perfil>                   # preset varejo-streaming-pesado (90 dias)
python install/prereqs.py --profile <perfil> --yes                  # views de fontes sobre os sintéticos
python install/executor.py --profile <perfil>
databricks bundle deploy -t demo -p <perfil> && python install/prereqs.py --profile <perfil> --pos-deploy
databricks bundle run lakehouse_efficiency_studio -t demo -p <perfil>
```

As datas dos dados sintéticos são relativas ao dia da geração: rode `demo/gerar_sintetico.py` de novo
para "atualizar" o demo. Roteiro sugerido: Visão geral → Achados → achado
`les-demo-ap-sem-autoterminacao` (explicar com IA → aplicar automaticamente → reverter) → achado
`les-demo-job-falha-proposital` (pausar e reativar) → `sync_crm_legado` (passo a passo; automático
travado por ser bundle) → Tabelas e pipelines → Tempestividade (`gold_vendas_por_hora_5min` vai de 5 min para 1 h pelo
dashboard; `pedidos_eventos_raw_5min` fica limitado pela query `monitor-ruptura-estoque`; abrir o achado e fazer o
dry-run de "Ajustar agendamento") → Arquitetura → Auditoria.

**Segurança no workspace compartilhado:** em `modo: demo` o motor só altera objetos reais com a tag
`les_demo=true` (conferida no dry-run e de novo antes de executar); objetos que só existem nos dados
sintéticos viram "simulado". O SP executor não é admin e só tem `CAN_MANAGE` no cluster e no job do
demo. O job do demo roda a cada 6 horas e falha de propósito (alguns segundos de serverless por
execução); pause-o no Jobs se o demo ficar parado. O job `les-demo-regenerar-sintetico` (bundle, serverless)
regenera os dados sintéticos todo dia às 5h30.

## Desenvolvimento

```bash
python -m pytest -q tests                                   # regras, fluxo de aplicar com mocks, guias, i18n
python scripts/validar_sintetico.py --profile <p>           # regras sobre o preset em CTEs (só leitura, nada é criado)
python scripts/gen_arquitetura.py                           # docs/arquitetura.yml -> frontend/src/arquitetura.json
cd frontend && npm run typecheck && npm run build           # build vai para app/static
python scripts/validar_regras.py --profile <p> [--sistema]  # regras no workspace; --sistema usa as system tables reais
python scripts/fluxo_e2e.py --url http://localhost:8765 --profile <p>   # aplicar e reverter de verdade no demo
```

Rodar local: `cd app && LES_PROFILE=<perfil> DATABRICKS_HOST=<host> uvicorn app:app --port 8765`.

## Licença

Apache License 2.0 — ver [`LICENSE`](LICENSE) e [`NOTICE`](NOTICE). Projeto de exemplo, sem suporte oficial da
Databricks. O pacote para entregar a um cliente sai de `scripts/empacotar.py` (sem o demo, com o manifesto de
arquivos e a conferência de termos proibidos).
