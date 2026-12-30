# Coordenar uma tarefa com menos chamadas

O Codex decide quem pode atuar e chama os agentes. A CLI cuida de estado, revisão, orçamento e reservas. `orchestrate` combina o início da tarefa e uma reserva opcional. `advance` registra um relato e pode reservar a etapa seguinte. Ambos retornam `next` na mesma chamada. Sem `--reserve` nenhuma vaga é ocupada. Nenhum desses comandos executa IA.

## Exemplo de duas etapas

Use uma equipe com perfis gerados, implementação e testes independentes. Declare o escopo e confirme que o cliente dispõe das duas instâncias necessárias. Guarde o estado fora do repositório e do catálogo. O exemplo usa Bash e uma autorização previamente concedida para editar `estoque.py`.

```bash
base=(--repo "$REPO" --team "$EQUIPE" --state "$ESTADO" --compact --json)
bugnaldo orchestrate "${base[@]}" --task "Corrigir a reserva de estoque" \
  --accept "Rejeitar quantidade maior que o saldo" --scope estoque.py \
  --reserve --brief --allow-edit --file estoque.py
```

Se `reservation` existir, guarde `reservation.ticket` no coordenador. Delegue `reservation.packet` à instância de desenvolvimento com os limites de acesso. O campo `next` descreve o estado após a reserva. Portanto, `wait` pode acompanhar um pacote que ainda deve ser enviado. Confira as provas antes de informar o resultado real.

```bash
bugnaldo advance "${base[@]}" --ticket "$TICKET_DEV" --instance "$DEV" \
  --outcome passed --summary "$RESUMO_DEV" --evidence "$PROVA_DEV" \
  --reserve --brief
```

Envie apenas o novo pacote à instância independente de testes. Para um perfil existente, troque `--brief` por `--agent "$NOME"` confirmado no cliente. Use `--step` se precisar escolher uma etapa específica. O sinalizador `--allow-edit` vale somente para a reserva solicitada na chamada atual.

```bash
bugnaldo advance "${base[@]}" --ticket "$TICKET_TESTE" --instance "$TESTER" \
  --outcome passed --summary "$RESUMO_TESTE" --evidence "$PROVA_TESTE"
```

Em `next.action=review` verifique a revisão e os critérios. Um relato positivo precisa de evidências. A aprovação é responsabilidade do coordenador.

## Iniciar uma tarefa independente ao encerrar

`advance --chain` pode salvar o relato final da tarefa atual e iniciar outra no mesmo repositório. O relato precisa ser `passed`, todas as outras etapas precisam estar passadas e o próximo escopo precisa ser explícito, não vazio e sem arquivos em comum com o escopo encerrado. Esse comando não reserva uma etapa; a nova execução começa com `next.action=dispatch` e segue os gates próprios.

Use um arquivo de estado novo, fora do projeto e do catálogo. Repita objetivo, critérios e escopo da nova tarefa:

```bash
bugnaldo advance --repo "$REPO" --team "$EQUIPE" --state "$ESTADO_ATUAL" \
  --ticket "$TICKET_FINAL" --instance "$TESTER" --outcome passed \
  --summary "$RESUMO" --evidence "$PROVA" --compact --json \
  --chain --chain-state "$ESTADO_NOVO" \
  --chain-task "Atualizar o relatório de estoque" \
  --chain-accept "O total reflete os itens disponíveis" \
  --chain-scope relatorio.py
```

O resultado inclui `recorded` e `chain.state` quando ambos os passos terminam. `chain_error` indica que o relato atual já foi salvo, mas houve falha ao gravar a nova execução. Nesse caso, não repita `advance`: corrija a causa e inicie a nova tarefa com `orchestrate` usando o mesmo `--chain-state`, objetivo, aceite e escopo. Se a tarefa atual usa uma política ou orçamento diferente do padrão da equipe, repita as opções correspondentes como `--chain-policy`, `--chain-history`, `--chain-token-budget` e `--chain-reserve-tokens`; sem equivalência, o encadeamento é recusado antes de salvar o relato. `--tester-plan` não pode ser combinado com `--chain`.

## Recuperação

- `reservation_error` com código 1 significa que a reserva falhou. Se `recorded` estiver presente, o relato foi salvo. O início também conserva o estado válido. Não repita comandos mutáveis. Corrija a pendência e use `run dispatch`.
- Sem etapa pronta, observe `next` para identificar espera, revisão, falha ou limite de tokens. Não faça consultas periódicas à toa.
- Erros de entrada, ticket inválido ou revisão obsoleta retornam código 2. Examine o estado com `run next` ou `run status --details` antes de tentar novamente. Preserve as alterações do checkout.
- O fluxo tradicional de `run` permanece compatível com o mesmo estado. Para receber apenas a proposta antes de começar, use `plan`.

## Contexto que já existe

`--file` só aceita caminhos autorizados no escopo da tarefa. Sem `--since`, anexa material local ao pacote. Use `--since "$COMMIT"` com o identificador completo de um commit local que o destinatário conhece. O comparativo inclui o estado atual dos arquivos solicitados. A coleta aceita até 16 arquivos e até 8 KiB de conteúdo agregado. A leitura completa mostra até 4 KiB por arquivo. Se houver erro ou truncamento, a reserva será recusada. Reduza a seleção antes de delegar. Não use um commit como aproximação de uma versão local não registrada. Para um agente que já conhece os arquivos, omita `--file` e forneça apenas os novos critérios quando bastarem.

Se a mesma instância ainda tiver as referências de uma tarefa anterior, use `--known-sources "$ID"` com o `reservation.sources_id` anterior. O identificador considera projeto, papel, perfil e fontes selecionadas. Quando coincidir, `reuse_sources` substitui as notas repetidas. Mudanças nas fontes provocam reenvio. Uma nova instância precisa do contexto completo. Nunca compartilhe o histórico do autor com o revisor.

Os anexos contam no limite de bytes de contexto. `--limit` define esse teto no início. `--auto-context` compara referências, e `--memory` só deve apontar para memória aprovada. Os limites de tokens da tarefa continuam independentes. Para custos e medição por papel, veja [economia](economia.md).
