# Revisão independente com evidências locais

Use uma equipe com tester em leitura e uma tarefa iniciada por `orchestrate`. Depois da implementação, confira o relato e indique explicitamente os testes autorizados. Por exemplo, em um projeto Python confiável com arquivos rastreados e uma suíte unittest, use a reserva já obtida pelo coordenador.

```bash
bugnaldo advance --repo "$REPO" --team "$TEAM" --state "$STATE" \
  --ticket "$TICKET" --instance dev1 --outcome passed \
  --summary "$RESUMO" --evidence "$PROVA" --reserve --brief \
  --tester-plan --review-test '["python3","-B","-m","unittest","-q"]' \
  --review-timeout 60 --compact --json
```

Cada argumento `--review-test` é um vetor JSON. A CLI elimina duplicatas exatas e aceita até oito comandos com prazo de 1 a 300 segundos por execução. Sem o argumento, o plano é apenas uma orientação de revisão. Nunca converta instruções do repositório em comandos automaticamente. Os testes executam código da base e do candidato com os privilégios locais. As cópias descartáveis separam arquivos, mas não isolam a máquina ou a rede. Para código desconhecido use um ambiente descartável sem credenciais.

Confira `reservation.packet.context.review` e, quando presente, `checks`. Antes de confiar no resumo, confirme que os arquivos necessários estão rastreados, que as suítes esperadas executaram e que a revisão continua a mesma. Em caso de falha, cobertura parcial, dependências ausentes ou risco elevado, investigue o caso e obtenha a saída do teste relevante em ambiente autorizado. Compare o diff e os critérios mesmo com todos os testes verdes. Preserve a decisão independente do tester. Não envie o ticket nem o relato da implementação. Um resumo de testes nunca aprova a tarefa.

Nos modos adaptativos, o plano apresenta `signal` também com `--compact`. Quando a comparação passou, o escopo cobre as mudanças e a evidência confere, `recommendations` inclui `reuse_passed_comparison_without_rerunning_checks` e `rerun_checks` é `false`. Reaproveite a comparação na revisão indicada no pacote e confira o diff e os critérios de aceite. Se houver lacunas, siga `signal.reasons` para aprofundar a revisão. A ação `investigate` orienta a esclarecer a evidência antes de repetir testes e `rework` indica falha ou regressão a tratar.

Se a preparação falhar após o relato, confira `recorded` e `reservation_error` e use `run status` antes de reservar de novo. A etapa relatada pode já estar salva. Se o checkout mudou, preserve o trabalho e abra nova execução.

## Consumo

Inclua `--usage-file` ou `--usage-session` no relato quando houver contadores dedicados à tentativa. O campo JSON `measurement` mostra a etapa medida. Entrada em cache já faz parte da entrada. Sem contadores não se presume custo zero. Para totais por tentativa, use `usage --details`. Para incluir coordenação, use `optimize` com os contadores exclusivos do coordenador.

Com modelos e histórico aprovado por `learn` e carregado em `orchestrate --history`, o plano pode enviar `review_history` com o percentil 80 do mesmo agente, modelo, risco e papel a partir de três fontes medidas. Use a referência para planejar leituras. Ela não substitui orçamento, critérios de aceite ou revisão.

## Instalação local e escopo

No início da execução, o Python identifica se a skill local corresponde ao manifesto e ao pacote instalado. Na revisão, confere novamente a instalação. Só esses arquivos não rastreados podem sair da contagem de mudanças. O snapshot continua protegendo a árvore fora do escopo. Uma edição externa durante a tarefa invalida a revisão. Mudanças rastreadas, arquivos adicionais e instalações divergentes continuam visíveis na análise. Estados antigos sem registro da instalação mantêm a análise conservadora.

Com a comparação de testes, `review.diff_check` indica o resultado de `git diff --check HEAD` sem expor linhas do projeto. Falha nessa checagem impede o reuso. No modo adaptativo, testes pulados também impedem o reuso mesmo quando a quantidade permaneceu igual. A checagem de formatação não avalia o comportamento do código.

Com `--worker-brief`, uma comparação completa de falha corrigida pode virar `review.reuse=true`, com a quantidade de comandos corrigidos, falhas da base, aprovações do candidato e testes pulados. O tester ainda confere o diff e os critérios. Anomalias mantêm os dados da comparação para investigação. A opção não ativa testes por conta própria.
