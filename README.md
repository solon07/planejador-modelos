# Planejador de modelos por projeto e cotas

CLI em português para uma sessão de trabalho serial. Lê documentos indicados, reconstrói pendências e compara combinações de conta, provedor, modelo, esforço e cliente. O resultado é uma proposta. Nenhuma tarefa é disparada, nenhuma reserva é feita e nenhum modelo é chamado.

## Experimentar em 1 minuto

Use Python 3.11+ com SQLite e JSON1. Não há dependências Python externas. Rode na pasta descompactada.

```sh
python3 planejador.py demo
python3 planejador.py mapa exemplos/projeto.md
python3 -m unittest discover -v
```

A demonstração usa probabilidades inventadas. Com três unidades na janela curta, o plano guarda as três para corrigir o bug. A regra que escolhe o melhor índice imediato usa uma no mapeamento e duas nos testes. As somas das quatro notas são 3,42 e 3,29 (o objetivo passou do produto para a soma em 15/12/2026, decisão D1). O conjunto de testes inclui 162 cenários com um cálculo independente. Nenhum resultado mede ganho real.

Para ver uma nova previsão com demanda concorrente, rode o mesmo caso com histórico. Sem a última opção, o resultado reproduz a demonstração.

```sh
python3 planejador.py planejar exemplos/projeto.md --offline \
  --inventario exemplos/inventario.json --em 2026-12-14T12:00:00Z \
  --perfil exemplos/perfil.json --benchmarks exemplos/benchmarks.json \
  --historico exemplos/historico.jsonl
```

O consumo paralelo projetado absorve as três unidades da janela curta. As quatro tarefas passam para o modelo leve. Os arquivos da pasta exemplos são inteiramente sintéticos.

## Consultar o ambiente local

```sh
python3 planejador.py inventario
python3 planejador.py inventario --json
python3 planejador.py planejar exemplos/projeto.md
python3 planejador.py --help
```

O terceiro comando cruza tarefas fictícias com a leitura real. Sem perfil comprovado, a saída correta é zero recomendações. Use `--json` para ver horários, janelas, bloqueios e alternativas em detalhe. Para listar os modelos e esforços declarados sem imprimir todo o inventário, use o filtro abaixo.

```sh
python3 planejador.py inventario --json | python3 -c '
import json,sys
for c in json.load(sys.stdin)["conexoes"]:
    if c["ativa"]:
        for m,meta in c["modelos"].items():
            print(c["id"],c["provedor"],m,meta["esforcos"])'
```

Em cada chamada real de `planejar`, `inventario` ou `preparar`, a CLI relê o SQLite e tenta a API local e os coletores configurados. Não há daemon. Uma nova consulta substitui a previsão anterior. `--offline` desliga as chamadas de rede e de cliente, inclusive op. Sem `--inventario`, o modo offline ainda lê o SQLite em disco. `--em` e `--inventario` são exclusivos do replay. Para reconstituir um momento passado, forneça documentos e inventário da época. O programa não volta o estado do disco no tempo.

### O que realmente se atualiza

| Origem | Leitura e validade |
|---|---|
| SQLite do OmniRoute | Transação com `mode=ro`, `query_only` e colunas nomeadas em `~/.omniroute/storage.sqlite` ou `--banco`. Inclui conexões inativas, catálogo sincronizado por conexão, modelos personalizados, aliases, capacidades e últimas janelas. O instante de uma nova leitura do banco não muda a idade da observação. |
| API do OmniRoute | O cliente instalado faz apenas GET em `http://127.0.0.1:20128/api/usage/provider-limits`. É **cache**. A ponte exige a versão inspecionada 3.8.55, Node com permissões e `--allow-net` (testado em 26.9), autenticação local já inicializada e CLI no PATH. Não cria salt, não aceita redirects e não utiliza contexto remoto. Erro mantém as leituras independentes do SQLite com a idade original. |
| Provedores | Cada entrada autorizada em `fontes` faz um GET direto com referência do 1Password, sem enviar projeto, modelo, consumo, identificador privado ou histórico. Apenas o cabeçalho de autenticação é enviado ao host fixo do respectivo serviço. O programa não pede senha. Use uma sessão op já autenticada. Ausência de referência significa ausência de medição direta. |
| Telemetria importada | Claude Code e cabeçalhos Azure vêm de eventos já ocorridos. Não se gera solicitação para obter os cabeçalhos. Os limites Azure são transitórios e ficam fora do orçamento utilizável. |
| Benchmarks | O cache Arena do gateway é relido. A consulta ao OpenRouter ocorre quando configurada. Datas de avaliação ou publicação permanecem separadas da hora da consulta. |

O GET de uso por ID da versão inspecionada chama `fetchAndPersistProviderLimits` com renovação habilitada. O GET da lista unificada de modelos pode agendar atualização. Ambos ficaram fora do programa, assim como POST de sincronização. O inventário é completo para as linhas sincronizadas locais. Pode faltar modelo estático, recém-lançado, não sincronizado ou exposto por outra política. `personalizados`, `capacidades` e `aliases` são pistas separadas. Nenhuma delas prova acesso via uma conta.

Uma medição feita na consulta significa resposta direta do endpoint, sem garantia da latência contábil interna. Veja `api`, `diretas`, `cobertura`, `recursos` e `exclusoes` no JSON. Um erro do coletor direto reaproveita a última leitura bem-sucedida, com a data original dela; vencida, ela só vale como estimativa (veja a regra de frescor). O cache local jamais adquire a data de uma tentativa frustrada. Timeout, HTTP 429 e falhas deixam em `.estado/backoff.sqlite` um hash de identificação, vencimento e contador, e a tabela `leituras` guarda, por hash, a última leitura com saldo: fonte, saldo, unidade, datas e recarga. A pausa começa em 60 segundos, dobra até uma hora e respeita Retry-After maior em segundos ou data HTTP. Não há repetição dentro da consulta. Há trava de 45 segundos durante uma tentativa. A trava controla a coleta, sem reservar cotas. O diretório do programa precisa permitir escrita para o modo online.

## Reconstrução sem fila paralela

Entregue arquivos locais existentes como argumentos. Cada caminho deve ser um documento UTF-8 regular .md, .rst ou .txt de até 2 MB. Não há varredura de diretórios, execução de comandos, leitura de chats ou envio de documentos. Evite fornecer arquivos contendo segredos. As regras para omitir linhas suspeitas são defesa adicional e não garantem anonimização de texto livre.

```sh
python3 planejador.py mapa exemplos/projeto.md exemplos/TAREFAS.md --json
python3 planejador.py planejar exemplos/projeto.md exemplos/TAREFAS.md --perfil perfil.json --historico eventos.jsonl
```

Adapte os nomes aos documentos do seu projeto. A CLI extrai checkboxes, pendências e requisitos explícitos. Entende `[x]`, `[!]`, seções de legado e propostas, rótulos e listas em próximos passos. TODO, hipótese e lista sem confirmação ficam como inferência. Mantém arquivo, linha e título. Sugere tipo pelo texto e marca a inferência. Blocos de código cercados ficam de fora.

Quando existirem, os campos `| depende: A, B`, `| aceite: teste passa`, `| bloqueado: decisão`, `| requer: shell local`, `| contexto: 32000` e `| tipo: correcao` permitem expressar restrições. Aceite e dependência também podem estar na linha seguinte. IDs explícitos como `A:` permitem cruzar documentos. Sem ID, usa hash do título. Conflitos, dependências ausentes e ciclos bloqueiam. Não infere relações por simples ordem textual. Aceite ausente permanece lacuna. O extrator não interpreta prosa arbitrária, não confirma testes citados nem descobre sozinho mudanças no Git. Revise o mapa antes de confiar nas prioridades.

## Ligar uma rota sem adivinhar a conta

O perfil é uma configuração de evidências reutilizável. Não contém tarefas. Comece por um ID pseudônimo e modelo exato do inventário. Substitua os argumentos entre sinais de menor e maior. O redirecionamento abaixo cria um arquivo local de trabalho, escolha um nome livre.

```sh
python3 planejador.py preparar --conexao '<id>' --modelo '<modelo>' \
  --cliente 'Claude Code' --esforco '<nível comprovado>' > perfil.json
```

1. Confira `esforcos_catalogo`. O catálogo pode omitir o esforço. `comprovados` é uma lista de esforços efetivamente verificados naquele cliente, versão, conta e rota. Registre em `prova` uma referência local curta à evidência já existente e em `valida_ate` um horário ISO com fuso. O programa confia nessa declaração e não prova sozinho que o gateway não trocou conta ou esforço. Um conflito com o catálogo impede a escolha.
2. Defina o mesmo pseudônimo `conta` na rota e em seus recursos compartilhados. Renomeie o ID da rota ao mudar versão ou configuração, para não contaminar o histórico. Una os arrays de rotas e os mapas de recursos ao incluir outras opções. Conexões da mesma assinatura compartilham os mesmos IDs de recurso. Uma dimensão repetida da mesma conta é rejeitada. Para dois nomes do mesmo teto, mantenha uma única fonte canônica e `dimensao` estável. Não há dedução de identidade por e-mail ou credencial.
3. Inclua todos os limites simultâneos, obrigatórios para todas as rotas da conta por padrão. Um limite específico pode restringir `aplica` a uma lista de IDs de rota declarada; vale também para os níveis expandidos dela. A rota deve citar os respectivos recursos. Confira semanal, curta, crédito, limite de chave e limites por modelo. Se o gateway informar máximo simultâneo, indique `ocupadas`. Marque `limites_completos` e `sem_excedente` como true só com prova da cobertura, fixação da conta, ausência de fallback oneroso e teto efetivo. O programa não verifica a cobrança no serviço.
4. Configure `ferramentas`, `contexto` e `custos` por tipo e recurso, ou forneça histórico compatível. Use o custo total conservador até aceite, incluindo repetições e retomada. Para janelas em %, o custo é em pontos percentuais. Para USD, o custo é em dólares. O programa não converte percentual em dinheiro. Sem uma estimativa positiva por limite, adia.
5. Configure uma métrica comparável por tipo ou forneça eventos de aceite. Veja os arquivos de exemplos. Sem evidência de qualidade e consumo, uma conexão ativa continua fora do plano.

Regra de frescor (regra A, decidida em 14/12/2026): uma leitura de cota vale 5 minutos a partir do momento em que foi feita na fonte, ou até o reset, se vier antes. Cada etapa do plano mostra "revalidar até": consulte de novo antes de iniciá-la. Vencida, a leitura só entra como **estimativa** se o recurso tiver no perfil `estimativa: {registro_completo: true, margem: <unidades>, idade_max_min: <minutos>}`. A estimativa é a última leitura menos o consumo do `--historico` registrado depois dela, menos a margem, e vale até a idade máxima ou o reset. Declare `registro_completo` só quando todo consumo daquela conta e unidade entrar no histórico; uso fora dele, como Claude Desktop ou CLI direto, faria a estimativa sobrar cota. Os três campos não têm valor padrão. Sem eles, a cota fica `vencido`, sem valor utilizável, e a rota não é recomendada. Mesmo dentro dos 5 minutos, o consumo do histórico registrado a partir da leitura é descontado; o `em` do evento é o fim do consumo e reservas não entram. Não repita em `pendente` o que já está no histórico. A leitura direta leva o instante de antes da consulta. A última leitura com saldo fica guardada em `.estado/`, só com fonte, saldo, unidade, datas e recarga, para servir de base quando a consulta seguinte falhar. Modelos sincronizados valem por 24 horas. Estes são parâmetros conservadores da implementação. Não há suposição de que toda assinatura renove em 5 horas. Desconte `pendente` ainda não refletido e `margem` de erro. O valor `refletida` é informativo. Só projete reposição quando conhecer `apos_reset` e `periodo_min` da janela. Se necessário, use `pendente_futuro` por período posterior. O programa evita atravessar uma renovação com a mesma tarefa.

Esforço (Etapa 1.5a, especificação em `pesquisa/ESFORCO.md`, seção d). O esforço é uma dimensão da rota.
- **Rótulos:** normalizados por uma lista fechada (none, minimal, low, medium, high, xhigh, max; "Extra High" e `ultra` viram xhigh). Rótulo desconhecido, `auto` ou "Reasoning" sem nível não casa com nada.
- **Expansão:** uma rota com `esforcos: "catalogo"` (os níveis que o catálogo do modelo anuncia, lidos só pelos nomes canônicos, sem apelidos como `ultra` ou `standard`) ou uma lista vira uma rota por nível, com id `rota#nivel`. O `esforco` declarado continua sendo a rota original. O consumo por tipo dos outros níveis é o declarado vezes a razão de custo do prior, marcado como estimado; o consumo medido no histórico da rota declarada também entra, escalado do mesmo jeito. Recursos em `req` não são escalados. Níveis sem prior (none, minimal) não são criados. `#` em ids e os campos `base`, `esforco_base`, `consumo_estimado`, `fator_consumo`, `fator_tempo` e `fonte_fatores` são reservados.
- **Prior ordinal** (aprovado em 14/12/2026, mediana de C1 a C5, relativo a medium): qualidade 0,83 / 1 / 1,11 / 1,19 / 1,23 e consumo 0,65 / 1 / 1,42 / 2,58 / 4,46 para low, medium, high, xhigh e max.
- **Nota por nível:** uma linha de benchmark do mesmo nível (literal ou normalizado) é usada direto. Uma de outro nível é ajustada pela razão de qualidade do prior aplicada ao valor cru da métrica, limitada à escala, e conta como evidência indireta; em métrica em que menor é melhor o prior não se aplica. Uma linha sem nível só serve a uma rota que não se expande, ou a qualquer nível se a rota declarar `esforco_padrao` (o nível a que essas notas se referem). Entre linhas compatíveis prevalece: direta, nível exato, sem ajuste, mais recente, sem fallback e, no empate, a nota menor.
- **Confiança graduada:** a rota declarada continua exigindo prova manual do esforço (`comprovados`). Um nível criado pela expansão passa com prova manual (origem "comprovado") ou, sem ela, se o catálogo do modelo anuncia o nível pelo nome canônico (origem "catálogo", mostrada no plano). As demais provas da rota continuam exigidas.
- **Consumo e tempo por nível (Etapa 1.5b):** a Artificial Analysis dá, por modelo e nível, custo por tarefa (`custo_tarefa`) e velocidade (`tokens_s`). `ttft_s` é lido, mas ainda não é usado. Arquivos antigos com só `custo_indice` continuam valendo.
  - **Linha escolhida:** uma linha inteira por modelo e nível. Vale a versão de índice mais recente do modelo, depois a linha mais recente, sem fallback e, no empate, o custo maior. A ordem do arquivo não importa.
  - **Consumo:** se a base e todos os níveis criados de uma rota têm custo na AA (pelo `modelo_benchmark`), o consumo de cada nível é o declarado vezes a razão desses custos. Senão, é a razão do prior em todos os níveis, sem misturar fontes. Subir de nível nunca reduz o consumo e descer nunca o aumenta. Razão fora de 1/50 a 50 é tratada como dado implausível e volta ao prior.
  - **Tempo:** o tempo da tarefa é a duração declarada vezes o fator de consumo e vezes a razão de velocidade (tokens/s do nível declarado ÷ do nível). Sem velocidade, supõe a mesma velocidade. O tempo entra no horizonte e no término. O item do plano traz `minutos` já com esse fator e `fonte_fatores` com a origem do consumo e do tempo.
  - **Limite:** é estimativa, porque supõe que o consumo da cota acompanha o custo, isto é, os tokens de saída.
- **Poda:** antes da busca, um nível da mesma rota-base com nota menor ou igual e consumo maior ou igual em todos os recursos, e tempo maior ou igual, com pelo menos uma diferença estrita (nota, consumo ou tempo), é descartado ("dominada por outro nível da mesma rota"). Uma opção com histórico medido não é descartada por outra só estimada.
- **Política de recomendação (Etapa 1.5c, decisões de 14/12/2026):** o plano maximiza a qualidade conjunta dentro das cotas (1A). A política só regula rotas com escolha de nível, isto é, declaradas com `esforcos` e os níveis criados delas; uma rota de nível fixo fica como você declarou. Toda restrição aparece como motivo em `inadequadas`, e `--usar` a dispensa.
  - **Nível inicial por tipo (2):**

    | Tipo | Começa em | Sobe para |
    |---|---|---|
    | revisão, correção, design | high | xhigh |
    | testes, geral | padrão do cliente (`esforco_padrao` ou o nível declarado) | high |
    | mapa, docs | medium | high |

    Nível acima do inicial fica de fora ("fica como degrau"), salvo ganho medido.
  - **Teto (4A):** xhigh e max só em tarefa marcada `[longa]` no título (ou `| longa: sim`), que começa em xhigh, ou com ganho medido; max exige sempre ganho medido.
  - **Ganho medido:** pelo menos 3 execuções próprias no nível e no começo da tabela, com taxa de aceite estritamente maior no nível (eventos externos, de outro tipo ou sem aceite booleano não contam). Se o nível inicial falha em mais da metade de 3 ou mais execuções, o começo sobe um degrau, mas nunca para dentro do teto: xhigh e max continuam exigindo `[longa]` ou ganho medido.
  - **Escada (3A):** só em tarefa com `aceite`. O item traz `degrau` com o menor nível acima que existe na mesma rota-base e não está excluído: consumo, se cabe no que sobra da cota depois da tarefa (sem descontar as seguintes) e, em `politica`, o motivo quando a política não o deixaria entrar sozinho (escalonamento manual depois de falha). Sem degrau, diz se não há nível acima ou se falta evidência ou consumo. Traz também a troca de modelo, para quando ele tentou e errou com o contexto certo: a alternativa de outro modelo com nota igual ou maior; sem ela, nenhuma. Nada é reservado na busca.
  - **Pares líder e executor (5A):** uma rota com `executor: {conexao, conta, modelo, esforco}` é composta. Ela gasta os recursos das duas contas (liste os dois em `recursos`), não se expande em níveis, não é regulada pela tabela nem pelo teto (é de nível fixo, escolhido por você) e só tem nota pelo seu histórico, porque benchmark público não avalia pares. O executor passa pelas mesmas checagens de conexão do líder (ativa, impedimentos, sincronização de 24 h, concorrência com `ocupadas`, janela curta e semana em claude/codex) e precisa de modelo e nível no catálogo ou em `comprovados`. O item do plano mostra o executor.
  - **Comando:** o item traz `comando`, só para imprimir, com flags por execução. Claude Code: `claude --model <modelo> --effort <nível>` (max vale só para a sessão). Codex: `codex -m <modelo> -c model_reasoning_effort=<nível>`. Use `modelo_cliente` quando o nome no cliente for diferente do id do catálogo; sem ele, um id com `/` sai com aviso de que é o id do gateway. O nome só vira comando se tiver apenas letras, dígitos e `_ . : @ + / -`, e sai entre aspas de shell; níveis que o cliente não aceita (none, minimal) não geram comando. Outros clientes e rotas compostas ficam sem comando.
- **Uso pontual:** `--usar TERMO` (repetível) restringe o plano às rotas cujo id, cliente ou modelo contém o termo, depois de validar o perfil inteiro. Termo vazio é recusado; termo sem nenhuma rota aparece como aviso.
- **Artificial Analysis:** `consultar --fonte aa --ref op://...` lê a API gratuita (até 4 páginas; o limite é 100 requisições por dia) e devolve linhas com `fonte: "Artificial Analysis"`, métrica sem o prefixo `artificial_analysis_`, `esforco` lido do sufixo do nome ("(Reasoning, High)" vira high), versão do índice em `indice` e atribuição obrigatória. Linha com nota ausente, negativa ou não numérica é ignorada; se a lista continuar além das páginas lidas, sai um aviso de truncamento. Nomes com caracteres fora do permitido viram `omitido-<hash>` e não casam com `modelo_benchmark`. Salve a saída e passe com `--benchmarks`. A API não traz data de avaliação por linha; `em` é o instante da consulta. O marcador "Default Fallback" só aparece em modelos Claude e não indica o nível padrão. Fica como ressalva da nota, porque provavelmente indica tentativas concluídas por modelo de fallback. Para casar com a rota, use `modelo_benchmark` com o nome base da AA, por exemplo "Claude Opus 5.5".

## Fontes oficiais e segurança

Configure somente perfis locais revisados. Não execute perfis de terceiros que apontem para referências op. As URLs são fixas, HTTP sem proxy e sem redirecionamento. Nenhum token deve ser colocado em JSON, argumento, variável do planejador, histórico ou documento. O exemplo abaixo contém apenas placeholders e mostra trechos para mesclar em um perfil.

```json
{
  "fontes": {
    "carteira": {"conexao":"<id>","conta":"p1","fonte":"deepseek","ref":"op://<cofre>/<item>/<campo>"},
    "indices": {"fonte":"benchmarks","ref":"op://<cofre>/<item>/<campo>"}
  },
  "recursos": {
    "saldo": {"arquivo":"carteira","conta":"p1","janela":"disponivel","unidade":"USD"}
  }
}
```

O nome em `arquivo` referencia a entrada em `fontes` ou a leitura normalizada fornecida em `--leitura nome=caminho.json`. Uma fonte direta configurada não pode ser substituída por arquivo em uma consulta real. Para consultar separadamente use `python3 planejador.py consultar --fonte benchmarks --ref 'op://<cofre>/<item>/<campo>'`. Para importar sem rede use `python3 planejador.py importar - --fonte claude --em '<hora original ISO com fuso>'` com JSON no stdin. O comando descarta campos fora da projeção. Os outros importadores aceitam a mesma sintaxe.

| Fonte | Leitura |
|---|---|
| [or-conta](https://openrouter.ai/docs/api/api-reference/credits/get-remaining-credits) | GET /api/v1/credits, credencial de gestão, janela `conta` em USD, créditos menos uso. |
| [or-chave](https://openrouter.ai/docs/api_reference/limits) | GET /api/v1/key, janela `chave` em USD, menor teto disponível entre chave e budgets. Sem teto numérico conhecido mantém o bloqueio. Exige também saldo da conta. |
| [cheaper](https://www.cheaperinference.com/docs) | GET /v1/account/balance, escopo account:read. Janela `disponivel` usa available_usd sem descontar novamente as reservas. Recarga habilitada ou desconhecida impede a recomendação. |
| [deepseek](https://api-docs.deepseek.com/api/get-user-balance/) | GET /user/balance, janela `disponivel` em USD. Não converte CNY. |
| [claude](https://code.claude.com/docs/en/statusline) | Importação de rate_limits da barra de status, janelas `5h`, `7d` e `gasto` em %. |
| [azure](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/quota) | Importação dos cabeçalhos restantes de tokens e requests. A capacidade financeira continua desconhecida. |
| [benchmarks](https://openrouter.ai/docs/api/api-reference/benchmarks/list-benchmarks) | GET /api/v1/benchmarks com include_run_config. Aceita índices de Artificial Analysis e linhas com benchmark_type e accuracy ou score. Linhas não reconhecidas ficam de fora. Preserve a atribuição ao publicar resultados. |

## Etapa 2 enxuta (15/12/2026)

O que mudou para o primeiro uso real. Decisões D1 a D7 em `DECISOES-PLANEJADOR` (arquivo do projeto).

**Coletores locais de cota** (`coletores.py`, sem op e sem rede própria). Declare em `fontes` com `conexao` e `conta`, sem `ref`, e ligue os recursos por `arquivo`:

| `fonte` | De onde vem | Janelas |
|---|---|---|
| `codex-app` | `codex app-server`, método `account/rateLimits/read` (cliente oficial; o grupo de processos é morto no fim) | `5h`, `7d`, nomeadas pela duração |
| `claude-statusline` | Captura gravada por `statusline.py` em `.estado/claude-statusline.json` | `5h`, `7d`, `gasto` |
| `claude-lifeos` | Cache que o LifeOS renova a cada minuto (`~/.cache/lifeos-statusline/usage.json`), só leitura; o instante é o `fetched_at` | `5h`, `7d` |
| `claude-local` | A mais recente de cada janela entre as duas acima | `5h`, `7d` |

A statusline é redesenhada a cada poucos segundos com o mesmo `rate_limits` da última resposta da API, então o instante da captura só avança quando muda a assinatura da sessão (o objeto `rate_limits`, `total_api_duration_ms` ou `total_cost_usd`). Pela documentação oficial, `rate_limits` só chega para login claude.ai; com o Claude Code apontado para o OmniRoute via apiKeyHelper ele pode não vir. Para instalar o wrapper sem editar o LifeOS, rode `comandos-locais/instalar-statusline.zsh` (faz backup com data; desfazer em `comandos-locais/desfazer-statusline.zsh`). A pasta `comandos-locais/` fica fora do Git.

**Níveis de esforço sem catálogo.** `esforcos: "catalogo"` agora usa, nesta ordem: o catálogo sincronizado da conexão, o `model_capabilities` do mesmo modelo (os modelos do Claude estão sob o provedor `anthropic`) e os níveis que o cliente aceita (`Claude Code`, `Codex`). A origem aparece em `esforco_origem` (`catálogo`, `capacidades` ou `cliente`). A rota declarada continua exigindo prova manual; um nível declarado fora das capacidades do modelo é recusado.

**Tarefas.** Além da sintaxe com `|`, o extrator lê o formato de BACKLOG: título `### [x] ID · Título · …`, item `- [ ] **ID · Título** …`, lista numerada `1. **Título.**` numa seção de fila ou num arquivo BACKLOG/TAREFAS, e `**Pronto quando:**` (na linha ou numa sublista) como critério de aceite. `**Depende de:**` só guarda identificadores. O corpo do item ("O quê", "Sessão", "Evidência") não vira tarefa. Modelo do formato fixo em `exemplos/TAREFAS.md`. O filtro de segredos não dispara mais em `op://…` nem em "1Password": a referência é guardada como `op://<referência>`, e um valor na mesma linha continua omitindo a linha.

**Objetivo e piso.** O plano maximiza a soma das notas (D1 C). Para cada tarefa, o piso é o maior índice cru da métrica do tipo entre as rotas com cota que atendem a tarefa (consumo conhecido que cabe no saldo disponível agora; rota de consumo desconhecido não define o melhor), fora o Fable e contando todos os níveis, menos 8 pontos. Só vale para métrica de 0 a 100 com `direcao: "maior"`; fora disso, `pisos` explica por que não há piso. Rota abaixo do piso, ou sem índice, sai com o motivo em `inadequadas`. Quando o nível inicial da tabela fica abaixo do piso e o nível logo acima passa, o de cima entra, inclusive xhigh (exceção ao teto 4A), com `subida_piso` no item; max continua exigindo ganho medido. `--usar` dispensa o piso, como a política.

**Estimativa pelo call_logs** (D2 B, `estimativa.py`). Com `estimativa: {fonte: "call_logs", registro_completo: true, margem, idade_max_min}`, o consumo desde a leitura vem da tabela `call_logs` do OmniRoute (só instante, conexão, status e tokens, nunca colunas de texto, conta ou os arquivos com corpo), convertido em % por uma calibração com o `quota_snapshots` dos últimos 7 dias. A calibração recusa com menos de 10 intervalos com uso ou quando mais de 10% da queda da janela acontece sem uso registrado (consumo fora do OmniRoute). Resets que diferem em até 60 s contam como o mesmo período. Em 15/12/2026 a calibração do Claude reprovou: 65% da queda da janela de 5h caiu em intervalos sem chamada registrada (a causa provável, não verificada, é uso do Claude fora do gateway). Para ver a calibração: `python3 planejador.py calibrar --conexao <id> --janela 5h`.

**Erros.** Perfil, histórico e arquivos JSON inválidos dizem o arquivo, o campo e a rota (por exemplo `perfil.json.rotas[1] (id forte).custos.correcao.curta: esperava número maior ou igual a zero`), sem repetir o valor.

## Como o cálculo funciona

- `metricas` mapeia tipo para fonte, métrica, min, max, direção maior ou menor e idade máxima `dias` (90 por padrão). Exemplo de regra para `correcao` com cache indireto do gateway — `{"fonte":"OmniRoute/arena_elo","metrica":"debugging","min":0,"max":1,"direcao":"maior"}`. O índice normalizado do gateway pode representar o melhor esforço entre variantes. A CLI preserva o Elo e a confiança originais quando presentes. Um exemplo externo é `{"fonte":"artificial-analysis","metrica":"engineering_index","min":0,"max":100,"direcao":"maior"}`. Use `modelo_benchmark` se a identificação externa comprovada diferir do modelo local.
- `--benchmarks` aceita o JSON bruto do OpenRouter ou uma lista normalizada de qualquer origem documentada, como em exemplos/benchmarks.json. Entre resultados compatíveis prevalece o de cliente, versão e esforço exatos, depois o mais recente. Nunca soma republicações. Ausência de metadados reduz o índice por fator 0,75. Configuração explicitamente incompatível é descartada. As regras de escala e relevância são escolhas do perfil.
- `--historico` aceita um evento JSONL por trajetória inteira, com ID único, data com fuso, tipo, rota estável, aceite booleano e consumo por recurso. Só os campos previstos entram no cálculo em memória. Repetições idênticas contam uma vez. Divergência no mesmo evento é erro. Eventos posteriores ao corte são descartados. Registros externos marcados com projeto diferente alimentam uma média de 7 dias projetada até cada renovação. Não registre o mesmo compromisso como reserva futura e consumo passado. Sem dados externos a margem depende do perfil.
- Por tipo e rota, usa o maior custo observado ou configurado. A nota combina aceites locais com o índice de referência pesando quatro exemplos diretos ou um indireto. Só com histórico usa (aceites + 1) / (amostras + 2). São heurísticas não calibradas. Histórico observa apenas escolhas realizadas. Mesmo com confiança moderada a partir de dez amostras, não há garantia estatística.
- Mantém ordem topológica estável. Explora executar, adiar ou esperar o próximo reset de cada recurso aplicável. Usa `minutos` por etapa e `horizonte` em minutos. Prioriza quantidade atendida, soma das notas, término mais cedo e menor pressão relativa nas cotas. A regra simples usa o melhor índice no primeiro horário viável. A soma só aparece com todas as tarefas pendentes cobertas. Não é probabilidade de sucesso real. Cada alternativa mantém o prefixo escolhido e mostra quais etapas mudariam.
- Acima de 2.048 estados mantidos por etapa, a busca é aproximada e preserva também a solução simples. A ordem entre tarefas independentes não é otimizada. Os planos futuros exigem revalidação e pressupõem que a telemetria e as provas relevantes continuarão disponíveis. Não há exclusão mútua entre consumidores de cota, estimativa automática de tempo de troca ou previsão de tarefas ainda não documentadas.
