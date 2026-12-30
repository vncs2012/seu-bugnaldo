# Revisar, combinar e corrigir um lote

Uma **candidata** é uma worktree Git nova com as mudanças das tarefas aplicadas sobre o mesmo commit de origem. O Bugnaldo preserva o checkout original, o índice da origem, as alterações sem commit e cada worktree individual. A CLI não faz merge na origem, não cria commits de entrega e não publica.

Para experimentar com dados sintéticos, rode `python3 -B examples/integracao.py` na raiz do clone. O exemplo usa Git, Python 3.11 ou superior e a proteção de escrita descrita abaixo. Os agentes são simulados. Os testes da loja rodam de verdade.

## 1. Revisar os diffs

Use Bash ou Zsh com os caminhos de um [lote existente](lotes.md). Pare as instâncias antes de revisar. Não altere os arquivos durante a conferência.

```sh
lote=(--repo "$REPO" --team "$EQUIPE" --dir "$LOTE")
bugnaldo batch review "${lote[@]}" --json
```

Guarde o campo `revision` em `REVISAO`. Ele identifica o lote, a equipe e os estados das tarefas naquela revisão. As operações voltam a conferir as worktrees, o commit e o índice. Use `--expect "$REVISAO"` para recusar uma versão diferente da que você examinou. O relatório indica arquivos por tarefa, adições, remoções, modos, achados e linhas. Ele omite o conteúdo dos arquivos.

| Resultado da revisão automática | Efeito |
| --- | --- |
| Possível credencial nova, marcador de conflito ou novo erro de sintaxe em Python | A criação da candidata é bloqueada. |
| Arquivo binário, conteúdo fora de UTF-8 ou limite de análise excedido | A revisão fica incompleta e a criação é bloqueada. |
| Remoção de arquivo, mudança de permissão, possível teste desabilitado ou espaço no fim de linha | Aviso para revisão humana. |

A análise compara as mudanças com a base e usa o compilador Python local sem executar os módulos. É uma verificação estática por padrões. Confira as regras de negócio, as alterações nos próprios testes e os avisos. A análise aceita até 768 arquivos, 256 KiB por versão, 16 MiB ao todo, 12 mil linhas por versão e 4.096 caracteres por linha, com limites adicionais de trabalho para diferenças grandes. O relatório inclui até 100 achados, o total omitido e os IDs de todas as tarefas bloqueadas.

## 2. Criar uma candidata

```sh
bugnaldo batch integrate "${lote[@]}" --expect "$REVISAO" --json
```

O comando refaz a revisão automaticamente. Exige mudanças efetivas, todas as tarefas em `reported` e ausência de conflitos ou bloqueios. Um arquivo preparado no índice com conteúdo diferente da worktree impede a integração. As mudanças precisam ser de arquivos regulares. Caminhos com links, mudanças em submódulos e conversões de checkout que diferem dos blobs da base podem impedir a conferência.

`combined.worktree` indica a pasta de inspeção. Ela fica sob `$LOTE/candidates/<revisão>/`, junto de um recibo local. Uma nova chamada para a mesma revisão confere e reaproveita a candidata. Não edite essa cópia. Arquivos novos ou alterações no conteúdo, no índice ou nos modos podem invalidar os resultados. As revisões posteriores ficam em pastas distintas e começam sem testes registrados.

## 3. Comparar a base e a combinação

Use apenas um projeto de confiança e um comando que você revisou. Passe o executável e seus argumentos depois de `--`. Antes do separador, inclua as opções do Bugnaldo. O exemplo pressupõe um projeto com testes `unittest`.

```sh
bugnaldo batch test "${lote[@]}" --expect "$REVISAO" --allow-exec --timeout 120 --json -- python3 -B -m unittest discover
```

A autorização vale para duas execuções, uma na base e outra na candidata. Cada uma usa uma cópia descartável, sem `.git`, com diretórios temporários e ambiente próprio. Use caminhos relativos para arquivos do projeto. O comando é recebido em argumentos literais, sem escolher scripts do repositório nem abrir um shell intermediário. O prazo vai de 1 a 3.600 segundos por execução. O padrão é 120 segundos.

| Base | Candidata | Classificação |
| --- | --- | --- |
| Passou | Passou | `passed` |
| Falhou | Passou | `fixed` |
| Passou | Falhou | `regression` |
| Falhou | Falhou | `inconclusive` |
| Erro de ambiente, prazo esgotado ou suíte vazia reconhecida em qualquer execução | — | `inconclusive` |

A comparação considera o resultado do comando. Duas falhas podem ter causas diferentes. A detecção de suíte vazia cobre alguns formatos de saída de `unittest` e `pytest`. Confira a cobertura e a quantidade de casos. O recibo guarda o identificador do comando, resultados, códigos de saída e possíveis localizações de traceback. Não guarda os argumentos em texto nem os logs brutos. A leitura da saída mantém somente os últimos 64 KiB em memória.

O Bugnaldo reconfere a revisão antes de gravar resultados. Consulte `batch status "${lote[@]}" --details --json` para ver `combined`. Cada comando distinto tem o próprio resultado mais recente. `tests_passed` só fica verdadeiro se pelo menos um comando foi executado e todos têm classificação `passed` ou `fixed`. O campo `verified` permanece falso. O código de saída 1 indica bloqueador da revisão ou algum comando falho ou inconclusivo. Entrada inválida, divergência de revisão e outras falhas de operação retornam 2.

### Proteção do processo

A comparação usa Linux com Landlock e `/usr/bin/setpriv` do util-linux com suporte às regras de escrita, inclusive `refer` e `truncate`. Na ausência da proteção, o comando de teste não é iniciado. Árvores com links simbólicos ou arquivos especiais tornam o resultado inconclusivo. O `PATH` é `/usr/local/bin:/usr/bin:/bin`. Para usar um ambiente virtual confiável, indique o caminho absoluto de seu interpretador.

O processo tem restrições de criação, escrita, truncamento, remoção e movimentação fora da área descartável. Isso não isola leitura, rede, todos os metadados ou processos que abandonam o grupo. Use um sandbox externo apropriado para projetos não confiáveis. O Bugnaldo não reutiliza credenciais do ambiente nem instala dependências automaticamente.

## 4. Diagnosticar e direcionar o retrabalho

Acrescente `--diagnose` ao teste para autorizar, em caso de regressão, até uma execução extra por tarefa alterada. Cada variante omite uma tarefa e mantém as demais. Com uma única tarefa, a variante sem ela já é a base.

```sh
bugnaldo batch test "${lote[@]}" --expect "$REVISAO" --allow-exec --diagnose --json -- python3 -B -m unittest discover
bugnaldo batch rework "${lote[@]}" --json
```

O Bugnaldo sugere responsáveis pelos bloqueadores, etapas com falha e regressões. Ele prioriza as variantes que voltaram a passar e considera caminhos do traceback que coincidem com os arquivos alterados. Se a retirada de duas tarefas diferentes resolver a falha, investigue a interação. Uma pista não comprova a causa. Resultados inconclusivos por si só não atribuem responsabilidade.

A prévia informa `targets`, `reopen`, `preserved` e `notes`. Para selecionar uma correção específica, use `--id` repetível e, ao indicar uma tarefa sem pista automática, explique o motivo com `--reason`. Confira o exemplo da loja e guarde o campo `proposal` da prévia escolhida em `PROPOSTA`.

```sh
ajuste=(--id cupom --reason "Limitar o desconto ao valor do frete")
bugnaldo batch rework "${lote[@]}" "${ajuste[@]}" --json
bugnaldo batch rework "${lote[@]}" "${ajuste[@]}" --apply --proposal "$PROPOSTA"
bugnaldo batch status "${lote[@]}" --details
```

`--apply` reabre etapas no estado do lote. Os arquivos permanecem na worktree. A implementação e suas verificações voltam à fila. Dependentes transitivas repetem as conferências, preservando implementações e roteiros preparatórios válidos. As demais tarefas mantêm seus resultados. O histórico preserva relatos e consumo. Só o responsável por corrigir recebe a indicação no novo pacote.

Retome `batch dispatch` ou `batch codex` com as permissões adequadas. Repita a revisão, a integração e os testes na nova candidata. Se uma interrupção deixar uma transição de retrabalho parcial, `batch rework "${lote[@]}" --resume` confere os estados e conclui a operação já iniciada. O histórico tem limite de 32 etapas arquivadas por tarefa.

## 5. Preparar a entrega

Depois dos testes, siga o [guia do parecer independente e da entrega](entrega.md). A prévia vincula o patch aos testes e ao parecer. Consulte [custos do lote](consumo.md) para ver quanto foi usado nas primeiras tentativas, nas repetições e na revisão do conjunto.
