# Atualizar uma instalação do Lakehouse Efficiency Studio

Passo a passo para trocar a versão do app numa instalação que já está no ar, **sem perder nada do que está
gravado**. As análises, os achados, as mudanças, a auditoria e os ajustes do Admin ficam nas tabelas do schema do
app (`<catálogo>.les_app`) e do schema de controle (`<catálogo>.les_controle`). A atualização não apaga nem recria
essas tabelas: na partida, o app só cria o que ainda não existe e aplica as migrações de schema.

## O que muda na 0.2.3

**Nesta atualização, rode `python install/prereqs.py --profile "$PERFIL" --pos-deploy` depois do deploy** (passo 4).
Em 09/12/2026 a Databricks acrescentou campos à system table `system.billing.usage`, e as views da camada de fontes
criadas pela instalação deixaram de ler: a análise sai com cerca de 20 checks em erro e a economia cai para uma fração.
As views passam a ser criadas com `WITH SCHEMA EVOLUTION`, que acompanha as próximas mudanças, e o `--pos-deploy` agora
recria as views sempre. Se um check mostrar "As views da camada de fontes ficaram desatualizadas", é o mesmo caso.

- **Rodar verificação** (Admin e saúde) roda em segundo plano: com muitas fontes levava mais de 3 minutos e caía no
  tempo limite do proxy.
- **Exportar para análise:** a barra avança achado a achado durante a anonimização (antes ficava parada em 40%).
- **Tempestividade:** o indicador "Fluxos com oportunidade" diz que soma só o que entra na economia potencial (sem os de
  confiança baixa); a lista mostra a economia de cada fluxo sozinho. O consumidor que limita fica sempre no diagrama.
- **Números da 0.2.2:** na tempestividade, os achados de confiança baixa caem (no ensaio, de 53 para 25) porque saíram os
  jobs parados e as tabelas internas (`__*`, `event_log_*`, catálogo `system`); a economia potencial não muda, porque
  esses achados já ficavam fora dela.
- Ajustes de texto: filtro de checks sem nome, aviso de desconto, cabeçalho da análise anterior, texto do C03, chave sem
  tradução em "O que roda por trás"; tabelas do catálogo `system` saem da aba Tabelas.

## O que muda na 0.2.2

Correções de 09/12:

- **Exportar para análise:** o ZIP é gerado em segundo plano, com barra de progresso e tamanho (aproximado antes,
  real no fim). Análises grandes (milhares de achados) passavam do tempo limite de uma requisição e o download não
  saía. O ZIP fica 30 min no servidor, só para quem exportou.
- **Matriz:** o ponto que soma vários achados (ex.: "C02 · 14") abre a aba Achados filtrada pelo check e pelo
  workspace do ponto, em vez de só o achado de maior economia.
- **Tempestividade:**
  - o consumidor que limita mostra a leitura na tabela do fluxo; quem lê poucas vezes aparece como "N leituras em
    D dias: esporádico", e não mais "a cada ~4 min";
  - a tabela lista quem a escreve mesmo quando o job está fora do diagrama (antes: "sem job ou pipeline");
  - tabelas internas (`__*`, `event_log_*`) saem da linhagem, o que tira ruído e libera o limite de arestas;
  - o cartão da tabela diz quantos leitores a linhagem tinha antes do limite;
  - jobs sem escrita nem execução há 7 dias aparecem como "parado" e não viram oportunidade;
  - botão **CSV** com uma linha por fluxo.
- **Aba Tabelas:** os indicadores contam todas as tabelas, antes do corte de gravação (na 0.2.1, "sem leitura há mais
  de 90 dias" parava em 1.000); a lista guarda primeiro as não lidas mais caras e avisa quando mostra só parte.
- **C08:** o achado tem "abrir o job que escreve" e "ver na tempestividade", para chegar no produtor e desligá-lo.

Rode uma análise nova depois de atualizar: a tempestividade, os totais da aba Tabelas e o link do C08 saem da
análise. As análises antigas continuam abrindo.

## O que muda na 0.2.1

- **C46, tabelas paradas:** tabelas managed ou externas sem nenhuma escrita e nenhuma leitura na linhagem em 90 dias,
  com o custo de storage pelo tamanho do `system.storage` (tabela externa sai sem valor). Completa o C08, que só vê
  tabelas ainda escritas por job. Confiança baixa: confira com o dono antes de arquivar.
- **Aba Tabelas e pipelines:** filtro de dias sem leitura (30, 60 ou 90) na visão "Escritas e não lidas" e no
  indicador; botão **Exportar CSV** com todas as tabelas guardadas da análise e a coluna `dias_sem_leitura`.
- **Corte da aba Tabelas:** em ambientes com mais de 3.000 tabelas, o corte de gravação alternava só pelas mais lidas e
  descartava as não lidas. Agora guarda, alternadamente, as mais lidas, as não lidas mais caras e as de leitura mais
  antiga.

Rode uma análise nova depois de atualizar.

## O que muda na 0.2.0

Fecha o backlog da revisão do SSA (03/12):

- **C02 em três saídas:** tarefas sobrepostas viram job contínuo (mesmas horas no SKU de jobs); execuções que não se
  sobrepõem e duram mais que a partida viram job cluster por execução (descontada a partida); execuções curtas ficam só
  como teto, fora do total. O texto mostra o preço do serverless do tier.
- **C07, C08 e C22:** leitura por view e de qualquer workspace conta como leitura; escritas contam por execução do
  produtor; o C08 sai com confiança baixa (até o dono confirmar que ninguém lê por fora) e com o custo no mesmo objeto do
  produtor (sem contar o dinheiro duas vezes com o C06 e o C45).
- **Airflow (SUBMIT_RUN):** o C15 mostra o custo de cada DAG e trata as falhas como o C14 (DAG sem nenhum sucesso,
  custo das execuções que falharam); o C16 agrupa os DAGs, inclui a VM no ponto de equilíbrio, mede a duração por
  execução e deixa de fora jobs contínuos e streams.
- **Ações:** só quem pediu, quem aprovou, um aprovador ou um admin reverte; a reversão bloqueia se o objeto mudou depois
  (para não apagar a mudança do dono) e vale também para mudança que falhou depois de escrever; na conta do cliente,
  cluster ligado não é alterado; predictive optimization passa a risco médio (custo sem teto, VACUUM irreversível) e
  não é oferecida quando já está ativa por herança; pausar job bloqueia sem leitura das execuções e com busca de
  dependentes incompleta; auto-termination e auto-stop só para menos que o atual; tag só com lista de valores; um
  aprovador por vez.
- **Premissas:** C03 conta só o ocioso além do limite em trechos contínuos; C05 mede a espera ociosa pelo histórico de
  consultas e pega auto-stop desligado (classic para serverless vira informativo, com os preços); C06 contínuo só pelo
  gatilho; C18 com uso periódico fica em confiança baixa e sugere scale-to-zero antes de apagar; C19 com os preços de SDP
  do tier e o NCC; C21 conta o mínimo de instâncias o tempo todo; C24 com o preço de storage da cloud; C33 com policy que
  não quebra o próprio job; C34 com ponto de equilíbrio pelo preço serverless e sem contínuo/streaming; C35 com gateway
  no preço de pipeline e o número de pipelines pela recomendação de 250 tabelas; C36 mostra serverless sem policy; C39
  deixa como "misto" o workspace interativo com jobs agendados; C40 soma todos os tipos de registro do billing; C41 trava
  gatilho por evento; C42 com dias sem custo como zero e comparação pelo dia da semana; C43 sugere `first_on_demand: 1`
  também no GCP; C44 sem comandos de metadados no p95; C45 diz a idade do dado na nova cadência; Databricks Apps sai do
  gasto em all-purpose; na cascata, o C13 que tira o cluster inteiro zera o C03 e o C04 do mesmo cluster.

Rode uma análise nova depois de atualizar.

## O que muda na 0.1.5

Correções da revisão do SSA (03/12):

- **Preço:** a razão Jobs ÷ All-Purpose não usa mais o Jobs Light (o C02 prometia −80% no lugar de −69%); VM e
  storage ficam sem o desconto da Databricks (são fatura da nuvem); a Visão geral diz em que base estão os valores
  (preço de lista, desconto da configuração ou do contrato); o período conta só dias completos (sem o dia de hoje).
- **KPI:** achados de confiança baixa ficam na lista, mas fora da economia potencial (a Visão geral mostra quanto ficou
  de fora).
- **Streaming:** clusters com tarefas longas ou sobrepostas saem do C03, do C04 e do C43; o C04 não sugere reduzir
  nós com memória p95 acima de 70% ou com swap.
- **C14:** falha é só FAILED, ERROR e TIMED_OUT; "100% de falha" é nenhum sucesso, não a porcentagem arredondada.
- **C45:** fluxo com ramo sem consumidor visível não tem ação automática; o ajuste de agendamento converte a hora da
  leitura para o fuso do job.
- **Rateio do all-purpose** normalizado (C06, C07, C19, C35 e C45): a soma das parcelas não passa do custo do cluster.
- **Ações:** desligar o modo automático corta também as propostas já feitas; proposta vence em 24 h; editar tag de
  cluster ligado pede o aceite de reinício, e um cluster que ligou depois do dry-run bloqueia; `jobs/get` lê todas as
  páginas antes de um `jobs/reset`.
- **C10** ignora gasto que não aceita tag; **C16** não oferece ligar o Photon quando a conta diz que não compensa.
- **Configuração de cliente:** aprovação e duas pessoas também no risco baixo; a regex do `run_name` corta o sufixo
  `#...` e o `__scheduled__`/`__manual__` do Airflow.

Os ajustes feitos em **Admin e saúde** ficam gravados e valem por cima do YAML na partida: desligar algo no YAML e
fazer o redeploy não desfaz um ajuste ligado pela tela. Confira em **Admin e saúde** depois de atualizar.

## O que muda na 0.1.4

- **Tempestividade com produção orquestrada fora do Databricks** (Airflow/Composer, `SUBMIT_RUN`): cada disparo do
  orquestrador ganha um `job_id` próprio, então cada passo do DAG aparecia como milhares de "jobs" de uma execução só,
  sem nome, sem cadência e sem custo, e as leituras deles enchiam o limite de arestas. Agora as execuções `SUBMIT_RUN`
  são agrupadas por DAG (workspace + `run_name` sem os sufixos de data, pela mesma `orquestrador_externo.regex_run_name`
  do C02): cada passo vira um produtor com cadência (intervalo entre disparos), custo (todos os disparos) e leitores
  estáveis. O achado de um DAG diz que a mudança é no agendamento do orquestrador.
- Se a tela mostrar "As execuções do <orquestrador> não estão agrupando por DAG", a regex não está tirando a parte que
  muda a cada execução do `run_name`: veja exemplos com
  `SELECT run_name FROM system.lakeflow.job_run_timeline WHERE run_type = 'SUBMIT_RUN' LIMIT 50` e ajuste
  `orquestrador_externo.regex_run_name` em `config/lakehouse-efficiency-studio.yaml` (redeploy).

Rode uma análise nova depois de atualizar.

## O que muda na 0.1.3

- **Tempestividade com "sem consumidor" em tudo** em ambientes grandes: no limite de arestas (`max_arestas`), a
  consulta da linhagem guardava todas as escritas antes de qualquer leitura, e as tabelas ficavam sem leitor. Agora o
  corte é por tabela: cada uma leva primeiro o escritor e o leitor mais frequentes. Só os fluxos que passam por uma
  tabela que perdeu arestas saem com confiança baixa. Volte `max_arestas` para 20000 se tiver aumentado: com o corte
  novo, um limite maior só deixa a análise mais pesada.
- **Mapa completo** com até 1.500 nós: acima disso mostra primeiro os fluxos com oportunidade (maior economia) e
  pede para escolher um workspace ou abrir o fluxo em **Por produtor**, em vez de travar o navegador.

Rode uma análise nova depois de atualizar (a tempestividade das análises gravadas continua com o corte antigo).

## O que muda na 0.1.2

Correções do que apareceu na primeira análise real (02/12) e o feedback da sessão:

- **Detalhe do achado que não abria** ("Achado não encontrado na última análise"): quando o achado não está na
  memória do app (outra análise rodou no meio, o app reiniciou ou a carga ainda não terminou), o app espera a carga
  e lê direto da tabela `achados`.
- **Último estado do job e do cluster**: o C14 passa a enxergar a execução em andamento (a timeline só grava o
  resultado quando a execução termina) e não conta cancelamento pelo usuário como falha. Um streaming contínuo
  rodando não aparece mais como "100% de falha ainda agendado". O C02 entra como resolvido quando nenhum job roda no
  cluster há 7 dias (já migrado). Depois da análise, o app confere pela API, em todos os workspaces que o SP alcança,
  job com execução ativa, job pausado e job ou cluster apagado.
- **Dono** no detalhe (criador pela API quando as system tables não trazem) e **nome do app** nos consumidores da
  tempestividade, no lugar do id do service principal.
- **Tempestividade vazia**: a tela diz o motivo real (o C45 falhou, sem acesso à linhagem, desligado ou sem fluxos).
- **Novo: filtro de análises anteriores** (seletor **Análise** ao lado do período). Abre uma análise gravada antes,
  de outro período ou data, sem rodar de novo, em todas as abas; somente leitura.
- **Novo: Já resolvido** no detalhe do achado, para correções feitas fora do app. O achado sai da matriz e da
  economia, fica na auditoria e na tabela nova `les_app.resolucoes` (criada sozinha na partida) e volta a abrir se o
  objeto continuar custando no mesmo ritmo uma semana depois.
- **Novo: últimos 7 dias** em cada achado de job, cluster, warehouse ou pipeline: custo médio do período contra o
  ritmo da última semana, com a marca "caiu nos 7 dias" e um filtro na lista de achados. Só nas análises novas.

Depois de atualizar, **rode uma análise nova**: as análises já gravadas continuam com o C14 e o C02 calculados do
jeito antigo e sem o sinal dos últimos 7 dias (dá para abrir as antigas pelo seletor **Análise**).

## O que muda na 0.1.1

Na 0.1.0, quando uma análise grande (muitos workspaces) passava de 25 MiB de achados, a carga na partida do app
falhava inteira e a tela mostrava "Nenhuma análise com dados reais ainda", mesmo com os dados gravados. A 0.1.1:

- lê resultados grandes pelo modo `EXTERNAL_LINKS` da Statement Execution API, e os achados em lotes por workspace;
- carrega cada parte (mudanças, auditoria, ajustes, análises, achados, histórico) separadamente: uma parte que falha
  não esconde as outras, e uma linha com JSON inválido é pulada sozinha;
- tenta recarregar a análise da fonte quando ela não está em memória e a carga na partida ficou incompleta;
- traz o botão **Recarregar análises gravadas** em **Admin e saúde** e, se ainda faltar algo, a tela diz
  "Há análises gravadas que não carregaram: <erro>. Veja Admin e saúde".

## Antes de começar

- A mesma máquina, CLI e perfil usados na instalação (`databricks auth login --host <host do hub> --profile <perfil>`).
- A pasta da instalação atual, com `config/lakehouse-efficiency-studio.yaml` e `app/les_config.yaml` (gerado pelo
  `install/prereqs.py`). Esses dois arquivos são da sua instalação e não vêm no pacote novo.
- As mesmas variáveis do bundle da instalação (`BUNDLE_VAR_warehouse_id`, `BUNDLE_VAR_app_name`,
  `BUNDLE_VAR_llm_endpoint`, `BUNDLE_VAR_executor_secret_scope`) ou os mesmos `--var`.

**Não rode** `install/uninstall.py` nem `databricks bundle destroy`: são eles que apagam o app e, com as opções de
limpeza, as tabelas.

## Passo a passo (cerca de 10 minutos)

```bash
export PERFIL=<perfil>
export ANTIGA=<pasta da instalação atual>               # ex.: ~/les/lakehouse-efficiency-studio

# 1. Pacote novo numa pasta nova (a atual fica como estava, para voltar se precisar)
mkdir -p ~/les-0.2.3 && cd ~/les-0.2.3
unzip <lakehouse-efficiency-studio-AAAAMMDD.zip> && cd lakehouse-efficiency-studio

# 2. A configuração da sua instalação
cp "$ANTIGA/config/lakehouse-efficiency-studio.yaml" config/
cp "$ANTIGA/app/les_config.yaml" app/

# 3. As mesmas variáveis do bundle da instalação
export BUNDLE_VAR_warehouse_id=<id do warehouse>
export BUNDLE_VAR_app_name=<app_nome>                    # o mesmo de app_nome na configuração
export BUNDLE_VAR_llm_endpoint=<endpoint>
export BUNDLE_VAR_executor_secret_scope=<scope>

# 4. Deploy e reinício do app
databricks bundle validate -t prod -p "$PERFIL"
databricks bundle deploy -t prod -p "$PERFIL"
databricks bundle run lakehouse_efficiency_studio -t prod -p "$PERFIL"
databricks apps get "$BUNDLE_VAR_app_name" -p "$PERFIL"  # app_status: RUNNING
```

O `bundle deploy` atualiza o mesmo app (o estado do bundle fica no workspace, em `/Workspace/Shared/.bundle/...`),
então o service principal do app e os grants continuam os mesmos. Rode
`python install/prereqs.py --profile "$PERFIL" --pos-deploy` quando "O que muda" da versão pedir (a 0.2.3 pede), se a
configuração mudou ou se a Saúde apontar grant ou view com problema: ele é idempotente e recria as views de fontes.

Para voltar à versão anterior: `cd "$ANTIGA"` e repita o passo 4 de lá. Os dados continuam os mesmos.

## O que conferir depois

1. Abra o app e vá em **Admin e saúde**.
2. Em **Análises gravadas**, clique em **Recarregar análises gravadas**. O esperado é **Carga completa** e uma linha
   por fonte com a última análise, por exemplo `Real · scan-… · N achados · <data e hora>`.
3. Clique em **Rodar verificação**: **Persistência em Delta** com o ícone verde e, no rodapé do cartão, `Versão 0.2.3 · modo producao`.
4. Volte para **Visão geral**: a análise que tinha sumido aparece de novo, com a data e o número de workspaces dela.

## Quanto ocupam os achados gravados (para confirmar a causa)

No SQL editor, com o catálogo da instalação no lugar de `<catálogo>`:

```sql
SELECT s.scan_id,
       s.iniciado_em,
       get_json_object(s.resumo, '$.fonte')            AS fonte,
       s.status,
       size(split(s.workspaces, ','))                  AS workspaces,
       count(a.finding_id)                             AS achados,
       round(sum(length(a.payload)) / 1048576, 1)      AS mib_achados,
       round(length(s.tabelas) / 1048576, 1)           AS mib_tabelas,
       round(length(s.resumo) / 1048576, 1)            AS mib_resumo
FROM <catálogo>.les_app.scans s
LEFT JOIN <catálogo>.les_app.achados a USING (scan_id)
GROUP BY s.scan_id, s.iniciado_em, s.resumo, s.status, s.workspaces, s.tabelas
ORDER BY s.iniciado_em DESC;
```

Se `mib_achados` da análise que sumiu passa de uns 20 MiB, a causa é o limite de 25 MiB do resultado (a resposta da
API escapa as aspas do JSON e fica maior que a soma de `length`). A versão 0.1.1 resolve.

Para ver em que workspaces está o volume:

```sql
SELECT workspace_id, count(*) AS achados, round(sum(length(payload)) / 1048576, 1) AS mib
FROM <catálogo>.les_app.achados
WHERE scan_id = '<scan_id>'
GROUP BY workspace_id
ORDER BY mib DESC;
```

## Se a causa for outra: diagnóstico pela aba Admin e saúde

**Recarregar análises gravadas** lista as partes que não carregaram, com o erro de cada uma:

| Parte | Erro típico | O que fazer |
|---|---|---|
| checks de custo (status de cada check) | `DATATYPE_MISMATCH.CAST_WITHOUT_SUGGESTION` / "views da camada de fontes ficaram desatualizadas" | A Databricks mudou uma system table e a view de fontes parou de ler: `python install/prereqs.py --profile <perfil> --pos-deploy` (recria as views com `WITH SCHEMA EVOLUTION`) |
| `analises` ou `achados scan-…` | `PERMISSION_DENIED` / `INSUFFICIENT_PERMISSIONS` | O SP do app perdeu `SELECT` no schema do app ou de controle: `python install/prereqs.py --profile <perfil> --pos-deploy` |
| `analises` ou `achados scan-…` | `Consulta excedeu o tempo limite` | Warehouse parado, na fila ou pequeno: confira o warehouse e clique de novo em Recarregar |
| `analises` | `resumo da análise … com JSON inválido` | A linha da análise está corrompida; as outras fontes carregam normalmente. Rode uma nova análise |
| `mudancas`, `auditoria`, `configuracao` | qualquer | Só aquela parte fica vazia; as análises carregam. Corrija o grant ou o warehouse e recarregue |
| — | `N linha(s) com JSON inválido foram puladas` | Linhas isoladas puladas; o resto da análise está na tela |

Se a recarga diz **Carga completa** mas a análise não aparece, confira na consulta acima se ela tem
`status = 'ok'` e a `fonte` que você está olhando no seletor (Real, Sintético ou Misto). Só análises com o registro
gravado (`status = 'ok'`) são carregadas; uma análise que falhou no meio da gravação aparece em **Rodar verificação**,
em **Persistência em Delta**, como erro de gravação.
