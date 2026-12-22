# SP executor: passo a passo

O SP executor (`sp-les-executor`) só existe para aplicar correções aprovadas no modo automático.
Com o modo automático desligado (`modo_automatico.global: desligado`), pule este passo: o app
funciona com diagnóstico e passo a passo, só com a identidade de leitura (o SP do app).

## Quem faz

- Um **admin do workspace hub** cria o SP, gera o segredo e guarda no secret scope.
- Para workspaces remotos, um **admin de conta** adiciona o mesmo SP a cada workspace escolhido.

## Passos

1. `python install/executor.py --profile <perfil>`: cria o SP (ou reaproveita), gera um segredo
   OAuth com validade de 30 dias (`--dias-segredo`), guarda em `<secret_scope>/<secret_key>` e grava
   o application ID em `config/lakehouse-efficiency-studio.yaml`, `app/les_config.yaml` (vale no próximo `bundle deploy`). Se o scope tinha a chave reservada
   `nao-configurado` (modo automático desligado no `prereqs.py`), o script troca pelo segredo real.
2. Confira que o SP **não é admin**: o script emite o token e falha se ele estiver no grupo `admins`.
3. Conceda `CAN_MANAGE` **só** nos clusters, jobs e pipelines aprovados pela gestão de mudanças
   (por objeto ou por um grupo que contenha o SP). Nunca no workspace inteiro.
4. Para tags e otimização preditiva (próximo marco): `MODIFY`/`APPLY TAG` só nos schemas alvo.
5. Workspaces remotos: adicione o SP como usuário comum e liste o host em `executor.workspaces`.
6. `databricks bundle deploy`: o recurso `executor-secret` do bundle dá ao SP do app `READ` no segredo.

## Rotação

`python install/executor.py --profile <perfil> --rotacionar` gera um segredo novo e substitui o do
scope. Faça antes do vencimento (a aba Saúde emite o token e mostra o erro se expirar).

## Desligar

Remova o SP dos workspaces ou ponha `modo_automatico.global: desligado` e faça o deploy de novo. A
análise e o passo a passo continuam funcionando.
