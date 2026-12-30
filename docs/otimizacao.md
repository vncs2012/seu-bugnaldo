# Seleção automática de contexto

Use `--auto-context` em `context`, `run dispatch` ou `run codex` para testar uma representação menor das notas autorizadas ao papel. A opção é incompatível com `--focus`. Nos três comandos, omitir as duas opções mantém a montagem integral existente.

```sh
bugnaldo context --repo . --team /tmp/equipe-loja.json --role dev \
  --task "Corrigir a emissão do recibo" \
  --accept "O valor da conciliação é preservado" --auto-context --json
```

Nos [lotes](lotes.md), o modo automático é o padrão. Use `--full-context` na reserva ou na rodada para enviar as notas completas. A decisão fica disponível em `batch status --details` ou `usage --details`, na métrica `optimization` de cada tentativa automática.

A busca usa palavras da tarefa e dos critérios de aceite, com normalização de acentos e caixa. O Bugnaldo compara as notas integrais aos parágrafos que coincidem com essas palavras. Os parágrafos incluem caminho e linhas de origem. Parágrafos com sinais de regras, listas e notas com título normativo ou blocos cercados são preservados na íntegra. O bloco mantém objetivo, critérios, missão, regras da equipe, instruções e ferramentas do papel, escopo de acesso, roteiro de QA quando aplicável e observações aprovadas recuperadas com `--memory`.

O campo `selection` indica a montagem escolhida. `optimization` registra a razão e os tamanhos completos de cada candidato antes de acrescentar os campos de auditoria. A medição usa bytes de JSON UTF-8 compacto, a mesma unidade de `--limit`. Em `context`, a auditoria faz parte do bloco e ocupa espaço no limite. Nas reservas, a auditoria fica fora do pacote enviado ao papel. Com `no_match`, `focused_bytes` vale `null`. `smaller` indica que o bloco focado economizou espaço e coube no limite. `no_savings`, `focused_over_limit` e `incomplete_sources` indicam uso das notas integrais por ausência de ganho, limite insuficiente para o bloco focado ou fonte indisponível.

`reads` conta leituras de notas autorizadas na chamada. Se a consulta à memória já leu uma nota para verificar sua revisão, a seleção reaproveita essa leitura. `sources_omitted` conta notas que ficaram de fora. Se o bloco integral exceder o limite, o contexto avisa com `truncated` e a orquestração recusa a reserva. A seleção lexical pode deixar escapar contexto relevante. Para conferir todas as notas, rode o comando sem a opção automática e ajuste o limite se necessário.

Os tamanhos não estimam tokens ou custo do provedor. Consulte o relatório de consumo quando houver medições registradas. [Consumo](consumo.md)
