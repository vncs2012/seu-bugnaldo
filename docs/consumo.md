# Quanto a tarefa consumiu?

Consulte também [como importar contadores de sessão e analisar cache, retrabalho e coordenação](economia.md).

Para uma consulta curta, use `bugnaldo usage --state "$ESTADO" --compact --json`. O resumo omite as tentativas individuais. Em tarefas e lotes, `unmeasured_attempts` conta tentativas sem medição completa de entrada e saída. `unpriced_attempts` conta as que ficaram sem preço por falta de tarifa ou dos contadores necessários. Uma tentativa pode aparecer nos dois grupos. Não some os contadores e trate o subtotal como parcial quando faltar preço.

O Bugnaldo mede dois objetos diferentes. O relatório da execução reúne o consumo que o cliente disponibiliza para cada tentativa. O contador de texto mede apenas os bytes fornecidos na entrada padrão conforme um vocabulário específico. Nenhum dos comandos consulta a conta do usuário ou varre sessões antigas.

Se a execução começou com `--history`, `usage` e `batch costs` também mostram a [comparação com a previsão](previsao.md). O total medido e os desvios da tarefa só ficam disponíveis quando todas as etapas passam e todas as tentativas têm entrada e saída completas. O parecer do lote é contabilizado separadamente.

## Consultar o estado da execução

Use os caminhos da [execução pelo Codex](orquestracao.md).

```sh
bugnaldo usage --repo "$REPO" --state "$ESTADO" --details --json
bugnaldo usage --repo "$REPO" --state "$ESTADO" --rates 2.50 0.25 10.00
```

Em `run codex`, o adaptador lê o fluxo JSON de `codex exec`. A origem `codex-exec` indica contadores informados por `turn.completed.usage`. Para cada tentativa, soma somente os campos válidos presentes em todos os turnos concluídos identificados. Uma falha depois de um turno pode ter consumo registrado. Um turno sem evento de conclusão pode ter consumido recursos que o cliente não informou. A CLI descarta o fluxo bruto e conserva separadamente o relato estruturado e as métricas.

Em `run dispatch`, o Codex da conversa cria a instância. Se o cliente exportar os contadores individuais, acrescente `--usage-file "$LAB/uso.json"` ao `run report` correspondente. O arquivo externo ao projeto e ao catálogo deve conter apenas os campos disponíveis daquela tentativa, como neste exemplo fictício.

```json
{"input_tokens":1200,"cached_input_tokens":300,"output_tokens":90,"reasoning_output_tokens":20}
```

Os valores devem ser inteiros não negativos. A origem será `client-reported`. O coordenador precisa conferir a procedência e a associação com a tentativa. Se houver apenas um total da conversa ou uma estimativa, omita a opção. Nunca use a contagem de um bloco de texto nesse arquivo.

## Interpretar o resultado

- `attempts` inclui tentativas com falha, interrompidas e em andamento. `--details` separa as linhas por etapa e papel. A duração inclui a espera entre reserva e relato. A soma de durações pode superar o tempo de relógio quando há paralelismo.
- `coverage` é `complete` quando há entrada e saída para toda tentativa registrada, `partial` quando há algum contador e faltam dados e `unavailable` quando nenhum contador foi informado. Essa cobertura se restringe às tentativas registradas. A conversa principal e as demais sessões ficam de fora.
- `observed_tokens` soma as tentativas com entrada e saída conhecidas. Em `totals`, cada campo incompleto aparece como `null`. Os tamanhos do bloco e do pacote são medidos em bytes UTF-8 do JSON compacto.
- No exemplo acima o total é 1.290 tokens. Os 300 em cache já fazem parte da entrada e os 20 de raciocínio já fazem parte da saída. Nenhuma dessas parcelas deve ser somada novamente.
- `--rates` recebe preços ilustrativos por milhão, na mesma moeda, para entrada sem cache, entrada em cache e saída, nessa ordem. Use as tarifas aplicáveis à sua execução. `estimated_cost` exige os três totais completos. A estimativa considera tarifas uniformes e não inclui serviços adicionais.

## Tarifas por modelo

Em execuções com [política de modelos](modelos.md), consulte `usage --state` ou `batch costs` sem `--rates` para usar as tarifas gravadas em cada tentativa. Em `--details`, `model` identifica a escolha, `actual_model` registra a informação do cliente quando disponível e `rates` guarda os preços usados. O relatório usa o modelo informado quando presente. Se o modelo informado não constar no catálogo, o preço fica indisponível.

A estimativa pelo modelo escolhido pressupõe que o cliente respeitou o pedido. Ela não comprova qual modelo foi faturado. Os campos `by_model` em `usage` e `total.by_model` em `batch costs` agrupam as medições. O grupo sem ID tem `model: null`. Os relatórios antigos sem qualquer identificação preservam o formato anterior.

## Acompanhar o custo por tarefa no lote

Use os caminhos do [lote](lotes.md). O relatório inclui tanto as etapas arquivadas quanto as atuais. Ele não precisa de uma candidata pronta. As tarifas de exemplo são fictícias, na mesma moeda por milhão de tokens.

```sh
lote=(--repo "$REPO" --team "$EQUIPE" --dir "$LOTE")
bugnaldo batch costs "${lote[@]}" --rates 2 1 10
bugnaldo batch costs "${lote[@]}" --rates 2 1 10 --compact --json
bugnaldo batch costs "${lote[@]}" --rates 2 1 10 --details --json
```

Para acompanhar pela conversa, prefira `--compact --json`. Para auditar tentativas individualmente, use `--details`. O JSON completo separa os seguintes grupos.

| Campo | Leitura |
| --- | --- |
| `tasks[].first_attempts` | Primeira reserva de cada etapa da tarefa, inclusive quando falhou. |
| `tasks[].rework` | Tentativas seguintes das mesmas etapas, inclusive verificações repetidas por dependência. |
| `tasks[].subtotal` | Todas as tentativas da tarefa. |
| `rework` | Soma do retrabalho das tarefas, já incluída nos subtotais. |
| `shared_reviews.subtotal` | Todos os pareceres da combinação, inclusive bloqueados, sem rateio entre tarefas. |
| `shared_reviews.additional` | Revisões após a primeira do lote, já incluídas em `shared_reviews.subtotal`. |
| `total` | Subtotais das tarefas mais as revisões compartilhadas, cada chamada contada uma vez. |

Uma etapa reaberta ainda sem nova reserva não gera outra tentativa. Em cada grupo, `estimated_cost` exige tarifas e entrada, cache e saída medidos em todas as tentativas. `observed_cost` considera apenas as `priced_attempts` com os três contadores completos. Dados ausentes ficam indisponíveis. A cobertura de tokens pode ser completa e a de preços parcial se faltou a parcela de cache.

A fórmula é `((entrada − cache) × tarifa de entrada + cache × tarifa de cache + saída × tarifa de saída) / 1.000.000`. A CLI usa aritmética decimal e retorna valores monetários como texto. `--rates` substitui os preços por uma tabela uniforme apenas para simular a consulta. O cálculo por modelo soma o preço individual de cada tentativa com sua tarifa registrada. A CLI não consulta faturas, não atribui o custo da conversa principal às tarefas e não mede infraestrutura ou tempo de máquina.

### Exemplo reproduzível

A [loja da entrega](../examples/entrega.py) simula 1.000 tokens de entrada, incluindo 200 de cache, e 100 de saída em cada tentativa. Com as tarifas acima, o custo unitário é 0,0028.

| Parcela | Tentativas | Custo ilustrativo |
| --- | ---: | ---: |
| Envio, incluindo duas tentativas de retrabalho | 4 | 0,0112 |
| Prazo | 2 | 0,0056 |
| Pareceres sobre o conjunto | 2 | 0,0056 |
| **Total** | **8** | **0,0224** |

Dos 0,0112 do envio, 0,0056 foram usados para corrigir e testar novamente. A segunda revisão do conjunto custou mais 0,0028, já contabilizados na linha dos pareceres.

## Medir um bloco de texto

O extra `count` é opcional. Em um terminal descartável na raiz do clone, a instalação e o primeiro carregamento do vocabulário podem usar a rede. Escolha uma pasta de cache sob seu controle.

```sh
LAB="$(mktemp -d)"
uv venv "$LAB/venv" --python python3
uv pip install --python "$LAB/venv/bin/python" '.[count]'
export TIKTOKEN_CACHE_DIR="$LAB/vocab"
"$LAB/venv/bin/python" -c 'import tiktoken; tiktoken.get_encoding("o200k_base")'
"$LAB/venv/bin/python" -B examples/conhecimento.py --count
printf '%s' 'Cancelar somente após a baixa' | "$LAB/venv/bin/bugnaldo" usage --count-stdin --json
```

O contador aceita até 1 MiB de texto UTF-8, incluindo quebras de linha. Ele exige o vocabulário `o200k_base` já preparado em caminho absoluto e confere o conteúdo antes de usar. `text_tokens` conta o texto literal. O modelo, as ferramentas, o histórico e as instruções da sessão podem mudar o consumo efetivo.

Na [loja fictícia](../examples/conhecimento.py), os dois blocos têm a mesma tarefa, o mesmo papel e a regra de baixa do estoque. O bloco integral teve 397 tokens e o focado, 200. A redução de 49,6% vale para esses dois blocos serializados. Para avaliar o efeito na execução completa, compare tarefas equivalentes com o mesmo modelo, revisão e critérios, incluindo repetições, cache e resultados dos testes.
