# Regras (checks) do Lakehouse Efficiency Studio

Este documento descreve cada check implementado em `app/rules`: o que detecta, de onde lê, os
limiares, como estima a economia (com as premissas), a confiança, a correção disponível e como entra
na cascata de economia.

Documentos relacionados: [Instalação](INSTALACAO.md), [Operação](OPERACAO.md) e [Segurança](SEGURANCA.md).

## 1. Como as regras funcionam

- **SQL acha, Python decide e precifica.** Cada check tem um ou mais arquivos em `app/rules/sql/`. O
  SQL lê só as views da camada de fontes (`<catálogo>.<schema_fontes>.<nome>`, que em produção são
  `SELECT *` sobre `system.*`) e o Python aplica limiares, calcula a economia e monta o achado.
- **Base de custo comum** (`_custo.sql`): `billing_usage` unido a `list_prices` por SKU, cloud,
  unidade e moeda USD, com o preço vigente no fim de cada registro de uso. Custo de lista =
  `usage_quantity × pricing.effective_list.default`, filtrado pelo período e pelos workspaces.
- **Valor mensal:** `custo USD do período × 30 ÷ dias × (1 − desconto) × câmbio`.
- **Preços reais, quando a conta tiver** (`precos_conta.sql`, `vm_cluster.sql`): o desconto efetivo do
  contrato (`system.billing.account_prices` contra o preço de lista no uso do período, nos SKUs
  cobertos) substitui o parâmetro `desconto`, e o custo de VM por cluster
  (`system.billing.cloud_infra_cost`, em preview, hoje só na AWS) substitui a estimativa `preco_vm ×
  horas × nós`. Sem as tabelas ou sem linhas, ficam os parâmetros. A Visão geral mostra qual foi usado
  (linha "Preços do contrato e custo de VM").
- **Razão Jobs ÷ All-purpose:** menor preço por DBU de Jobs classic Premium dividido pelo menor preço
  de All-purpose classic Premium sem Photon, ambos de `list_prices` vigente. Sem preços, usa 0,3.
- **Severidade** (onde a regra usa a escala de custo): economia mensal em USD de 1000 ou mais é alta,
  de 200 ou mais é média, abaixo disso é baixa.
- **Confiança:** alta quando a medição cobre o fato diretamente; média quando há rateio ou amostra
  curta; baixa quando a economia depende de premissa ou de estimativa ao vivo.
- **Prioridade:** economia mensal dividida pelo peso do esforço (trivial 1, baixo 2, médio 4, alto 8).
- **Falha de acesso:** se uma fonte faltar ou não tiver permissão, o check fica "sem acesso" e os
  outros seguem.
- **Limiares:** em `app/rules/thresholds.yaml`. Os numéricos podem ser ajustados na aba Admin
  (`limiares.<check>.<chave>`). `geral.amostra_minima_dias` (7) define a amostra mínima usada na
  confiança do C02.

## 2. Cascata de economia

Achados sobre o mesmo custo não somam. A cascata (`app/rules/cascata.py`) calcula a economia líquida
que aparece na Visão geral:

1. Considera só achados abertos com economia maior que zero.
2. Agrupa pelo objeto que carrega o custo (`custo_ref`, por exemplo `cluster:<id>`, `job:<id>`,
   `warehouse:<id>`, `tabela:<nome>`).
3. **Mesma alavanca, mesmo objeto:** fica só o maior achado. C06, C07, C22 e C45 são a mesma alavanca
   ("frequência"); C32 e C02 também ("job compute": trocar o all-purpose por job compute); C18 e C40
   também ("escala a zero": desligar o mesmo endpoint sem demanda); os demais checks são cada um a sua
   alavanca.
4. A base do grupo é o maior custo mensal de base dos achados do grupo.
5. As alavancas são aplicadas na ordem `ORDEM`:

   `C32 → C02 → C61 → C13 → C03 → C21 → C18 → C40 → C04 → C43 → C34 → C41 → C44 → C05 → C08 → C06 → C45 → C07 →
   C22 → C16 → C09 → C24 → C46 → C01`

   Desligar vem antes de redimensionar (C18/C40 antes de C44 e C05 no mesmo warehouse ou endpoint). Checks
   fora dessa lista (C10, C12, C14, C15, C19, C25, C33, C35, C36, C38, C39, C42) vão para o fim; nenhum
   deles tem economia (C33 e C42 mostram custo em risco; C35, três colunas de comparação; C39 é
   configuração).
6. Para cada alavanca, se o grupo tem base: a fração de redução do achado (economia ÷ custo base do
   próprio achado) é aplicada ao que sobrou; o valor é limitado ao que sobrou; o que sobrou diminui.
   Sem base conhecida, a economia do achado entra como está.
7. **Checks já líquidos:** C06, C07, C08, C22 e C45 já descontam a migração do C02 no próprio cálculo.
   Para eles a cascata não reaplica a fração; só limita ao que sobrou e evita contar a mesma alavanca
   duas vezes.
8. **Nunca acima do bruto:** quando as bases diferem no mesmo objeto (o C13 conta DBU + VM, o C04 só
   DBU), o líquido de um achado é limitado à economia bruta dele.
9. **Pote de VM (C43):** o spot/preemptible economiza VM da nuvem, não DBU, e fica em `vm:<objeto>`. Não
   reduz o DBU do objeto, mas vale zero se uma alavanca anterior tira a VM (C13 troca o cluster por
   warehouse, C34 vai para serverless) e encolhe na mesma proporção do rightsizing do C04.
10. **Conciliação com o C45:** C06, C07 e C22 espaçam o produtor sem olhar os consumidores (30 min ou a
    cadência simulada do C06). Quando o C45 conhece a necessidade dos consumidores daquele produtor
    (confiança média ou alta) e a cadência suposta pelo outro check passa dela, a economia do outro check
    fica zerada antes da cascata, com a trava `consumidor_limita`, o motivo no resumo e o valor original em
    `extra.c45` (`checks5.conciliar`, chamado na análise).

O resultado mostra o total somado, o total na cascata, a sobreposição (o que seria contado duas
vezes) e os valores por check.

## 3. Matemática do Photon

Com Photon, o consumo de DBU por hora sobe sobre o mesmo tipo de nó (é consumo de DBU, não preço por
DBU). O multiplicador vem do adaptador de cloud (`app/adapters`):

| Cloud | Fator em Jobs | Fator em All-purpose |
|---|---|---|
| AWS | 2,9 | 2,0 |
| GCP | 2,5 | 2,0 |
| Azure (adaptador genérico) | 2,5 | 2,0 |

Sejam `D` o custo de DBU atual do job no período, `V` o custo de VM atual, `f` o fator em Jobs e `r` a
redução de duração com Photon. O custo com Photon é `D × f × (1 − r) + V × (1 − r)`. O ponto de
equilíbrio, a redução mínima de duração para o custo total cair, é:

```
r* = 1 − (D + V) / (D × f + V)
```

Exemplos: só DBU (`V = 0`) e `f = 2,5` dá `r* = 60%`; com `f = 2,9`, `r* ≈ 65,5%`; com `V = D` e
`f = 2,5`, `r* ≈ 42,9%`. Quanto maior a parcela de VM, mais fácil o Photon compensar. O C16 mostra os
cenários de `C16.reducao_tempo` e usa `C16.reducao_tempo_referencia` para a economia.

## 4. Checks

### C01 · Participação de all-purpose no gasto

- **Detecta:** workspaces em que o gasto em SKUs all-purpose passa do limiar.
- **Fontes:** `billing_usage`, `list_prices` (`c01_gasto.sql`). Os mesmos dados alimentam os
  indicadores de gasto da Visão geral.
- **Limiar:** `C01.pct_all_purpose_alerta` = 40 (%).
- **Economia:** nenhuma (informativo). Aponta para o C02, que mede a parte de produção.
- **Confiança:** alta. **Esforço:** médio.
- **Correção:** só passo a passo (guia informativo).
- **Cascata:** último da ordem; sem valor.

### C02 · Produção rodando em all-purpose

- **Detecta:** clusters all-purpose (`cluster_source` UI ou API) que rodam tarefas de jobs agendados
  (`JOB_RUN`) ou execuções externas (`SUBMIT_RUN`, orquestrador externo).
- **Fontes:** `clusters` (inclui `policy_id` e a tag de chargeback), `job_run_timeline`,
  `job_task_run_timeline`, `node_timeline` (horas ligado pelo driver), `billing_usage`, `list_prices`
  (`c02_producao_all_purpose.sql`). Em all-purpose o billing não traz `job_id`; a atribuição é pelo
  cluster.
- **Limiares:** `C02.horas_tarefa_minimas` = 2 (h no período), `C02.execucoes_minimas` = 5;
  `orquestrador_externo.regex_run_name` normaliza o nome dos DAGs.
- **Recorte por policy e área:** cada achado traz a policy e a área do cluster; a Visão geral agrupa
  os achados por esses dois campos ("quanto do autoatendimento em all-purpose é workflow"). O
  parâmetro `padroes.regex_policy_jobs` marca a policy de workflows (pelo nome, quando a API de
  policies do hub o traz, senão pelo id).
- **Economia:** `fração = min(1, horas de tarefa ÷ horas ligado)` (0,5 sem dado de horas ligado);
  `custo atribuído = custo do cluster × fração`; `economia = custo atribuído × (1 − razão Jobs ÷ AP)`.
  Premissa: a mesma carga em job compute consome as mesmas horas de DBU, ao preço de Jobs.
- **Confiança:** alta com horas ligado e ao menos `geral.amostra_minima_dias` dias observados; média
  com menos dias; baixa sem horas ligado. **Esforço:** médio.
- **Correção:** o achado das system tables é sobre o cluster e fica no passo a passo (guia de
  migração ou de correção do DAG). Execuções externas acrescentam a trava `SUBMIT_RUN`. Antes de
  migrar em massa, os guard-rails do C33.
- **Camada ao vivo (hub):** jobs cujas tarefas usam `existing_cluster_id` num all-purpose geram um
  achado por job, com a ação `migrar_job_compute` (risco médio). Estimativa, confiança baixa:
  DBU/h = 0,25 por vCPU (driver + workers, máximo do autoscale); horas all-purpose por dia = 24 sem
  auto-termination, senão `min(24, execuções/dia × (duração + auto-termination) ÷ 60)`; horas em job
  compute por dia = `execuções/dia × (duração + 5 min de partida) ÷ 60`; preços de
  lista `<TIER>_ALL_PURPOSE_COMPUTE` e `<TIER>_JOBS_COMPUTE` da cloud analisada, com o tier (PREMIUM,
  ENTERPRISE...) detectado pelo prefixo mais frequente dos SKUs no billing (padrão 0,55 e 0,15 USD/DBU se faltar preço).
- **Cascata:** alavanca `job_compute` (a mesma do C32 no mesmo cluster; fica a maior); base = custo
  mensal do cluster.
- **Destino (01/12):** job compute classic quando o cluster ou uma execução é marcado como rede interna
  (`padroes.regex_rede_privada`/`tag_rede_privada`) e não há NCC; senão serverless sugerido, com job compute
  classic como alternativa. Jobs curtos e frequentes do cluster saem para o C61 (a economia deles sai daqui).

### C03 · All-purpose sem auto-termination

- **Detecta:** clusters all-purpose ativos sem auto-termination ou com valor acima do limite do
  workspace.
- **Fontes:** `clusters`, `node_timeline`, `billing_usage` (`c03_auto_termination.sql`).
- **Limiares:** `C03.limite_dev_min` = 30 em workspaces cujo nome casa com `C03.regex_workspace_dev`
  (dev, sandbox, explora, lab, poc); `C03.limite_padrao_min` = 60 nos demais; `C03.cpu_ociosa_pct` = 3
  (intervalo do driver com CPU user + system abaixo disso conta como ocioso).
- **Economia:** `0,8 × horas ociosas × (custo do cluster ÷ horas ligado)`. Premissa conservadora: 80%
  das horas ociosas medidas somem, descontando o tempo até desligar.
- **Confiança:** média (baixa sem horas ligado). **Esforço:** trivial.
- **Correção:** automática com `definir_auto_termination` (risco baixo), propondo o limite do
  workspace; trava para recursos com tag de Terraform.
- **Camada ao vivo (hub):** clusters all-purpose visíveis pela API com auto-termination 0 ou acima de
  `limite_padrao_min` geram achado sem valor (confiança baixa), com a mesma ação. Resolvido quando o
  valor fica entre 1 e `limite_padrao_min`.
- **Cascata:** segunda alavanca; base = custo mensal do cluster.

### C04 · Clusters com CPU baixa (rightsizing)

- **Detecta:** clusters com CPU p95 baixa e amostra suficiente.
- **Fontes:** `node_timeline` (todos os nós), `clusters`, `billing_usage` (`c04_cpu_baixa.sql`).
- **Limiares:** `C04.cpu_p95_max` = 40, `C04.amostras_min` = 100, `C04.alvo_p95` = 60,
  `C04.reducao_max` = 0,5.
- **Economia:** `redução = min(reducao_max, max(0, 1 − max(p95, 10) ÷ alvo_p95))`;
  `economia = custo do cluster × redução`. Premissa: o custo cai na proporção da redução de nós ou do
  tipo de nó, mantendo a p95 perto do alvo.
- **Confiança:** média. **Esforço:** médio.
- **Correção:** só passo a passo (rightsizing; em streaming, testar a latência).
- **Cascata:** quarta alavanca do cluster, depois de C02, C03 e C21; base = custo do cluster.

### C05 · Warehouses com auto-stop alto ou classic

- **Detecta:** warehouses ativos com auto-stop acima do limiar ou de tipo diferente de `SERVERLESS`.
- **Fontes:** `warehouses`, `billing_usage` (`c05_warehouses.sql`).
- **Limiares:** `C05.auto_stop_max` = 10 (min), `C05.economia_auto_stop` = 0,1,
  `C05.economia_serverless` = 0,15.
- **Economia:** `custo × (0,10 se auto-stop alto + 0,15 se não for serverless)`. Premissas: 10% do
  custo é espera ociosa antes do auto-stop; 15% é o ganho de ir para serverless.
- **Confiança:** baixa. **Esforço:** trivial.
- **Correção:** automática com `auto_stop_warehouse` (risco baixo) só quando o auto-stop está alto;
  a troca para serverless é passo a passo. Resolvido quando o auto-stop fica entre 1 e `auto_stop_max`.
- **Cascata:** quinta alavanca; base = custo mensal do warehouse.

### C06 · Custo do near real time (frequência)

- **Detecta:** jobs com muitas execuções por dia, contínuos ou ligados 20 h por dia ou mais, e jobs
  **caros de média frequência** (por exemplo, a cada 50 minutos).
- **Fontes:** `job_run_timeline`, `job_task_run_timeline`, `node_timeline`, `jobs`, `billing_usage`
  (`c06_frequencia.sql`).
- **Limiares:** `C06.execucoes_min` = 48 (execuções por dia); média frequência: `C06.execucoes_min_caro`
  = 12 por dia **e** custo do job no período ≥ `C06.custo_minimo_usd` = 300; usa `C07.fator_partida` = 1,3.
- **Economia:** base = custo direto do job (job compute, serverless) + rateio do all-purpose pelas
  horas de tarefa × razão Jobs ÷ AP (ou seja, já líquida da migração do C02). Contínuo conta como
  pelo menos 288 execuções por dia. Simulação: `fração = min(1, novas ÷ atuais × fator_partida +
  novas × 4 min ÷ 1440)` para as cadências de 30, 60 e 120 min (48, 24 e 12 por dia). A economia usa a
  primeira cadência abaixo da frequência atual que reduz o custo (com a partida, 29 → 24 por dia não
  reduz; a cadência de 120 min sim). Premissa: o custo é proporcional às execuções, com partida.
- **Média frequência:** o texto aponta as alavancas de performance quando a cadência é requisito
  (C19, C16 e C25).
- **Confiança:** média. **Esforço:** médio.
- **Correção:** só passo a passo; a frequência é decisão de negócio. Trava para jobs de bundle.
- **Cascata:** alavanca "frequência" (com C07 e C22), já líquido; agrupa em `job:<id>`.

### C07 · Tabelas atualizadas muito mais do que lidas

- **Detecta:** tabelas com 48 escritas por dia ou mais, até `leituras_dia_max` leituras por dia e
  muitas escritas por leitura. Quando a escrita é de streaming de poucos minutos, o achado sai como
  C22.
- **Fontes:** `table_lineage` (escritas, leituras diretas, leitores, painéis e Genie), `jobs`,
  `pipelines`, `job_task_run_timeline`, `node_timeline`, `billing_usage` (`c07_tabelas.sql`). Também
  alimenta a aba Tabelas e pipelines.
- **Limiares:** `C07.escritas_por_leitura_alerta` = 50, `C07.leituras_dia_max` = 4,
  `C07.fator_partida` = 1,3; a janela de leitura vem de `C08.janela_dias` = 90.
- **Economia:** custo do produtor (direto pelo billing mais o rateio do all-purpose por horas de
  tarefa) dividido pelas tabelas que ele escreve; base = esse rateio menos a parte em all-purpose ×
  (1 − razão); economia = base − base simulada a cada 30 min (mesma fórmula do C06). Premissas: rateio
  simples entre as tabelas do produtor e custo proporcional às execuções.
- **Confiança:** média. **Esforço:** médio.
- **Correção:** só passo a passo (reduzir a frequência).
- **Cascata:** alavanca "frequência", já líquido; agrupa em `job:<id do produtor>`, junto com o C06.
- **Fora da linhagem:** tabelas internas (nome iniciado por `__`, `event_log_*` e catálogos `__databricks_internal`).
  A aba Tabelas grava até 3.000 tabelas (primeiro as não lidas mais caras, até 2/3) mais 50 por workspace; os
  indicadores usam os totais de antes do corte (`tabelas_totais`).

### C08 · Tabelas escritas e não lidas

- **Detecta:** tabelas sem nenhuma leitura na janela e com escrita em dias suficientes.
- **Fontes:** as mesmas do C07.
- **Limiares:** `C08.janela_dias` = 90, `C08.dias_com_escrita_minimos` = 5.
- **Economia:** a base do C07 (parte do custo do produtor atribuída à tabela, líquida da migração do
  C02). Premissa: desligar o produtor da tabela elimina essa parte. A linhagem não vê leituras feitas
  direto no storage; confirme com o dono.
- **Confiança:** média. **Esforço:** baixo.
- **Correção:** automática com `quarentena_tabela` (risco baixo): tag `les_quarentena=<data>` e
  comentário; não revoga acesso nem apaga. Resolvido quando a tag ou o comentário estão presentes.
- **Cascata:** sexta alavanca, já líquido; agrupa em `tabela:<nome>`.

### C09 · Data Classification por catálogo

- **Detecta:** catálogos com custo de Data Classification acima do mínimo, com as tabelas criadas e
  excluídas no catálogo e quantos nomes têm data ("safras": cada dia um nome novo).
- **Fontes:** `billing_usage` (`billing_origin_product = DATA_CLASSIFICATION`, custo por
  `usage_metadata.catalog_id`), `audit` (`unityCatalog`: `createTable`, `deleteTable` e `getCatalog`,
  que traz o id do catálogo) (`c09_data_classification.sql`). **Os eventos do Unity Catalog chegam com
  `workspace_id = '0'` (nível de conta)**; o workspace de origem vem de `request_params['workspace_id']`.
  Views de fontes com filtro por workspace não podem descartar `workspace_id = '0'`.
- **Execução em três passos (30/11):** (1) `c09_dc_custo.sql` lê só o billing e acha os workspaces e catálogos com
  custo acima do mínimo; sem nenhum, o audit não é lido. (2) `c09_dc_nomes.sql` dá o nome de cada catálogo com custo pelo
  `getCatalog` numa janela curta (`C09.dias_nomes_catalogo`; o catálogo classificado é lido todo dia). (3)
  `c09_data_classification.sql` conta criações e exclusões só nos workspaces e catálogos com custo, nos últimos
  `C09.dias_criacoes` dias (as razões safras ÷ nomes e criações ÷ nome não dependem da janela), em lotes de
  `C09.lote_workspaces` (os mais caros primeiro; a varredura domina, então o padrão é um lote só). Cada consulta tem tempo
  limite próprio (`C09.timeout_lote_s`; a consulta é cancelada no warehouse) e o check tem um orçamento total
  (`C09.orcamento_s`). O que falhar ou não couber não derruba o check: os catálogos saem só com o custo do billing, com o
  aviso "Análise parcial", confiança baixa e economia zero, e o check aparece como "parcial" na Visão geral. Medido numa
  conta grande (200 workspaces, ~100 M eventos do Unity Catalog por dia): a consulta única antiga passava de 240 s; os três
  passos levaram 139 s na análise "todos", sem parcial.
- **Parâmetros:** `padroes.regex_sandbox` (catálogos de exploração da instalação; vazio desliga) e
  `padroes.regex_safra` (nome com data).
- **Limiares:** `C09.custo_minimo_usd` = 100 (no período), `C09.fracao_safra_alta` = 0,3 (nomes com
  data ÷ nomes distintos), `C09.recriacoes_por_nome` = 3 (criações ÷ nomes distintos), `C09.lote_workspaces` = 500,
  `C09.timeout_lote_s` = 240, `C09.orcamento_s` = 420, `C09.dias_nomes_catalogo` = 2, `C09.dias_criacoes` = 7.
- **Economia:** catálogo de sandbox: 100% do custo do catálogo (sai do escopo; confiança média);
  catálogo com safras acima do limiar: `custo × fração de safras` (confiança baixa, porque o billing só
  atribui custo por catálogo); demais: zero. Premissa: o custo dos catálogos curados se mantém.
- **Por que não "trocar `DROP` + `CREATE` por `CREATE OR REPLACE`":** recriar com o mesmo nome e as
  mesmas colunas normalmente reaproveita a classificação. O custo vem de nomes novos e de colunas que
  mudam. O sinal de recriação (muitas criações por nome) só aparece no texto, sem economia.
- **Esforço:** médio. **Correção:** só passo a passo (excluir schemas do escopo com `excluded_schemas`
  na interface ou na Data Classification API; trocar safras por uma tabela com coluna de data).
- **Cascata:** alavanca própria; agrupa em `dc:<workspace>:<catalog_id>`.

### C10 · Gasto sem a tag de chargeback

- **Detecta:** a parcela do gasto de cada workspace sem a tag `tag_chargeback.chave`, e os recursos
  mais caros sem ela.
- **Fontes:** `billing_usage` (`custom_tags`), `jobs`, `clusters` (`c10_sem_tag.sql`).
- **Limiares:** achado por workspace quando 5% ou mais do gasto está sem tag (severidade média a
  partir de 20%); achados por recurso para os de custo `C10.custo_minimo_recurso_usd` = 50 ou mais no
  período, até `C10.max_recursos` = 40.
- **Economia:** nenhuma (governança).
- **Confiança:** alta. **Esforço:** médio (workspace) ou trivial (recurso).
- **Correção:** automática com `aplicar_tag` (risco baixo) em jobs e clusters all-purpose, com valor
  da lista `tag_chargeback.valores`; trava para jobs de bundle. A política de tag obrigatória é passo
  a passo.
- **Cascata:** não participa (sem valor).

### C12 · Tabelas sem Predictive Optimization

- **Detecta:** schemas com tabelas managed sem nenhuma operação de predictive optimization em 30
  dias, e tabelas externas agrupadas por schema (não suportam PO).
- **Fontes:** `table_metrics_history` (última foto), `predictive_optimization_operations_history`,
  `information_schema_tables` (`c12_po_externas.sql`). Os achados ficam no workspace hub, porque os
  dados são do metastore.
- **Limiares:** `C12.gb_minimo` = 1 (schemas managed abaixo disso ficam de fora) e `C12.limite` = 50 (os maiores
  schemas de cada tipo, porque as fontes de storage e o `information_schema` cobrem o metastore inteiro).
- **Economia:** nenhuma.
- **Confiança:** média (managed) ou alta (externas). **Esforço:** trivial ou médio.
- **Correção:** managed: automática com `predictive_optimization` (risco baixo) no schema; resolvido
  quando o schema fica com `ENABLE`. Externas: passo a passo com `ALTER TABLE … SET MANAGED` (DBR 17.3
  LTS+ ou serverless; dono ou `MANAGE`; parar `OPTIMIZE` agendado; reiniciar os streams que leem ou
  escrevem a tabela; reversão com `UNSET MANAGED` dentro da janela documentada) e, depois, a ação de
  predictive optimization no schema. Automático: não (copia dados e reinicia streams; risco médio).
- **Cascata:** não participa (sem valor).

### C14 · Jobs que falham

- **Detecta:** nível 1, jobs com 0% de sucesso no período (e última execução sem sucesso) ainda
  agendados, ou, se a instalação ligar a regra, com `C14.falhas_consecutivas` falhas seguidas desde o
  último sucesso; nível 2, jobs com sucesso abaixo do limiar. Jobs pausados **sem** a tag `les-pausado`
  (pausados pelo processo do próprio cliente) aparecem como informativo, com o custo que a pausa já
  evita (custo médio por dia com execução × 30), para não duplicar o que o cliente já faz.
- **Fontes:** `job_run_timeline` (linha final de cada execução `JOB_RUN`), `jobs`, `billing_usage`
  (`c14_jobs_falhando.sql`).
- **Limiares:** `C14.execucoes_minimas` = 5, `C14.pct_sucesso_nivel2` = 50,
  `C14.triggers_agendados` = CRON, PERIODIC, FILE_ARRIVAL, CONTINUOUS, TABLE,
  `C14.falhas_consecutivas` = 0 (desligada; a instalação define, por exemplo 3).
- **Economia:** nível 1 = custo inteiro do job (cada execução gasta sem entregar dado); pela regra de
  falhas seguidas, `custo × (1 − sucesso)`. Nível 2 = `custo × (1 − sucesso) × 0,5`. Premissa: metade do
  custo das falhas é evitável. Pausa do cliente: sem economia (já realizada).
- **Confiança:** alta (nível 1) ou média (nível 2). **Esforço:** trivial ou médio.
- **Correção:** nível 1, automática com `pausar_job` (risco baixo). Travas: job de bundle ou
  Terraform, sem agendamento no Databricks, já pausado (o achado nem é gerado), sucesso recente na
  releitura e dependências via `run_job` sem aceite. Gera o aviso ao dono. Nível 2: passo a passo
  (investigar falhas). Resolvido quando o agendamento fica `PAUSED`.
- **Cascata:** fora da ordem (aplicado por último); agrupa em `job:<id>`.

### C15 · Execuções externas (SUBMIT_RUN)

- **Detecta:** inventário das execuções `SUBMIT_RUN` por DAG (nome normalizado), com horas, falhas e
  clusters usados.
- **Fontes:** `job_run_timeline`, `job_task_run_timeline` (`c15_submit_run.sql`).
- **Limiares:** `C15.execucoes_minimas` = 5; `orquestrador_externo.regex_run_name`.
- **Economia:** nenhuma; alimenta o C02.
- **Confiança:** alta. **Esforço:** médio.
- **Correção:** só passo a passo, com a trava `SUBMIT_RUN` (a correção é no código do DAG).
- **Cascata:** não participa (sem valor).

### C16 · Jobs sem Photon (custo × benefício)

- **Detecta:** jobs em job compute classic sem Photon, com execuções longas.
- **Fontes:** `billing_usage` (`product_features.is_photon`, `is_serverless`, SKUs de Jobs),
  `job_run_timeline` (execuções com sucesso), `jobs` (`c16_photon.sql`).
- **Limiares:** `C16.duracao_minima_min` = 10, `C16.execucoes_minimas` = 3,
  `C16.reducao_tempo` = [0,3; 0,5; 0,7], `C16.reducao_tempo_referencia` = 0,5.
- **Economia:** pela matemática da seção 3; economia = `max(0, custo atual − custo com Photon no
  cenário de referência)`. Pelas system tables só o DBU é conhecido (`V = 0`), então o cálculo é
  conservador e o ponto de equilíbrio fica em `1 − 1/f`. Premissa: a redução de duração é um cenário,
  não uma medição; meça com uma execução.
- **Confiança:** baixa. **Esforço:** baixo.
- **Correção:** automática com `ligar_photon` (risco médio, aprovação obrigatória). Travas: bundle ou
  Terraform, job sem job compute classic, já com Photon, tipo de nó sem suporte a Photon.
- **Camada ao vivo (hub):** jobs com job clusters sem Photon e ao menos uma execução com sucesso de
  duração mínima (no demo, também os marcados com `les_demo=true`). D e V são estimados: DBU/h = 0,25
  por vCPU e VM pelo preço de referência do adaptador. Resolvido quando todos os job clusters usam
  `PHOTON`.
- **Cascata:** décima alavanca; base = custo atual (D + V).

### C19 · Candidatos a Spark Declarative Pipelines (só detecção)

- **Detecta:** jobs com pelo menos `pontos_minimos` destes quatro sinais: usa all-purpose; contínuo ou
  mais de `horas_30d` horas por 30 dias; três ou mais tarefas com dependência; falhas no período.
- **Fontes:** `clusters`, `job_run_timeline`, `job_task_run_timeline`, `job_tasks`, `jobs`; para o
  reprocessamento, `table_lineage` (tabelas que o job escreve), `table_metrics_history`, `node_timeline`
  e `billing_usage` (`c19_sdp.sql`).
- **Limiares:** `C19.pontos_minimos` = 2, `C19.horas_30d` = 600; `C19.gb_por_hora_padrao` = 50 e
  `C19.reducao_cenarios` = 10%, 20% e 30%.
- **Economia:** nenhuma. A economia do SDP é incremental e pode ser negativa; a recomendação fixa é um
  piloto medido.
- **Custo único do reprocessamento:** tamanho das tabelas que o job escreve ÷ throughput × custo por
  hora de tarefa do job (direto + rateio do all-purpose). Throughput medido = crescimento das tabelas ÷
  horas de tarefa, só em batch e quando não fica muito abaixo da premissa (em contínuo o cluster espera
  dados e a taxa de entrada subestima a capacidade); senão, a premissa. Payback = custo único ÷
  (custo mensal do job × cenário de redução). O texto recomenda começar pelos processos novos ou por uma
  fatia.
- **Confiança:** baixa. **Esforço:** alto.
- **Correção:** só passo a passo.
- **Cascata:** não participa (sem valor).

### C21 · Pools com instâncias ociosas

- **Detecta:** pools com `min_idle_instances` maior que zero que mantêm horas de VM sem uso.
- **Fontes:** `instance_pools`, `clusters` (pool dos workers), `node_timeline` (`c21_pools.sql`);
  preço de VM do adaptador de cloud.
- **Limiar:** `C21.minimo_horas_ociosas` = 24.
- **Economia:** `horas ociosas = min_idle × 24 × dias − horas de nó em uso`; `economia = horas ociosas
  × preço da VM por hora` (`preco_vm(node_type, regiao)` do adaptador). É custo de VM da nuvem, não de
  DBU. Sem preço para o tipo de nó, a economia fica zero.
- **Confiança:** média com preço de VM, baixa sem. **Esforço:** baixo.
- **Correção:** só passo a passo.
- **Cascata:** terceira alavanca; base = horas mantidas × preço; agrupa em `pool:<id>`.

### C22 · Streaming contínuo em tabela pouco lida

- **Detecta:** dentro da análise do C07, tabelas com `C22.escritas_dia_min` escritas por dia ou mais
  e até `C22.leituras_dia_max` leituras por dia. Também precisa passar nas condições do C07.
- **Fontes, economia, confiança e correção:** as mesmas do C07 (passo a passo; a recomendação é
  rodar disparado na cadência de leitura).
- **Limiares:** `C22.escritas_dia_min` = 288 (a cada 5 min), `C22.leituras_dia_max` = 4.
- **Cascata:** alavanca "frequência", já líquido; o maior entre C06, C07, C22 e C45 do mesmo produtor
  conta. O `custo_ref` é `job:<id>` ou `pipeline:<id>` pelo tipo do produtor (a mesma chave do C45 e do C41).

### C24 · MERGE inflando storage

- **Detecta:** tabelas managed em que time travel mais vacuumable passam de um múltiplo dos dados
  ativos.
- **Fontes:** `table_metrics_history`, última foto (`c24_storage.sql`). Achados no workspace hub.
- **Limiares:** `C24.gb_minimo` = 10 (GB ativos), `C24.razao_minima` = 2, `C24.usd_gb_mes` = 0,023.
- **Economia:** `(GB de time travel + GB vacuumable) × 0,023 × 0,8` por mês. Premissas: preço padrão de
  object storage e 80% do excesso recuperável.
- **Confiança:** média. **Esforço:** médio.
- **Correção:** só passo a passo (deletion vectors, liquid clustering, retenção).
- **Cascata:** décima segunda alavanca; agrupa em `tabela:<nome>`, junto com um eventual C08 da mesma
  tabela.

### C46 · Tabelas paradas (sem escrita e sem leitura)

- **Detecta:** tabelas managed ou externas do metastore sem nenhuma escrita e nenhuma leitura na linhagem (de qualquer
  workspace, leitura por view incluída) na janela, e sem alteração no `information_schema` nesse tempo. Completa o C08,
  que só vê tabelas ainda escritas: aqui entra o que ninguém escreve nem lê, que é o que um painel de "tabelas sem
  leitura" pelo inventário costuma medir.
- **Fontes:** `information_schema.tables`, `table_lineage` e `table_metrics_history`, foto mais recente de cada tabela
  nos 7 dias até a última (`c46_tabelas_paradas.sql`). Ficam de fora catálogos internos, nomes iniciados por `__`
  (tabelas sincronizadas, materializações), `event_log_*`, tabelas federadas e clones rasos. Achados no workspace hub.
- **Limiares:** `C46.janela_dias` = 90, `C46.gb_minimo` = 1 (só para as managed; externas sem tamanho entram),
  `C46.max_tabelas` = 300 (as maiores primeiro; o total aparece na evidência).
- **Economia:** `GB × preço de storage da cloud` por mês (`C24.usd_gb_mes_por_cloud`, sem o desconto da Databricks).
  Tabela externa não tem métrica no `system.storage` e sai sem valor. Só storage: o compute do produtor é do C08.
- **Confiança:** baixa (arquivo morto, dado regulatório e leitura por Delta Sharing ou direto no storage não aparecem na
  linhagem). **Esforço:** baixo.
- **Correção:** quarentena da tabela (tag), só com aprovação; arquivar ou apagar fica com o dono.
- **Cascata:** última alavanca de storage; agrupa em `storage:<tabela>`.

### C32 · Streaming em all-purpose compartilhado

- **Detecta:** clusters all-purpose ligados quase o tempo todo que servem streams iniciados de notebook
  (sem tarefas de job), candidatos a um job contínuo com uma tarefa por stream.
- **Fontes:** `clusters`, `node_timeline` (horas ligado e CPU pelo driver), `audit` (`notebook`:
  `runCommand` e `attachNotebook`, com `clusterId`, `notebookId` e `commandText`; exige audit verboso),
  `table_lineage` (`entity_type = NOTEBOOK`), `job_task_run_timeline`, `billing_usage`, `list_prices`
  (`c32_streaming_all_purpose.sql`). Um notebook conta como stream se o código tiver `readStream`,
  `writeStream`, `awaitTermination` ou `trigger(`, ou se escrever uma tabela `escritas_dia_min` vezes
  por dia ou mais.
- **Limiares:** `C32.fracao_ligado_min` = 0,8, `C32.streams_min` = 2, `C32.escritas_dia_min` = 48,
  `C32.fracao_job_max` = 0,2 (horas de job ÷ horas ligado; acima disso é o C02).
- **Economia:** `DBU de all-purpose × (preço AP − preço Jobs)` do mesmo plano e cloud, pelo
  `list_prices` (sem preço, `custo × (1 − razão Jobs ÷ AP)`). Premissas: mesmo tamanho e mesma VM, então
  a VM e o tempo de processamento não mudam.
- **Confiança:** média. **Esforço:** médio.
- **Correção:** só passo a passo (risco alto para automático: para e reinicia os streams). O guia traz
  a definição do job contínuo (uma tarefa por notebook, `job_cluster_key` compartilhado com a
  especificação atual), um job por grupo de criticidade e a pausa de uma tabela com
  `tasks[].disabled`. A ação `migrar_job_compute` não serve aqui porque não existe job.
- **Cascata:** mesma alavanca do C02 (`job_compute`) no mesmo `cluster:<id>`; fica a maior das duas.

### C38 · Inventário de compute por cluster e job

- **Detecta:** nada; é informativo. Lista cada cluster com uso no período: tamanho (driver e workers
  fixos ou autoscale), tipos de nó, runtime, policy, modo de acesso, auto-termination, horas ligado,
  CPU média e p95, memória, jobs que usam e custo de DBU.
- **Fontes:** `clusters`, `node_timeline`, `job_task_run_timeline`, `billing_usage`, `list_prices`
  (`c38_inventario_compute.sql`).
- **Limiar:** `C38.custo_minimo_job_usd` = 50 (job clusters só acima disso no período, para não listar
  milhares de clusters efêmeros).
- **Economia:** não se aplica; alimenta C04, C32 e C02.
- **Onde aparece:** aba **Compute** (filtro por workspace e tipo) e exportação
  `/api/export/inventario.csv` (até 2.000 clusters, os de maior custo primeiro). Na lista de checks
  da Visão geral aparece o número de linhas.

### C13 · Carga só SQL em all-purpose → SQL Warehouse

- **Detecta:** clusters all-purpose em que a maior parte do tempo executado é SQL, ou com vários
  usuários que só usam SQL, candidatos a um SQL Warehouse serverless.
- **Fontes:** `audit` (`notebook.runCommand` com `commandLanguage`, `executionTime` e `clusterId`;
  **exige audit verboso**), `clusters`, `node_timeline` (horas ligado), `billing_usage`, `list_prices`
  (`c13_sql_em_all_purpose.sql`). Horas ativas de SQL = janelas de 10 min com algum comando SQL. Sem
  audit verboso, o check fica sem linhas.
- **Limiares:** `C13.comandos_min` = 20; `C13.fracao_sql_min` = 0,8 (substituir o cluster) ou
  `C13.usuarios_so_sql_min` = 3 (reduzir o cluster).
- **Economia:** custo atual do cluster (DBU + VM; VM medida pelo `cloud_infra_cost` quando houver,
  senão `preco_vm × horas ligado × (1 + workers mínimos)`) − warehouse estimado
  (`horas ativas de SQL × (1 + C13.folga_auto_stop) × C13.dbu_h_warehouse × preço SQL Serverless`).
  Premissas: folga de auto-stop 0,2; 12 DBU/h (Small). Quando só parte dos usuários é só SQL, a economia
  é uma faixa de zero a `custo × fração SQL − warehouse`, com o ponto central em
  `C13.reducao_parcial` = 0,5 (confiança baixa). O DBU do SQL Serverless é mais alto que o do
  all-purpose; o achado mostra a conta inteira e fica sem economia quando o warehouse sai mais caro.
- **Confiança:** média (substituir) ou baixa (reduzir, ou sem preço de VM). **Esforço:** médio.
- **Correção:** só passo a passo (warehouse serverless com auto-stop, `CAN_USE` ao grupo, troca no
  notebook ou no Power BI/AI/BI).
- **Cascata:** depois do C02, sobre o mesmo `cluster:<id>`.

### C33 · Jobs sem guard-rails (timeout, duração, tamanho)

- **Detecta:** jobs sem `timeout_seconds` e sem regra de saúde `RUN_DURATION_SECONDS` que já tiveram
  execução anômala (muito longa ou várias vezes a mediana) ou usam job cluster grande. Condição para dar
  autonomia às áreas de negócio (workflows em job compute) sem perder o controle.
- **Fontes:** `jobs` (`timeout_seconds`, `health_rules`, `tags`, `trigger_type`), `job_tasks`
  (`timeout_seconds`), `job_run_timeline`, `job_task_run_timeline`, `clusters` (job clusters),
  `billing_usage` (`c33_guardrails_jobs.sql`). Jobs contínuos ficam fora da regra de duração.
- **Limiares:** `C33.horas_max_alerta` = 8, `C33.fator_mediana` = 3 (com pelo menos
  `C33.execucoes_min` = 5 execuções e máxima ≥ 1 h), `C33.workers_alerta` = 16.
- **Economia:** nenhuma. O custo das horas acima de `fator × mediana` aparece como **custo em risco**
  (`custo do job × horas em excesso ÷ horas totais`), não como economia garantida.
- **Confiança:** média. **Esforço:** baixo.
- **Correção:** só passo a passo, com três vias: regra de saúde de duração (`fator × mediana`,
  arredondada para cima em 10 min) com aviso ao dono e timeout no dobro (JSON gerado); compute policy
  para o autoatendimento (máximo de workers, tipos de nó, tag de área obrigatória; JSON gerado); e
  budget policy por área (C36). A regra de saúde só notifica e é candidata a ação automática de baixo
  risco na Fase 2; o timeout fica como risco médio, porque pode parar uma execução legítima.
- **Cascata:** sem valor; agrupa em `job:<id>`.

### C34 · Jobs classic candidatos a serverless

- **Detecta:** jobs em job compute classic com execuções curtas (a partida pesa), CPU baixa ou tempo
  pago sem tarefa, candidatos a serverless; com trava para jobs que precisam de rede privada.
- **Fontes:** `billing_usage` (`billing_origin_product = JOBS`, não serverless), `job_run_timeline`
  (execuções), `job_task_run_timeline`, `clusters` (`cluster_source = JOB`), `node_timeline`, `jobs`
  (`c34_serverless_jobs.sql`). O `node_timeline` só cobre o tempo com nós ligados (o provisionamento não
  aparece): a fração sem tarefa é piso.
- **Parâmetros:** `padroes.regex_rede_privada` (nome do job) e `padroes.tag_rede_privada` (tag do job):
  o achado vira "bloqueado" (severidade informativa, sem economia) até haver conectividade serverless
  (NCC com Private Link/PSC).
- **Limiares:** `C34.execucoes_min` = 5 e pelo menos um sinal: `C34.min_execucao_max` = 15 min de
  cluster por execução, `C34.cpu_p50_max` = 20% ou `C34.fracao_sem_tarefa_min` = 0,3.
- **Economia (sempre faixa):** custo classic = DBU + VM (`preco_vm × horas de cluster × nós`). Faixa de
  `−C34.perda_max` (30%) a `+C34.ganho_max` (40%) do custo classic; o ponto central sobe com o número de
  sinais (0 a 3): `−perda + (ganho + perda) × sinais ÷ 3`, e só conta economia quando é positivo (2 ou 3
  sinais). Selo "Estimativa" e recomendação de A/B com um job.
- **Confiança:** baixa. **Esforço:** baixo.
- **Correção:** só passo a passo (trocar `job_clusters` por `environment` no bundle ou na interface;
  budget policy da área, C36). Automático: Fase 2 ("mover job para serverless", risco médio).
- **Cascata:** depois do C04 e antes da frequência, sobre o mesmo `job:<id>`.
- **Rede (01/12):** com `padroes.ncc_serverless` = verdadeiro a rede não bloqueia. Bloqueado com execução
  curta ou tempo sem tarefa: trava extra sugerindo pool de instâncias (passo a passo do C61).

### C36 · Orçamento por área e serverless sem budget policy

- **Detecta:** áreas (valor da tag de chargeback) cujo gasto do mês corrente projetado até o fim do mês
  passa do orçamento configurado, e áreas com serverless sem budget policy (esse gasto não aparece por
  área nos orçamentos da conta).
- **Fontes:** `billing_usage` (`custom_tags`, `product_features.is_serverless`,
  `usage_metadata.budget_policy_id`), `list_prices` (`c36_budget_area.sql`). Olha o **mês corrente até
  ontem**, independente do período da análise.
- **Parâmetro:** `orcamentos` (área → valor mensal **na moeda da instalação**), editável na aba Admin
  (`orcamentos.<área>`). O gasto de lista é convertido com desconto e câmbio no Python antes da
  comparação.
- **Limiares:** `C36.projecao_alerta` = 0,9 (projeção ÷ orçamento: alerta), `C36.consumo_critico` = 1,0
  (gasto do mês ÷ orçamento: crítico), `C36.fracao_sem_policy_min` = 0,1 (serverless sem budget policy
  ÷ serverless da área). Projeção linear: `gasto do mês ÷ dias decorridos × dias do mês`.
- **Economia:** nenhuma (evita estouro). Severidade pelo orçamento: alta se já estourou, média se a
  projeção passa do alerta, baixa só pela governança.
- **Correção:** só passo a passo (budget policy por área com a tag; budget com alerta por e-mail no
  console de conta; exige admin de conta). Cortar o gasto ao atingir o orçamento não é recurso nativo:
  o guia descreve a combinação com o C14/C33 e deixa claro que é decisão do cliente.
- **Cascata:** sem valor; agrupa em `area:<valor>`.

### C35 · Custo da ingestão por streaming (Zerobus × Lakeflow Connect)

- **Detecta:** tabelas da camada de entrada escritas com alta frequência, com o produtor, as escritas
  por dia, o GB/dia (crescimento da tabela) e o custo do produtor rateado, ao lado do custo simulado de
  Zerobus Ingest e de Lakeflow Connect. É o lado "Databricks" da conta Kafka/Debezium × Zerobus ×
  Lakeflow Connect.
- **Fontes:** `table_lineage`, `table_metrics_history` (managed), `job_task_run_timeline`,
  `node_timeline`, `billing_usage`, `list_prices` (`c35_ingestao_streaming.sql`). O custo do produtor
  soma o billing direto (job compute, pipeline) e o rateio do all-purpose pelas horas de tarefa (como
  no C06). Com uma foto só de tamanho, o GB/dia fica desconhecido.
- **Parâmetro:** `padroes.regex_camada_ingestao` (padrão `(raw|bronze)`).
- **Limiares e premissas:** `C35.escritas_dia_min` = 48; `C35.dbu_por_gb` = 0,143 (Zerobus, Jobs
  Serverless); `C35.kafka_usd_mes` e `C35.debezium_usd_mes` = 0 até a instalação informar (rateados
  pelas tabelas por GB/dia); Lakeflow Connect: `C35.gateway_dbu_h` = 1 e `C35.gateway_vm_usd_h` = 0,4
  (gateway classic 24/7, rateado) e `C35.lfc_dbu_por_gb` = 0,1 (pipeline serverless).
- **Colunas:** atual = produtor rateado + Kafka + Debezium; Zerobus = `GB/dia × dias × dbu_por_gb ×
  preço Jobs Serverless + Debezium`; Lakeflow Connect = gateway rateado + `GB/dia × dias × lfc_dbu_por_gb
  × preço Jobs Serverless`. **Nunca uma economia única**; severidade informativa.
- **Confiança:** baixa. **Esforço:** alto.
- **Correção:** só informativo + guia de POC (Zerobus com o Debezium Server; Lakeflow Connect com CDC
  já ativo).
- **Cascata:** sem valor; agrupa em `tabela:<nome>`.

### C25 · Particionamento pequeno → Liquid Clustering

- **Detecta:** tabelas particionadas com arquivo médio pequeno ou pequenas demais para particionar,
  ordenadas pelo quanto são lidas, como fatias para Liquid Clustering.
- **Fontes:** `information_schema_columns` (`partition_index`; fonte nova), `table_metrics_history`
  (managed), `table_lineage` (`c25_particionamento.sql`). O `information_schema.columns` cobre o
  metastore inteiro: numa conta grande a consulta leva alguns minutos (limite de 600 s por consulta). No
  demo, `checks_desligados.real: [C25]` evita esse tempo na análise ao vivo da fonte real.
- **Limiares:** `C25.mb_por_arquivo_max` = 32, `C25.gb_min_particionar` = 1, `C25.limite` = 100.
- **Economia:** qualitativa (leitura mais rápida, menos arquivos); sem valor. Confiança baixa.
- **Esforço:** médio. **Correção:** só passo a passo (`ALTER TABLE … CLUSTER BY (…)` ou
  `CLUSTER BY AUTO` em managed e `OPTIMIZE … FULL`), com o custo único do rewrite. Automático: não
  (reescreve dados).
- **Cascata:** sem valor; agrupa em `tabela:<nome>`.

### C39 · Propósito do workspace (configuração, não achado)

- **O que é:** a classificação de cada workspace em produção, desenvolvimento, sandbox, BI, IA/Apps ou
  misto. Não gera achado: roda antes dos outros checks e calibra limiares e severidade.
- **Fontes:** `billing_usage` (mix de gasto por produto e pessoas com gasto próprio em
  `identity_metadata.run_as`), `job_run_timeline` (execuções agendadas × manuais pelo `trigger_type`),
  `workspaces_latest` (`c39_proposito.sql`).
- **Classificação:** o nome primeiro (`padroes.regex_workspace_sandbox`, `regex_workspace_desenvolvimento`,
  `regex_workspace_producao`); depois o gasto: IA/Apps (serving, vector search, AI functions, agentes,
  Apps, Lakebase) ≥ `C39.frac_dominante` (0,6); BI (SQL, Genie) ≥ 0,6; lote (jobs, pipelines) ≥ 0,6 com
  `C39.frac_agendado_min` (0,8) das execuções agendadas = produção; interativo ≥ `C39.frac_interativo_min`
  (0,5) = sandbox com `C39.usuarios_sandbox_min` (5) pessoas ou mais, senão desenvolvimento; o resto, misto.
- **Admin:** `propositos.<workspace_id>` na aba Admin confirma ou troca o propósito (gravado com quem,
  quando e por quê); "automatico" volta ao inferido.
- **Onde aparece:** no seletor de workspaces (`proposito`, `proposito_sugerido`, `proposito_fonte`), em
  cada achado (`workspace_proposito`) e no detalhe do achado.
- **Calibra:** o limite de auto-termination do C03 (`limite_dev_min` em desenvolvimento e sandbox, também
  na camada ao vivo; sem propósito, o regex do C03); a premissa ociosa do C40
  (`C40.premissa_ociosa`); e a severidade por propósito (`C39.ajuste_severidade`, por exemplo +1 nível
  para C14, C33, C02 e C42 em produção e para C03, C40, C18 e C43 em dev e sandbox). A severidade
  original fica em `extra.severidade_base`.

### C41 · Serverless agendado em modo performance optimized

- **Detecta:** jobs serverless com gatilho agendado (`CRON`, `PERIODIC`, `FILE_ARRIVAL`, `TABLE`) e
  pipelines triggered com custo em `product_features.performance_target = 'PERFORMANCE_OPTIMIZED'`. Jobs
  sem agendamento (disparo manual ou por API, que costuma ter prazo de partida) e pipelines contínuos
  ficam fora.
- **Fontes:** `billing_usage`, `list_prices`, `jobs`, `pipelines`, `job_run_timeline`
  (`c41_serverless_performance.sql`).
- **Limiares:** `C41.custo_minimo_usd` = 50; `C41.economia_standard` = [0,1; 0,25; 0,4] e
  `C41.referencia` = 0,25; `C41.tag_sla` = `sla` (trava).
- **Economia:** a documentação diz que o modo standard consome menos DBU, sem número fixo: faixa de 10% a
  40% do custo, ponto central 25% (premissa), com recomendação de A/B (`run-now` com `performance_target =
  STANDARD`). Confiança baixa. Esforço baixo.
- **Correção:** passo a passo e, para jobs, a ação `modo_performance_standard` (risco médio, aprovação):
  só o campo `performance_target` via `jobs/update`, reversão ao valor lido; travas de Asset Bundle,
  Terraform, SLA, compute classic, sem agendamento e `les_demo` no modo demo. Pipelines: só passo a passo.
- **Cascata:** depois do C34, sobre `job:<id>` ou `pipeline:<id>`.

### C42 · Anomalia e pico de gasto por workspace × produto

- **Detecta:** dias da janela recente em que o custo de um produto num workspace passou de `fator` × a
  média da base **e** de `desvios_min` desvios-padrão **e** do mínimo diário; produto novo (sem base)
  entra se passar do mínimo. O drill-down lista os 5 recursos que mais cresceram nos dias do pico.
- **Fontes:** `billing_usage`, `list_prices` (`c42_anomalia_gasto.sql`, `c42_recursos.sql`).
- **Limiares:** `C42.janela` = 7, `C42.dias_base_min` = 14, `C42.periodo_dias` = 35 (período mínimo do
  check), `C42.custo_dia_min_usd` = 100, `C42.fator` = 2, `C42.desvios_min` = 3, `C42.alerta_alta_usd` = 1000.
- **Economia:** nenhuma. O custo acima da base aparece como custo em risco; fora da cascata e da matriz.
- **Correção:** alerta e investigação (guia com SQL de detalhe e alerta agendado). Sem ação automática.

### C18 · Model Serving de capacidade reservada sem demanda (antecipado)

- **Detecta:** endpoints de capacidade reservada (provisioned throughput, modelo próprio em CPU/GPU,
  feature serving) com custo e sem requisição no período. Pay-per-token e batch ficam fora (não cobram
  parado).
- **Fontes:** `billing_usage` (`product_features.serving_type`, `model_serving.offering_type`,
  `usage_metadata.endpoint_id`) e, opcionais, `served_entities` (escala mínima) e `endpoint_usage`
  (requisições) (`c18_serving_custo.sql`, `c18_serving_config.sql`, `c18_serving_uso.sql`).
- **Log de requisições:** `endpoint_usage` só registra endpoints com usage tracking (AI Gateway) ligado.
  Requisições do endpoint nos últimos 90 dias provam o log; sem elas, zero requisição não prova nada.
- **Economia:** com o log provado, 100% do custo (apagar ou escalar a zero), confiança média; sem o log
  ou sem as tabelas `system.serving`, alerta de confiança baixa e sem valor.
- **Correção:** só passo a passo (scale-to-zero, `min_provisioned_throughput = 0` ou apagar). Nunca
  automático (partida a frio).
- **Cascata:** `serving:<id>`, mesma alavanca do C40 ("escala a zero").

### C40 · Recursos que não escalam a zero

- **Detecta:** warehouse com `min_num_clusters > 1` ou classic cobrado em ≥ `frac_horas` das horas;
  serving de capacidade reservada sem scale-to-zero (escala mínima > 0, ou configuração desconhecida com
  cobrança contínua); compute do Lakebase sempre ligado (`COMPUTE_NODE_ALWAYS_ON_MIN` ou cobrança
  contínua); pools com `min_idle_instances > 0`.
- **Fontes:** `billing_usage` (horas com cobrança por recurso, contando cada hora uma vez),
  `warehouses`, `instance_pools` e, opcionais, `query_history` (horas com consulta), `served_entities` e
  `endpoint_usage` (`c40_sempre_ligado.sql`, `c40_demanda_warehouse.sql`, `c40_pools.sql` e as do C18).
- **Limiares:** `C40.frac_horas` = 0,95, `C40.custo_minimo_usd` = 100, `C40.premissa_ociosa` por
  propósito (0,5 em desenvolvimento e sandbox; 0 nos demais).
- **Economia:** `custo × fator × fração ociosa`. Fração ociosa = 1 − horas com demanda ÷ horas ligadas
  (medida) ou a premissa do propósito; fator = `(min − 1) ÷ min` no warehouse com mínimo > 1, senão 1.
  Pools: sem valor (a economia é do C21 do mesmo pool). Warehouse sem linha em `compute.warehouses` fica
  fora.
- **Correção:** passo a passo; warehouse com mínimo > 1: ação `min_clusters_warehouse` (baixo risco,
  `min_num_clusters → 1` com a especificação completa, reversão). Serving e Lakebase: só passo a passo.
- **Cascata:** antes de C04, C44 e C05; mesma alavanca do C18 no mesmo endpoint.

### C43 · Workers on-demand onde spot/preemptible serve

- **Detecta:** clusters classic (UI, API e job clusters agregados por job) com workers on-demand
  (`availability` on-demand ou `first_on_demand` maior que os workers) e custo de DBU no período.
  Clusters de jobs contínuos e jobs com a tag de SLA ficam fora.
- **Fontes:** `clusters` (`aws_attributes`, `azure_attributes`, `gcp_attributes`), `billing_usage`,
  `node_timeline`, `job_task_run_timeline`, `jobs` (`c43_spot.sql`).
- **Adaptador por cloud:** AWS `SPOT_WITH_FALLBACK` e Azure `SPOT_WITH_FALLBACK_AZURE` (com
  `first_on_demand = 1`); GCP `PREEMPTIBLE_WITH_FALLBACK_GCP`, **a validar no piloto** (o valor legado
  `use_preemptible_executors` também é lido). A cloud sai do próprio valor de `availability`.
- **Limiares:** `C43.custo_minimo_usd` = 50, `C43.desconto_vm_spot` = 0,6, `C43.fracao_vm_workers` = 0,85,
  `C43.perda_preempcao` = 0,1.
- **Economia:** VM dos workers × desconto × (1 − perda). VM medida (`cloud_infra_cost` × fração dos
  workers) ou preço do adaptador × horas de workers (ou horas do cluster × workers médios). Confiança
  média (baixa em GCP ou sem preço de VM).
- **Correção:** só passo a passo; automático na Fase 2 (risco médio, padrão do Photon).
- **Cascata:** pote de VM (`vm:<objeto>`), ver o item 9 da seção 2.

### C44 · Warehouse super ou subdimensionado (histórico de consultas)

- **Detecta:** pelo `query_history`, warehouse **subdimensionado** (fila > 1 s em ≥ `frac_fila_alerta`
  das consultas ou spill em ≥ `frac_spill_alerta`) e **superdimensionado** (Medium ou maior, sem fila nem
  spill e p95 ≤ `p95_curta_s`). Real-time fica fora. Completa o C05.
- **Fontes:** `query_history`, `warehouses`, `billing_usage` (`c44_warehouse_dimensionamento.sql`). O
  tamanho vem como `X_SMALL`, `LARGE`, `2X_SMALL`: o SQL normaliza.
- **Limiares:** `C44.consultas_min` = 100, `C44.custo_minimo_usd` = 50, `C44.frac_fila_alerta` = 0,05,
  `C44.frac_spill_alerta` = 0,02, `C44.p95_curta_s` = 10, `C44.economia_degrau` = 0,5,
  `C44.premissa_conservadora` = 0,3.
- **Economia:** superdimensionado: 30% do custo (central; teto 50% descendo um degrau). Subdimensionado:
  achado de performance sem economia (fila → `max_num_clusters`; spill → tamanho).
- **Correção:** só passo a passo; "redimensionar warehouse" na Fase 2 (risco médio).
- **Cascata:** depois do C40 e antes do C05, sobre `warehouse:<id>`.

### C45 · Tempestividade consumida (cadência × leitura)

- **Pergunta:** a tabela final é atualizada com mais frequência do que os usuários a leem? Analisa jobs e
  pipelines, faz a linhagem até o dado final do fluxo, mede com que frequência cada consumidor realmente lê
  e sugere a cadência que atende o consumidor mais exigente, sem piorar ninguém. A aba **Tempestividade**
  mostra a lista e o diagrama do fluxo inteiro.
- **Fontes:** `table_lineage` (`c45_linhagem.sql`: escritas de jobs e pipelines nos workspaces da análise e
  leituras dessas tabelas em **qualquer** workspace, inclusive por view), `job_run_timeline`, `jobs`,
  `pipelines`, `job_task_run_timeline`, `node_timeline` e billing (`c45_produtores.sql`: cadência e custo do
  produtor, como no C06) e, opcional, `query_history` ligado pelo `statement_id` (`c45_consultas.sql`: nomeia
  como "BI externo" a leitura de usuário vinda de Power BI, Tableau etc.).
- **Grafo:** produtor (`job:<id>`, `pipeline:<id>`) → tabela → leitor. Um job ou pipeline que lê e escreve é
  um nó intermediário; o que só lê é consumidor final, como dashboards (`dashboard_id`), Genie spaces
  (`genie_space_id`), queries (`sql_query_id`), notebooks, alertas, apps e usuários (`created_by`).
- **Cadência atual:** job: p50 do intervalo entre o início das execuções; contínuo quando o gatilho é
  `CONTINUOUS` ou o job roda 20 h por dia ou mais. Pipeline: contínuo pelo `settings.continuous`; triggered
  e job sem execuções: p50 do intervalo entre escritas na linhagem.
- **Cadência consumida:** leituras do mesmo consumidor na mesma tabela a menos de `sessao_min` minutos
  contam como uma (um dashboard dispara várias consultas por atualização). Por consumidor e tabela: p50 e
  p90 do intervalo entre leituras distintas, dias com leitura, quem leu, as 5 últimas leituras e o
  histograma por hora no `fuso_horario` da instalação.
- **Heurística da necessidade:** necessidade do consumidor = p50 do intervalo entre leituras ×
  `fator_necessidade`. Com menos de `leituras_min` leituras no período, o consumidor é **esporádico** e a
  necessidade assumida é `necessidade_esporadica_min` (diária), com confiança baixa.
- **Propagação:** necessidade de uma tabela = mínimo entre os consumidores dela; necessidade de um job que
  lê e escreve = mínimo entre as tabelas que ele escreve. Ou seja, a necessidade de um nó é a do consumidor
  mais exigente em **todos** os caminhos abaixo dele. Um ramo sem consumidor não limita. O consumidor que
  define o mínimo é o **consumidor limitante**, guardado com o caminho até o produtor. Além de
  `profundidade_max` saltos, o leitor conta como final (e a confiança cai).
- **Sugestão:** a maior cadência de `cadencias_min` (5, 15, 30, 60 min, 2 h, 6 h, diária) que é ≤ a
  necessidade e mais espaçada que a atual × `folga_atual`; quem roda em rajadas também precisa reduzir as
  execuções por dia (o piso usa o intervalo médio do dia). Sem cadência assim, ou se ela não reduz o custo,
  o produtor fica **limitado** (não vira achado; aparece na aba).
- **Limiares:** `C45.sessao_min` = 3, `leituras_min` = 5, `necessidade_esporadica_min` = 1440,
  `fator_necessidade` = 1,0, `folga_atual` = 1,2, `cadencias_min`, `profundidade_max` = 8, `nos_max` = 80
  (só o diagrama), `max_arestas` = 20000, `custo_minimo_usd` = 20, `minutos_execucao_continuo` = 10,
  `dias_minimos` = 7, `dias_sem_execucao_parado` = 7.
- **Fora da linhagem:** tabelas internas (nome iniciado por `__`, `event_log_*` e catálogos
  `__databricks_internal`), as mesmas do C46; elas enchiam o grafo e gastavam o limite de arestas.
- **Produtor parado:** sem escrita na linhagem nem execução há `dias_sem_execucao_parado` dias, contados da
  atividade mais recente vista na linhagem, o fluxo sai com status "parado" e não vira achado (job desligado no
  meio da janela).
- **Na aba:** o consumidor limitante mostra a leitura na tabela do fluxo (o nó guarda a dele em todas as tabelas);
  a tabela lista os escritores mesmo quando eles ficam fora do diagrama e diz quantos leitores a linhagem tinha
  antes do limite de arestas; o CSV traz uma linha por fluxo.
- **Economia:** a mesma lógica do C06 sobre a base líquida do C02 (direto + all-purpose × razão de preço):
  custo por execução × execuções evitadas, com fator de partida. Streaming contínuo: custo-hora × horas
  evitadas, com execuções triggered/availableNow de `minutos_execucao_continuo` cada.
- **Confiança:** alta com job agendado (cron ou periódico), todos os ramos com consumidor e o limitante com
  leituras suficientes; média com ramo sem consumidor, pipeline ou contínuo; baixa com consumidor
  esporádico, grafo truncado (`max_arestas` ou profundidade), menos de `dias_minimos` dias de leitura ou
  nenhum consumidor conhecido. **Sem consumidor conhecido:** achado de confiança baixa, sem economia e sem
  automação (o C08 trata a tabela escrita e não lida).
- **Correção:** guia `ajustar_cadencia` (cron do job, trigger do streaming com `availableNow` agendado ou
  pipeline continuous → triggered, sempre validando com os donos dos consumidores). Ação automática
  `ajustar_agendamento` (risco médio) só para jobs com cron ou gatilho periódico.
- **Cascata:** alavanca "frequência" com C06, C07 e C22 no mesmo `job:<id>` ou `pipeline:<id>` (fica a maior)
  e conciliação do item 10 da seção 2.

### C61 · Jobs curtos em all-purpose: a partida pesa

- **Detecta:** jobs (`JOB_RUN` e `SUBMIT_RUN`) em all-purpose compartilhado com duração mediana da
  tarefa menor que a partida de um job cluster e frequência alta. Caso típico: o cluster é compartilhado
  de propósito porque o job cluster demorava mais para ligar do que para rodar.
- **Fontes:** `job_run_timeline`, `job_task_run_timeline`, `clusters`, `node_timeline`, `jobs`,
  `table_lineage` e `billing_usage` (`c61_jobs_curtos_all_purpose.sql`).
- **Partida:** medida nos job clusters do workspace = mediana de (1º nó do driver no `node_timeline` −
  início da 1ª tarefa). O início do run e o da 1ª tarefa coincidem nas system tables (validado em 01/12:
  p50 = 0 s em 23 mil runs de job cluster); a partida fica dentro da tarefa e aparece no 1º nó (p50 de
  3,3 min e p90 de 5,0 min em 51 job clusters do workspace de demonstração; 3,9 e 5,0 min na conta).
  Vale a medida com pelo menos `C61.partida_amostras_min` job clusters e valor positivo; senão
  `C61.partida_job_cluster_min` (6 min, ajustável em Admin).
- **Limiares:** `C61.execucoes_min` = 20, `C61.execucoes_dia_min` = 24; duração mediana < partida.
- **Caminhos (custo do período, mesmo tamanho e mesma VM):** `atual` = (DBU + VM do cluster) × horas de
  tarefa do job ÷ horas ligado; (a) **pool** = execuções × (duração + `C61.partida_pool_min`) × (DBU de
  jobs + VM) + VM de `C61.pool_instancias_ociosas` instância 24x7; (b) **serverless** = execuções ×
  duração × (DBU de jobs + VM) × `C61.serverless_fator` (faixa 0,8–1,3, centro 1,0; sem partida);
  (c) **job compute sem pool** = execuções × (duração + partida) × (DBU de jobs + VM), mais a espera da
  partida em cada execução; (d) **all-purpose dimensionado** = atual (auto-termination curto,
  consolidação num job multitask, policy). DBU e VM pagos durante a partida (premissa).
- **Regra de decisão (01/12):** serverless é o padrão quando a partida pesa (sempre, neste check) ou o
  job não acessa a rede interna. Pool ou all-purpose dimensionado (o mais barato dos dois) só quando o job
  **precisa da rede interna** e o serverless não tem NCC (`padroes.ncc_serverless` = falso). Rede interna,
  do sinal mais forte ao mais fraco: nome/tag da instalação (`padroes.regex_rede_privada`,
  `padroes.tag_rede_privada`; confiança alta), leitura de path fora do Unity Catalog na linhagem (média),
  leitura só de tabelas do Unity Catalog = não precisa (média), sem sinal = não precisa com confiança
  baixa (JDBC, Kafka e APIs não aparecem na linhagem). O motivo sai no achado.
- **Economia:** atual − custo do caminho recomendado. **Confiança:** média com partida medida e sinal de
  rede; senão baixa. **Esforço:** médio (baixo no all-purpose dimensionado).
- **Correção:** só passo a passo (`partida_jobs_curtos`), com os quatro caminhos; nenhuma ação automática.
- **C02:** a economia do C02 do mesmo cluster cai na fração das horas de tarefa desses jobs, e o achado
  ganha a ressalva apontando para o C61 (`checks6.conciliar_c61`). **Cascata:** logo depois do C02, um
  achado por job, base = cluster inteiro (DBU + VM); jobs que vão para serverless levam a parte deles da
  VM do cluster no C43.

## 5. Ações por check

| Check | Ação automática | Risco |
|---|---|---|
| C03 | `definir_auto_termination` | Baixo |
| C05 (auto-stop alto) | `auto_stop_warehouse` | Baixo |
| C08 | `quarentena_tabela` | Baixo |
| C10 (recurso) | `aplicar_tag` | Baixo |
| C12 (managed) | `predictive_optimization` | Baixo |
| C14 (nível 1) | `pausar_job` | Baixo |
| C02 (camada ao vivo, por job) | `migrar_job_compute` | Médio |
| C16 | `ligar_photon` | Médio |
| C40 (warehouse com mínimo > 1) | `min_clusters_warehouse` | Baixo |
| C41 (job) | `modo_performance_standard` | Médio |
| C45 (job com cron ou periódico, confiança média ou alta) | `ajustar_agendamento`: troca só o `schedule` (cron, mantendo segundo e minuto; diária uma hora antes da primeira leitura do limitante) ou o `trigger.periodic`, nunca acima da cadência necessária; travas de bundle, Terraform, contínuo, pausado, `les_demo` e confiança baixa; reversão para o valor lido no dry-run | Médio |
| C01, C04, C06, C07, C09, C15, C19, C21, C22, C24 | Nenhuma: só passo a passo | — |
| C18, C39, C42, C43, C44 | Nenhuma: só passo a passo (C18 tem partida a frio; C43 e C44 ficam para a Fase 2) | — |
| C13, C25, C32, C33, C34, C35, C36, C38 | Nenhuma: só passo a passo (C32 para e reinicia streams; C34 é a Fase 2, "mover job para serverless", risco médio; a regra de saúde de duração do C33 é candidata de baixo risco na Fase 2) | — |
