# Previsão de orçamento por tarefa

O Bugnaldo estima o consumo das etapas a partir do histórico que você aprovou. O cálculo roda em Python, sem chamadas de IA ou leitura de conversas. As estatísticas ficam fora do pacote do agente.

```sh
python3 -B examples/previsao.py
```

A demonstração cria oito execuções descartáveis com contadores fictícios, incluindo duas falhas seguidas de correção. Usa `learn --apply` para registrar cada execução. Com sete fontes, o Bugnaldo usa as reservas do catálogo. Na oitava, passa a usar as medições comparáveis.

## Ler uma previsão

| Etapa | Média medida | P80 das médias por fonte | Reserva por chamada | Margem para repetição | Orçamento sugerido |
| --- | ---: | ---: | ---: | ---: | ---: |
| Desenvolvimento | 150 | 200 | 150 | 50 | 250 |
| Testes | 90 | 90 | 150 | 0 | 150 |

O consumo esperado é **240 tokens**. As reservas de uma primeira tentativa somam **300**. O Bugnaldo sugere **400** para a tarefa. Um teto de 350 comporta as reservas iniciais e fica 50 abaixo da sugestão. A CLI avisa sem mudar o teto. A tarefa concluída consumiu 260 tokens simulados, 20 acima da previsão e 140 abaixo da sugestão.

## Planejar com o próprio histórico

Use uma [equipe com modelos](modelos.md) e os caminhos da [execução individual](orquestracao.md). Defina `HISTORICO` em uma pasta de confiança, fora do projeto e dos catálogos. Use a mesma equipe e checkout das execuções anteriores.

```sh
HISTORICO="$LAB/historico.json"
bugnaldo learn --repo "$REPO" --team "$EQUIPE" --state "$ESTADO_ANTERIOR" \
  --out "$HISTORICO" --json
```

Depois de conferir as observações, repita a chamada com `--apply`. Para um lote estável, use `--dir "$LOTE"` no lugar de `--state`. Reaplicar uma mesma execução substitui sua contribuição, inclusive depois de uma correção. O formato de histórico da 0.7.0 e da 0.8.0 continua válido.

Em Bash ou Zsh, reutilize os mesmos parâmetros no plano e ao iniciar a tarefa.

```sh
base=(--repo "$REPO" --team "$EQUIPE")
pedido=(--task "Corrigir saldo" --accept "Saldo igual a dois" --history "$HISTORICO")
bugnaldo plan "${base[@]}" "${pedido[@]}" --compact --json
bugnaldo plan "${base[@]}" "${pedido[@]}" --json
```

`--history` ativa a seleção histórica de modelos e a previsão. Sem catálogo na equipe, acrescente `--policy "$POLITICA"`. A rota de cada etapa determina quais medições são comparáveis. `--compact` omite as linhas de `forecast.steps` e mantém a rota, os totais, os avisos e as pendências do plano.

| Campo do plano | Significado |
| --- | --- |
| `planned_reservations` e `tight_budget` | Soma das reservas iniciais e indicação de que ultrapassam o limite. |
| `forecast.expected_tokens` | Consumo esperado na primeira passagem. Inclui a reserva nas etapas sem evidência suficiente. |
| `forecast.retry_tokens` | Parcela da sugestão para falhas e retrabalho. |
| `forecast.suggested_budget` | Orçamento sugerido para a tarefa inteira, já com a margem. |
| `forecast.historical_steps` e `total_steps` | Etapas que usam medições históricas e total de etapas. |
| `forecast.initial_limit` e `limit_source` | Limite de partida e sua origem. `configured` indica um teto existente, `unlimited` indica ausência de teto e `forecast` indica aplicação automática. |
| `forecast.exceeds_limit` | A sugestão supera o teto de partida. Este aviso é independente de `tight_budget`. |

### Usar ou só consultar a sugestão

Por padrão, a previsão é consultiva. Para definir um limite, informe `--token-budget N` no plano e no início. Para adotar automaticamente o orçamento sugerido **somente quando a tarefa ainda não tiver limite**, acrescente `--auto-budget` aos dois comandos.

```sh
bugnaldo plan "${base[@]}" "${pedido[@]}" --auto-budget
bugnaldo run start "${base[@]}" "${pedido[@]}" --auto-budget \
  --scope saldo.py --state "$LAB/nova.json"
bugnaldo run budget "${base[@]}" --state "$LAB/nova.json" --json
```

O limite individual do manifesto prevalece sobre `--token-budget`, que prevalece sobre o catálogo efetivo. A previsão automática só preenche uma lacuna. Sem medições úteis, usa a soma das reservas. A opção exige `--history`. O planejamento não grava estado. O início usa os arquivos vigentes naquele momento e guarda uma cópia da previsão e dos agregados. Confira novamente o resultado se algo mudou entre as chamadas.

A CLI continua reservando o valor por chamada do modelo. O consumo real pode ultrapassar a reserva ou o teto durante a resposta. A previsão não garante um limite financeiro no provedor. O Bugnaldo não aumenta o teto ao detectar um desvio. Depois de conferir os dados, é possível ajustar o limite de uma tarefa aberta sem instâncias ativas usando `run budget --set N` ou `batch budget --id ID --set N`.

### Lotes

```sh
lote=(--repo "$REPO" --team "$EQUIPE" --manifest "$MANIFESTO" --history "$HISTORICO")
bugnaldo batch plan "${lote[@]}" --auto-budget --compact --json
bugnaldo batch start "${lote[@]}" --auto-budget --dir "$LOTE"
bugnaldo batch budget "${base[@]}" --dir "$LOTE" --id saldo --json
bugnaldo batch costs "${base[@]}" --dir "$LOTE" --compact --json
```

Cada tarefa recebe sua própria previsão e saldo. As duas participações do QA, quando previstas, contam como chamadas separadas. O parecer sobre a combinação tem custo compartilhado, fora dos orçamentos individuais.

## Como a CLI calcula

1. A CLI procura a combinação exata de **perfil, papel, modelo e risco efetivo** no mesmo checkout e equipe. Usa o modelo efetivamente relatado quando disponível. Uma execução ou lote conta como uma única fonte por combinação, mesmo com várias tentativas.
2. Cada etapa exige ao menos **oito fontes distintas com medição** e entrada e saída completas em **75% ou mais** das tentativas comparáveis. A medição soma entrada e saída. Cache e raciocínio já estão incluídos. Se faltar histórico ou cobertura, a etapa usa a reserva do modelo, sem margem aprendida. `source` indica `history` ou `catalog` e `reason` informa o motivo. Um plano pode combinar as duas origens.
3. A média geral divide tokens medidos por tentativas medidas. Para o P80, calcula-se a média por fonte e ordenam-se as médias. Escolhe-se a posição de 80% da quantidade de fontes, arredondada para cima, contando a partir de 1. Assim um lote grande contribui com uma única média no percentil, embora cada tentativa medida pese na média geral.
4. A referência por etapa é o maior valor entre média geral, P80 e reserva do modelo. A margem multiplica a referência pela parcela de tentativas com falha ou retrabalho. O cálculo provisiona até uma repetição por etapa. O orçamento sugerido soma referência e margem. Os cálculos de tokens arredondam para cima.
5. O [aprendizado](modelos.md) diferencia uma implementação reaberta de uma conferência que encontrou um defeito. Tentativas sem avaliação de qualidade ainda podem gerar custo. O histórico não separa o tamanho da mudança nem as fases de um mesmo papel. O P80 descreve as fontes observadas, sem garantia de cobertura futura.

## Acompanhar e conferir a diferença

`run status`, `run resume` e `batch status` mostram resumos. Use `run status --details`, `run budget` ou `batch budget --id ID` para ver as etapas. Quando uma mudança de saldo ou uma repetição altera o modelo previsto, `revised_steps` mostra as rotas recalculadas para as etapas pendentes. A previsão inicial permanece intacta.

- `progress.projected_tokens` soma o gasto observado, as reservas ainda comprometidas e a sugestão das etapas pendentes. As etapas ativas entram pela reserva atual. Uma etapa com falha ou bloqueada volta à projeção futura ao ser reaberta. O cálculo usa o saldo atual de cada consulta e não reserva nada adicional.
- `progress.projected_shortfall` é quanto falta para cobrir a projeção com o limite atual. Sem limite, fica `null`.
- `usage` e `batch costs` comparam o total medido com a previsão inicial. `delta_tokens` é o total menos o consumo esperado. `budget_delta` é o total menos a sugestão. Ambos incluem o retrabalho medido. Um valor positivo indica excesso em relação àquela referência.
- `actual_tokens` e as diferenças ficam `null` até todas as etapas passarem e todas as tentativas terem entrada e saída medidas. O [relatório de consumo](consumo.md) ainda mostra os dados parciais disponíveis.

Para aprender com o resultado, confira uma nova prévia de `learn` e só depois incorpore os dados. Consultar a previsão não altera o histórico.
