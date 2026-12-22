# Instalação do Lakehouse Efficiency Studio

Este guia descreve como instalar o Lakehouse Efficiency Studio num workspace Databricks (o
"workspace hub"), em modo de produção ou de demonstração. A instalação leva cerca de uma hora
quando as permissões já estão disponíveis; o tempo de máquina é de ~15 min (ensaio de 30/11/2026, do zero:
`prereqs` 1 min 53 s, deploy 30 s, `--pos-deploy` 1 min 18 s, `bundle run` 2 min 49 s, Saúde 2 min 17 s e a
primeira análise de 1 workspace 5 min 30 s, com o C25).

Documentos relacionados: [Operação](OPERACAO.md), [Segurança](SEGURANCA.md) e [Regras](REGRAS.md).

## 1. O que é instalado

| Peça | Onde fica | Quem cria |
|---|---|---|
| Databricks App `lakehouse-efficiency-studio` (FastAPI + React; nome em `app_nome`) | Workspace hub | `databricks bundle deploy` |
| Schema do app (`schema_app`): snapshots, achados, mudanças e auditoria | `<catálogo>` | `install/prereqs.py`; as tabelas são criadas pelo app na partida |
| Schema de controle (`schema_controle`): versão do schema e ajustes do admin | `<catálogo>` | `install/prereqs.py`; tabelas criadas pelo app |
| Schema de fontes (`schema_fontes`): views sobre `system.*` (produção) ou sobre os dados sintéticos (demo) | `<catálogo>` | `install/prereqs.py` |
| Grupos `les-usuarios`, `les-aprovadores`, `les-admins` (nomes configuráveis) | Workspace hub | `install/prereqs.py` |
| Secret scope do SP executor (com a chave reservada `nao-configurado` enquanto o modo automático estiver desligado) | Workspace hub | `install/prereqs.py` ou `install/executor.py` |
| SP executor `sp-les-executor` (opcional) | Workspace hub e workspaces remotos escolhidos | `install/executor.py` |
| Experimento MLflow para traces de IA (opcional) | Workspace hub | `install/prereqs.py` (o `--pos-deploy` dá `CAN_EDIT` ao SP do app) |
| Job diário de regeneração dos dados sintéticos | Workspace hub, **só no demo** | `databricks bundle deploy -t demo` |

O app lê as system tables sempre pela camada de views, com a identidade do próprio app (o "SP
leitor"). As correções automáticas, quando ligadas, são feitas por um segundo service principal
(o "SP executor"), sem perfil de administrador. Detalhes em [Segurança](SEGURANCA.md).

## 2. Pré-requisitos

### 2.1 Ferramentas na máquina do instalador

- Databricks CLI com um profile apontando para o workspace hub (`<perfil>`).
- Python 3.11 com `databricks-sdk`, `pyyaml` e `requests`.
- Uma cópia deste repositório. Os scripts de instalação rodam localmente e usam o profile da CLI.

### 2.2 Papéis e quem concede o quê

| Quem | O que precisa fazer ou conceder |
|---|---|
| Admin do metastore | Habilitar os system schemas `billing`, `compute`, `lakeflow`, `access`, `query`, `storage` e `serving` (opcional: sem ele, C18 e C40 rodam só pelo billing), e conceder `USE SCHEMA` e `SELECT` neles ao instalador (que será o dono das views de fontes) |
| Admin do workspace hub | Rodar `prereqs.py` e `executor.py`: criar grupos, secret scope e o SP executor; gerar o segredo OAuth do SP; definir permissões do app; confirmar que Databricks Apps e os escopos de identidade de apps (`iam.current-user:read`, `iam.access-control:read`) estão liberados no workspace |
| Dono do `<catálogo>` (ou alguém com `CREATE SCHEMA` e poder de conceder grants nele) | Criar os schemas do produto e conceder os grants mínimos ao SP do app e ao SP executor |
| Dono do SQL warehouse | Dar `CAN_MANAGE` ao instalador (o bundle concede `CAN_USE` ao app; o `executor.py` concede `CAN_USE` ao SP executor) |
| Admin de conta | Só se o SP executor for agir em workspaces remotos: adicionar o mesmo SP, como usuário comum, a cada workspace escolhido |
| Donos dos objetos que o modo automático pode alterar | Conceder `CAN_MANAGE` ao SP executor só nos clusters, jobs e warehouses aprovados pela gestão de mudanças |

Na prática, o instalador costuma ser um admin do workspace hub que também é dono do catálogo do
app. Ele não é usado pelo app em tempo de execução.

### 2.3 Recursos do workspace

- **SQL warehouse** (serverless recomendado). Todas as consultas do app e dos scripts rodam nele.
- **Endpoint da Foundation Model API** (padrão `databricks-claude-sonnet-5-5`). Sem ele, o app
  funciona sem explicações de IA e os guias saem só do template.
- **Databricks Apps** disponível na região do workspace hub.

### 2.4 Recomendação: catálogo dedicado, sem grants amplos

Instale o produto num catálogo dedicado, sem `SELECT`, `USE CATALOG` ou `ALL PRIVILEGES` para
`users`, `account users` ou outros grupos amplos.

O motivo: no Unity Catalog uma view lê com os privilégios do dono. As views de fontes são
`SELECT * FROM system.<schema>.<tabela>` e pertencem ao instalador. Quem tiver `SELECT` numa dessas
views lê o conteúdo da system table correspondente (custo, configuração e auditoria de todos os
workspaces da região) sem ter grant nenhum em `system.*`. Por isso o produto concede `SELECT` nas
views só ao SP do app, e o relatório de permissões aponta qualquer grant herdado do catálogo ou do
metastore.

## 3. Configuração

Edite `config/lakehouse-efficiency-studio.yaml` antes de rodar os scripts. Numa instalação nova, parta de
`config/exemplo-producao.yaml` (o pacote de instalação já traz esse modelo no lugar da configuração do demo) ou do
exemplo do cliente em `install/config-<cliente>.example.yaml`, quando houver; o código do produto não lê esses
exemplos. O `prereqs.py` valida o arquivo e grava `app/les_config.yaml`, que o app lê na partida. Não edite
`app/les_config.yaml` à mão. Todos os scripts aceitam `--config <arquivo>` para usar outro arquivo.

| Grupo de chaves | Para que serve |
|---|---|
| `versao_config` | Versão do formato do arquivo |
| `modo`, `preset_demo`, `fonte_dados` | `producao` (views sobre `system.*`) ou `demo` (views sobre dados sintéticos). Em `demo`, `preset_demo` escolhe o cenário em `demo/presets/` e `fonte_dados` define a fonte padrão: `sintetico`, `real` ou `misto`. Em produção a fonte é sempre `real` |
| `organizacao.nome`, `organizacao.logo` | Nome exibido no cabeçalho e nos textos da IA; logo opcional |
| `cloud`, `regiao` | `gcp`, `aws` ou `azure`; escolhe o adaptador de cloud (fator de DBU do Photon e preço de VM de referência) |
| `idioma_padrao`, `tema` | `pt-BR` ou `en`; `neutro` ou `databricks` |
| `moeda`, `cambio`, `desconto` | Moeda de exibição, unidades da moeda por 1 USD e desconto contratual geral (0 a 1). Os preços de lista vêm em USD |
| `catalogo_app`, `schema_app`, `schema_controle`, `schema_fontes` | Catálogo e schemas do produto. Em demo também `schema_sintetico` e, para fonte real ou mista, `schema_fontes_real` |
| `restringir_fontes` | Só em produção e só quando o catálogo herda grants amplos (sem catálogo dedicado): as views de fontes filtram por `current_user()` e só devolvem linhas para o instalador e o SP do app. Padrão `false` |
| `app_nome` | Nome do Databricks App; o mesmo da variável `app_name` do bundle (`--var app_name=` ou `BUNDLE_VAR_app_name`). Outra instância no mesmo workspace usa outro nome |
| `mlflow_experimento_id` | Experimento dos traces de IA; gravado pelo `prereqs.py` (vazio desliga o tracing) |
| `warehouse_id`, `workspace_hub`, `llm_endpoint` | Warehouse das consultas, host do workspace hub e endpoint do LLM |
| `tag_chargeback.chave`, `tag_chargeback.valores` | Tag de centro de custo verificada pelo C10 e valores aceitos pela ação "aplicar tag" |
| `orquestrador_externo.nome`, `regex_run_name` | Nome exibido do orquestrador (ex.: Airflow) e a regex que remove datas e sufixos do `run_name` das execuções `SUBMIT_RUN` |
| `fontes_streaming` | Rótulos usados nos guias (ex.: Kafka) |
| `padroes.regex_sandbox` | Catálogos de exploração/sandbox (C09); vazio desliga |
| `padroes.regex_safra` | Nome de tabela com data ("safra", C09) |
| `padroes.regex_camada_ingestao` | Tabelas da camada de entrada (C35), padrão `raw`/`bronze` |
| `padroes.regex_rede_privada`, `padroes.tag_rede_privada` | Jobs que precisam de rede privada sem conectividade serverless (C34): nome ou tag |
| `padroes.regex_policy_jobs` | Policy de autoatendimento de workflows (recorte do C02) |
| `orcamentos` | Orçamento mensal por área (valor da tag de chargeback), na moeda da instalação (C36); editável no Admin |
| `limiares` | Limiares desta instalação por cima de `app/rules/thresholds.yaml` (ex.: `C14.falhas_consecutivas: 3`, custos de Kafka e Debezium do C35) |
| `checks_desligados` | Checks que não rodam por origem (`sintetico`, `real`), ex.: `real: [C25]` |
| `grupos.usuarios`, `grupos.aprovadores`, `grupos.admins` | Grupos do workspace que viram os papéis usuário, aprovador e admin |
| `executor.*` | Nome do SP executor, `client_id` (preenchido pelo `executor.py`), secret scope e chave do segredo, e a lista de hosts em que o executor pode agir |
| `modo_automatico.global`, `modo_automatico.por_acao.*` | Liga ou desliga o modo automático inteiro e cada ação do catálogo |
| `aprovacao.aprovacao_obrigatoria_riscos`, `duas_pessoas_riscos`, `exigir_numero_mudanca` | Quais riscos exigem aprovação explícita, quais exigem duas pessoas e se o número da mudança é obrigatório. Recomendação para produção: `[medio, alto]` nas duas listas |
| `periodo_padrao_dias` | Período padrão da análise |
| `mlflow_experimento` (opcional) | Caminho do experimento de traces; sem a chave, o padrão fica na pasta do instalador |

Os limiares das regras ficam em `app/rules/thresholds.yaml` (ver [Regras](REGRAS.md)). Parte da
configuração pode ser ajustada depois, sem novo deploy, na aba **Admin e saúde** (ver
[Operação](OPERACAO.md)).

## 4. Passo a passo (produção)

Rode os comandos na raiz do repositório, nesta ordem.

### Passo 1: pré-requisitos e camada de fontes

```bash
python install/prereqs.py --profile <perfil>
```

O script pergunta antes de criar cada item (use `--yes` para não perguntar) e:

1. Testa a leitura das system tables usadas pelas regras e mostra as que faltam.
2. Confere o warehouse, o endpoint de LLM e a disponibilidade do Databricks Apps.
3. Cria, se faltarem, os schemas `schema_app`, `schema_controle` e `schema_fontes`.
4. Cria os três grupos do produto (`--adicionar-me` coloca o instalador neles; útil no demo).
5. Cria as views da camada de fontes (`CREATE OR REPLACE VIEW ... AS SELECT * FROM system...`).
6. Cria o secret scope do SP executor. Com o modo automático desligado, guarda nele a chave reservada
   `nao-configurado`: o bundle declara o recurso do segredo e precisa que a chave exista; sem `client_id` do
   executor, o app não usa o segredo, e o `executor.py` troca a chave pelo segredo real quando o automático for ligado.
7. Cria (se faltar) o experimento do MLflow Tracing e grava o ID em `mlflow_experimento_id`.
8. Grava `app/les_config.yaml`.

Com `restringir_fontes: true`, as views só devolvem linhas para o instalador até o `--pos-deploy`, que as recria
incluindo o SP do app.

### Passo 2: SP executor (só com o modo automático ligado)

```bash
python install/executor.py --profile <perfil> [--dias-segredo 30]
```

Cria (ou reaproveita) o service principal `sp-les-executor` com acesso ao workspace e o entitlement
`databricks-sql-access` (exigido pelas APIs de warehouse e de SQL usadas no auto-stop e na quarentena), sem perfil de
admin, gera um segredo OAuth com validade curta (30 dias por padrão), guarda o segredo em
`<secret_scope>/<secret_key>` e grava o application ID em `config/lakehouse-efficiency-studio.yaml`,
`app/les_config.yaml` (o application ID não é segredo; vale no próximo `bundle deploy`). Em seguida emite um token e
falha se o SP estiver no grupo `admins`.

Depois, conceda ao SP executor, manualmente, só o necessário para as ações ligadas:

| Ação | Permissão do SP executor |
|---|---|
| Auto-termination, tag em cluster | `CAN_MANAGE` nos clusters aprovados |
| Pausar job, tag em job, migrar para job compute, ligar Photon | `CAN_MANAGE` nos jobs aprovados |
| Auto-stop de warehouse | `CAN_MANAGE` nos warehouses aprovados |
| Quarentena de tabela | `USE CATALOG`, `USE SCHEMA`, `SELECT`, `MODIFY` e `APPLY TAG` nas tabelas alvo, e `CAN_USE` no warehouse do app |
| Predictive optimization | `USE CATALOG`, `USE SCHEMA` e `MANAGE` nos schemas alvo |

Nunca conceda permissões no workspace inteiro. Para workspaces remotos, um admin de conta adiciona o
mesmo SP como usuário comum e o host entra em `executor.workspaces`. Mais detalhes em
`install/executor.md`.

Com `modo_automatico.global: desligado`, pule este passo: o `prereqs.py` já reservou a chave do segredo que o
bundle declara. Sem `client_id`, o app não usa o executor.

### Passo 3: deploy do bundle

O target `prod` não tem host fixo: o profile da CLI define o workspace hub. Informe as variáveis que
não têm valor padrão ou que diferem do padrão, por `--var` ou, para não repetir em cada comando `bundle`
(deploy, run, destroy), por variáveis de ambiente `BUNDLE_VAR_<nome>`:

```bash
export BUNDLE_VAR_warehouse_id=<id-do-warehouse>
export BUNDLE_VAR_app_name=<app_nome>                 # padrão: lakehouse-efficiency-studio
export BUNDLE_VAR_llm_endpoint=<endpoint>             # padrão: databricks-claude-sonnet-5-5
export BUNDLE_VAR_executor_secret_scope=<scope>       # padrão: les (o mesmo de executor.secret_scope)
databricks bundle deploy -t prod -p <perfil>
```

O deploy cria o app com três recursos: o warehouse (`CAN_USE`), o endpoint de LLM (`CAN_QUERY`) e o
segredo do executor (`READ`). O app não pede escopos de dados da pessoa.

O job diário de regeneração dos dados sintéticos fica declarado só no alvo `demo` do `databricks.yml`;
o alvo `prod` não o cria. O `app/app.yaml` não tem valores da instância: o application ID do executor e o
experimento do MLflow vêm de `app/les_config.yaml`.

### Passo 4: grants do SP do app e relatório de permissões

```bash
python install/prereqs.py --profile <perfil> --pos-deploy
```

O script descobre o service principal criado para o app (pelo nome em `app_nome`) e:

1. Concede ao SP do app (SP leitor) só o mínimo: `USE CATALOG` no catálogo; `USE SCHEMA` e `SELECT`
   no schema de fontes; `USE SCHEMA`, `SELECT`, `MODIFY` e `CREATE TABLE` nos schemas do app e de
   controle.
2. Define as permissões do app: `CAN_USE` para o grupo de usuários e `CAN_MANAGE` para o grupo de
   admins. Se encontrar permissão para `users`, `account users` ou `all users`, avisa para remover.
3. Dá `CAN_EDIT` no experimento do MLflow Tracing só ao SP do app (e, com `restringir_fontes`, recria as views
   de fontes com o SP do app entre os leitores).
4. Gera o relatório de permissões efetivas (seção 5) e termina com código 2 se houver problema.

Para o dry-run e a camada ao vivo, o SP do app também precisa enxergar os objetos analisados.
Conceda o menor nível que permite ler cada objeto (`CAN_VIEW` em jobs e warehouses, `CAN_ATTACH_TO`
em clusters) e `USE SCHEMA` mais `SELECT` (ou `BROWSE`) nas tabelas e schemas que podem receber
quarentena ou predictive optimization.

### Passo 5: iniciar o app

```bash
databricks bundle run lakehouse_efficiency_studio -t prod -p <perfil>
```

Na partida, o app cria as tabelas Delta que faltam e aplica as migrações de schema.

### Passo 6: verificação

Abra o app com uma pessoa do grupo de admins, vá em **Admin e saúde** e clique em **Rodar
verificação**. Confira fontes e colunas, modelo de linguagem, token do executor em cada workspace,
gravação no schema de controle e MLflow Tracing.

## 5. Relatório de permissões

O `--pos-deploy` grava `install/relatorio-permissoes-<AAAAMMDD>.md` com:

- os grants de cada schema do produto (principal, privilégio e se é direto ou herdado do catálogo ou
  do metastore);
- as permissões do app;
- as identidades (SP leitor, SP executor e workspaces do executor) e o estado do modo automático;
- **Problemas**: grants diretos amplos, `SELECT` nas views de fontes para alguém além do SP do app
  e escritores inesperados no schema de controle. Com algum problema, o script sai com código 2;
- **Avisos**: os mesmos casos quando o grant é herdado. Nesse caso o relatório recomenda o catálogo
  dedicado.

Guarde o relatório junto com a documentação da mudança. Rode o `--pos-deploy` de novo depois de
corrigir os grants.

## 6. MLflow Tracing (opcional)

O app registra as chamadas de IA (explicação e guia) como traces do MLflow quando duas condições
valem: o pacote `mlflow-skinny` está instalado (já está em `app/requirements.txt`) e há um experimento em
`mlflow_experimento_id` (ou na variável de ambiente `LES_MLFLOW_EXPERIMENT_ID`).

1. O `prereqs.py` (antes do deploy) cria o experimento (em `mlflow_experimento` ou, sem essa chave, em
   `/Users/<instalador>/<app_nome>/traces`) e grava o ID em `mlflow_experimento_id`, que vai no deploy.
2. O `--pos-deploy` dá `CAN_EDIT` ao SP do app. Se o experimento mudar, ele avisa para repetir prereqs, deploy e run.

Sem experimento, o tracing fica desligado e o app funciona igual. A aba Saúde mostra o estado. Os
traces guardam só o prompt com metadados do achado e a resposta (ver [Segurança](SEGURANCA.md)).

## 7. Instalação de demonstração

O target `demo` usa dados sintéticos e recursos reais baratos marcados com a tag `les_demo=true`.
Em `config/lakehouse-efficiency-studio.yaml`, use `modo: demo`. Ordem:

```bash
python install/prereqs.py --profile <perfil> --yes --adicionar-me   # schemas, grupos e scope
python demo/recursos_reais.py --profile <perfil> --disparar-falhas 5 # recursos reais com les_demo=true
python demo/gerar_sintetico.py --profile <perfil>                   # dados sintéticos do preset
python install/prereqs.py --profile <perfil> --yes                  # views sobre os sintéticos
python install/executor.py --profile <perfil>
databricks bundle deploy -t demo -p <perfil>
python install/prereqs.py --profile <perfil> --pos-deploy
databricks bundle run lakehouse_efficiency_studio -t demo -p <perfil>
```

`demo/recursos_reais.py` cria, todos com a tag `les_demo=true`: um cluster all-purpose single node
sem auto-termination (criado e desligado em seguida), um job serverless agendado a cada 6 horas que
falha de propósito, um warehouse serverless 2X-Small com auto-stop de 60 min (parado), uma tabela para
a quarentena e um schema sem predictive optimization. Os IDs ficam em `demo/estado_demo.json`. Em
demo, o `executor.py` dá ao SP executor `CAN_MANAGE` só nesses recursos.

`demo/gerar_sintetico.py` lê o preset (`demo/presets/varejo-streaming-pesado.yaml`) e grava tabelas
com as mesmas colunas das system tables no `schema_sintetico`, com 90 dias até a data da geração.

**Job diário de regeneração** (alvo `demo` do `databricks.yml`): o job
`les-demo-regenerar-sintetico` roda todo dia às 5h30 (America/Sao_Paulo), em serverless, e executa
`demo/job_regenerar.py`, que chama o mesmo gerador. Assim a janela móvel de dados sintéticos nunca
fica velha. Ele tem a tag `les_demo=true` e não deve existir em produção.

**Fontes real e mista no demo:** com `schema_fontes_real` preenchido, o `prereqs.py` também cria
views sobre as system tables reais do workspace de demo. Essas views só devolvem linhas para o
instalador e o SP do app (filtro por `current_user()`), o que mantém a regra "só o SP leitor lê"
mesmo se o catálogo herdar grants amplos.

## 8. Atualização

O passo a passo completo, sem perder o que está gravado e com o que conferir depois, está em
[ATUALIZAR.md](ATUALIZAR.md). Em resumo: para instalar uma nova versão, atualize o repositório, rode `prereqs.py` se a configuração mudou e
faça `bundle deploy` e `bundle run`. As tabelas têm versão de schema (`<schema_controle>.versao_schema`)
e as migrações rodam na partida do app. Os ajustes feitos na aba Admin ficam preservados na tabela
`<schema_controle>.configuracao`.

## 9. Desinstalação

```bash
python install/uninstall.py --profile <perfil> [--config <arquivo>] [--apagar-auditoria | --tudo] [--yes]
databricks bundle destroy -t <alvo> -p <perfil> --auto-approve
python install/uninstall.py --profile <perfil> [--config <arquivo>] --conferir
```

O `uninstall.py` remove as views do schema de fontes e, no demo, o cluster e o job do demo (só se
tiverem a tag `les_demo=true`). Por padrão a auditoria é mantida; `--apagar-auditoria` remove as
tabelas `auditoria`, `mudancas`, `achados` e `scans` do schema do app. O `bundle destroy` remove o app
e, no demo, o job de regeneração.

Com `--tudo` (só em produção), o `uninstall.py` remove também o que a instalação criou: os schemas do produto
(só os que têm o comentário "Lakehouse Efficiency Studio" gravado pelo `prereqs.py`, com tudo dentro, inclusive a
auditoria), os grupos do produto, o secret scope, o SP executor no workspace e o experimento do MLflow. O
`--conferir` lista o que ainda existe (app, schemas, grupos, secret scope, SP executor e experimento) e sai com
código 1 se sobrar algo; ensaiado em 30/11/2026 numa instalação do zero. Ficam sempre: o SP executor na conta e em
workspaces remotos (console da conta) e, no demo, o warehouse, a tabela de quarentena e o schema de predictive
optimization criados por `demo/recursos_reais.py`.

## 10. Outra instância no mesmo workspace e pacote para o cliente

**Outra instância** (ensaio, homologação): use outro `app_nome` (e `BUNDLE_VAR_app_name`), outros schemas, grupos e
secret scope, e um alvo do bundle com outro `root_path` (num arquivo `resources/<nome>.target.yml` da sua cópia, com
`targets.<nome>.workspace.root_path`). Assim o deploy, o `--pos-deploy` e o `uninstall.py --tudo` não tocam na outra
instância.

**Pacote para o cliente:** `python scripts/empacotar.py --saida <arquivo.zip> --exemplo install/config-<cliente>.example.yaml
--so-no-exemplo "<nome do cliente>" --proibido <termo interno> ...` monta o zip a partir dos arquivos do git, sem o
demo (gerador, presets, vídeos, screenshots), sem testes, scripts de desenvolvimento, relatórios de permissões e
exemplos de outros clientes; troca a configuração pelo modelo de produção, tira o alvo `demo` do `databricks.yml` e
as seções do demo do README e deste guia, e para com código 2 se achar algum termo proibido. O `MANIFESTO.txt`
dentro do zip lista o commit e o SHA-256 de cada arquivo.
