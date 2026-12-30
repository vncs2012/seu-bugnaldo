# Coordenar tarefas em paralelo

Um lote distribui de uma a doze tarefas por worktrees Git. Cada tarefa segue o mesmo ciclo de [implementação e conferência individual](orquestracao.md). Até três tarefas podem ter uma instância ativa ao mesmo tempo. Dentro de uma tarefa, cada etapa espera a anterior liberar a vaga.

Para ver o fluxo completo sem chamar um modelo, use `python3 -B examples/paralelo.py` na raiz do clone. A demonstração usa agentes simulados e testa o código produzido nas duas worktrees.

## Preparar o lote

Use Linux, Python 3.11 ou superior, Git e a [CLI instalada](../README.md). O exemplo abaixo usa Bash ou Zsh em um terminal de laboratório. Ele cria uma origem sintética com um único commit, sem Git remoto.

```sh
LAB="$(mktemp -d)"
export CODEX_HOME="$LAB/catalogo-vazio"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
REPO="$LAB/loja"
EQUIPE="$LAB/equipe.json"
MANIFESTO="$LAB/tarefas.json"
LOTE="$LAB/rodada"
mkdir "$CODEX_HOME"
git init -q --template= -b main "$REPO"
printf '%s\n' 'def frete(): return 0' > "$REPO/frete.py"
printf '%s\n' "def recibo(): return ''" > "$REPO/recibo.py"
git -C "$REPO" add frete.py recibo.py
git -C "$REPO" -c user.name=Loja -c user.email=test@example.invalid commit -qm "Loja de teste"
bugnaldo init --repo "$REPO" --out "$EQUIPE"
cat > "$MANIFESTO" <<'JSON'
{
  "tasks": [
    {
      "id": "frete",
      "task": "Corrigir frete local",
      "scope": ["frete.py"],
      "accept": ["frete() retorna 7"]
    },
    {
      "id": "recibo",
      "task": "Corrigir nome da loja no recibo",
      "scope": ["recibo.py"],
      "accept": ["recibo() retorna Loja 42"]
    }
  ]
}
JSON
origem=(--repo "$REPO" --team "$EQUIPE")
lote=("${origem[@]}" --dir "$LOTE")
bugnaldo batch plan "${origem[@]}" --manifest "$MANIFESTO" --parallel 2 --json
bugnaldo batch start "${lote[@]}" --manifest "$MANIFESTO" --parallel 2
bugnaldo batch status "${lote[@]}" --json
```

Use a mesma equipe e a mesma origem para retomar com `batch status`. `plan` apenas consulta. `start` recusa um lote com conflitos e exige que o caminho de destino ainda não exista. A pasta pai precisa existir. O limite padrão é de duas vagas, ajustável de uma a três com `--parallel`. `--limit` define o teto por contexto, 4.000 bytes por padrão.

| Campo do manifesto | Significado |
| --- | --- |
| `id` | Identificador único de até 32 caracteres, começando por letra minúscula. Use letras minúsculas de a a z, números, hífen ou sublinhado. |
| `task` e `accept` | Objetivo e lista não vazia de critérios de aceite. |
| `scope` | Arquivos individuais autorizados para escrita. Obrigatório para implementação. Omita para análise. |
| `reads` | Arquivos de leitura dos quais a tarefa depende. As notas dos papéis selecionados entram automaticamente. |
| `depends_on` | IDs que precisam chegar a `reported` antes de liberar a tarefa. Dependências cíclicas são recusadas. |
| `risk` | `auto` por padrão. Também aceita `low`, `normal` e `high`. |

**Dependências ordenam tarefas.** Todas as worktrees partem da mesma revisão. Uma tarefa que precisa do novo código de outra exige uma integração revisada e um novo lote.

## Delegar pelo Codex da conversa

No cliente, use a [skill pública](../bugnaldo/skill/SKILL.md) e o [roteiro de lotes](../bugnaldo/skill/references/batch.md). O coordenador escolhe entre as tarefas de `ready`. Para a primeira etapa da equipe gerada no exemplo, reserve uma vez por tarefa.

```sh
bugnaldo batch dispatch "${lote[@]}" --id frete --brief --allow-edit --json
bugnaldo batch dispatch "${lote[@]}" --id recibo --brief --allow-edit --json
```

O cliente cria duas instâncias independentes, cada uma no caminho `worktree` indicado, com o próprio `packet` e os limites do usuário. O coordenador guarda os tickets. Se o cliente tiver o perfil correspondente, use `--agent NOME` no lugar de `--brief`. A reserva por si só não inicia processos. As opções `--allow-edit` e `--allow-exec` exigem autorização para seus respectivos efeitos.

Após conferir a resposta de cada instância, preencha as variáveis com os dados reais e registre o resultado. Os valores de `RESULTADO` são `passed`, `failed` e `blocked`. Um relato positivo exige evidência. Para contadores exportados pelo cliente, acrescente [`--usage-file`](consumo.md).

```sh
bugnaldo batch report "${lote[@]}" --id "$ID" --ticket "$TICKET" --instance "$INSTANCIA" \
  --outcome "$RESULTADO" --summary "$RESUMO" --evidence "$PROVA"
bugnaldo batch status "${lote[@]}" --details
```

Se as duas implementações forem relatadas com sucesso, o exemplo libera as etapas de testes. Repita a delegação em instâncias novas, sem permissão para editar. Cada ID mantém um arquivo de execução separado em `run-<id>.json`. O lote reaproveita a equipe da origem e mantém a identidade de cada checkout separada. A memória do checkout de origem não é herdada.

## Usar processos do Codex CLI

Este caminho alternativo exige um [cliente configurado e autorizado](codex-exec.md). O laboratório acima tem um catálogo vazio e não faz login. Uma rodada pode consumir cota em várias chamadas. Não use `dispatch` antes de `codex` para a mesma etapa.

```sh
bugnaldo batch codex "${lote[@]}" --allow-exec --allow-edit
bugnaldo batch status "${lote[@]}" --details
```

O comando processa uma etapa de cada tarefa pronta em paralelo, com um processo por tarefa e prazo padrão de 300 segundos por processo. Use `--id` uma ou mais vezes para selecionar um subconjunto de `ready` e `--timeout` para ajustar o prazo. Todos os papéis da rodada precisam ser gerados. As reservas são validadas antes de liberar os processos. O coordenador aguarda a rodada, reconfere os arquivos e registra os resultados por tarefa. O código de saída 1 indica pelo menos uma etapa falha ou bloqueada. Verifique as etapas liberadas antes de autorizar outra rodada.

A [seleção automática](otimizacao.md) vem ligada nos dois caminhos. Use `--full-context` na reserva ou rodada para preferir notas integrais. O diagnóstico de seleção fica fora do pacote do agente. `status --details` mostra evidências válidas e métricas por tentativa.

## Resolver conflitos e interrupções

- `write_write` indica sobreposição de escrita. `write_read` indica escrita de uma tarefa sobre leitura de outra. A comparação inclui caminhos iguais e relações entre um arquivo e um caminho descendente. Ajuste o manifesto ou separe os lotes. A análise depende dos arquivos declarados e observados. Dependências semânticas podem passar despercebidas.
- `out_of_scope` indica uma mudança observada fora da lista autorizada. A conferência inclui índice Git, arquivos novos, excluídos e ignorados. Direcione caches e artefatos de teste para fora da worktree. A CLI pode detectar uma divergência depois da escrita. O cliente precisa impor as permissões durante a execução.
- `stale` invalida a tarefa afetada e suas dependentes. Tarefas independentes ainda podem aparecer em `ready`. Se o HEAD da origem mudar, todo o lote perde a validade. Preserve o trabalho e replaneje em outro diretório. Se uma instância do cliente ainda ocupar vaga em tarefa inválida, confirme sua parada e use o próprio ticket para registrar `blocked`.
- Em uma falha com revisão ainda válida, investigue e use `batch retry` com `--id` e `--step`. Acrescente `--stopped` apenas se a instância reservada foi interrompida e já parou. A tentativa anterior continua no histórico. Uma edição não relatada impede repetir automaticamente o trabalho.
- `reported` indica que os relatos chegaram. Revise código, cenários, arquivos novos e consumo antes de decidir como integrar os resultados. A CLI mantém `verified` falso.

## O que fica em disco

O laboratório guarda o índice do lote, os relatos em texto claro, um repositório Git privado em `git/` e as worktrees destacadas em `trees/<id>/`. A cópia rasa contém o commit de HEAD e os objetos da árvore atual. Ela não registra worktrees na origem, herda remotos ou inicializa submódulos. Arquivos locais sem commit, inclusive os preparados no índice original, ficam de fora. Não há merge, publicação ou exclusão automática. Guarde os caminhos e preserve o laboratório até concluir a revisão.

Para combinar as mudanças em outra worktree, use o [guia de revisão, testes e retrabalho](integracao.md).

O isolamento separa arquivos de trabalho. Processos sob o mesmo usuário ainda podem acessar dados que o sandbox permitir, e as árvores compartilham o repositório Git do laboratório. Use projetos confiáveis e um ambiente com os acessos apropriados. A conferência local não é resistente a adulteração deliberada por alguém com acesso à sua conta.
