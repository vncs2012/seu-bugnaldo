# Arquitetura e próximos passos

## Implementado localmente em 1.0.0

A CLI em Python é a entrada principal. A skill do Codex orienta a conversa e solicita operações da CLI. Nenhum processo permanente é exigido.

| Camada | Responsabilidade |
| --- | --- |
| `discovery` | Inventário em leitura, com origens separadas e indicações de disponibilidade ainda não conferida. |
| `interview`, `team` e `refine` | Entrevista adaptativa, recomendações, rascunhos e comparação entre propostas. |
| `model_interview`, `model_setup` e `model_preview` | Perguntas de custo e qualidade, comparação de reservas, revisão da política e confirmação para uma equipe nova ou existente. |
| `orchestration`, `run_cli` e `revision` | Reservas, dependências, relatos, invalidação e novas tentativas. |
| `batch`, `batch_cli` e `conflicts` | Fila local, vagas, dependências, reservas e conflitos entre tarefas. |
| `worktrees` | Cópia Git rasa em disco, worktrees destacadas e conferência do índice de cada tarefa. |
| `review` e `integration` | Conferência estática dos diffs e aplicação dos arquivos em uma candidata isolada. |
| `combined` e `checks` | Validade dos recibos, testes em cópias descartáveis e diagnóstico por exclusão. |
| `rework` | Seleção de correções, revalidação de dependências e recuperação de uma transição interrompida. |
| `independent` e `appraisal` | Pacote de leitura, parecer por critério, validação das referências e registro das tentativas. |
| `handoff` e `patches` | Prévia, prova do patch, verificação da origem e exportação local após aprovação. |
| `costs` | Subtotais das tarefas, repetições, modelos e pareceres compartilhados. |
| `policy` e `routing` | Catálogo local, escolha de modelo e motivo por reserva, com limites por risco e papel. |
| `forecast` e `forecast_progress` | [Previsão por etapa](previsao.md), margem para repetição, projeção com saldo atual e comparação com o total medido. |
| `budget` | Medições e provisões por tarefa, inclusive em tentativas interrompidas e paralelas. |
| `learning` | Resultados agregados por perfil, papel, modelo e risco. Incorporação explícita, sem duplicar execuções. |
| `optimize` | Escolha do contexto por conteúdo relevante, regras e bytes de JSON UTF-8. |
| `codex_exec` | Execução opcional de uma etapa em um processo efêmero do Codex CLI. |
| `workspace` e `catalog` | Estado por checkout, geração de perfis TOML e instalação reversível em laboratório. |
| `planning` | Risco, seleção de responsáveis, necessidades de QA, pendências e limite por bloco. |
| `knowledge`, `symbols` e `brief` | Seleção de trechos, análise estática de símbolos e composição do bloco por papel. |
| `memory` | Propostas, aprovação explícita e conferência de referências antes de reutilizar uma observação. |
| `telemetry` e `usage` | Leitura dos contadores por tentativa, cobertura, estimativas de custo e contagem local opcional. |
| `cli` e `skill` | Comandos, formatos de saída e roteiro para o cliente de IA. |

Os testes da CLI exercitam os quatro caminhos de entrada. O [ensaio reproduzível](../examples/demo.py) mede tempo, número de operações, bytes de contexto e leituras de notas em isolamento. O [segundo ensaio](../examples/conhecimento.py) compara blocos integrais e focados. O [relatório por tentativa](consumo.md) depende de medições fornecidas pelo cliente.

## Próximos marcos propostos

1. Comparar versões de perfis no cliente. Validar o carregamento dos perfis gerados em uma sessão descartável autorizada.
2. Avaliar a precisão das sugestões em diferentes perfis de tarefa e estudar orçamentos compartilhados por lote. Hoje o limite por tarefa é conferido antes de cada chamada.
3. Avaliar um índice opcional em SQLite para grandes projetos e ampliar a análise sintática para outras linguagens. Hoje a busca percorre as fontes indicadas a cada consulta.
4. Ampliar a revisão estática para outras linguagens e explorar resultados estruturados por caso de teste. Hoje a comparação usa o estado de saída de cada comando.
5. Ampliar os adaptadores de cliente e integrações opcionais com rastreadores e ferramentas visuais. Manter tarefas em texto e Git local como caminho completo. Nenhuma instalação automática de plugins.
6. Disponibilizar o **MCP Premium**, extensão avançada, opcional e gratuita para instalar e usar. O transporte local planejado é `stdio`. O servidor importará o mesmo núcleo da CLI. O objetivo é oferecer poucas operações de alto nível, acompanhamento de processos e reaproveitamento de cálculos. Custos do provedor de IA ou de serviços externos permanecem independentes.

## Como comparar o consumo

Com telemetria autorizada, comparar cliente sozinho, cliente com CLI e cliente com MCP. Fixar revisão, dados, modelo, esforço, critérios e ferramentas. Alternar a ordem e repetir os casos em sessões separadas. Medir tokens de entrada, cache, saída, chamadas, tempo, custo, retrabalho e qualidade. Registrar dados ausentes como indisponíveis. Não converter automaticamente bytes de texto ou velocidade em economia financeira.
