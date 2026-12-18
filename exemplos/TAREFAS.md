# Tarefas

Modelo do formato fixo (D5). Uma tarefa por linha: checkbox, ID com dois-pontos, título e campos separados por " | ".
Campos: tipo (revisao, correcao, testes, mapa, docs, design, geral), aceite, depende (IDs), requer, contexto (tokens),
longa (sim/não) e bloqueado. "[longa]" no título também marca a tarefa como longa.
Estados: [ ] pendente, [x] concluída, [!] bloqueada, [~] ou [-] ideia ainda não confirmada.

## Pendentes
- [ ] MAP-01: Mapear os arquivos do coletor | tipo: mapa | aceite: lista dos arquivos com a função de cada um
- [ ] COR-01: Corrigir a leitura do reset | tipo: correcao | depende: MAP-01 | aceite: teste do reset passa | requer: shell
- [ ] REV-01: Revisar a Etapa 2 [longa] | tipo: revisao | depende: COR-01 | aceite: nenhum achado crítico aberto
- [!] PUB-01: Publicar no remoto privado | bloqueado: aguarda o sim do Mateus
- [~] IDEIA-01: Modo "próxima tarefa"

## Concluídas
- [x] BASE-01: Ler os coletores do agent-router
