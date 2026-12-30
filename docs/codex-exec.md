# Execução de uma etapa com Codex CLI

A execução local usa um binário Codex CLI recente no `PATH`, fora do checkout,
e requer Linux com o sandbox do cliente operacional. Autentique o CLI previamente
com `codex login` no `CODEX_HOME` escolhido. O instalador, o login e a conexão
com o provedor do modelo dependem da configuração do cliente. O briefing e os
arquivos do projeto consultados pelo agente podem ser enviados ao provedor.

```sh
bugnaldo run codex --state /caminho/do/estado.json --team /caminho/do/time.json \
  --repo /caminho/do/projeto --allow-exec
```

Use também `--allow-edit` quando a etapa exigir alteração de código. O briefing
fornece a missão do papel, o objetivo, o contexto disponível e os caminhos
autorizados. O nome do agente é uma referência no briefing. Cada chamada abre uma
sessão nova e efêmera para uma etapa.

O adaptador pede ao Codex que desative pesquisa na web, memórias, subagentes,
plugins, hooks e rede para comandos no sandbox. Ignora o `config.toml` do usuário
e recusa camadas de projeto que possam adicionar configuração, MCP ou hooks.
O cliente continua sujeito às políticas da instalação. Use um cliente e um
checkout de confiança. Se a configuração local impedir o modo seguro, abra um
checkout sem os arquivos de configuração recusados ou atualize o cliente
antes de tentar de novo.

Etapas de leitura usam o sandbox `read-only`. Etapas de edição usam
`workspace-write`, cuja permissão de escrita alcança o checkout. Os caminhos
individuais autorizados são instruções do briefing. O orquestrador checa as
alterações ao fim da etapa. Essa checagem acontece depois que o processo teve
permissão de escrita no checkout.

Com [política de modelos](modelos.md) na equipe ou em `--policy`, o coordenador passa `--model` ao executável por argumento literal. Sem catálogo, preserva o padrão do cliente. O limite de tokens controla reservas antes da chamada. A resposta pode ultrapassar a previsão.

O adaptador tem um limite de cinco minutos por padrão. Uma etapa concluída
precisa de um resultado estruturado com situação, resumo e evidências. O
orquestrador recebe somente os campos validados. Falhas do executável, tempo
esgotado ou resposta inválida geram um erro sem a saída bruta do cliente.

O adaptador processa os contadores de `turn.completed.usage` no fluxo
`--json`, inclusive quando há dados disponíveis antes de uma falha. Consulte
[o relatório de consumo](consumo.md) para conferir as tentativas registradas.

## Parecer independente

Em `batch ai-review --allow-exec`, o adaptador abre uma sessão em leitura sobre uma cópia da candidata testada. Além dos controles acima, define `project_doc_max_bytes=0` e verifica a presença de `AGENTS.md` e `AGENTS.override.md` na raiz de `CODEX_HOME`. Se encontrar um desses arquivos, não inicia a chamada. Preserve as suas configurações e use [a delegação pelo cliente ou um ambiente separado](entrega.md).

## Validar o transporte sem uma conta

Na raiz do projeto, `python3 -B -m tests.smoke_codex` usa o binário real em
Linux, um HOME temporário e um provedor simulado em `127.0.0.1`. O teste exige
permissão para abrir uma porta local. Ele percorre uma tarefa individual e duas rodadas de [lote](lotes.md), valida a troca
de respostas estruturadas e confere os contadores sintéticos por tarefa. No lote, o servidor
aguarda duas requisições simultâneas antes de responder em cada rodada. O provedor não
aciona ferramentas nem gera código. O laboratório adiciona duas alterações sintéticas,
executa a suíte combinada e confere o parecer em leitura e a exportação. A entrevista configura a equipe para priorizar qualidade. O provedor confere se cada papel recebeu o modelo fictício selecionado entre os níveis disponíveis e o laboratório verifica o cálculo de custo pelas tarifas de cada modelo. Com oito fontes sintéticas, a prova também verifica o orçamento automático de cada tarefa, a diferença entre previsão e consumo e a ausência de campos estatísticos no pedido ao provedor. O ensaio
verifica que o marcador de instruções do projeto não chegou ao provedor e que a
presença de instruções globais bloqueou a chamada. Ele não mede consumo faturado.
A suíte comum usa um executável de teste e não precisa abrir uma porta.
