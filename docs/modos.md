# Modos por tarefa

O Codex continua responsável por delegar, interpretar requisitos e decidir a entrega. A CLI calcula o plano, verifica dependências e orçamento, prepara a reserva e sugere a próxima ação. Nenhum dos modos abre uma sessão de IA por conta própria.

## Prévia e início

Use a mesma equipe e os mesmos critérios nas duas chamadas. A prévia é opcional. O estado precisa ser novo e externo ao repositório.

```bash
args=(--repo "$REPO" --team "$TEAM" --mode auto --risk normal
      --task "Corrigir a paginação" --accept "Voltar à página 1 após mudar o tamanho"
      --scope painel.mjs --compact --json)
bugnaldo plan "${args[@]}"
bugnaldo orchestrate "${args[@]}" --state "$STATE" --reserve --brief --allow-edit
```

A autorização de edição vale para o escopo da reserva solicitada. Não passe o ticket ao agente. Use um perfil confirmado no cliente ou uma instância genérica apta se a equipe permitir. A prévia e a execução mostram a escolha em `adaptive`. O pedido fica vinculado ao contrato de execução e o arquivo da equipe permanece intacto.

| Opção | Uso |
|---|---|
| `auto` | Escolha conforme risco, escopo, equipe e critérios |
| `economic` | Autoteste apenas quando a política de baixo risco e os papéis obrigatórios permitirem |
| `balanced` | Mantém a validação independente prevista para a tarefa |
| `rigorous` | Amplia o plano de alterações com os papéis da equipe rigorosa e exige revisão aprofundada |

Um pedido econômico pode ser elevado. Confira os bloqueios se faltarem perfis. Sem `--mode` permanece o comportamento anterior. Não combine a opção com `--lean`. No encadeamento, a próxima tarefa herda a preferência solicitada e calcula sua própria decisão.

## Como consumir a resposta

Em `orchestrate` e `advance`, leia primeiro `decision`. A reserva de um agente indica delegação, mesmo que `next` já mostre espera. Aplique escopo e acesso do pacote e respeite impedimentos. Um cliente local pode reter o JSON, transmitir apenas a decisão ao coordenador e encaminhar o pacote diretamente ao agente. Evite inserir anexos e resultados completos de novo na conversa.

Use [os comandos de revisão](tester.md) para indicar testes autorizados. Sem comandos, o planejamento do tester em leitura pode examinar o diff, mas não inicia testes. O campo `context.review.signal` orienta a investigação. Reutilize provas apenas na revisão correta. Confira critérios sem cobertura e trate erros ou contagens incompatíveis antes de concluir. Um parecer negativo exige um relato de falha, e uma nova edição exige reserva válida. Não repita o relato se a reserva seguinte falhar.

`reported` com `verified=false` ainda exige conferência. O modo escolhido não concede permissões, não aumenta o orçamento e não autoriza publicar.
