<p align="center">
  <img src="assets/seu-bugnaldo.png" width="152" alt="Seu Bugnaldo de boné laranja, dando um joinha atrás do notebook">
</p>

<h1 align="center">Seu Bugnaldo</h1>

<p align="center"><strong>Português</strong> · <a href="README.en.md" lang="en">English</a></p>

<p align="center"><strong>Coordene agentes de IA, acompanhe o uso de tokens e saiba qual revisão passou nos testes.</strong></p>

<p align="center">
  <a href="#comece-aqui">Comece aqui</a> ·
  <a href="#controle-de-tokens">Controle de tokens</a> ·
  <a href="#demonstração">Demonstração</a> ·
  <a href="#guias">Guias</a> ·
  <a href="docs/guia.md">Guia da CLI</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

O **Seu Bugnaldo** é uma CLI em Python que funciona com agentes de desenvolvimento capazes de executar comandos no terminal e ler JSON. Você define as regras do projeto e quem pode consultar cada documento. O Bugnaldo prepara o contexto de cada papel e registra os resultados.

A ideia é **evitar gastar tokens com trabalho repetido**. Por exemplo, o tester pode revisar a correção de estoque com os resultados da suíte em mãos. Se o código mudar, o Bugnaldo sinaliza que aquela prova perdeu a validade.

![Simulação no terminal. O Bugnaldo pergunta sobre o estoque, propõe quatro papéis e o Codex delega a correção ao dev e os dois testes ao tester.](assets/bugnaldo-pt.gif)

*Simulação da conversa no Codex. [Execute o exemplo local sem IA](#demonstração).*

## Comece aqui

Você precisa de Linux, Python 3.11+, Git e [uv](https://docs.astral.sh/uv/). Na raiz do projeto, instale a CLI e confira o que ela encontrou.

```sh
uv tool install --link-mode copy git+https://github.com/vncs2012/seu-bugnaldo.git
bugnaldo inspect --repo . --json
```

### Use com seu agente de IA

A inspeção identifica tecnologias, lista documentos e sugere testes. Para que seu agente faça essa leitura e proponha um time, abra o projeto na sua ferramenta de IA e envie este pedido.

```text
Execute bugnaldo inspect --repo . --json e use o resultado para propor
um time para este projeto. Pergunte quais regras e documentos cada papel
pode consultar. Aguarde minha aprovação antes de alterar arquivos.
```

Para dividir o trabalho entre vários agentes, sua ferramenta precisa delegar tarefas diretamente ou por meio de um adaptador. No [fluxo pela CLI](docs/orquestracao.md), o coordenador usa `bugnaldo run dispatch --json` para reservar uma etapa, guarda o `ticket` e envia apenas o `packet` ao agente. Depois, registra o resultado e as evidências com `bugnaldo run report`.

### Integração com o Codex

A versão 1.0.0 busca perfis automaticamente nos catálogos do Codex. Se você usa o Codex, instale a skill no projeto e confira a instalação.

```sh
bugnaldo install
bugnaldo doctor --project
```

Abra o projeto no Codex e envie este pedido.

```text
$seu-bugnaldo Conheça este projeto e aproveite os agentes que já tenho.
Pergunte quais regras e documentos cada papel pode consultar.
Mostre o time proposto antes de alterar qualquer arquivo.
```

**O que esperar** · A entrevista ajuda a identificar quais papéis faltam. Você pode revisar a proposta e escolher as fontes de cada agente. A instalação da skill preserva os agentes existentes.

Quer experimentar sem instalar nada? [Rode a demonstração local](#demonstração).

<details>
<summary><strong>Skill do Codex · instalação global, atualização e remoção</strong></summary>

Se o terminal não encontrar `bugnaldo`, adicione a pasta de executáveis do uv ao `PATH` usado pelo Codex. Se a skill ainda não aparecer, reinicie o cliente.

A pasta `.agents/skills/seu-bugnaldo-publico/` mantém o nome original por compatibilidade. A chamada é `$seu-bugnaldo`. Confira os arquivos antes de incluí-los no Git.

Se instalou a CLI pelo uv a partir do GitHub, atualize as duas partes na raiz do projeto.

```sh
uv tool install --reinstall --link-mode copy git+https://github.com/vncs2012/seu-bugnaldo.git
bugnaldo update
```

| Objetivo | Comando |
| --- | --- |
| Ver a prévia sem gravar | `bugnaldo install --dry-run` |
| Escolher outro projeto | `bugnaldo install --project --repo /caminho/do/projeto` |
| Instalar para seu usuário em `~/.agents/skills/` | `bugnaldo install --global` |
| Conferir os arquivos instalados | `bugnaldo doctor --project` |
| Sincronizar a skill com a CLI já atualizada | `bugnaldo update` |
| Remover só a skill gerenciada | `bugnaldo uninstall` |

Escolha um escopo para evitar duplicatas. Para o perfil pessoal, use `--global` também ao conferir, atualizar ou remover. As operações de escrita aceitam `--dry-run`. O instalador recusa colisões, links e alterações manuais nos arquivos gerenciados. `team apply` continua reservado aos catálogos de laboratório.

</details>

## Controle de tokens

Antes de delegar, peça um plano ao seu agente. Se usar a skill do Codex, comece o pedido com `$seu-bugnaldo`.

```text
Use a equipe aprovada. Planeje a correção do cancelamento
em estoque.py. Só reponha estoque se já houve baixa.
Mostre quem precisa participar, quais notas cada papel pode consultar
e quais testes precisamos executar. Aguarde minha aprovação para editar.
```

| Onde há trabalho repetido | Como o Bugnaldo ajuda |
| --- | --- |
| Reenviar documentos inteiros | [`--auto-context`](docs/otimizacao.md) compara as notas autorizadas com trechos relevantes e mostra o tamanho em bytes. |
| Repetir instruções ao delegar | [`--worker-brief`](docs/economia.md#entrevista-e-tarefa-individual) encurta a mensagem de uma tarefa individual e mantém escopo, critérios e alertas. |
| Rodar a mesma suíte sem mudança no código | O [tester independente](docs/tester.md) pode reaproveitar uma comparação válida da mesma revisão. Ele ainda examina o diff e os critérios de aceite. |
| Convocar o time inteiro para uma correção pequena | [`--mode auto`](docs/modos.md) considera risco, escopo e papéis obrigatórios. Você também pode definir um [orçamento por tarefa](docs/previsao.md). |

**Como saber se houve economia?** Compare tarefas equivalentes, incluindo o orquestrador, agentes e retrabalho. Uma mensagem menor pode custar menos em uma etapa e a coordenação pode consumir mais no conjunto. [Como medir o fluxo completo](docs/economia.md#medir-no-cliente) · [Como interpretar custos e medições incompletas](docs/consumo.md)

<details>
<summary><strong>Resultados do exemplo de estoque com o Codex</strong></summary>

Em cinco pares por cenário, o Codex com e sem Bugnaldo delegou a um desenvolvedor e a um tester independentes. As 20 execuções produziram o mesmo diff e passaram pelos mesmos testes. O Bugnaldo reaproveitou a comparação de testes nas dez tarefas, mas consumiu mais tokens em média.

| Média de entrada sem cache + saída | Codex puro | Com Bugnaldo |
| --- | ---: | ---: |
| Primeiro uso, com entrevista e montagem do time | 46.615 | 58.730 |
| Uso recorrente, com a equipe salva em uma nova conversa | 37.279 | 45.334 |

Medição local com Codex CLI 0.180.0 e GPT-6.3 Astra Medium. Inclui as revisões automáticas de permissões do cliente. O cache do provedor variou. Uma tentativa interrompida antes da delegação ficou fora dos pares completos e consumiu mais 18.267 tokens nessa métrica. O teste cobre uma correção pequena e repetida. Esses contadores não indicam o valor cobrado.

</details>

## Demonstração

> Um cliente cancelou um pedido de três unidades. O sistema devolveu os itens ao estoque, mas a loja ainda não tinha dado baixa. Como evitar que o saldo suba de quatro para sete?

Rode o [exemplo de cancelamento](examples/orquestracao.py) em uma pasta de sua escolha. Ele simula os agentes e executa testes reais em uma loja temporária. Basta ter Git e Python 3.11+ no Linux. Nenhuma conta de IA é necessária.

```sh
git clone https://github.com/vncs2012/seu-bugnaldo.git
cd seu-bugnaldo
python3 -B examples/orquestracao.py
```

O saldo começa em quatro nos dois testes. A saída final mostra os casos com e sem baixa, nessa ordem.

```text
Saldo com e sem baixa · antes [7 7] · depois [7 4]
Etapas da mesma revisão · dev → tester
Alteração posterior detectada · relatos anteriores invalidados.
```

Para conferir o efeito da compactação, procure a linha `Mesmo turno`. Ela compara a resposta completa da entrevista com a versão compacta em **bytes de JSON**. Para medir a economia de tokens, use os contadores da sua ferramenta de IA para a tarefa inteira.

**O que mudou?** Se a loja já tinha dado baixa, o saldo volta a sete. Se não, fica em quatro. Depois dos testes, o exemplo edita o arquivo de novo. O Bugnaldo detecta a mudança e invalida os relatos da revisão anterior.

<details>
<summary><strong>Monte o time da loja no terminal e ensine o termo “desfazer venda”</strong></summary>

Continue na raiz do clone criado na demonstração. Os passos abaixo usam uma equipe e um catálogo temporários.

### Instale a CLI em um ambiente separado

Na raiz do clone, com o [uv](https://docs.astral.sh/uv/) disponível, rode os comandos abaixo. Continue no mesmo terminal para os próximos exemplos.

```sh
uv venv --python python3 .venv
uv pip install --link-mode copy --python .venv/bin/python .
. .venv/bin/activate
bugnaldo doctor
bugnaldo self-test
```

O modo de cópia evita que o instalador crie links físicos para os arquivos da skill, que a CLI recusa por segurança. O `doctor` verifica os recursos locais. O `self-test` simula a entrevista, a execução e a reversão dos perfis em uma pasta temporária. Os 220 tokens exibidos são fictícios.

Para testar sem instalar, use `python3 -B -m bugnaldo self-test`.

**Já usa a 1.0.0?** A versão do pacote continua a mesma. Depois de atualizar o clone, reinstale no ambiente escolhido com `uv pip install --reinstall-package seu-bugnaldo --link-mode copy --python .venv/bin/python .`. Depois use `bugnaldo install` para a primeira instalação da skill ou `bugnaldo update` para atualizar uma cópia gerenciada.

### Monte seu primeiro time

Use a [loja de exemplo](examples/store/) e um catálogo vazio. O plano abaixo permite ver como o risco da tarefa influencia a equipe antes de executar qualquer agente.

```sh
LAB="$(mktemp -d)"
REPO="$PWD/examples/store"
mkdir "$LAB/origem"

bugnaldo inspect --repo "$REPO"
bugnaldo init --repo "$REPO" --codex-home "$LAB/origem" \
  --strategy quick --out "$LAB/time.json"
bugnaldo plan --repo "$REPO" --team "$LAB/time.json" \
  --task "Corrigir a permissão de consulta de pedidos" \
  --accept "Cada loja vê apenas os próprios pedidos"
```

A mudança de permissão recebe risco alto. O plano propõe desenvolvimento, testes técnicos, QA funcional e revisão independente. Se houver uma pendência de disponibilidade, confirme se o perfil está acessível na sessão da sua ferramenta de IA.

### Personalize o time pela entrevista

Na entrevista abaixo, use estas respostas para reproduzir o exemplo. Você pode trocar qualquer uma delas ao montar a sua equipe.

| Pergunta | Resposta de exemplo |
| --- | --- |
| O que o projeto faz? | Loja de artesanato |
| Qual regra os agentes devem seguir? | Devolver estoque só quando houve baixa |
| Que nota podem consultar? | `docs/pedidos.md` |
| Quem pode ler a nota? | `dev,qa` |
| Como montar a equipe? | `completar` |
| Qual nível de validação? | `equilibrado` |
| Quem deve participar de toda tarefa? | `nenhum` |

```sh
bugnaldo init --repo "$REPO" --codex-home "$LAB/origem" \
  --strategy guided --draft "$LAB/rascunho.json" --out "$LAB/equipe.json"
bugnaldo team preview --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/equipe.json" --dest "$LAB/catalogo"
```

Se precisar interromper, digite `/pausa` e depois retome o `init` com `--resume`. Execute a prévia só depois que a equipe estiver salva. A prévia mostra os arquivos propostos. Para aplicar e reverter os perfis em um catálogo isolado, siga o [guia da CLI](docs/guia.md).

Para usar seu próprio projeto, defina `REPO` com o caminho da raiz do checkout e omita `--codex-home` para consultar o catálogo padrão do Codex. Use `bugnaldo discover --repo "$REPO" --kind agent` para listar os perfis encontrados nesse catálogo e no projeto. Guarde a equipe, os rascunhos e o estado em uma pasta privada e persistente fora do projeto. Esses arquivos podem conter regras internas em texto claro.

### Ensine o vocabulário da equipe

Se a equipe chama o cancelamento de “desfazer venda”, associe a expressão à linha 4 da [nota de pedidos](examples/store/docs/pedidos.md). O exemplo usa a proposta da entrevista e salva uma cópia com o novo vocabulário para o papel `dev`.

```sh
bugnaldo team refine --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/equipe.json" --role dev --note docs/pedidos.md \
  --vocabulary "4:desfazer venda" --out "$LAB/vocab.json"
bugnaldo search --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/vocab.json" --role dev --query "Como desfazer uma venda?"
```

A busca local retorna o parágrafo que contém a regra. A expressão não amplia as permissões de leitura. Se a nota mudar, confirme a referência de novo. Veja [como cadastrar termos durante a entrevista](docs/conhecimento.md#reutilizar-expressões-da-entrevista).

</details>

<details>
<summary><strong>Como o Python prepara a fila e a ferramenta de IA delega tarefas</strong></summary>

- **Em clientes com delegação**, use a [fila em JSON](docs/coordenacao.md) para encaminhar cada tarefa a um agente disponível e conferir o resultado antes de avançar.
- **Na conversa com o Codex**, a [skill](bugnaldo/skill/SKILL.md) orienta a entrevista e a delegação. O cliente confirma os perfis disponíveis, entrega a cada agente o seu pacote e confere as evidências.
- **Com o Codex no terminal**, o [adaptador do Codex CLI](docs/codex-exec.md) pode chamar `codex exec` com autorização explícita. Essa execução usa a conta configurada e pode consumir sua cota. Os comandos de planejamento acima funcionam sem conta de IA.

### Fila, contexto e QA

| Quando | O que usar |
| --- | --- |
| Há várias tarefas independentes | [`coordinate --prepare`](docs/coordenacao.md#preparar-no-python-antes-de-iniciar-o-coordenador) confere revisões e vagas. Só inicie o coordenador se `ready` for verdadeiro. |
| O cliente pode enviar a fila na primeira mensagem | [`--first-message`](docs/coordenacao.md#enviar-a-fila-na-primeira-mensagem) prepara o guia e a fila. [`--reports`](docs/coordenacao.md#registrar-resultados-por-recibo) registra os resultados com recibos locais. |
| Vários agentes precisam de instruções curtas na fila | [`--worker-briefs`](docs/coordenacao.md#delegar-com-mensagens-menores) — Ativo por padrão com `--prepare`. A fila indica o resumo individual. O pacote completo fica disponível para auditoria. Orienta buscas pelo escopo e o reuso de testes válidos na mesma revisão. |
| A mudança é simples e de baixo risco | [`--direct`](docs/coordenacao.md#execução-econômica-pelo-coordenador) permite ao coordenador editar e testar quando o escopo está autorizado e o plano permite. |
| Já existem evidências de testes | O [tester](docs/tester.md) pode reutilizar comparações válidas da mesma revisão. [`--reuse-qa`](docs/coordenacao.md#retomar-o-qa) permite retomar a sessão de QA e [`--adaptive-qa`](docs/coordenacao.md#qa-adaptativo-opcional) aceita testes funcionais em casos elegíveis. |

O cliente decide quando delegar e confere a entrega. Em cada delegação ou retomada, confirme o diretório absoluto do projeto. Guarde os recibos fora da conversa e compartilhe apenas o pacote autorizado para aquele papel.

</details>

## Guias

| Quero… | Por onde começar |
| --- | --- |
| Aproveitar meus perfis e ajustar o QA | [Ajuste de equipe](docs/ajuste-de-equipe.md) · [Equipe personalizada](examples/team.json) |
| Selecionar notas e reaproveitar descobertas | [Conhecimento](docs/conhecimento.md) · [Contexto por papel](docs/otimizacao.md) · [Memória aprovada](docs/memoria.md) |
| Escolher modelos e estimar um orçamento | [Modelos](docs/modelos.md) · [Previsão por tarefa](docs/previsao.md) |
| Ajustar o fluxo ao risco | [Modos de execução](docs/modos.md) · [Validação técnica](docs/tester.md) |
| Dividir tarefas e detectar conflitos | [Worktrees e lotes](docs/lotes.md) · [Exemplo em Python](examples/paralelo.py) |
| Testar mudanças juntas e revisar um patch | [Integração e retrabalho](docs/integracao.md) · [Entrega assistida](docs/entrega.md) |

### Desenvolvimento

Os testes combinados exigem Git, Linux com Landlock e uma versão compatível de `/usr/bin/setpriv`. Para rodar a suíte local com projetos fictícios, use `python3 -B -m unittest discover -q` na raiz do clone.

[Arquitetura e próximos passos](docs/roadmap.md) · [Exemplos](examples/) · **1.0.0** · [Apache License 2.0](LICENSE)
