# Entregar uma candidata com revisão independente

A entrega assistida termina num arquivo `.patch` local. O checkout de origem permanece como estava. O Bugnaldo não faz commit, merge, push, publicação nem instalação. Para experimentar sem conta de IA, rode `python3 -B examples/entrega.py` na raiz do clone. O exemplo simula os pareceres e os contadores. Ele cria a loja, testa o código e aplica o patch em um clone de prova descartável.

## O que a revisão acrescenta

Na loja do exemplo, o frete deve ser grátis **a partir de R$ 100**. A suíte passa com R$ 80 e R$ 120. Uma condição que exige valor maior que R$ 100 ainda cobra frete de quem gastou exatamente R$ 100. A revisão confronta o código combinado com os critérios e aponta essa lacuna. O coordenador reabre só o envio, preservando o prazo já conferido.

Comece com um [lote](lotes.md) com [integração e testes combinados](integracao.md) válidos. Em Bash ou Zsh, use os mesmos caminhos da integração. Guarde em `REVISAO` o campo `revision` da candidata.

```sh
lote=(--repo "$REPO" --team "$EQUIPE" --dir "$LOTE")
bugnaldo batch status "${lote[@]}" --details --json
```

Confira `combined.tests_passed` e a lista `combined.last_results`. As verificações cobrem os comandos que você forneceu. Confira também a cobertura da suíte e os avisos da revisão estática. Um lote da 0.5.0 com candidata e testes válidos pode seguir deste ponto. A CLI guarda o histórico adicional em `reviews.json` dentro do lote.

## Escolha um dos canais

### Delegar a partir da conversa do Codex

```sh
bugnaldo batch ai-review "${lote[@]}" --expect "$REVISAO" --dispatch --json
```

O coordenador guarda o `ticket`. Envie somente `packet`, o caminho `worktree` e os limites autorizados a uma instância nova em modo de leitura, sem herdar a conversa. O pacote lista a base, as tarefas, os critérios numerados pela ordem de `accept` e as mudanças com seus modos. A instância consulta a cópia separada, inclusive arquivos novos que um diff simples pode omitir. Ela não recebe respostas, histórico, logs de testes nem diagnósticos dos autores.

Use uma instância que não tenha participado do lote. A CLI rejeita identificadores já registrados nas tarefas, no histórico e em pareceres anteriores. Cabe ao cliente impor o acesso e conferir a identidade real do agente. O ticket não autentica uma pessoa nem garante a qualidade do parecer.

Registre a resposta recebida. Este exemplo de reprovação se refere à loja de demonstração.

```sh
bugnaldo batch ai-report "${lote[@]}" --ticket "$TICKET" --instance "$INSTANCIA" \
  --outcome failed --summary "Frete incorreto no limite" \
  --evidence "envio [1] failed entrega.py:1 — Uma compra de R$ 100 ainda paga frete." --json
```

Acrescente `--usage-file "$MEDICAO"` apenas se o cliente tiver fornecido os [contadores daquela chamada](consumo.md). Em caso de interrupção, confira se a instância já parou. Só então use `batch ai-review "${lote[@]}" --stopped "$TICKET"`. Isso encerra a revisão como bloqueada. A cópia usada pela instância do cliente fica no lote.

### Chamar o Codex CLI diretamente

```sh
bugnaldo batch ai-review "${lote[@]}" --expect "$REVISAO" --allow-exec --timeout 300 --json
```

Este comando inicia uma sessão efêmera em outra cópia, com `read-only`, sem memória de sessões, subagentes, pesquisa web ou plugins. A chamada pode transmitir material ao provedor e consumir cota. Use um projeto confiável e autorizado. O adaptador limita o carregamento de instruções do projeto com `project_doc_max_bytes=0` e rejeita configurações locais incompatíveis. O Codex ainda pode injetar instruções globais. Se houver `AGENTS.md` ou `AGENTS.override.md` na raiz do `CODEX_HOME`, a revisão direta é recusada antes da reserva. Use um ambiente autorizado separado ou a delegação pelo cliente. O acesso em leitura não garante sigilo de arquivos acessíveis ao processo. Para isolamento de leitura, limite os arquivos disponíveis no ambiente. Veja os [requisitos do adaptador](orquestracao.md).

O diretório temporário desta chamada é descartado ao sair. A CLI reconfere a cópia e a candidata depois da resposta. Falhas com consumo informado também entram na medição. Não é preciso fazer uma reserva manual para este canal.

## Interpretar o parecer

| Resultado | Próxima ação |
| --- | --- |
| `passed` | Confira as evidências de cada critério e prossiga para a prévia. |
| `failed` | Confira `batch rework`. A proposta usa os IDs apontados no parecer. Confirme a causa e, se necessário, oriente a correção com `--reason`. |
| `blocked` | Investigue a lacuna ou a falha de execução antes de solicitar outra revisão. |

O formato de `evidence` está em `packet.context.response`. Use até oito itens com até 500 caracteres cada. Agrupe registros com ` | ` e indique critérios como `[1,3-4]`. Uma aprovação precisa cobrir todos os critérios de todas as tarefas. A CLI confere IDs e referências `caminho:linha` na cópia. Para mudanças do arquivo inteiro, como uma remoção, use `caminho:arquivo`. Uma resposta bloqueada pode usar `-` como localização. A validação da estrutura não comprova que a conclusão está correta.

Um relato inválido pelo cliente pode ser corrigido enquanto o ticket continuar aberto. Uma resposta inválida do executável bloqueia a tentativa. `batch status --details` mostra o último parecer em `ai_review` e sinaliza se corresponde à candidata em `current`. Uma nova tentativa de revisão substitui a anterior para fins de entrega. O histórico de consumo continua disponível. Após retrabalho, repita integração, testes e revisão.

## Conferir e exportar

Escolha um nome novo em uma pasta existente, externa ao projeto, ao lote e aos catálogos. O patch contém código e pode incluir linhas de contexto ou dados removidos. Revise seu conteúdo antes de compartilhá-lo.

```sh
ARQUIVO="$LAB/entrega.patch"
bugnaldo batch deliver "${lote[@]}" --expect "$REVISAO" --out "$ARQUIVO" --json
```

A prévia apresenta arquivos, avisos, resultados de testes, parecer, tamanho e SHA-256. Para inspecionar os arquivos completos, use a candidata em `combined.worktree`. A CLI gera o patch em isolamento e prova a aplicação em uma cópia do commit base, conferindo bytes e modos Git. Ela verifica também o HEAD, o índice e os arquivos atingidos na origem. Mudanças locais nos caminhos afetados impedem a entrega. Rascunhos independentes permanecem no checkout.

Depois da aprovação explícita da prévia, use o campo `proposal` em `PROPOSTA`.

```sh
bugnaldo batch deliver "${lote[@]}" --expect "$REVISAO" --out "$ARQUIVO" --approve "$PROPOSTA"
bugnaldo batch deliver "${lote[@]}" --expect "$REVISAO" --out "$ARQUIVO" --check
```

A proposta identifica também a saída, o parecer e os registros de teste. Repetir um teste altera a proposta. Um novo resultado favorável para o mesmo código permite reaproveitar o parecer. A exportação não sobrescreve arquivos. `--check` compara o patch existente com a candidata e volta a conferir a origem. O campo `applied` fica falso. Cada conferência vale para o estado observado naquele momento.

O Git transporta o bit de execução de arquivos regulares. Outras permissões POSIX dependem do ambiente. A prova de aplicação usa configuração Git isolada. Filtros locais e conversões de checkout podem mudar o comportamento de uma aplicação posterior. Para aplicar com autorização, prefira um checkout separado e confira ali o patch com `git apply --check "$ARQUIVO"` antes de `git apply "$ARQUIVO"`. Repita os testes no destino.

Consulte [consumo por tarefa e retrabalho](consumo.md) a qualquer momento. O custo do coordenador na conversa não é inferido a partir da duração ou do texto do parecer.
