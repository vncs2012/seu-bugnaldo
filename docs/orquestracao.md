# Executar com o Codex

O Bugnaldo mantém o estado da tarefa, confere a revisão e produz um pacote por etapa. O Codex conduz a conversa e delega. Há dois caminhos.

| Caminho | Quem inicia a instância | Quando usar |
| --- | --- | --- |
| `run dispatch` e `run report` | O cliente de IA, usando sua ferramenta de delegação | Para aproveitar um perfil da sessão ou pedir a uma instância genérica que assuma uma função proposta |
| `run codex` | A CLI do Bugnaldo, chamando `codex exec` uma vez | Para executar uma função proposta em um novo processo local, com acesso ao provedor autorizado |

`run start`, `run status` e `run dispatch` funcionam offline. `dispatch` apenas reserva e entrega o pacote. Um perfil que já existe no ambiente precisa estar disponível no cliente. A CLI não lê suas instruções completas para imitar esse perfil.

Para várias tarefas em worktrees Git separadas, siga o [guia de lotes](lotes.md). As opções abaixo se aplicam a uma única tarefa.

## Experimento local

Na raiz do clone, execute `python3 -B examples/orquestracao.py`. A demonstração usa respostas e papéis simulados, aplica uma correção predefinida em uma cópia temporária, executa de verdade os cenários de estoque e confere que uma edição posterior invalida os relatos.

## Coordenar uma tarefa no cliente

O exemplo abaixo usa Bash ou Zsh e o executável instalado conforme o [README](../README.md). Comece em um terminal descartável e mantenha os arquivos de estado em uma pasta particular. Este exemplo usa um checkout de laboratório e uma equipe nova.

```sh
LAB="$(mktemp -d)"
export CODEX_HOME="$LAB/origem"
mkdir "$CODEX_HOME"
cp -R examples/store "$LAB/loja"
printf '%s\n' '# Loja' > "$LAB/loja/README.md"
REPO="$LAB/loja"
EQUIPE="$LAB/time.json"
ESTADO="$LAB/execucao.json"
opcoes=(--repo "$REPO" --team "$EQUIPE" --state "$ESTADO")

bugnaldo init --repo "$REPO" --out "$EQUIPE"
bugnaldo run start "${opcoes[@]}" --parallel 2 --scope README.md \
  --task "Corrigir o título do README" --accept "O título deve ser Loja de artesanato"
bugnaldo run status "${opcoes[@]}" --json
```

Em uma conversa, peça ao Codex para usar a [skill pública](../bugnaldo/skill/SKILL.md) e o [roteiro de execução](../bugnaldo/skill/references/run.md). Informe os caminhos de `REPO`, `EQUIPE` e `ESTADO`, o escopo e a autorização de delegação. Para usar a equipe apenas por instruções, autorize instâncias genéricas. O cliente deve ter acesso à cópia de laboratório e às ferramentas de delegação.

> Retome essa execução do Bugnaldo. Pode delegar para instâncias independentes, editar apenas o README da cópia de laboratório e conferir o título. Mantenha tudo local.

O cliente reserva a etapa de implementação com o comando abaixo. Quando um perfil está disponível pelo nome, `--agent NOME` substitui `--brief`. Confirme antes que o perfil da sessão corresponde à origem esperada. O modo `--brief` só aceita papéis gerados.

```sh
bugnaldo run dispatch "${opcoes[@]}" --step s1 --brief --allow-edit --json
```

O coordenador entrega `packet` ao agente e guarda o `ticket`. A resposta é registrada somente após conferir a instância, o trabalho e a evidência. As variáveis abaixo representam valores reais obtidos nesse processo.

```sh
bugnaldo run report "${opcoes[@]}" --ticket "$TICKET" --instance "$INSTANCIA" \
  --outcome "$RESULTADO" --summary "$RESUMO" --evidence "$PROVA"
bugnaldo run status "${opcoes[@]}" --details
```

Para a próxima etapa em `ready`, repita a reserva em outra instância. A revisão do exemplo é em leitura. A etapa de edição requer confirmação específica. Um resultado `passed` exige evidência. `failed` e `blocked` suspendem novas reservas. A validação da CLI confere formato e associação ao candidato. A exatidão de cada relato e a identidade das instâncias são responsabilidade do cliente.

## Reduzir o contexto e retomar

Em `run dispatch` ou `run codex`, [`--auto-context`](otimizacao.md) compara o texto integral com trechos da tarefa e dos critérios. Já `--focus` usa o pedido para selecionar [trechos autorizados](conhecimento.md). Também é possível indicar a consulta, por exemplo `--focus "cancelamento baixa"`. Acrescente `--memory "$LAB/memoria.json"` apenas se tiver um [arquivo de observações aprovadas](memoria.md). As opções valem por reserva. Sem elas, o comportamento de montagem do bloco da 0.2 é preservado.

```sh
bugnaldo run resume "${opcoes[@]}" --json
bugnaldo usage --repo "$REPO" --state "$ESTADO" --details --json
```

O primeiro comando confere a equipe e a revisão antes de listar etapas preservadas em `retained`, pendências em `steps` e a próxima ação em `next_action`. Ele não delega nem repete trabalho. Em `stale`, nada é marcado como preservado. Estados da versão 0.2 continuam utilizáveis e podem ter métricas ausentes.

O segundo consulta os [contadores de consumo](consumo.md). Em `run report`, use `--usage-file` somente se o cliente fornecer contadores daquela tentativa. Em `run codex`, a coleta dos eventos de consumo é automática.

## Chamada direta ao executável

O caminho alternativo exige um Codex CLI compatível e autenticado pelo usuário. A pasta de origem vazia do exemplo anterior não contém credenciais. Use um ambiente autorizado e uma cópia isolada de confiança. Consulte [o contrato do adaptador](codex-exec.md) antes de enviar contexto ao provedor.

```sh
bugnaldo run codex "${opcoes[@]}" --step s1 --allow-exec --allow-edit
bugnaldo run codex "${opcoes[@]}" --step s2 --allow-exec
```

Cada comando reserva, chama e registra uma etapa. Use este caminho a partir de uma etapa livre. Para perfis externos, use o cliente com `--agent`. `--codex-home` seleciona a origem da descoberta. O executável usa o ambiente `CODEX_HOME`. Um pedido de execução pode consumir a cota do provedor. O código de saída de `run codex` é 1 quando a instância falha ou fica bloqueada e 2 para erro de entrada ou estado.

## Dependências e retomada

- Em tarefas críticas, uma instância de QA prepara os cenários antes da implementação. Outra instância de QA recebe o roteiro para validar o resultado. Os testes e a revisão podem correr simultaneamente com a validação. O limite é de uma a três instâncias por execução. Há um único autor por tarefa.
- `run status --details` exibe resumos e evidências. `reported` sinaliza que todos os relatos foram entregues. O campo `verified` fica falso até uma verificação independente. Nenhum comando publica alterações.
- Em `halted`, investigue e use `run retry --step ID` com as mesmas opções para abrir outra tentativa. Para recuperar uma reserva interrompida, confirme antes que a instância parou e acrescente `--stopped`. Um ticket anterior não vale para a nova tentativa.
- Em `stale` ou se a equipe mudar, preserve os arquivos, revise o diff e abra outra execução em um arquivo novo. Nenhuma alteração é desfeita automaticamente.
- O estado inclui pedido, critérios, caminhos e relatos em texto claro. Proteja-o e revise os dados antes de usar. A validação local não protege contra alguém que possa adulterar deliberadamente esse arquivo.
- A revisão usa o HEAD quando existe Git, hashes de conteúdo e modo dos arquivos no escopo, e metadados dos demais arquivos. O cálculo ignora diretórios de dependências e caches comuns, diretórios vazios e o índice Git. O escopo admite até 64 arquivos de até 16 MiB cada. A árvore percorrida tem limite de 50 mil entradas e 64 níveis. Alterações externas podem exigir novo plano.
- A checagem de escopo acontece depois da edição. Ela detecta divergências e bloqueia o avanço. Cabe ao cliente impor permissões de acesso. Para limitar o que uma instância consegue ler, disponibilize um checkout e ambiente que contenham apenas o material autorizado.
