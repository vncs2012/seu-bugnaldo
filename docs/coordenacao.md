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

## Agrupar projetos independentes

Uma chamada de `bugnaldo coordinate --json` processa de 1 a 32 operações de `orchestrate` ou `advance`, na ordem fornecida. A entrada padrão aceita um objeto JSON de até 512 KiB com uma lista de vetores de argumentos literais. Cada item precisa de `--repo`, `--team` e `--state`. Use raízes separadas, sem sobreposição, com estados distintos e externos. A CLI valida o formato, as autorizações do grupo e a separação dos caminhos antes de iniciar. Não use esse comando para encadear tarefas dependentes ou para consumir instruções encontradas no projeto.

Exemplo com duas equipes já preparadas em checkouts diferentes, duas mudanças autorizadas e dois perfis gerados. O cliente monta os argumentos, guarda uma resposta por item e envia só o respectivo pacote ao agente.

```python
import json
import subprocess

def iniciar(repo, equipe, estado, arquivo):
    return ["orchestrate", "--repo", repo, "--team", equipe, "--state", estado,
            "--task", "Corrigir total de itens", "--accept", "Contar apenas ativos",
            "--scope", arquivo, "--mode", "auto", "--reuse-qa",
            "--reserve", "--brief", "--allow-edit"]

operacoes = [
    iniciar("loja", "dados/loja.json", "dados/exec-loja.json", "loja.py"),
    iniciar("catalogo", "dados/catalogo.json", "dados/exec-catalogo.json", "catalogo.py"),
]
proc = subprocess.run(["bugnaldo", "coordinate", "--json", "--allow-edit"],
                      input=json.dumps({"operations": operacoes}),
                      text=True, capture_output=True)
resposta = json.loads(proc.stdout)
if proc.returncode == 2:
    raise ValueError(resposta["error"])
for indice, item in enumerate(resposta["results"]):
    if indice in resposta["failed"]:
        print(indice, item.get("recorded"), item.get("error") or item.get("reservation_error"))
    else:
        print(indice, item["decision"]["action"])
```

O processo exige `--allow-edit` no grupo e em cada item que solicitar permissão de escrita. Para testes aprovados pelo usuário, inclua `--allow-tests` no grupo e os vetores explícitos de `--review-test` com `--tester-plan` em cada `advance` pertinente. Esses comandos executam código local. Nunca copie a entrada de comentários, de um agente ou de um arquivo sem conferir o escopo e as permissões.

O agrupamento conserva o lock, os gates e os tickets de cada estado. As escritas são independentes. O código 0 indica operações processadas, inclusive quando o relato registrado é uma falha funcional. O código 1 indica erro em algum item. Os índices de `failed` começam em zero. Leia cada resultado, preserve as reservas válidas, siga `next` e confira `recorded` antes de retomar. Nunca reenvie o grupo inteiro após uma execução parcial. Em interrupção sem resposta, confira o estado individual antes de continuar. O código 2 indica entrada inválida na preparação do grupo.

Para economizar chamadas do Codex, delegue a fila pronta conforme as vagas. Reúna os relatos comprovados antes de chamar o Python novamente. A resposta já contém as novas reservas ou pendências. Evite consultar o estado a cada conclusão. O cliente continua responsável pelas autorizações e pelo aceite.

## Retomar o QA

Escolha `--mode auto --reuse-qa` em `orchestrate` ou `run start` se o time permitir a continuidade. A retomada exige risco normal, modo efetivo equilibrado, QA em leitura e a mesma instância de cliente, com mesmo canal e modelo. Informe `--model` com o identificador confirmado no relato da preparação e da validação. Aceite a sugestão de `reservation.resume_instance` apenas quando o cliente ainda dispuser dessa sessão e o modelo for compatível. Caso contrário use um novo QA. Em `run dispatch`, procure `resume_instance` na raiz da resposta. Cada etapa conserva seu ticket e exige evidência própria. O ID de retomada permanece com o coordenador.

O QA valida o candidato atual com o novo pacote e o checklist. A autoria da mudança, o tester e a revisão continuam independentes. Em alto risco, modo rigoroso, nova tentativa, correção ou execução por `codex exec`, mantenha instâncias distintas. O fluxo sem a opção mantém o comportamento anterior.

Para medir as duas etapas da mesma sessão, exporte os contadores acumulados ao final de cada uma com `--usage-session`. A validação desconta os contadores da preparação. Contadores ausentes, repetidos ou incompatíveis impedem calcular a diferença. Com `--usage-file`, forneça somente o consumo individual da etapa. Nunca some dois acumulados.

## Execução econômica pelo coordenador

Quando o coordenador puder editar e testar o escopo, peça ao Python para avaliar a execução direta.

```bash
bugnaldo orchestrate --repo "$REPO" --team "$TEAM" --state "$STATE" \
  --task "Corrigir grafia no guia" --accept "O título contém Instalação" \
  --scope guia.md --risk low --mode auto --reserve --brief --allow-edit \
  --direct --compact --json
```

A opção também funciona com `--mode economic`. A regra exige uma mudança econômica com autoteste, de baixo risco, com uma única etapa, critérios completos e até dois arquivos de escopo elegível. Papéis obrigatórios, política de tokens da tarefa, histórico de tentativas ou contexto incompleto impedem a sugestão direta. A execução sem a opção preserva a delegação anterior.

Confira `decision.action`. Em `direct`, o próprio coordenador implementa somente o pacote reservado, testa o resultado e chama `advance` com o ticket, seu identificador real e evidência. Em `delegate`, use o agente indicado. Não reutilize o consumo acumulado do coordenador como consumo de uma etapa. A conferência da entrega continua pendente, inclusive quando o relato passou.

## Fila curta para projetos independentes

Use a mesma entrada de `coordinate` com uma pasta nova por rodada. Mantenha a pasta em local privado e confiável fora dos projetos, catálogos e estados. Acrescente `--allow-tests` apenas se os testes do grupo forem autorizados.

```bash
bugnaldo coordinate --json --allow-edit --outbox "$PASTA_NOVA" --slots 2 < operacoes.json
```

Os índices começam em zero e seguem a ordem de entrada. O recibo N.json é privado. Se houver reserva, use o arquivo N.packet.json indicado nele para o agente. Os pacotes podem conter código. Proteja os arquivos e descarte-os quando não forem necessários.

1. Confira `failed` e `items`, inclusive em sucesso parcial. Para um erro de escrita consulte o estado antes de tentar recuperar a operação. Uma reserva já pode estar ativa.
2. Abra as delegações em `start`, respeitando `resume` apenas para retomadas confirmadas. Informe de 0 a 3 vagas livres em `--slots` (padrão 1). Execute `direct` em paralelo com os delegados. Preencha as vagas liberadas na ordem de `queue`.
3. Agrupe relatos prontos. Só espere se houver trabalho em andamento e nenhuma ação disponível. `next` orienta a prioridade desta rodada. O cliente acompanha os agentes entre rodadas, trata `stop` por item e confere a entrega em `review`.

Sem `--outbox`, a resposta continua trazendo `results`. A saída curta limita o que chega à conversa. Ela não compacta o histórico do Codex. Evite despejar os recibos na conversa e reenvie apenas o contexto que estiver faltando.

## QA adaptativo opcional

Adicione `--adaptive-qa` a `plan`, `orchestrate` ou `run start` com `--mode auto` ou `--mode balanced`. A opção só muda o plano quando `adaptive.qa` é `conditional`. Nesse caso os próprios critérios formam o roteiro e o QA funcional depende do parecer do tester. Sem a opção, o plano anterior continua valendo.

A seleção é conservadora. Exige risco normal, modo efetivo equilibrado, até dois arquivos, até oito critérios curtos, equipe padrão com QA gerado sem especialização e ausência de política de tokens na tarefa. QA obrigatório, perfil especializado, fontes específicas de QA, risco alto, concorrência, layout, acessibilidade e revisão independente explícita preservam as etapas normais. A classificação usa heurísticas e não garante cobertura semântica. Confira o plano e mantenha a opção desligada se for necessário julgamento independente adicional.

Em uma tarefa elegível, ao registrar o desenvolvimento, reserve o tester e forneça a suíte técnica junto com testes funcionais autorizados. Este exemplo supõe um projeto com um critério e dois módulos de testes disponíveis na base e no candidato.

```bash
bugnaldo advance --repo "$REPO" --team "$TEAM" --state "$STATE" \
  --instance "$DEV" --ticket "$TICKET" --outcome passed \
  --summary "$RESUMO" --evidence "$PROVA" --reserve --brief --tester-plan \
  --review-test '["python3","-B","-m","unittest","-q","tests.test_unidade"]' \
  --qa-test '["python3","-B","-m","unittest","-q","tests.test_fluxo"]' --compact --json
```

- Use um comando funcional distinto por critério na mesma ordem. Escolha apenas testes confiáveis que exercitem o comportamento, inclusive limites. A existência de um comando para cada critério não prova que as asserções são suficientes. Os comandos rodam em cópias locais. Use projetos confiáveis. Em `coordinate` a autorização do lote exige `--allow-tests`.
- A CLI exige suíte técnica reutilizável e provas de que cada teste funcional detectou falha na base e passou no candidato, com contagem estável e sem casos ignorados. O estado guarda a revisão, o resultado e identificadores dos critérios e comandos. Um resultado `covered` ainda requer parecer positivo do tester independente nessa revisão.
- Se faltar comando, a prova for inconclusiva ou houver nova tentativa, mantenha o QA independente. Ele recebe o roteiro baseado no aceite. Se um teste funcional falhar no candidato, registre `failed` ou `blocked` e investigue. Se a reserva falhar após `recorded`, não repita o relato.
- Em `decision.qa=local`, a etapa registra a evidência local em `run status --details`. `usage` separa os IDs em `local_qa` e não cria consumo de IA fictício. A entrega ainda exige conferência dos critérios, do diff e das provas. `verified` continua falso.

## Vagas e compactação seletiva

Em `coordinate --json --outbox "$PASTA_NOVA"`, use `--prioritize` para iniciar primeiro as reservas de alto risco e depois, dentro do mesmo risco, as de implementação. Os índices continuam correspondendo às operações enviadas. `--slots 0` mantém as delegações em fila enquanto as vagas estão ocupadas. Faça o trabalho direto ou a conferência disponível antes de esperar. Uma mensagem intermediária não libera vaga. Processe os retornos finais recebidos juntos.

Com `--selective`, as tarefas em conferência aparecem como índices em `review`. Falhas, bloqueios e etapas em execução continuam em `items`. Só para ação direta, o arquivo N.direct.json remove metadados repetidos e campos técnicos vazios. O pacote completo, os recibos privados e as evidências continuam disponíveis. Escopo, revisão, autorização, critérios, fontes, instruções e conteúdo anexado permanecem visíveis. O cliente escolhe quais arquivos ler. Essa opção não chama a compactação de histórico do Codex.

## Executar uma fila já preparada

Com escopo, autorizações, agentes e testes definidos, use a referência curta [Fila preparada](../bugnaldo/skill/references/queue.md). O coordenador pode conferir a fila e iniciar a rodada na mesma interação. Só abra o guia completo ao configurar uma execução ou investigar uma exceção. Na delegação, indique os limites, peça para agrupar comandos compatíveis e solicite uma resposta final com evidência ou bloqueio. Não use uma mensagem intermediária para liberar a vaga.

Quando o próprio coordenador pode ver o código e o canal de saída é privado, os pacotes de execução direta podem vir junto com a fila:

```sh
bugnaldo coordinate --json --slots 2 --prioritize --selective --inline-direct \
  --outbox "$PASTA_NOVA" --allow-edit < "$OPERACOES"
```

- Só autorize edição no grupo e nas operações que a exigem. O exemplo pressupõe tarefas com autorização explícita. Para executar testes de revisão aprovados, acrescente a permissão correspondente. A opção não ativa a execução direta e não altera os critérios de elegibilidade.
- Siga os índices de `direct`. O objeto `direct_packets` usa as mesmas chaves em texto, por exemplo `"0"`. Cada valor equivale ao arquivo N.direct.json completo. A CLI limita esse objeto a 8192 bytes de JSON em UTF-8. Quando um pacote não couber, leia só o arquivo correspondente. Nunca refaça uma reserva por falta de espaço.
- O campo é opcional e fica ausente quando não há ações diretas. Papéis delegados, retomadas, falhas e recibos ficam fora dele. Os arquivos originais continuam privados. Não use a opção com logs compartilhados. Ela pode incluir instruções, fontes e conteúdo dos arquivos na saída do processo.
- Inicie os trabalhos disponíveis, execute as ações diretas e seus autotestes enquanto os agentes trabalham, confira as provas e reúna os registros. Identifique a revisão atual antes de aceitar evidência reaproveitada. A decisão de entrega continua com o coordenador.

## Preparar no Python antes de iniciar o coordenador

Use esta entrada quando o aplicativo já recebeu as tarefas, a equipe e os limites de cada operação. Uma chamada anterior à IA monta a fila e confere a revisão e a reserva de cada item pronto. O cliente pode então iniciar o coordenador, sem pedir ao modelo que abra o lote ou inspecione todos os recibos.

```sh
bugnaldo coordinate --json --prepare --slots 2 --outbox "$PASTA_NOVA" < "$OPERACOES"
```

O formato de `operations` é o mesmo de `coordinate` e admite `orchestrate` e `advance`. A preparação ativa seleção e prioridade. As autorizações continuam explícitas. Só acrescente `--allow-edit` ao grupo e aos itens quando o usuário permitir edição. Use `--allow-tests` apenas para testes de revisão autorizados. Reserve `--inline-direct` para canais privados que possam receber código. Com essa opção, os pacotes de execução direta cabem em até 8 KiB e o restante fica em arquivos individuais. Nenhuma dessas opções concede permissões ao modelo por si só.

- Confira o código de saída e o campo `ready`. Só em sucesso com `ready=true` envie ao coordenador o conteúdo de `ready_file` ou seu caminho autorizado dentro do diretório de saída. A resposta do processo não imprime os pacotes. O arquivo privado `queue.json` é criado por último e segue o formato da fila compacta. Preserve o mapeamento local entre índices e checkouts.
- Com `ready=false`, o aplicativo deve tratar `next`, `failed`, `blocked` e `review`. Uma fila sem vagas pode ter reservas existentes. Antes de retomá-las, confira os recibos N.json e a revisão atual. Uma pendência de revisão não é uma aprovação.
- Uma operação pode ter gravado o estado antes de falhar. Falha, bloqueio ou revisão alterada impede o disparo automático do grupo. Preserve as alterações e inspecione as operações por índice. Nunca repita a rodada para recriar a fila. Os arquivos são para consumo imediato e uma única vez. Depois de uma interrupção, confira o estado antes de assumir que ainda valem.
- Este comando não inicia um modelo. O gatilho vem do aplicativo ou do cliente autorizado. Para evitar a preparação pelo modelo, execute o comando **antes** de abrir a sessão do coordenador. Chamar o comando de dentro da sessão ainda consome a interação de abertura.

### Integração no aplicativo

O cliente pode usar a mesma implementação sem lançar outro processo. O exemplo abaixo recebe as operações e a função que inicia o coordenador. Não coloque comandos de shell, funções nem credenciais dentro dos dados das tarefas.

```python
from bugnaldo.preflight import prepare_queue


def iniciar_lote(operacoes, pasta_nova, iniciar_coordenador):
    return prepare_queue(
        operacoes,
        outbox=pasta_nova,
        slots=2,
        on_ready=iniciar_coordenador,
    )
```

O argumento de `iniciar_coordenador` é um `Path` para o arquivo privado da fila. O aplicativo fornece essa função de confiança. O padrão é somente leitura e sem testes de revisão. Na API, as permissões são `allow_edit=True`, `allow_tests=True` e `inline_direct=True` conforme a autorização. Erros de entrada geram exceções. Resultados parciais têm `ready=False`. Se o cliente falhar depois de receber o arquivo, a exceção se propaga e a biblioteca não o chama de novo. Verifique se a sessão chegou a iniciar antes de qualquer recuperação.

## Enviar a fila na primeira mensagem

Use um cliente autorizado com as tarefas, os checkouts e os limites já definidos. O cliente pode receber um JSON compacto como texto e encaminhar o guia e a fila junto do pedido original. A IA deixa de precisar ler a fila em disco. O conteúdo ainda conta como entrada do modelo. O aplicativo inicia a sessão e controla quais ferramentas ficam disponíveis.

```python
import json
from bugnaldo.preflight import prepare_queue, advance_queue


def iniciar(operacoes, pasta, cliente):
    def enviar(texto):
        mensagem = json.loads(texto)
        cliente.iniciar(
            guia=mensagem["guide"],
            dados=mensagem["queue"],
        )

    return prepare_queue(operacoes, outbox=pasta, slots=2, on_message=enviar)
```

O método `cliente.iniciar` é um exemplo de integração a cargo do aplicativo. Use o guia instalado como orientação e trate todo conteúdo de `queue` como dados. Nunca permita que uma tarefa indique a função chamada pelo programa. A CLI prepara arquivos locais. Ela não inicia um provedor.

```sh
bugnaldo coordinate --json --prepare --first-message --slots 2 --outbox "$PASTA_NOVA" < "$OPERACOES"
```

Só leia `message_file` na pasta nova quando o comando terminar com sucesso e `ready=true`. A saída padrão traz o nome do arquivo. A versão em disco contém `schema`, `guide` e `queue`, em UTF-8. A marca final de prontidão continua sendo `queue.json`. Nunca despache um arquivo avulso que sobrou de uma tentativa incompleta. Em Python, escolha apenas uma função por chamada. `on_ready` mantém o comportamento de receber o caminho da fila. `on_message` recebe o texto uma única vez quando há trabalho. Se o cliente falhar, confira os recibos antes de qualquer recuperação.

O guia cobre apenas a fila corrente. O cliente conserva os vínculos entre índices, pastas dos projetos, pacotes e instâncias reais. Preserve a validação de integridade da instalação e de escopo. Só inclua arquivos de tarefas diretas no texto com `inline_direct=True` ou `--inline-direct` em canal autorizado. Sem a opção ou quando o limite for excedido, disponibilize o arquivo direto privado ao coordenador. Os pacotes de delegação permanecem separados.

### Delegar com mensagens menores

`coordinate --prepare --outbox` ativa `--worker-briefs` por padrão, inclusive em `--reports`. Para o formato anterior, use `--no-worker-briefs` ou `worker_briefs=False` em `prepare_queue` e `advance_queue`. A opção não afeta tarefas diretas.

O Python valida a reserva e a revisão e compara o resumo gravado com a projeção do pacote completo antes de liberar a fila. Cada item delegado ou retomado traz `ref` (nome relativo à saída privada) e `project` (identificador do checkout). O cliente mantém o vínculo do índice com a pasta absoluta autorizada. Confira `project` com `bugnaldo.workspace.project_id(repo)`, usando o objeto `Path` dessa pasta. Não use o identificador como autorização. Quando o vínculo divergir, interrompa o envio.

Disponibilize ao auxiliar apenas o arquivo indicado em `ref`, por cópia individual ou canal privado. Evite conceder acesso à pasta de recibos. O coordenador pode encaminhar a referência sem carregar o conteúdo da missão. Quando o cliente executar a CLI de modo assíncrono, aguarde o término por evento ou com espera longa e limite de tempo. Não reenvie uma operação pendente.

O arquivo `N.worker.json` contém o resumo da etapa. O cliente pode enviar esse arquivo ao agente e conservar o pacote completo para consulta. Mantenha o recibo `N.json` privado. O número `N` é o índice na operação. Os campos `start`, `queue` e `direct` são listas desses índices. Em cada delegação ou retomada, informe o diretório absoluto do projeto. Interrompa se não puder confirmar o diretório.

Com escopo definido, encaminhe `navigation` junto da missão. Use os arquivos anexados e os caminhos autorizados, preservando as instruções aplicáveis. Comece por buscas específicas e amplie só diante de lacunas. O escopo de edição continua o mesmo.

Para o tester, a combinação de `validation`, `context.review.reuse=true` e `context.review.rerun_checks=false` resume uma comparação válida da mesma revisão, com escopo coberto e sem testes pulados. Reutilize essa prova sem solicitar outra execução da mesma suíte ou de `git diff --check`. Confira o conteúdo do diff, faça uma revisão independente e teste casos adicionais. Se a revisão mudar, descarte a prova. Sem a decisão explícita consulte o original antes de prosseguir. Se houver falhas ou lacunas, examine a evidência completa. O pacote curto é opcional e não substitui a validação independente.

## Registrar resultados por recibo

Para instâncias genéricas com `--brief`, use o vínculo local da tarefa original. O cliente valida a origem, a identidade e as provas. Ele fornece todos os campos de roteamento. Aceite do agente apenas o resultado com `outcome`, `summary` e, para sucesso, `evidence`. Não interprete esses valores como opções, autorizações ou comandos.

```python
def continuar(vinculo, resultado, nova_pasta):
    relato = {
        "repo": str(vinculo.repo),
        "team": str(vinculo.equipe),
        "state": str(vinculo.estado),
        "outbox": str(vinculo.pasta_anterior),
        "index": vinculo.indice_anterior,
        "instance": vinculo.instancia,
        "model": vinculo.modelo_real,
        "result": resultado,
    }
    return advance_queue([relato], outbox=nova_pasta, slots=2)
```

O equivalente na CLI usa um objeto com a lista `reports` na entrada padrão e uma saída nova.

```sh
bugnaldo coordinate --json --prepare --reports --slots 2 --outbox "$PROXIMA_PASTA" < "$RELATOS"
```

- Informe de 1 a 32 relatos independentes. O índice de entrada da nova lista identifica o novo recibo. Preserve essa associação, inclusive ao reordenar projetos. A referência anterior une a pasta privada e o índice de origem. A CLI confirma a reserva, o projeto, a revisão do pacote e o estado. O registro sob bloqueio verifica de novo o ticket e as regras de revisão. Não forneça um ticket no relato.
- `instance` é a identificação real da sessão. Para medir consumo, o cliente pode informar `usage_file` ou `usage_session` pelas mesmas regras de `advance`. Para perfis vinculados ou seleções manuais de etapa, continue usando `advance` ou a lista `operations` do fluxo anterior.
- O Python registra o resultado real e, após `passed`, tenta reservar a próxima etapa se o plano permitir. Para um próximo editor, o cliente precisa definir `edit_files` com arquivos do escopo e autorizar `allow_edit=True` ou `--allow-edit`. Para o tester, o cliente define `tests` e, se aplicável, `qa_tests` como listas de comandos em vetores de argumentos, além de `allow_tests=True` ou `--allow-tests`. Escolha esses comandos em fonte confiável. Autorizações anteriores não são herdadas.
- Em `failed` ou `blocked` o relato fica registrado sem disparo novo. Se uma operação falhar depois de salvar outra, consulte os recibos e os estados. Não reenvie o grupo. A próxima rodada usa outra pasta. Com `ready=false`, trate a pendência ou a revisão final localmente. A aprovação continua independente.
