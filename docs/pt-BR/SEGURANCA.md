# Segurança do Lakehouse Efficiency Studio

Este documento descreve as identidades, as permissões, o que o produto pode alterar, as travas, a
auditoria, a reversão e o tratamento de dados pela IA. Serve de base para a revisão de segurança da
informação e da gestão de mudanças.

Documentos relacionados: [Instalação](INSTALACAO.md), [Operação](OPERACAO.md) e [Regras](REGRAS.md).

## 1. Princípios

- **Tudo roda na conta do cliente.** O app, o warehouse, o LLM (endpoint da Foundation Model API do
  workspace) e as tabelas ficam no workspace hub. Nada é enviado à Databricks nem a terceiros.
- **Leitura e escrita separadas.** Uma identidade lê e nunca altera; outra só altera depois de uma
  aprovação registrada.
- **Catálogo fechado.** O modo automático só executa ações conhecidas, implementadas em código, com
  dry-run, conferência e reversão. O LLM nunca executa nada.
- **Auditoria antes de escrever.** Se o registro na auditoria falhar, a escrita não acontece.
- **Degrada sem quebrar.** Sem LLM, sem uma fonte ou sem o executor, o resto continua funcionando.

## 2. Identidades

| Identidade | Usada para | Não faz |
|---|---|---|
| Pessoa (usuário do app) | Abrir o app, escolher o modo, pedir, confirmar, aprovar e reverter. Os headers do Databricks Apps dizem quem é; o token de identidade dela serve só para ler os próprios grupos (SCIM `Me`) | Não lê dados nem executa nada; não precisa de acesso às system tables |
| SP leitor (o service principal do app, credencial gerenciada pelo Databricks Apps) | Ler as views de fontes, ler o estado dos objetos para o dry-run e a camada ao vivo, chamar o LLM, gravar snapshots, propostas, auditoria e ajustes | Não tem permissão de escrita fora dos schemas do app e de controle |
| SP executor (`sp-les-executor`, separado e sem perfil de admin) | Aplicar e reverter só mudanças aprovadas do catálogo, nos hosts de `executor.workspaces` | Não lê system tables; não é usado pela análise nem pelo passo a passo |
| Instalador | Rodar os scripts de instalação e o deploy | Não é usado pelo app em tempo de execução |

Os papéis do app (usuário, aprovador, admin) vêm dos grupos configurados e são decididos no servidor
a cada requisição. Os headers de identidade só são considerados quando o app roda dentro do
Databricks Apps. O app não declara escopos de dados da pessoa (`user_api_scopes`); usa só os escopos
padrão de identidade.

## 3. Grants de menor privilégio

| Principal | Grants |
|---|---|
| SP leitor | `USE CATALOG` no catálogo do app; `USE SCHEMA` e `SELECT` no schema de fontes; `USE SCHEMA`, `SELECT`, `MODIFY` e `CREATE TABLE` nos schemas do app e de controle; `CAN_USE` no warehouse; `CAN_QUERY` no endpoint de LLM; `READ` no segredo do executor; `CAN_EDIT` no experimento MLflow (opcional); o menor nível de leitura nos objetos analisados (`CAN_VIEW` em jobs e warehouses, `CAN_ATTACH_TO` em clusters, `SELECT` ou `BROWSE` em tabelas e schemas alvo) |
| SP executor | Usuário comum em cada workspace escolhido; `CAN_MANAGE` só nos clusters, jobs e warehouses aprovados; `SELECT`, `MODIFY` e `APPLY TAG` nas tabelas alvo da quarentena; `MANAGE` nos schemas alvo da predictive optimization; `CAN_USE` no warehouse do app (para o SQL das ações). Nunca admin |
| Grupo de usuários | `CAN_USE` no app. Nenhum grant em dados |
| Grupo de admins | `CAN_MANAGE` no app |
| Dono das views de fontes (instalador) | `USE SCHEMA` e `SELECT` nos system schemas lidos |

**Cuidado com as views de fontes.** No Unity Catalog, uma view lê com os privilégios do dono. Quem
tiver `SELECT` numa view de fontes lê a system table correspondente sem grant em `system.*`. Por isso:

- só o SP leitor recebe `SELECT` no schema de fontes;
- o relatório de permissões da instalação aponta `SELECT` para qualquer outro principal (direto ou
  herdado) e para grants amplos (`users`, `account users`, `all users`), e a instalação para com
  código 2 nos casos diretos;
- recomenda-se um catálogo dedicado, sem grants amplos;
- no demo, as views sobre as system tables reais filtram as linhas por `current_user()`, devolvendo
  dados só para o instalador e o SP leitor.

O instalador também recusa deixar o app acessível a `users` ou `account users`.

## 4. Catálogo fechado de ações

Todo achado tem o modo **passo a passo**, que só gera texto. O modo **aplicar automaticamente** existe
só para as ações abaixo.

| Ação | Objeto | Risco | Como aplica (SP executor) | Reversão |
|---|---|---|---|---|
| `definir_auto_termination` | Cluster all-purpose | Baixo | `clusters/update` só em `autotermination_minutes` (10 a 240 min, sempre menor que o atual) | Valor anterior |
| `auto_stop_warehouse` | SQL warehouse | Baixo | `sql/warehouses/{id}/edit` com o novo `auto_stop_mins` (5 a 120 no serverless, 10 a 120 no classic; sempre menor que o atual) | Valor anterior |
| `min_clusters_warehouse` | SQL warehouse | Baixo | `sql/warehouses/{id}/edit` com `min_num_clusters = 1` (o autoscaling continua até o máximo) | Valor anterior |
| `aplicar_tag` | Job ou cluster | Baixo | Tag de chargeback com valor da lista permitida (sem lista, não aplica) | Tags anteriores (`jobs/reset` em jobs) |
| `quarentena_tabela` | Tabela | Baixo | Tag `les_quarentena=<data>` e comentário `[QUARENTENA ...]`; não revoga acesso, não apaga, não para o produtor | `UNSET TAGS` e comentário anterior |
| `pausar_job` | Job | Baixo | `pause_status = PAUSED` no agendamento, tag `les-pausado=<data>` e linha na descrição | Agendamento, tags e descrição anteriores (`jobs/reset`) |
| `predictive_optimization` | Schema | Médio | `enable_predictive_optimization = ENABLE` (manutenção serverless sem teto no schema inteiro; o VACUUM é irreversível) | Valor anterior (`INHERIT`, `DISABLE`); não traz de volta o que o VACUUM removeu |
| `migrar_job_compute` | Job | Médio | `jobs/reset`: cada tarefa troca o cluster all-purpose por um job cluster de especificação equivalente, com as bibliotecas copiadas | Settings anteriores inteiras (`jobs/reset`) |
| `ligar_photon` | Job | Médio | `jobs/reset` com `runtime_engine = PHOTON` nos job clusters (só quando a conta diz que compensa) | Settings anteriores inteiras (`jobs/reset`) |
| `modo_performance_standard` | Job serverless | Médio | `jobs/reset` com `performance_target = STANDARD` | Valor anterior (`jobs/reset`) |
| `ajustar_agendamento` | Job | Médio | `jobs/update` no `schedule` ou `trigger.periodic` até a cadência que os consumidores precisam (nunca acima), com a hora convertida para o fuso do job | Agendamento anterior |

Regras que valem para todas: o `jobs/get` lê todas as páginas antes de qualquer `jobs/reset`; na conta do cliente
(`modo: producao`) cluster ligado não é alterado; a proposta vence em 24 h; desligar o modo automático corta também as
propostas já feitas; só quem pediu, quem aprovou, um aprovador ou um admin reverte, e a reversão é bloqueada quando o
objeto mudou depois da aplicação (para não apagar a mudança de outra pessoa). Uma mudança que falhou depois de escrever
também pode ser revertida.

**Níveis de risco:**

- **Baixo:** confirmação de quem pediu basta, salvo se a configuração exigir aprovação.
- **Médio:** aprovação obrigatória por alguém do grupo de aprovadores antes de executar (padrão da
  configuração).
- **Alto:** nenhuma ação de risco alto está no catálogo. Achados desse tipo ficam só no passo a passo.
  A configuração sempre mantém `alto` nas listas de aprovação obrigatória e de duas pessoas.

O que o app nunca faz: apagar tabelas, dados ou arquivos; executar `DROP`, `DELETE`, `TRUNCATE` ou
`VACUUM`; alterar permissões de acesso a dados; alterar código de notebooks, DAGs, bundles ou
Terraform; alterar recursos gerenciados como código; aplicar qualquer coisa sem confirmação humana.

## 5. Travas de segurança

O motor confere, nesta ordem:

1. **Catálogo e configuração:** a ação existe, está implementada, não é de risco alto e o modo
   automático está ligado (global e para a ação).
2. **Travas estáticas do achado**, calculadas pela regra:
   - job gerenciado por Asset Bundle (`deployment.kind = BUNDLE`) ou recurso com tag de Terraform: a
     próxima implantação desfaria a mudança, então só passo a passo com a mudança no código;
   - execuções `SUBMIT_RUN` de orquestrador externo: a correção é no código do DAG;
   - job com 100% de falha sem agendamento no Databricks: não há o que pausar.
3. **Executor configurado** para o host do objeto (em produção). No demo, objetos fora do hub ou sem
   executor viram execução simulada.
4. **Trava do demo** (seção 6).
5. **Travas do estado atual**, lidas com o SP leitor no dry-run: cluster que não é all-purpose,
   agendamento já pausado, sucesso recente, dependências via `run_job` sem aceite, tabela já em
   quarentena, schema com predictive optimization já ligada, tipo de nó sem suporte a Photon, job sem
   job compute classic, entre outras.
6. **Aprovação humana** registrada na auditoria antes de qualquer chamada de escrita.
7. **Releitura antes de executar:** o estado é lido de novo; as travas do demo e do estado são
   reaplicadas; se o estado mudou desde o dry-run, a execução é recusada.
8. **Conferência depois de executar:** o objeto é relido e, se o novo estado não confirmar, a mudança
   fica como "falhou".

Parâmetros são validados pelo motor (faixas de minutos, valor de tag dentro da lista permitida, nomes
de tabela e schema com formato estrito).

## 6. Trava do modo demo

No modo demo o app só altera recursos reais que tenham a tag `les_demo=true`, criados pelo próprio
demo. A trava:

- é verificada no dry-run e **verificada de novo imediatamente antes da execução**, com o estado relido
  pelo SP leitor, e também antes de uma reversão;
- bloqueia achados reais (fonte real ou mista) de objetos sem a tag, que ficam só no passo a passo;
- não é configurável: não existe chave na configuração nem na aba Admin para desligá-la;
- é complementada pelas permissões: no demo, o SP executor só tem `CAN_MANAGE` nos recursos do demo.

Objetos que só existem nos dados sintéticos não recebem nenhuma chamada de escrita: a execução é
registrada como simulada.

## 7. Auditoria

- Toda transição de uma mudança (dry-run, envio para aprovação, aprovação, execução, bloqueio, falha,
  reversão, descarte) e todo ajuste de configuração viram um evento na tabela
  `<schema_app>.auditoria`, com pessoa (e-mail e ID), executor, modo, `change_id` e detalhes (antes,
  depois, resultado).
- O evento de aprovação é gravado **antes** de qualquer escrita. Se a gravação falhar, a execução não
  acontece. O mesmo vale para ajustes do admin.
- `<schema_app>.mudancas` é append-only: uma linha por transição de cada mudança.
- Toda chamada do SP executor leva o user agent `lakehouse-efficiency-studio/<versão> change_id=<id>`.
  No log de auditoria da Databricks, a ação aparece em nome do SP executor, e o `change_id` liga o
  evento à pessoa que pediu e à que aprovou:

```sql
SELECT event_time, action_name, user_identity.email, user_agent, request_params
FROM system.access.audit
WHERE user_agent LIKE '%lakehouse-efficiency-studio%change_id=%'
ORDER BY event_time DESC;
```

Recomenda-se um alerta para qualquer ação do SP executor sem `change_id` no user agent.

## 8. Reversão

O estado anterior dos campos alterados fica salvo na mudança. **Reverter** relê o objeto, confere a
trava do demo e reaplica o estado anterior pelo SP executor. Nas ações de job que usam `jobs/reset`,
as settings anteriores são restauradas inteiras. A reversão também é auditada
(`reversao_solicitada`, `revertida` ou `reversao_falhou`).

## 9. IA e dados

**O que o LLM recebe:** o check, a categoria, o título, o resumo, o tipo, o ID e o nome do objeto, o
nome do workspace, a evidência (métricas e configurações, como horas, contagens, custos e minutos), a
economia estimada, a confiança, a ação sugerida pela regra e as travas. Nunca recebe linhas de tabelas
de negócio.

**O que o LLM não pode fazer:** chamar APIs, executar SQL ou escolher uma ação fora do catálogo. A
resposta é validada: uma ação desconhecida vira "nenhuma", os textos são truncados e a ação aplicável
continua sendo a da regra. Nos guias, o LLM escreve só texto; comandos, SQL e código vêm de templates
versionados.

**Onde os dados ficam:** o LLM é o endpoint da Foundation Model API do próprio workspace, chamado pelo
SP leitor. Snapshots, propostas e auditoria ficam em Delta no catálogo do app.

**MLflow Tracing (opcional):** com `LES_MLFLOW_EXPERIMENT_ID` definido, as chamadas de explicação e de
guia viram traces num experimento do workspace, só com `CAN_EDIT` para o SP do app. Os traces guardam
o prompt (os metadados acima) e a resposta, com tags de check, ação e idioma.

## 10. Limites da configuração do admin

O grupo de admins pode, sem novo deploy, ligar e desligar o modo automático e cada ação, mudar as
listas de aprovação, exigir número de mudança e ajustar câmbio, desconto e limiares numéricos. Limites:

- `alto` não pode sair de `aprovacao_obrigatoria_riscos` nem de `duas_pessoas_riscos`, e `medio` não pode
  sair de `aprovacao_obrigatoria_riscos`;
- desconto até 0,9 e câmbio entre 0,01 e 1000;
- modo, identidades, grupos, catálogo, schemas, warehouse, endpoint de LLM e a trava do demo não mudam
  pela aba Admin;
- cada ajuste exige motivo e fica registrado (quem, quando, por quê, valor anterior).

A configuração aceita `baixo`, `medio` e `alto` nas duas listas; a validação só impede tirar `medio` e `alto`. Os
modelos de cliente (`config/exemplo-producao.yaml` e os exemplos por cliente) já vêm com os três níveis nas duas listas:
quem age é o SP executor, que pode alterar objetos em que quem pediu não tem permissão.

## 11. Segredo do executor

O SP executor usa um segredo OAuth (client credentials) com validade curta, guardado num secret scope
e entregue ao app como recurso com `READ`. O `executor.py` falha se o SP estiver no grupo `admins`.
Gire o segredo antes do vencimento (ver [Operação](OPERACAO.md)) e revogue os antigos: com o segredo vencido, as
reversões também falham.

Riscos que ficam com o executor configurado:

- O SP do app recebe `READ` no segredo do executor (recurso do bundle). Quem tem `CAN_MANAGE` no app pode publicar
  código que use o executor: limite `CAN_MANAGE` ao grupo de admins do app.
- O executor recebe `MODIFY` na tabela (para comentar) e `MANAGE` no schema (para a predictive optimization), que é o
  mínimo documentado para essas ações, mas `MODIFY` também permite escrever dados e `MANAGE` permite mudar grants. Dê
  esses grants só nos schemas em que a ação vai ser usada, não no metastore inteiro.
- Para instalar só leitura, deixe `executor.client_id` vazio e `executor.workspaces: []`: o executor só escreve com os
  três juntos (client_id, segredo e host na lista). Se o cliente
tiver, restrinja o acesso de rede (IP access list ou controles equivalentes). Para desligar o
automático, ponha `modo_automatico.global: desligado` ou remova o SP dos workspaces: a análise e o
passo a passo continuam.

## 12. Workspaces compartilhados

Num workspace usado por outras equipes (como uma instância de demonstração):

- use `modo: demo`, que ativa a trava `les_demo=true`;
- dê ao SP executor `CAN_MANAGE` só nos recursos do demo, como faz o `executor.py` em demo;
- dê ao SP leitor o menor nível de leitura (`CAN_ATTACH_TO` no cluster, `CAN_VIEW` no job e no
  warehouse do demo);
- use views reais com filtro por identidade (`schema_fontes_real`) se quiser mostrar dados reais;
- restrinja o app ao grupo de usuários e não conceda grants amplos no catálogo;
- pause o job do demo que falha de propósito quando o demo não estiver em uso.

Outros controles: o app envia `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` e
`Cache-Control: no-store` nas respostas da API, e a configuração pública exibida na interface não
contém segredos.
