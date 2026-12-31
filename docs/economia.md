# Menos chamadas por tarefa

## Planejar uma correção pequena

O fluxo normal continua disponível. Para uma mudança já classificada como simples e de baixo risco, compare a prévia e o início com os mesmos argumentos. Exemplo em Bash com equipe pronta, projeto confiável e arquivo de estado novo fora do checkout.

```bash
opcoes=(--repo "$REPO" --team "$EQUIPE" --task "Corrigir a grafia no README"
        --accept "Conferir a palavra corrigida no título" --scope README.md --lean)
bugnaldo plan "${opcoes[@]}" --json
bugnaldo run start "${opcoes[@]}" --state "$ESTADO" --json
```

Confira `lean.applied` e `lean.reason`. O plano pode reunir implementação e autoteste quando há critérios e um ou dois arquivos. O modo rigoroso, a conferência obrigatória, sinais de risco e pedidos de validação independente impedem essa redução. Os demais papéis obrigatórios continuam previstos. A classificação é heurística. Preserve restrições e revisões do projeto mesmo quando o texto da tarefa não as menciona. Não force `--risk low` para reduzir consumo.

## Reunir evidências

```sh
bugnaldo evidence --repo "$REPO" --file estoque.py --file test_estoque.py --compact --json
bugnaldo evidence --repo "$REPO" --compact --json -- python3 -B -m unittest -q
```

Use um checkout Git confiável em Linux. A primeira chamada mostra estado, estatísticas e checagem do diff no índice e na árvore de trabalho, além dos arquivos pedidos. O JSON compacto omite verificações Git bem-sucedidas sem saída. Arquivos novos não rastreados aparecem no status e precisam de inspeção própria. Confira a revisão antes de reaproveitar os dados e leia separadamente o que foi truncado. Compartilhe somente material autorizado. A filtragem de credenciais é heurística.

Limites de 16 arquivos, 128 KiB para leitura de cada arquivo, 4 KiB exibidos por arquivo e 8 KiB por saída de comando. Depois de `--`, o programa indicado roda diretamente no projeto, com ambiente reduzido e prazo padrão de 60 segundos (`--timeout` de 1 a 300). O comando tem as permissões locais do usuário e pode alterar arquivos. Use somente testes autorizados e ambiente isolado. Verificações Git precedem o teste. Saída 1 indica falha na coleta ou no teste. Entrada inválida retorna 2.

## Medir no cliente

`run codex` já lê os contadores disponíveis do processo. Com delegação nativa, `run report` e os relatos de lote aceitam `--usage-file` ou `--usage-session sessao.jsonl`. Para a segunda opção, use em `--instance` o UUID minúsculo da sessão dedicada à tentativa. Use uma exportação autorizada e estável fora dos catálogos ativos e do projeto. Uma exportação reduzida pode conter só `session_meta` com `payload.id` e eventos `event_msg` com `payload.type` igual a `token_count` e `payload.info.total_token_usage`. O importador lê o último acumulado disponível, não soma snapshots e não salva a transcrição no estado. Não use uma conversa anterior, compartilhada ou com outras tarefas. A CLI não busca sessões automaticamente.

```sh
bugnaldo optimize --repo "$REPO" --state "$ESTADO" --json
bugnaldo optimize --repo "$REPO" --state "$ESTADO" --overhead "$CONTADORES" --json
```

Para agregar o consumo do coordenador, forneça `--overhead` com as parcelas do mesmo intervalo ou combine `--overhead-session sessao.jsonl --overhead-id UUID` com uma exportação autorizada de uma sessão dedicada. Não inclua agentes no arquivo do coordenador. Ao reutilizar uma sessão para várias fases, use a diferença de contadores por fase via `--overhead`. O acumulado inteiro só vale para um período iniciado com a sessão.

O JSON `end_to_end` distingue `observed` de `totals`. Quando faltam medições, os valores incompletos aparecem como `null` em `totals`. A participação percentual de cada papel e da coordenação depende de um total completo maior que zero. A declaração de cobertura refere-se à entrada e à saída. Confira a disponibilidade de cache separadamente.

O diagnóstico separa o coordenador dos agentes, mostra cobertura, cache, bytes de contexto e tentativas adicionais. O arquivo opcional contém só contadores do coordenador no [formato de uso](consumo.md), medidos no mesmo intervalo. Não some cache novamente à entrada.

## Comparar rodadas

`bugnaldo benchmark --repo "$REPO" --pairs "$PARES" --json` compara medições locais já coletadas, sem iniciar modelos. Use um arquivo externo como o exemplo fictício abaixo.

```json
{
  "task": "Correção de grafia no mesmo commit",
  "model": "modelo e esforço iguais",
  "rounds": [
    {
      "baseline": {"id":"a1","passed":true,"calls":4,"input_tokens":300,"cached_input_tokens":100,"output_tokens":30},
      "candidate": {"id":"b1","passed":true,"calls":3,"input_tokens":270,"cached_input_tokens":90,"output_tokens":35}
    },
    {
      "baseline": {"id":"a2","passed":true,"calls":3,"input_tokens":290,"cached_input_tokens":90,"output_tokens":40},
      "candidate": {"id":"b2","passed":true,"calls":3,"input_tokens":300,"cached_input_tokens":90,"output_tokens":40}
    }
  ]
}
```

Use de 2 a 500 pares com IDs únicos e os mesmos critérios de aceite. Registre falhas separadamente. A CLI recusa pares reprovados e confia nas declarações do arquivo. Alterne a ordem, use sessões novas e mantenha versão, permissões e ferramentas comparáveis. Conte chamadas pelo avanço dos contadores cumulativos quando o cliente os fornecer por interação. Os totais representam entrada mais saída. `saved_pct` compara as somas, `median_saved` usa diferenças absolutas por par e `wins` conta reduções estritas. Um denominador zero produz percentual nulo. Menos tokens em cache pode refletir menos chamadas. Verifique também a entrada sem cache e a saída antes de estimar custos.

## Entrevista e tarefa individual

Uma chamada de `init --strategy guided --compact --json` sem respostas nem rascunho mostra a inspeção e os papéis provisórios em `preview`. Confirme regras, leitores, origem dos perfis e disponibilidade. Se a pessoa já respondeu a várias perguntas, use vários `--set` na mesma chamada. Por exemplo, com autorização para salvar uma proposta nova e com a nota sanitizada já confirmada, execute

```sh
bugnaldo init --repo "$REPO" --strategy guided --compact --json \
  --set 'business=Loja' --set 'rules=Repor estoque só após baixa' \
  --set 'knowledge=docs/pedidos.md' --set 'readers=dev,qa' \
  --set 'reuse=complete' --set 'mode=balanced' --set 'required=-' \
  --out "$EQUIPE"
```

Se faltar informação, confira `next` e use o [rascunho da entrevista](guia.md). Confirme `saved_team` e apresente a proposta antes da execução. Para a próxima tarefa no mesmo checkout use a equipe aprovada com outro arquivo de estado.

Em `orchestrate` e `advance`, acrescente `--worker-brief` a `--reserve --brief --compact --json` para reduzir o pacote da instância genérica. A opção reaproveita a projeção da fila sem precisar criar uma fila. Envie só `reservation.packet` com a pasta e os limites de acesso. Campos repetidos de papel e acesso ficam no nível superior. As métricas do estado continuam descrevendo o pacote antes da projeção. Meça tokens no cliente. O fluxo sem a nova opção mantém o pacote habitual.
