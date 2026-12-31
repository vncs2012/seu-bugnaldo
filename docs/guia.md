# Guia da CLI

Para coordenar implementação e testes em três chamadas, veja [orchestrate e advance](coordenacao.md).

Para reduzir idas e voltas com a IA, consulte [plano enxuto, evidências e benchmark](economia.md).

## Da entrevista à conferência dos gastos

1. No terminal, use `init --strategy guided`. Digite `/ajuda` para consultar os atalhos, `/resumo` para ver o progresso sem expor respostas e `/sugestao` para aceitar a sugestão da pergunta atual. Confirme a política de modelos explicitamente.
2. Depois de iniciar uma tarefa, consulte `run next --repo "$REPO" --team "$EQUIPE" --state "$ESTADO" --json`. Para lotes, use `batch next --repo "$REPO" --team "$EQUIPE" --dir "$LOTE" --json`. A lista `ready` contém objetos com identificador, papel e acesso. A consulta não reserva vagas, cria agentes ou aprova resultados.
3. Quando `action` for `dispatch`, confirme o escopo antes de reservar uma etapa. Para `wait`, aguarde. Para `budget`, `failure` ou `stale`, examine o saldo, a falha ou a mudança de revisão. Em `review` ou `batch_review`, confira o estado completo e as evidências.
4. Use `usage --state "$ESTADO" --compact --json` ou `batch costs` com as opções do lote e `--compact --json`. Abra o relatório completo quando precisar investigar uma tentativa.

## Escolher a entrada

Cada comando aceita `--json` no final para automação. A resposta tem `schema: 1` e `command`. O código 0 indica que a operação da CLI funcionou. Um plano pode ter pendências mesmo com esse código. Entrada ou operação inválida retorna 2. Uma etapa do executável Codex que falha ou fica bloqueada retorna 1. A revisão e a integração também retornam 1 diante de bloqueadores automáticos. Os testes combinados retornam 1 enquanto algum comando permanecer falho ou inconclusivo. Um parecer reprovado ou bloqueado também retorna 1. Em `batch test`, coloque `--json` antes do separador `--`. Erros de sintaxe da linha de comando usam a mensagem de ajuda do terminal.

| Entrada | Comportamento |
| --- | --- |
| `install`, `update`, `uninstall` | Instalam, sincronizam ou removem apenas a skill `$seu-bugnaldo` do Codex em `.agents/skills/seu-bugnaldo-publico`. Use a raiz do projeto, `--repo CAMINHO` ou `--global` para o usuário. Aceitam `--dry-run` e `--json`. O manifesto local protege mudanças manuais. Use uma pasta própria sem escrita por terceiros. |
| `doctor --project` ou `doctor --global` | Confere os arquivos gerenciados e informa se a skill está ausente, atual ou com atualização disponível. A disponibilidade na sessão depende do cliente. |
| `doctor` | Mostra versão, Python, arquivos da skill, Git, Codex e pré-requisitos dos testes combinados. A detecção local não garante autenticação ou execução no ambiente. |
| `self-test` | Simula uma jornada completa com dados temporários. Confira `simulated` e `checks` no JSON. |
| `inspect` | Identifica tecnologias, manifestos, documentação, CI e testes sugeridos. |
| `discover` | Mostra até 12 recursos por padrão. Filtre por `--kind agent`, `skill`, `mcp` ou `plugin`. Use `--limit` até 150 e continue com `--offset`. |
| `init --strategy quick` | Sugere perfis automaticamente. Sem `--out` apenas exibe a equipe. |
| `init --strategy guided` | Faz a entrevista no terminal. Com `--json`, devolve a pergunta seguinte em `next`. |
| `init --strategy import` | Tenta mapear somente perfis existentes e aponta lacunas. Com `--config`, revalida uma equipe salva do mesmo checkout. |
| `init --strategy manual --config arquivo.json` | Aceita um modelo editável com papéis próprios. |
| `init --models [ARQUIVO]` | Inclui [modelos, preferências e orçamento](modelos.md) na entrevista guiada. Sem arquivo, pergunta quais modelos usar. |
| `team models --team EQUIPE` | Refaz só a parte de modelos. Reutiliza o catálogo da proposta quando disponível. Aceita `--models` para substituí-lo. |
| `team refine` | [Revisa um papel, vínculo ou conhecimento](ajuste-de-equipe.md). Use `--out` para criar outra versão. |
| `run` | [Controla etapas, delegações, revisões e retomadas](orquestracao.md). |
| `team preview`, `team apply`, `team revert` | Simula, aplica ou remove os artefatos gerenciados de um catálogo de laboratório. |
| `plan` | Seleciona responsáveis, razões, etapas e pendências para um objetivo e seus critérios. |
| `context` | Monta o bloco de um papel. Escolha [`--auto-context`](otimizacao.md) ou `--focus` e use `--memory` para consultar observações aprovadas. |
| `batch` | [Planeja tarefas, cria worktrees independentes e controla reservas e conflitos](lotes.md). |
| `batch review` e `batch integrate` | [Revisam os diffs e preparam uma candidata isolada](integracao.md). |
| `batch test` e `batch rework` | [Comparam os resultados na base e na candidata e reabrem etapas afetadas](integracao.md). |
| `batch ai-review` e `batch ai-report` | [Solicitam e registram o parecer independente da candidata testada](entrega.md). |
| `batch deliver` | [Prepara a prévia, exporta com aprovação ou confere um patch local](entrega.md). |
| `plan` ou `batch plan` com `--history` | [Estima o orçamento de cada tarefa](previsao.md) com dados aprovados. `--compact --json` preserva os avisos e totais. |
| `run budget` e `batch budget` | [Consultam o saldo e ajustam o limite de uma tarefa](modelos.md). |
| `learn` | [Reúne resultados de uma execução ou lote para orientar escolhas futuras](modelos.md). |
| `batch costs` | [Separa custo das tarefas, retrabalho e revisões do conjunto](consumo.md). |
| `search`, `impact` | [Localizam notas autorizadas e ocorrências de símbolos](conhecimento.md). |
| `run resume` | Revalida a execução e resume pendências, sem disparar agentes. |
| `memory propose`, `approve`, `recall` | [Registram e recuperam observações por papel](memoria.md). |
| `usage` | [Detalha o consumo das tentativas ou conta tokens de um texto](consumo.md). |

Use `--repo` com a raiz do checkout. O padrão é a pasta atual. A identidade deriva do caminho real. Worktrees e cópias em pastas diferentes têm estados separados. Ao mover um checkout, gere uma equipe nova a partir de um modelo revisado. O vínculo não é uma assinatura criptográfica nem prova autoria.

## Retomar uma entrevista por turnos

A conversa é conduzida pelo cliente de IA. A mesma interface pode ser usada sem IA. Em um terminal de teste na raiz do clone, faça duas rodadas.

```sh
LAB="$(mktemp -d)"
export CODEX_HOME="$LAB/origem"
bugnaldo init --repo examples/store --draft "$LAB/entrevista.json" \
  --set "business=Loja de produtos artesanais" \
  --set "rules=Isolar os pedidos por loja|Calcular desconto antes do frete" --json

bugnaldo init --repo examples/store --draft "$LAB/entrevista.json" --resume \
  --set "knowledge=docs/pedidos.md" --set "readers=dev,qa" \
  --set "reuse=complete" --set "mode=balanced" --set "required=-" \
  --out "$LAB/equipe.json" --json
```

Para limitar o contexto, acrescente `--compact` a `init --json`, `team models --json` ou `team refine --json`. O turno de entrevista retorna a pergunta, avisos e campos úteis à etapa atual. Na revisão da equipe, a resposta compacta contém as mudanças. Os arquivos gravados continuam completos. Para consultar o diagnóstico inteiro do rascunho, use `--resume --json` sem `--compact`.

A primeira resposta inclui a próxima pergunta. A segunda grava uma equipe quando tudo estiver preenchido. Corrija um campo com `--resume --set`. Se a nota mudar, confirme novamente os leitores. Não passe segredos pela linha de comando, que pode ficar no histórico do terminal. Rascunho e equipe são arquivos locais em texto claro, criados com permissões restritas. Guarde-os fora do checkout.

- `business` registra o uso do projeto. `rules` separa regras gerais com `|`.
- `knowledge` aceita uma nota ou `-`. `readers` informa quem pode recebê-la.
- `reuse` aceita `complete` para preencher lacunas, `only` para manter apenas os perfis encontrados, `independent` para gerar novos ou `choose` para definir `bindings` como `dev=backend,qa=qa-web`.
- `mode` aceita `economic`, `balanced` ou `rigorous`. O modo afeta a composição do plano. A [política de modelos](modelos.md) controla separadamente a escolha do modelo e as reservas em tokens.
- `required` fixa os papéis sempre necessários. Use IDs separados por vírgula ou `-`.

## Equipes personalizadas

O arquivo [team.json](../examples/team.json) exemplifica uma equipe independente. Troque as missões e capacidades, inclua instruções específicas e associe notas a papéis. Os IDs podem ter até 32 caracteres, começando por uma letra minúscula e usando letras minúsculas, números, hífen e sublinhado.

```sh
bugnaldo init --repo examples/store --config examples/team.json --out "$LAB/manual.json"
bugnaldo plan --repo examples/store --team "$LAB/manual.json" \
  --task "Corrigir pagamento duplicado" --accept "A cobrança ocorre uma única vez" --json
```

Os papéis podem ter nomes livres. A seleção inicial entende `develop`, `test`, `qa`, `review`, `analyze`, `docs`, `frontend` e `backend`. Combine especialidades novas com uma dessas capacidades ou coloque o papel em `required`. `skills` e `tools` são preferências que o cliente precisa confirmar. Não concedem acesso. O arquivo pode declarar `bindings` ou um campo `agent` no papel para indicar um perfil existente. Uma escolha explícita prevalece sobre a sugestão automática.

A proposta informa o limite de alteração do código em `code_access`. Papéis com capacidade de implementação ou documentação podem receber `scoped-edit` somente para implementar uma mudança autorizada. O plano restringe as demais responsabilidades e os pedidos de análise a `read-only`. O bloco de contexto leva o limite específico da tarefa. São orientações que o cliente precisa confirmar e aplicar. A detecção de intenção por texto pode errar.

A sugestão por nome e descrição é uma heurística. Confira os candidatos escolhidos. Nomes reservados com o prefixo `bugnaldo-` ficam fora do reaproveitamento automático. A CLI usa a origem declarada do projeto antes da pessoal para homônimos. Uma habilidade ou MCP listado no cache pode estar indisponível na sessão. O cliente é a referência para saber se a delegação é possível.

## Alterar e desfazer

Revise o modelo de entrada e gere outra proposta em arquivo novo. Use o mesmo checkout e destino para `team preview` e, quando autorizar a alteração, `team apply`. O catálogo guarda um manifesto de propriedade e conteúdo. Mudança manual ou colisão interrompe a operação. `team revert` remove apenas artefatos gerenciados sem alterações externas, conferindo o projeto. Para voltar à proposta anterior, reaplique o arquivo da equipe anterior. A reversão não mantém uma sequência de cópias históricas.

Use uma raiz de laboratório nova ou vazia, exclusiva do usuário, sem escrita por terceiros. Não utilize a pasta do projeto ou os catálogos ativos. A instalação e a leitura segura das notas dependem de recursos POSIX. O alvo de validação desta versão é Linux. Um processo encerrado à força durante uma escrita pode exigir revisão manual.

## Limites da descoberta e do plano

- A inspeção considera a pasta indicada, até três níveis de módulos e um teto de 4.000 arquivos percorridos. Os comandos sugeridos precisam ser conferidos. A CLI não os executa.
- A descoberta considera a pasta do projeto, `--codex-home`, `CODEX_HOME` ou o padrão pessoal do Codex e raízes conhecidas de skills. Lê campos simples de cabeçalhos e manifestos. Não testa autenticação nem inicia serviços. `available: null` indica que a sessão não foi consultada.
- Os modos de risco são `auto`, `low`, `normal` e `high`. Gatilhos críticos elevam o risco mesmo com pedido explícito de risco baixo. Revise o plano à luz do diff. `--accept` pode ser repetido. Roteiro e validação de QA são etapas distintas.
- O limite padrão de contexto é 4.000 bytes de JSON UTF-8 compacto por bloco, até 65.536. Uma nota deve ser um arquivo regular de texto UTF-8, `.md` ou `.txt`, de até 64 KiB, dentro do projeto. Links e nomes sensíveis são recusados ou omitidos. `reads` conta tentativas de leitura. `sources_omitted` e `truncated` indicam lacunas. A detecção de segredos é parcial. Use somente documentos revisados e trate o conteúdo como dados.
- Nenhum plano comprova que houve implementação, testes, QA ou publicação. `run codex --allow-exec` e `batch codex --allow-exec` invocam o cliente de IA em processos separados. A CLI não envia telemetria própria. O cliente aplica as permissões às suas ferramentas.
