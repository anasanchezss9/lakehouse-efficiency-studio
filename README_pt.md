# Aurora Retail · Gasto e desperdício no Databricks, encontrados e corrigidos

Contas grandes de Databricks acumulam desperdício que ninguém tem tempo de procurar: clusters all-purpose ligados o dia
inteiro para jobs, clusters sem auto-termination, jobs que falham em todas as execuções, tabelas gravadas a cada hora e
quase nunca lidas. Cada um é pequeno; juntos são a conta. O time de plataforma precisa explicar essa conta e reduzi-la,
mas as evidências estão espalhadas entre as tabelas de sistema, as APIs do workspace e as pessoas donas de cada recurso.

O studio lê os dados de uso que o Databricks já registra, encontra cada oportunidade com uma estimativa mensal, contada
uma única vez na cascata de achados, e pede à IA que explique em linguagem de negócio. Corrigir é uma escolha: um guia
passo a passo que não altera nada, ou uma correção automática para casos de risco baixo e médio, com dry-run, aprovação
de uma segunda pessoa, auditoria no Delta e no log de auditoria do Databricks, e reversão com um clique. Nada muda sem
revisão, e as estimativas não são apresentadas como economia medida até a cobrança confirmar.

Tudo roda em dados sintéticos: a Aurora Retail (empresa fictícia), seus seis workspaces, o gasto e os achados vêm de um
preset de demonstração, e as ações automáticas só mexem nos recursos da própria demo.

> **Português.** Versão principal em inglês: [README.md](README.md). O app abre em inglês; o seletor **PT | EN** no topo
> troca o idioma, e a escolha fica no navegador; o padrão é definido por `idioma_padrao` na configuração. As respostas da
> IA seguem o idioma da tela. Tags de chargeback, nomes dos recursos sintéticos e a moeda (R$, definida pela instalação)
> são valores da conta, então ficam como dado.

Dois minutos de app ([vídeo, MP4](docs/media/demo5-table-quarantine-en.mp4)): uma tabela gravada a cada hora e quase
nunca lida, a linhagem que mostra quem grava e quem lê, e a quarentena aplicada como tag e comentário, que o app relê
para confirmar, com a reversão a um clique.

Vídeos curtos, um por tela (em inglês):

- [Como o app funciona](docs/media/demo0-how-the-app-works-en.mp4) (1:48): o que ele lê, o que corrige sozinho e com qual identidade.
- [Freshness](docs/media/demo6-freshness-en.mp4) (1:52): com que frequência cada tabela é gravada, comparada com a frequência de leitura.
- [Mapa completo de freshness](docs/media/demo7-full-freshness-map-en.mp4) (1:29): todos os workspaces num só grafo, até um nó.
- [Matriz de prioridade](docs/media/demo8-priority-matrix-en.mp4) (1:24): cada achado por ganho e esforço, para escolher o que fazer primeiro.

## Resultado

Números do Overview do app de demonstração, no preset sintético: 30 dias, seis workspaces, fonte Synthetic, a preço de
lista (o desconto da instalação continua 0, como o app avisa).

| Medida | Resultado |
|---|---|
| Gasto mensal, preço de lista | R$ 383.750 |
| Economia potencial por mês (estimativa) | R$ 221.911, cerca de 58% do gasto |
| Achados | 245; 100 deles têm correção no catálogo |
| Parcela do all-purpose no gasto | 52,4% |
| Vitórias rápidas (ganho alto, esforço baixo) | 12 achados, R$ 100.721 por mês em cascata |

As estimativas são do app, não economia medida. O efeito medido de uma correção aparece na cobrança algumas horas
depois, e o app só o mostra então.

## Arquitetura

![Arquitetura: o time de plataforma e o aprovador, o Databricks App com o motor de regras, a camada de IA e o motor de correções, a identidade de leitura e o SQL warehouse, a identidade de execução e os workspaces, as tabelas de sistema, o Unity Catalog, a trilha de auditoria no Delta e o log de auditoria do Databricks](docs/img/arquitetura.svg)

- O time de plataforma entra com SSO e só vê o app se pertencer ao grupo de uso. Quem aprova precisa ser outra pessoa
  que não quem pediu.
- O app lê os dados de uso com uma identidade de leitura (o service principal do app), por uma camada de views sobre as
  tabelas de sistema, num SQL warehouse.
- A camada de IA explica os achados e escreve os guias. Ela recebe só metadados e métricas, e não tem permissão de escrita.
- No modo automático, o motor de correções simula a mudança (dry-run), espera aprovação nas mudanças de risco médio, e só
  então a identidade de execução a aplica. A identidade de execução é um service principal dedicado, que não é admin e
  só gerencia os objetos aprovados.
- Cada mudança vai para a trilha de auditoria no Delta (antes, depois, quem pediu, quem aprovou, quem executou) e para o
  `system.access.audit`, ligadas por um `change_id`.

## O app

O app verifica custo (parcela do all-purpose, auto-termination, clusters ociosos, Photon contra o benefício, frequência
dos jobs), governança (tabelas gravadas e pouco ou nunca lidas, gasto sem tag, frescor dos dados contra o consumo) e
engenharia (jobs com falha, streaming em all-purpose compartilhado, particionamento e Liquid Clustering). A lista
completa, os limites e as fórmulas estão em [docs/pt-BR/REGRAS.md](docs/pt-BR/REGRAS.md) e em `app/rules/thresholds.yaml`.

**Overview.** Gasto, economia potencial e os achados por tipo de computação e por workspace.

![Overview: gasto mensal, economia potencial, gasto por tipo de computação e por workspace](docs/img/01-visao-geral-en.png)

**Achados.** Cada linha traz a verificação, o objeto, a economia por mês, a confiança e como corrigir: passo a passo, ou
automático (simulado na demo).

![Tabela de achados com as verificações, a economia por mês e como corrigir cada um](docs/img/02-achados-en.png)

**Matriz facilidade × ganho.** Cada achado aberto fica entre a economia que dá e o esforço para corrigir, então o time
começa pelas vitórias rápidas.

![Matriz facilidade × ganho com os quadrantes Quick win, Project, Routine e Defer](docs/img/03-matriz-en.png)

## Como rodar

Leia antes o guia de instalação e o modelo de segurança: [docs/pt-BR/INSTALACAO.md](docs/pt-BR/INSTALACAO.md) e
[docs/pt-BR/SEGURANCA.md](docs/pt-BR/SEGURANCA.md).

```bash
# 1. Edite as configurações da instalação: organização, moeda, warehouse, grupos
#    config/lakehouse-efficiency-studio.yaml
# 2. Prepare o workspace: confere, cria a camada de views e grava a configuração gerada
python install/prereqs.py --profile <perfil>
# 3. Faça o deploy do bundle e inicie o app
databricks bundle deploy -t <target> -p <perfil> --var warehouse_id=<id>
python install/prereqs.py --profile <perfil> --pos-deploy
databricks bundle run lakehouse_efficiency_studio -t <target> -p <perfil>
# 4. Opcional, só para correções automáticas: o service principal executor (ver install/executor.md)
python install/executor.py --profile <perfil>
```

Operação e atualização: [docs/pt-BR/OPERACAO.md](docs/pt-BR/OPERACAO.md). Regras e limites:
[docs/pt-BR/REGRAS.md](docs/pt-BR/REGRAS.md).

## Como foi construído

O app já tinha seletor PT | EN. A versão em inglês tornou o inglês o padrão, traduziu os textos que ainda saíam crus
(tipos de objeto, valores ligado/desligado) e reescreveu a documentação em inglês. Estas são as decisões que moldaram o
resultado:

- **Palavras que são dado ficam como dado.** Tipos de objeto e ligado/desligado foram traduzidos nas telas, mas tags de
  chargeback, nomes dos recursos sintéticos e a moeda BRL ficaram como a instalação os registra.
- **Correções automáticas vêm de um catálogo fechado.** O app nunca roda uma mudança livre. Tipos de recurso gerenciados
  por bundle, Terraform ou orquestrador externo ficam só no modo passo a passo, porque uma mudança feita pela API seria
  desfeita no próximo deploy.
- **Mais rápido nem sempre é mais barato.** A verificação do Photon pesa o ganho de velocidade contra a taxa de DBU por
  hora, mais alta, e recomenda medir uma execução antes de decidir.
- **Quarentena, não exclusão.** Uma tabela em quarentena recebe tag e comentário com a data, e o comentário original é
  guardado para a reversão. Leituras e o produtor continuam funcionando.
- **O app relê o estado que mudou.** Depois de aplicar uma correção, uma nova varredura confere o estado atual do objeto
  pela API, e o achado aparece como resolvido.

## Ressalvas

- Dados sintéticos. A Aurora Retail é fictícia, e o gasto, os achados e as economias da demo são gerados por um preset.
  Não são números de cliente.
- Os valores são a preço de lista, sem o desconto contratual. Defina o desconto na configuração antes de mostrar qualquer
  valor a um cliente.
- As economias são estimativas. Uma economia medida só aparece quando a cobrança tem as horas de uso, o que pode levar horas.
- Mudanças de risco médio exigem uma segunda pessoa no grupo de aprovadores. Numa demo de um usuário só, ficam aguardando
  aprovação.
- A integração com o Genie Code (continuar a correção no código dos notebooks) é a segunda fase e não está nesta versão.
