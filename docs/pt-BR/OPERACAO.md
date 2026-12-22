# Operação do Lakehouse Efficiency Studio

Este guia cobre o uso diário do app, a aba de administração, a trilha de auditoria, a rotação do
segredo do executor e a solução de problemas.

Documentos relacionados: [Instalação](INSTALACAO.md), [Segurança](SEGURANCA.md) e [Regras](REGRAS.md).

## 1. Papéis

Os papéis vêm dos grupos do workspace e são conferidos no servidor a cada requisição (a interface só
esconde botões).

| Papel | Grupo (padrão) | O que pode fazer |
|---|---|---|
| Usuário | `les-usuarios` | Analisar, ver achados, gerar explicação e guia, simular (dry-run), confirmar a própria proposta, descartar, reverter e exportar CSV |
| Aprovador | `les-aprovadores` | Tudo do usuário, mais aprovar mudanças que aguardam aprovação |
| Admin | `les-admins` | Tudo do aprovador, mais a aba **Admin e saúde** (ajustes de configuração e verificação da instalação) |

Rotina sugerida: uma análise por semana, revisão dos achados com os donos dos objetos, fila de
aprovações tratada no mesmo dia e conferência da economia no billing depois de 30 dias.

## 2. Fazer uma análise

No topo da tela:

1. **Workspaces:** escolha um, vários ou todos. O seletor marca o workspace **hub** e os workspaces
   com a identidade de **execução** configurada. Em contas grandes a lista mostra os 200 primeiros
   (hub, executor e depois por nome).
2. **Período:** de 7 a 90 dias (o padrão vem de `periodo_padrao_dias`).
3. **Fonte** (só no modo demo): `Sintético`, `Real` (system tables reais do workspace, só leitura) ou
   `Misto` (os dois lado a lado, com selo de origem). Em produção a fonte é sempre real.
4. Clique em **Analisar**. A análise roda em segundo plano e o resultado fica gravado em Delta
   (`<schema_app>.scans` e `<schema_app>.achados`); a última análise é recarregada quando o app reinicia.

Se o workspace hub estiver no escopo, a análise também lê o estado atual de clusters, jobs,
warehouses e objetos do Unity Catalog pela API (camada ao vivo; ver seção 6).

**O seletor de workspaces também filtra a tela.** Ele é o escopo da próxima análise e, ao mesmo tempo,
o filtro de todas as abas que dependem da última análise da fonte: Visão geral (KPIs, gráficos, matriz,
cascata e recorte do C02, recalculados só com os achados e o gasto dos workspaces escolhidos), Achados,
Tabelas e pipelines, Tempestividade, Compute, o CSV e o "Exportar para análise". Com "Todos os
workspaces" (ou uma seleção que cobre todos os da análise), aparece a análise inteira; o cabeçalho diz
"Mostrando 1 de 200 workspaces da análise de ...". Nada roda de novo para filtrar.

- Workspace escolhido que não estava na última análise: a tela mostra "Este workspace não está na última
  análise" e o botão Analisar, em vez de dados de outros workspaces. Se só parte da seleção estava na
  análise, um aviso diz quantos ficaram de fora.
- Na Tempestividade, o filtro recorta os **produtores** (jobs e pipelines que escrevem, e as tabelas
  deles). Os **consumidores** dessas tabelas continuam vindo de qualquer workspace, como na linhagem, e o
  nó mostra "de <workspace>" quando o consumidor está em outro workspace.
- Achados de nível de área ou conta (C36, C12, C24, C25) ficam no workspace a que o check os atribui
  (principal da área ou hub).
- Análises feitas antes desta versão não guardavam o gasto por tipo de compute de cada workspace: no
  recorte delas, o gasto por tipo e o % em all-purpose ficam sem valor, com aviso para rodar de novo.
- A seleção fica salva por fonte no navegador. Sem seleção salva, a tela abre com os workspaces da última
  análise da fonte.
- Arquitetura, O que roda por trás, Auditoria, Admin e saúde e Custo de rodar o app não mudam com o filtro.

## 3. Visão geral

| Indicador | Como é calculado |
|---|---|
| Gasto mensal | Preço de lista em USD do período, normalizado para 30 dias, com o desconto contratual e convertido pelo câmbio |
| Economia potencial / mês | Soma da economia **líquida** da cascata, só de achados abertos |
| Achados | Achados abertos; o subtítulo mostra quantos têm correção no catálogo |
| Gasto em all-purpose | Percentual do gasto do período em SKUs all-purpose |

A tela também mostra o gasto por tipo de compute e por workspace, a economia por categoria, a
**cascata de economia**, o status de cada check (ok, sem acesso, erro) e as **próximas melhores
ações**, ordenadas por economia mensal dividida pelo peso do esforço (trivial 1, baixo 2, médio 4,
alto 8).

**Cascata de economia:** achados sobre o mesmo custo não somam. A cascata agrupa os achados pelo
objeto que carrega o custo, aplica as alavancas numa ordem fixa (all-purpose para job compute,
auto-termination, pools, rightsizing, warehouses, quarentena, frequência, Photon, ...) e cada alavanca
atua sobre o que sobrou da anterior. A tabela mostra, por check, o valor "Somado" e o valor "Na
cascata", e quanto seria contado duas vezes. A regra completa está em [Regras](REGRAS.md).

Um check "sem acesso" não derruba a análise: os outros checks continuam e a aba Saúde mostra o que
falta.

## 4. Lista de achados

Filtros: busca por objeto ou título, categoria (custo, engenharia, governança, performance), check,
workspace, origem (só na fonte mista), **Só com aplicar automático** e **Mostrar resolvidos**. O
rodapé dos filtros soma a economia dos achados abertos filtrados (soma simples, sem cascata).

Cada linha mostra:

- severidade (alta, média, baixa, informativo), check e categoria;
- **selo de origem**: `Real` (system tables reais), `Sintético` (dados do demo) ou `Real · ao vivo`
  (estado atual pela API, sem esperar as system tables);
- **selo de status**: `Resolvido` (o estado atual já está corrigido) ou `Resolvido (simulado)` (a
  correção foi simulada sobre um objeto que só existe nos dados sintéticos);
- economia mensal estimada e confiança (alta, média, baixa);
- **Como corrigir**: `passo a passo` sempre; `automático` quando a ação está disponível (com
  "simulado" se o objeto só existe nos dados sintéticos); `automático indisponível` com o motivo no
  tooltip quando há ação no catálogo, mas alguma trava impede.

## 5. Detalhe do achado

### 5.1 Evidência e execuções

O detalhe mostra o resumo, a amostra, o esforço, o link para o objeto e a **evidência** (os números
que a regra usou, com unidade). Para achados de job, a seção **Execuções recentes** lista as últimas
execuções pela API, com compute usado, duração, partida e custo: medido no billing quando já chegou,
ou estimado (0,25 DBU/h por vCPU vezes o preço de lista; com Photon, multiplicado pelo fator da cloud).

### 5.2 Explicação com IA

**Explicar com IA** gera uma explicação curta, até três riscos, até três itens a validar com o negócio,
a ação sugerida e a confiança. A IA recebe só metadados e métricas do achado, nunca linhas de dados.
A ação aplicável é sempre a do catálogo, definida pela regra: a interface mostra se a sugestão da IA
confere com ela. Se o LLM falhar, o resto do app segue normalmente.

### 5.3 Passo a passo

**Passo a passo** gera um guia a partir de um template versionado por tipo de ação (em
`app/guides/<idioma>/`), preenchido com os dados do achado. O LLM escreve só os trechos de texto (por
que corrigir, impacto, observações); comandos, SQL e trechos de código vêm do template. Sem LLM, o
guia sai só com o template. O guia pode ser copiado, e **Marcar como feito** registra a intenção na
auditoria; o próximo scan confirma se foi resolvido. Gerar o guia não altera nada.

### 5.4 Aplicar automaticamente

Disponível só quando a ação está no catálogo, o modo automático está ligado (global e para a ação),
o achado passa nas travas e, em produção, o executor está configurado para o workspace do objeto.
O fluxo tem seis etapas, mostradas na tela:

1. **Dry-run:** informe os parâmetros, se houver (minutos de auto-termination ou auto-stop, valor da
   tag, aceite das dependências de um job) e clique em **Simular (dry-run)**. O app lê o estado atual
   com a identidade de leitura e mostra o antes e depois campo a campo, o impacto, se o cluster vai
   reiniciar e como reverter. Nada é alterado. Se alguma trava bloquear, a proposta fica "bloqueada
   pelas travas" com o motivo.
2. **Revisão:** quem pediu confirma. Se `exigir_numero_mudanca` estiver ligado, informe o número da
   mudança. Se o cluster estiver ligado e for reiniciar, marque o aceite do reinício.
3. **Aprovação:** para riscos em `aprovacao_obrigatoria_riscos` ou `duas_pessoas_riscos`, a proposta
   fica "aguardando aprovação" até alguém do grupo de aprovadores clicar em **Aprovar e aplicar**. Com
   a regra de duas pessoas, quem aprova precisa ser diferente de quem pediu. Para os demais riscos, a
   confirmação de quem pediu já executa.
4. **Execução:** o app grava a aprovação na auditoria, relê o estado, confere as travas de novo
   (inclusive a trava do demo e, na conta do cliente, a de cluster ligado), recusa se o estado mudou
   desde o dry-run ou se o cluster ligou depois dele, aplica um único comando com o SP executor, relê o
   objeto e confere o novo estado. Desligar o modo automático corta também as propostas já feitas, e a
   proposta vence em 24 h.
5. **Auditoria:** cada etapa vira um evento com quem pediu, quem aprovou, o executor, o antes e o
   depois, o resultado e o user agent com o `change_id`.
6. **Reversão:** numa mudança "aplicada" (ou que "falhou" depois de escrever), **Reverter** reaplica o
   estado anterior salvo pela mesma via, depois de reler o objeto e conferir a trava do demo. Só quem
   pediu, quem aprovou, um aprovador ou um admin reverte. Se o objeto mudou depois da aplicação, a
   reversão é bloqueada para não apagar a mudança de outra pessoa: reverta à mão, olhando o estado atual.

Estados possíveis de uma mudança: proposta, bloqueada pelas travas, aguardando aprovação, aplicada,
falhou, revertida e descartada. Uma proposta pode ser descartada antes da execução.

Na ação **Pausar o agendamento do job**, o app gera também o **aviso ao dono**, um texto pronto para
copiar e enviar. O envio não é automático.

### 5.5 Histórico

O **Histórico do achado** lista tudo o que foi feito nele: guias gerados, propostas, aprovações,
execuções e reversões.

## 6. "Resolvido" e o atraso do billing

As system tables de billing chegam com algumas horas de atraso. Para não esperar, os checks de
configuração conferem o estado atual pela API do workspace hub a cada nova análise:

| Check | Considerado resolvido quando |
|---|---|
| C02 | Nenhuma tarefa do job usa `existing_cluster_id` |
| C03 | Auto-termination entre 1 min e `C03.limite_padrao_min` |
| C05 | Auto-stop entre 1 min e `C05.auto_stop_max` |
| C08 | A tabela tem a tag `les_quarentena` ou o comentário começa com `[QUARENTENA` |
| C12 | `enable_predictive_optimization = ENABLE` no schema |
| C14 | O agendamento do job está `PAUSED` |
| C16 | Todos os job clusters usam `runtime_engine = PHOTON` |

Achados de configuração da análise anterior que não foram detectados de novo também são conferidos,
se o objeto ainda existe. O achado resolvido continua na lista com o selo `Resolvido`, fora da
economia potencial. O efeito no custo só aparece no billing horas depois. A camada ao vivo enxerga
apenas o workspace hub e só os objetos que a identidade de leitura pode ver.

## 7. Tabelas e pipelines

A aba mostra, a partir da linhagem, as tabelas com escrita, as mais e menos lidas, as escritas e não
lidas em 90 dias e as atualizadas com muito mais frequência do que são lidas, com o produtor (job,
pipeline ou notebook), o custo atribuído e a simulação a cada 30 e 60 minutos. O custo do dado é o
custo do produtor dividido pelas tabelas que ele escreve (rateio simples). A linhagem não vê leituras
feitas direto no storage.

### Tempestividade

A aba **Tempestividade** (C45) responde se as tabelas finais são atualizadas com mais frequência do que
os usuários as leem. À esquerda fica a lista de produtores (job ou pipeline) com a cadência atual → sugestão,
o status, a economia, a confiança e o consumidor que limita, com filtros de status, workspace e confiança. À
direita, já visível ao abrir e com o primeiro fluxo selecionado, o mapa de linhagem no mesmo desenho do mapa
de domínio: colunas por camada (raw/bronze, silver/prata, gold fatos e métricas, gold dimensões, consumidores
finais, pela camada do schema ou pela posição no grafo), cartões de tabela com o job ou pipeline que escreve
como chip ("⚙ job · 5 min"), consumidores em cartões escuros com o tipo e "lê a cada X", e curvas coloridas
pelo status (verde = dá para espaçar, laranja = limitado, vermelho tracejado = caminho até o consumidor que
limita, cinza = ok ou sem consumidor). **Por produtor** mostra o fluxo inteiro em volta do produtor: tudo o que
ele lê, todas as tabelas que dependem dele e os outros ramos que saem das mesmas tabelas. **Mapa completo**
mostra todos os fluxos de um workspace, com busca, zoom (Ctrl/⌘ + roda ou botões) e pan. Passar o mouse ou o
foco do teclado num nó destaca tudo a montante e a jusante; clicar (ou Enter) abre o cartão com quem escreve,
p50/p90 do intervalo entre leituras, últimas leituras, horários de acesso (no `fuso_horario` da instalação) e
quem leu. Na fonte real, dashboards e Genie spaces aparecem pelo nome quando o SP do app consegue lê-los pela
API do workspace hub; senão, pelo tipo e id. **Abrir achado** leva ao passo a passo ou à ação **Ajustar
agendamento** (risco médio, com aprovação). Antes de mudar, confirme com os donos dos consumidores, inclusive
leituras fora do Unity Catalog, que a linhagem não vê.

## 8. Auditoria e exportação

A aba **Auditoria** mostra os eventos mais recentes, com filtro **Só modo automático**. Eventos
registrados: `scan`, `dry_run`, `enviada_para_aprovacao`, `aprovada`, `aplicada`, `bloqueada`,
`falhou`, `reversao_solicitada`, `revertida`, `reversao_falhou`, `rejeitada`, `guia_gerado`,
`marcado_como_feito`, `marcado_resolvido`, `reaberto`, `config_alterada`, `pacote_exportado`, `pacote_mapa_baixado`,
`pacote_importado` e `pacote_removido`. A marcação de "Já resolvido" fica também na tabela `resolucoes` do schema do app
(append-only; vale a última linha de cada achado).

O botão **CSV** no topo exporta os achados da última análise (check, categoria, severidade,
workspace, objeto, título, economia mensal, confiança, esforço, ação e link).

Para exportar a trilha de auditoria completa, consulte a tabela Delta:

```sql
SELECT ts, evento, change_id, finding_id, modo, pessoa_email, executor, detalhes
FROM <catálogo>.<schema_app>.auditoria
ORDER BY ts DESC;
```

A tabela `<catálogo>.<schema_app>.mudancas` guarda uma linha por transição de cada mudança
(append-only). Para ligar uma mudança ao log de auditoria da Databricks, veja [Segurança](SEGURANCA.md).

### 8.1 Exportar para análise (pacote para um especialista da Databricks)

O botão **Exportar para análise**, ao lado do CSV, gera um ZIP com os resultados da análise em tela para enviar a um
especialista da Databricks, que avalia se as recomendações fazem sentido. No diálogo: a análise (data, fonte, nº de
achados e workspaces), **Anonimizar** (padrão: sim) e o idioma do relatório, com a lista do que vai e do que não vai.

| Arquivo | Conteúdo |
|---|---|
| `manifesto.json` | Versão do app (versão e SHA-256 do código), quando e quem exportou, fonte, período, workspaces (nº e propósito), cloud e região, moeda, câmbio, desconto usado (e de onde veio), limiares e a configuração relevante. Sem segredos, tokens, IDs de service principals, warehouse, endpoint, URLs, catálogo/schemas do app nem grupos |
| `achados.json`, `achados.csv` | Todos os achados: check, título, resumo, objeto, workspace, propósito, área, economia bruta e líquida (cascata), esforço, confiança, quadrante da matriz, status, recomendação, ação sugerida com os parâmetros, evidências e `extra` |
| `resumo.json` | Visão geral, cascata, matriz, status de cada check (ok/erro/parcial, duração, avisos como timeout parcial), tempestividade (fluxos, nós e arestas), inventário de compute, uso de tabelas e recorte do C02 |
| `catalogo_tecnico.json` | O SQL e as regras de cada check (o mesmo de **O que roda por trás**), sem os componentes da instalação |
| `relatorio.html` | Relatório autocontido no idioma escolhido: KPIs, matriz, maiores achados pelo líquido, premissas e status dos checks |
| `LEIAME.txt` | O que é cada arquivo e como abrir o pacote no app |

**Anonimização (padrão ligada).** Nomes e IDs de workspaces, jobs, clusters, warehouses, pipelines, endpoints, policies,
catálogos, schemas, tabelas, e-mails e pessoas viram pseudônimos estáveis dentro do pacote (`ws-1a2b3c4d`, `job-…`,
`tb-…`; HMAC-SHA-256 com sal aleatório por exportação, então duas exportações dão pseudônimos diferentes). O id e o nome
de um workspace viram o mesmo pseudônimo. Primeiro os campos estruturados, pelo nome da chave; depois todos os textos
(títulos, resumos, SQL, nós do grafo, chaves de dicionário) trocam os identificadores conhecidos (com fronteira de
identificador; números com menos de 6 dígitos e palavras de até 3 letras ficam, para não estragar custos e frases), e
e-mails, URLs e UUIDs restantes viram pseudônimo ou `<url>`. Links e URLs do workspace saem. Custos, contagens, tipos de
nó, runtime, SKUs, limiares e a área de chargeback ficam. O mapeamento pseudônimo → original **não vai no ZIP**: fica no
servidor, em memória, por 24 h, e quem exportou (ou um admin) baixa pelo botão **Baixar o mapeamento**
(`GET /api/export/mapa/<export_id>`). Sem anonimização, os nomes originais vão, mas nunca segredos, IDs de SP nem URLs.

Cada exportação entra na auditoria (`pacote_exportado`: quem, quando, análise, fonte, anonimizado ou não, idioma,
tamanho) e cada download do mapeamento também (`pacote_mapa_baixado`). API: `GET /api/export/pacote?fonte=&scan_id=&anonimizar=true|false&lang=`.

### 8.2 Importar um pacote (lado da Databricks)

Em **Admin e saúde → Importar pacote de análise**, um admin carrega um ZIP exportado (até 50 MB; formato e versão do
pacote conferidos; `POST /api/import/pacote`). A análise aparece na fonte **Importado**, com selo e uma faixa com quando,
por quem e de qual fonte foi exportada: todas as abas funcionam com os dados do pacote (visão geral, achados, tabelas,
tempestividade, compute, o que roda por trás), mas é somente leitura: sem nova análise, sem dry-run, aplicar ou "marcar
como feito", sem execuções ao vivo e sem custo do app. O pacote fica só em memória até o app reiniciar ou até
**Remover** (`DELETE /api/import/pacote`); importar e remover entram na auditoria.

## 9. Admin e saúde

A aba aparece só para o grupo de admins.

### 9.1 Ajustes de configuração

Mudanças valem na hora, sem novo deploy. Cada ajuste exige um motivo, é registrado na auditoria
(`config_alterada`) e gravado em `<schema_controle>.configuracao` com valor anterior, novo valor,
versão, quem mudou, quando e por quê. A tabela é append-only; vale a última versão de cada chave. Na
partida, o app reaplica os ajustes; os que deixarem de ser válidos aparecem em "Ajustes ignorados na
partida".

| Chave | Valores aceitos |
|---|---|
| `modo_automatico.global` | `ligado` ou `desligado` |
| `modo_automatico.por_acao.<ação>` | `ligado` ou `desligado`, para cada ação listada na instalação |
| `aprovacao.aprovacao_obrigatoria_riscos` | Lista com `baixo`, `medio`, `alto`; precisa conter `medio` e `alto` |
| `aprovacao.duas_pessoas_riscos` | Lista com `baixo`, `medio`, `alto`; precisa conter `medio` e `alto` |
| `aprovacao.exigir_numero_mudanca` | `true` ou `false` |
| `cambio` | 0,01 a 1000 |
| `desconto` | 0 a 0,9 |
| `limiares.<check>.<chave>` | Qualquer limiar numérico de `thresholds.yaml`, entre 0 e o maior de 1000 ou 100 vezes o valor atual |

Não mudam por aqui (só na instalação ou no código): o modo (demo ou produção), a fonte padrão, as
identidades e os grupos, o catálogo e os schemas, o warehouse, o endpoint de LLM, a moeda, os limiares
que não são números (regex e listas) e a trava `les_demo=true` do demo. Os limiares ajustados valem a
partir da próxima análise.

### 9.2 Saúde da instalação

**Rodar verificação** confere:

- cada fonte da camada de views: existe, tem as colunas usadas pelas regras e não está vazia (no demo,
  separado em fontes sintéticas e reais);
- o acesso direto do SP leitor às system tables (informativo: mostra os grants que faltariam sem a
  camada de views);
- a leitura de configuração pela API (clusters e jobs visíveis no hub);
- o modelo de linguagem;
- o MLflow Tracing (ativo, experimento e erro);
- o token do SP executor em cada workspace de `executor.workspaces` (só emite o token, não chama API);
- a gravação no schema de controle (cria a tabela `saude_teste`, grava e apaga uma linha);
- a persistência em Delta, a versão e o modo.

## 10. Rotação do segredo do executor

O segredo OAuth do SP executor tem validade curta (30 dias por padrão). Antes do vencimento:

```bash
python install/executor.py --profile <perfil> --rotacionar [--dias-segredo 30]
python install/executor.py --profile <perfil> --validar
databricks bundle run lakehouse_efficiency_studio -t <alvo> -p <perfil>
```

O primeiro comando gera um segredo novo e substitui o valor no secret scope. O segundo emite um token
com o segredo guardado e confere que o SP não é admin. O terceiro reinicia o app para ele ler o novo
valor. Depois, revogue os segredos antigos do SP. Se o segredo expirar, a aba Saúde mostra o erro do
token e as execuções automáticas falham; a análise e o passo a passo continuam funcionando.

## 11. Dados do demo

No modo demo, o job `les-demo-regenerar-sintetico` regenera os dados sintéticos todo dia às 5h30
(America/Sao_Paulo). Para atualizar na hora, rode `python demo/gerar_sintetico.py --profile <perfil>`.
O job real do demo falha de propósito a cada 6 horas; pause-o no Jobs se o demo ficar parado.

## 12. Solução de problemas

| Sintoma | Causa provável e o que fazer |
|---|---|
| "Acesso restrito ao grupo ..." (403) | A pessoa não está no grupo exigido. Adicione ao grupo e recarregue |
| Lista de workspaces vazia ou erro ao carregar | A view `workspaces_latest` não lê `system.access.workspaces_latest`. Confira o system schema `access` e o grant do dono das views |
| Check "sem acesso" | A fonte não existe, falta coluna ou falta grant. A aba Saúde mostra a fonte e as colunas que faltam |
| Persistência em Delta com erro na Saúde | Faltam grants do SP do app nos schemas do app e de controle. Rode `prereqs.py --pos-deploy` |
| Explicação com IA falha | Endpoint indisponível ou sem `CAN_QUERY`. O guia sai só com o template |
| "automático indisponível" | Veja o motivo no tooltip: ação desligada pelo admin, trava (bundle, Terraform, `SUBMIT_RUN`, sem agendamento), executor não configurado no workspace ou, no demo, objeto real sem `les_demo=true` |
| Dry-run "bloqueada pelas travas" | A releitura do estado encontrou uma trava. Corrija pelo passo a passo ou no código |
| "O estado do objeto mudou desde o dry-run" | Alguém alterou o objeto entre o dry-run e a execução. Gere um novo dry-run |
| "Só quem pediu confirma a proposta" | Outra pessoa tentou confirmar. Ela deve aprovar pelo fluxo de aprovação |
| "Regra de duas pessoas" | Quem pediu tentou aprovar. Outra pessoa do grupo de aprovadores precisa aprovar |
| Execução "falhou" com 401 ou 403 | Segredo do executor vencido ou SP sem `CAN_MANAGE` no objeto. Rode `executor.py --validar` e confira as permissões |
| Achado corrigido não aparece como Resolvido | O hub não estava no escopo da análise ou a identidade de leitura não enxerga o objeto |
| Economia não aparece depois da correção | O billing chega com horas de atraso. Compare de novo depois de um ou dois dias |
| MLflow Tracing desligado | `LES_MLFLOW_EXPERIMENT_ID` não definido ou sem `CAN_EDIT` para o SP do app |
| Dados do demo velhos | O job de regeneração está pausado ou falhou. Rode o gerador manualmente |
