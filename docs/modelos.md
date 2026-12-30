# Modelos, orçamento e histórico

A CLI escolhe localmente entre os modelos autorizados. É possível preparar uma equipe nova ou ajustar só os modelos de uma equipe existente. Sem modelos na equipe, `--policy` ou opções de orçamento, permanece o padrão do cliente.

## Experimente a entrevista

```sh
python3 -B examples/entrevista_modelos.py
```

Na loja fictícia, o Bugnaldo recomenda priorizar qualidade porque há uma regra sobre pagamentos. A pessoa prefere economizar em tarefas comuns. A simulação compara uma correção normal com 2.000 tokens em reservas no modo econômico e 3.000 na preferência por qualidade. Uma mudança em pagamentos envolve cinco etapas, contando a preparação e a validação de QA. A previsão de 7.500 supera o limite inicial de 4.000. A pessoa opta por ajustá-lo antes de confirmar.

### Equipe nova

No terminal, a partir do clone com a CLI disponível, use um diretório de laboratório e um checkout de exemplo.

```sh
LAB="$(mktemp -d)"
export CODEX_HOME="$LAB/origem"
REPO="$PWD/examples/store"
cp examples/modelos.json "$LAB/modelos.json"
bugnaldo init --repo "$REPO" --models "$LAB/modelos.json" \
  --draft "$LAB/entrevista.json" --out "$LAB/equipe.json"
```

A entrevista pede as informações da equipe e depois trata dos modelos. Também funciona com `--models` sem arquivo. Nesse caso, informe os modelos autorizados como `leve:1:500,medio:2:1000,forte:3:1500`. Cada grupo representa ID do cliente, nível atribuído por você e reserva em tokens por chamada. A entrada direta não inclui tarifas nem restrições por papel. Para definir esses campos, use o catálogo JSON. Diga “padrão” na pergunta de modelos ou de preferência para deixar a escolha com o cliente.

1. **Preferência**. A recomendação leva em conta uma preferência já registrada, sinais de risco e o modo de validação. Você decide. A pergunta mostra uma comparação para a mesma correção de risco normal antes de aplicar o limite. Quando todos os modelos escolhidos têm preço, o custo de referência soma as reservas multiplicadas pela maior tarifa de cada modelo, por milhão. É uma simulação na moeda do catálogo. O faturamento real depende do uso.
2. **Orçamento**. Informe o total de tokens por tarefa, “catálogo” se houver um limite nele, ou “sem limite”. A CLI soma as reservas de uma correção de exemplo de risco alto quando reconhece sinais críticos e normal nos demais casos. Sem teto no catálogo, a entrevista sugere esse número se o plano estiver completo. A previsão exclui retrabalho.
3. **Prévia**. Cada papel aparece com as escolhas para risco baixo, normal e alto, começando com o saldo integral. Falta de cobertura, reserva acima do saldo e preços ausentes geram avisos. O parecer independente de um lote tem uma linha própria que simula risco alto, fora do orçamento individual. No lote real vale o maior risco das tarefas.
4. **Confirmação**. Responda “sim” para incluir a política na proposta. “Não” descarta a política sugerida. Para rever o limite antes de aceitar, use `/corrigir budget=8000`. Use `/pausa` e retome com `--draft` e `--resume`. O rascunho guarda o catálogo validado. Um catálogo diferente exige outro rascunho.

O modo de validação da equipe controla as etapas. A preferência de modelos controla quem as executa dentro dos limites de risco, papel e saldo. A CLI mantém os perfis e a instalação do cliente intactos. O orçamento não garante que todas as etapas caberão. Se faltar saldo, a execução pausa antes de reservar a chamada correspondente.

### Equipe existente e conversa pelo Codex

O exemplo a seguir funciona em um terminal novo. A primeira rodada prepara a prévia e a segunda demonstra como registrar uma confirmação depois de conferir os modelos e avisos.

```sh
LAB="$(mktemp -d)"
export CODEX_HOME="$LAB/origem"
REPO="$PWD/examples/store"
cp examples/modelos.json "$LAB/modelos.json"
bugnaldo init --repo "$REPO" --out "$LAB/anterior.json"
revisao=(--repo "$REPO" --team "$LAB/anterior.json" --draft "$LAB/ajuste.json")
bugnaldo team models "${revisao[@]}" --models "$LAB/modelos.json" \
  --set preference=economia --set budget=8000 --compact --json
```

Para aceitar a prévia e planejar com a política salva, continue no mesmo terminal.

```sh
bugnaldo team models "${revisao[@]}" --resume --set confirm_models=sim \
  --out "$LAB/nova.json" --compact --json
bugnaldo plan --repo "$REPO" --team "$LAB/nova.json" \
  --task "Corrigir pagamento duplicado" --accept "Cobrar uma vez" --json
```

Em uma conversa por turnos, use `next.key` em `--set chave=valor`. As chaves são `models`, `preference`, `budget` e `confirm_models`. O JSON compacto traz `next.comparison` ao escolher a preferência e `model_preview` na confirmação. A seleção por risco usa pares `[modelo, reserva]` ou os motivos `no_coverage` e `insufficient_budget`. O resumo mostra até quatro papéis. Confira `omitted_roles` e use `--resume --json` sem `--compact` para ver todos. Mudar uma resposta reabre a confirmação.

`team models` reutiliza os modelos da proposta quando disponíveis. Passe `--models` para informar novos IDs ou `--models ARQUIVO` para trocar o catálogo. Se recusar a prévia, o comando mantém a proposta original e não cria outra. Para criar uma cópia que volte ao padrão do cliente, informe `--set preference=padrão`. O checkout e os perfis permanecem os mesmos. A memória e o histórico aprovado continuam disponíveis quando só muda a política de modelos. Continue as execuções em andamento com o arquivo de equipe original.

### Uso automático e precedência

O campo `model_policy` da proposta salva é usado por `plan`, `run start`, `batch plan` e `batch start`. Não é preciso repetir o catálogo. Para substituir os modelos e a preferência em uma ocasião, use `--policy` no plano e no início. Um catálogo externo sem preferência usa o equilíbrio da 0.7.0. Se não declarar um teto, herda o limite da equipe. O orçamento do manifesto por tarefa prevalece sobre `--token-budget`, que prevalece sobre o catálogo efetivo. A reserva fixa `--reserve-tokens` só se aplica sem catálogo.

## Testar retrabalho e histórico

```sh
python3 -B examples/modelos.py
```

O exemplo usa uma loja descartável e dados fictícios. Ele mostra as escolhas de três níveis de risco, a influência de oito falhas anteriores e uma retomada após ajuste do limite. Nenhum modelo é executado.

## Configurar os modelos disponíveis

Prepare um arquivo JSON fora do checkout e dos catálogos ativos. Comece com a [configuração de exemplo](../examples/modelos.json). Todos os nomes e preços abaixo são fictícios. Antes de executar uma chamada real, use IDs que o cliente aceite, níveis que você atribuiu aos modelos e preços aplicáveis à sua conta, na mesma moeda.

```json
{
  "token_budget": 4000,
  "models": [
    {"id": "exemplo-leve", "tier": 1, "reserve": 500, "rates": ["1", "0.1", "3"]},
    {"id": "exemplo-medio", "tier": 2, "reserve": 1000, "rates": ["2", "1", "10"]},
    {"id": "exemplo-forte", "tier": 3, "reserve": 1500, "rates": ["4", "2", "20"]}
  ]
}
```

- `preference`, opcional, aceita `economic`, `balanced` ou `quality`. Se ausente, a regra inicial é `balanced`.
- `models` admite de 1 a 64 IDs distintos. A lista é a autorização local de escolha. A CLI não consulta a conta para verificar disponibilidade.
- `tier` é o nível atribuído pelo usuário. Risco baixo admite níveis 1 a 3, normal admite 2 ou 3, alto exige 3. O risco efetivo pode subir após a análise do pedido.
- `roles`, opcional, limita o modelo aos IDs de papéis indicados, por exemplo `["dev", "tester"]`. Lista vazia libera todos. Para a revisão do conjunto, inclua um modelo apto para `reviewer` e para o maior risco do lote.
- `reserve` é a previsão de tokens de entrada mais saída para uma chamada. Inclua margem para instruções do ambiente, ferramentas e resposta. Compare as previsões com as medições e ajuste o arquivo para as próximas execuções.
- `rates`, opcional, contém três textos decimais por milhão de tokens, na ordem entrada sem cache, entrada em cache e saída. Omitir preços mantém a contagem de tokens e deixa os custos correspondentes indisponíveis.
- `token_budget`, opcional, limita o consumo por tarefa. Pode ser diferente em cada tarefa de um lote.

## Planejar e executar

Use os caminhos da [execução individual](orquestracao.md). Em Bash ou Zsh, com `LAB` externo ao checkout, confira a sugestão antes de reservar.

```sh
POLITICA="$LAB/modelos.json"
pedido=(--repo "$REPO" --team "$EQUIPE" --task "Corrigir saldo" --accept "Saldo igual a 2")
bugnaldo plan "${pedido[@]}" --policy "$POLITICA" --json
bugnaldo run start "${pedido[@]}" --scope saldo.py --state "$ESTADO" --policy "$POLITICA" --json
bugnaldo run dispatch --repo "$REPO" --team "$EQUIPE" --state "$ESTADO" --brief --allow-edit --json
```

O plano lista `routing` por etapa e a soma das reservas iniciais em `planned_reservations`. `tight_budget` avisa que essa soma supera o orçamento. A escolha é recalculada na reserva conforme o saldo. A execução guarda uma cópia do catálogo e dos agregados fornecidos no início. Editar os arquivos externos depois não muda uma tarefa em curso.

No fluxo pela conversa, o coordenador lê `routing.model` e pede esse modelo ao cliente ao abrir a instância, se disponível. O campo `packet` permanece separado das tarifas, reservas e estatísticas. Confirme o modelo quando o cliente usar um perfil fixo ou outra opção. Informe o ID efetivamente usado com `--model` em `run report`, `batch report` ou `batch ai-report`. Use `--usage-file` apenas com os contadores daquela chamada. A CLI não altera os perfis da pessoa.

Com autorização para consumir cota, `run codex`, `batch codex` e `batch ai-review --allow-exec` passam o ID selecionado ao executável por `--model`. Não reserve via `dispatch` antes desse caminho. Uma falha não autoriza uma nova chamada automática. O seletor não troca ferramentas, credenciais, papéis ou permissões do agente.

### Critérios da escolha

1. A CLI filtra os modelos por papel, risco e saldo. Se nenhum couber, interrompe a reserva. A prioridade econômica (`economic`) compara a reserva multiplicada pela maior tarifa entre todos os níveis aptos. Se faltar algum preço entre os candidatos, compara só as reservas. Em empate, prefere o nível menor. O equilíbrio (`balanced`) prefere o menor nível apto, como na 0.7.0. A qualidade (`quality`) prefere o maior nível viável. Nesses dois casos o desempate dentro do nível compara os custos de referência ou, se faltarem preços, as reservas. O último desempate é pelo ID. Os níveis são atribuídos pelo usuário e não garantem a qualidade de uma resposta.
2. Com histórico autorizado, a CLI compara apenas o mesmo perfil, papel e risco, separando os modelos. A partir de oito resultados por modelo, usa intervalos de Wilson de 95% para a proporção de conclusões. Pode evitar um modelo cujo limite superior fique abaixo de 75% quando houver alternativa (`history_avoid`) ou preferir outro com intervalo inteiramente superior (`history_quality`).
3. No mesmo nível, pode preferir consumo ponderado pelo preço pelo menos 20% menor (`history_consumption`). Exige oito medições e cobertura de pelo menos 75% por modelo, com proporção de conclusões igual ou superior à referência, que precisa chegar a 75%. Esses sinais refletem as tarefas observadas. Não garantem desempenho futuro.
4. Em uma repetição da mesma etapa, o seletor busca um nível superior considerando o modelo anterior e a escolha atual (`retry_escalation`). Se não couber, mantém uma opção elegível (`retry_available`). O piso de risco continua obrigatório. A escolha inicial sem ajuste aparece como `economy` para a regra legada de equilíbrio, `preference_economic` para economia ou `preference_quality` para qualidade.

O campo `samples` conta os resultados do modelo selecionado. Quando o histórico muda a escolha inicial, `baseline` mostra também o modelo de referência, o volume e o número de conclusões.

## Prever o orçamento de uma tarefa

A entrevista usa uma correção ilustrativa para explicar o custo das opções. Depois de escolher a equipe, passe `--history` ao plano da tarefa real para [estimar o consumo e o orçamento](previsao.md) com base nos agentes selecionados. Repita a opção ao iniciar. `--auto-budget` permite usar a sugestão nas tarefas que ainda não têm teto. A escolha preserva as reservas configuradas para os modelos.

## Acompanhar o saldo

```sh
tarefa=(--repo "$REPO" --team "$EQUIPE" --state "$ESTADO")
bugnaldo run budget "${tarefa[@]}" --json
bugnaldo run budget "${tarefa[@]}" --set 6000
bugnaldo run resume "${tarefa[@]}" --json
```

O ajuste define o novo limite total, com autorização do usuário. É possível ajustar uma tarefa em aberto sem instâncias ativas. O histórico e o consumo permanecem. Para controlar o orçamento sem selecionar modelos, inicie com `--token-budget 4000 --reserve-tokens 1000`. A opção `--limit` continua medindo o bloco de contexto em **bytes**.

**A reserva controla o início de cada chamada.** O provedor pode consumir mais. O Bugnaldo registra o excesso em `overrun` e bloqueia novas reservas que não couberem. A última resposta ainda pode ser registrada. Use o controle de gastos do provedor quando precisar de limite financeiro rígido.

| Campo | Como interpretar |
| --- | --- |
| `spent` | Entrada e saída medidas nas tentativas, inclusive as já arquivadas. Cache e raciocínio já pertencem a esses totais. |
| `reserved` | Reservas ativas e parcela provisionada de tentativas com telemetria incompleta. |
| `remaining` | Limite menos tokens medidos e provisionados, com mínimo de zero. Sem limite, retorna `null`. |
| `unmeasured` | Tentativas encerradas sem entrada e saída completas. A reserva continua cobrindo a parte não medida. |
| `blocked_steps` em `status` | Etapas que aguardam orçamento ou modelo apto. Uma tentativa sem reserva nem medição suficiente impede nova chamada sob limite finito. |

Para [lotes](lotes.md), use a política da equipe ou passe `--policy` a `batch plan` e `batch start`. O campo `token_budget` de uma tarefa no manifesto tem precedência sobre `--token-budget`, que por sua vez prevalece sobre o valor do catálogo. A falta de saldo de uma tarefa não consome a vaga de outra. A revisão independente da combinação tem custo compartilhado e fica fora dos limites individuais.

```sh
lote=(--repo "$REPO" --team "$EQUIPE" --dir "$LOTE")
bugnaldo batch budget "${lote[@]}" --id envio
bugnaldo batch budget "${lote[@]}" --id envio --set 6000
bugnaldo batch costs "${lote[@]}" --compact --json
```

## Aprender com resultados conferidos

Use uma execução estável, concluída ou interrompida por uma falha, e analise os resultados antes de incorporá-los. O aprendizado é local e explícito. Não há treinamento de pesos, varredura de sessões ou envio para outro serviço.

```sh
HISTORICO="$LAB/historico.json"
bugnaldo learn "${tarefa[@]}" --out "$HISTORICO" --json
bugnaldo learn "${tarefa[@]}" --out "$HISTORICO" --apply
bugnaldo plan "${pedido[@]}" --policy "$POLITICA" --history "$HISTORICO" --json
```

Para incorporar um lote, use `learn "${lote[@]}"` com as mesmas opções de saída. Para efetivar a escolha em uma nova execução, repita `--history` e qualquer substituição via `--policy` no comando de início. Sem `--history`, as decisões ignoram o arquivo. Para recomeçar, use outro arquivo de histórico.

Cada fonte tem um ID aleatório e contribui uma única vez. Repetir `--apply` após retrabalho substitui os agregados dessa execução. O arquivo guarda IDs dos perfis e modelos, papéis, nível de risco, contadores de conclusões, falhas, retrabalho, medições e tokens. Os vínculos do checkout e da equipe são conferidos. O arquivo não contém código, pedido, caminhos da tarefa, notas, respostas nem evidências em texto. Guarde-o em pasta de confiança. Os arquivos JSON têm limite de 512 KiB, e a política com agregados carregados tem limite de 96 KiB.

Na implementação, uma tentativa reaberta para correção conta como retrabalho. A CLI evita creditar uma implementação ainda sem as validações concluídas. Em etapas de leitura, detectar um defeito conta como conferência realizada. Respostas bloqueadas ou interrompidas não viram avaliação de qualidade. O custo dessas tentativas continua no [relatório de consumo](consumo.md). Um relato não comprova a qualidade da entrega. Reavalie os agregados depois de corrigir uma falha.
