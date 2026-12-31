<p align="center">
  <img src="assets/seu-bugnaldo.png" width="240" alt="Seu Bugnaldo de boné laranja, dando um joinha atrás do notebook">
</p>

<h1 align="center">Seu Bugnaldo</h1>

<p align="center"><strong>Português</strong> · <a href="README.en.md" lang="en">English</a></p>

<p align="center">Monte uma equipe de agentes para o seu projeto e coordene o trabalho pelo Codex.</p>

<p align="center">
  <strong>1.0.0</strong> · <a href="LICENSE">Apache 2.0</a> · Python 3.11+ · Linux ·
  <a href="docs/guia.md">Guia da CLI</a> ·
  <a href="docs/orquestracao.md">Uso com o Codex</a> ·
  <a href="examples/">Exemplos</a>
</p>

> “Quando alguém cancela um pedido, a loja está devolvendo estoque até quando não houve baixa. Corrija isso e teste os dois casos.”

O **Codex** interpreta o pedido, chama os agentes e avalia as evidências. O **Bugnaldo** é uma ferramenta de linha de comando em Python. Ele prepara o contexto de cada agente, controla a ordem das etapas e registra qual revisão foi testada. Se o código mudar depois da validação, o Bugnaldo sinaliza quais resultados perderam a validade.

Você pode aproveitar agentes que já usa, criar os papéis que faltam e escolher quem recebe cada nota do projeto. A CLI funciona sem servidor permanente, MCP ou ECC.

## Instale a skill no Codex

Com [uv](https://docs.astral.sh/uv/), Git e Python 3.11+ no Linux, abra a raiz do **projeto em que você quer usar o Bugnaldo**. Se já instalou a CLI pelo clone, basta o segundo comando.

```sh
uv tool install --link-mode copy git+https://github.com/vncs2012/seu-bugnaldo.git
bugnaldo install
```

Mantenha `bugnaldo` no `PATH` do Codex. Se o terminal não encontrar a CLI, siga a orientação do uv para adicionar a pasta de executáveis ao `PATH` e reabra o terminal.

No Codex, digite **`$seu-bugnaldo`** e peça “Conheça este projeto e monte meu time”. Se a skill não aparecer, reinicie o cliente. A instalação copia a skill e seus guias para `.agents/skills/seu-bugnaldo-publico/`. Os arquivos ficam visíveis ao Git. Confira antes de incluí-los em um commit. Os agentes existentes e a configuração do Codex ficam intactos.

Se já instalou a versão anterior, atualize a CLI e execute `bugnaldo update` no projeto ou `bugnaldo update --global` no perfil pessoal. A pasta original é mantida para evitar uma segunda cópia.

| Objetivo | Comando |
| --- | --- |
| Ver a prévia sem gravar | `bugnaldo install --dry-run` |
| Escolher outro projeto | `bugnaldo install --project --repo /caminho/do/projeto` |
| Instalar para seu usuário em `~/.agents/skills/` | `bugnaldo install --global` |
| Conferir os arquivos instalados | `bugnaldo doctor --project` |
| Sincronizar a skill com a CLI já atualizada | `bugnaldo update` |
| Remover só a skill gerenciada | `bugnaldo uninstall` |

Escolha um escopo para evitar duplicatas. Para o perfil pessoal, use `--global` também ao conferir, atualizar ou remover. As operações de escrita aceitam `--dry-run`. O instalador recusa colisões, links e alterações manuais nos arquivos gerenciados. `team apply` continua reservado aos catálogos de laboratório.

## Veja a correção de estoque sem usar IA

Com Git e Python 3.11 ou superior, execute no Linux. A demonstração usa apenas a biblioteca padrão do Python.

```sh
git clone https://github.com/vncs2012/seu-bugnaldo.git
cd seu-bugnaldo
python3 -B examples/orquestracao.py
```

O exemplo simula os agentes e executa testes reais em uma loja temporária. Nos dois casos, o saldo no momento do cancelamento é de quatro unidades e o pedido é de três.

| Situação | Antes da correção | Depois da correção |
| --- | ---: | ---: |
| A loja já tinha descontado as três unidades | 7 | 7 |
| A loja ainda não tinha descontado nada | 7 | 4 |

No fim, o exemplo altera o código outra vez para mostrar por que os resultados anteriores já não bastam.

## Instale a CLI em um ambiente separado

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

## Monte seu primeiro time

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

A mudança de permissão recebe risco alto. O plano propõe desenvolvimento, testes técnicos, QA funcional e revisão independente. Uma pendência de disponibilidade significa que o Codex ainda precisa confirmar o perfil na sessão.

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

Para usar seu próprio projeto, defina `REPO` com o caminho da raiz do checkout e omita `--codex-home` para consultar o catálogo padrão. Use `bugnaldo discover --repo "$REPO" --kind agent` para listar os agentes existentes. Guarde a equipe, os rascunhos e o estado em uma pasta privada e persistente fora do projeto. Esses arquivos podem conter regras internas em texto claro.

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

## Passe do plano à execução

- **Na conversa com o Codex**, a [skill](bugnaldo/skill/SKILL.md) orienta a entrevista e a delegação. O cliente confirma os perfis disponíveis, entrega a cada agente o seu pacote e confere as evidências. Veja [como coordenar uma tarefa](docs/coordenacao.md).
- **Pelo terminal**, o [adaptador do Codex CLI](docs/codex-exec.md) pode chamar `codex exec` com autorização explícita. Essa execução usa a conta configurada e pode consumir sua cota. Os comandos de planejamento acima funcionam sem conta de IA.

### O que o Python pode adiantar

| Quando | O que usar |
| --- | --- |
| Há várias tarefas independentes | [`coordinate --prepare`](docs/coordenacao.md#preparar-no-python-antes-de-iniciar-o-coordenador) confere revisões e vagas. Só inicie o coordenador se `ready` for verdadeiro. |
| O cliente pode enviar a fila na primeira mensagem | [`--first-message`](docs/coordenacao.md#enviar-a-fila-na-primeira-mensagem) prepara o guia e a fila. [`--reports`](docs/coordenacao.md#registrar-resultados-por-recibo) registra os resultados com recibos locais. |
| Um agente precisa de uma missão curta | [`--worker-briefs`](docs/coordenacao.md#delegar-com-mensagens-menores) gera uma versão compacta por delegação. O pacote completo fica disponível para consulta. |
| A mudança é simples e de baixo risco | [`--direct`](docs/coordenacao.md#execução-econômica-pelo-coordenador) permite ao coordenador editar e testar quando o escopo está autorizado e o plano permite. |
| Já existem evidências de testes | O [tester](docs/tester.md) pode reutilizar comparações válidas da mesma revisão. [`--reuse-qa`](docs/coordenacao.md#retomar-o-qa) permite retomar a sessão de QA e [`--adaptive-qa`](docs/coordenacao.md#qa-adaptativo-opcional) aceita testes funcionais em casos elegíveis. |

O cliente decide quando delegar e confere a entrega. Em cada delegação ou retomada, confirme o diretório absoluto do projeto. Guarde os recibos fora da conversa e compartilhe apenas o pacote autorizado para aquele papel.

## Como avaliar o consumo de tokens

O Bugnaldo seleciona trechos por tarefa e papel. Uma mensagem menor pode economizar contexto, mas a coordenação e o retrabalho também consomem tokens. Para comparar com o Codex puro, use os mesmos critérios de aceite e inclua o orquestrador, os agentes e as novas tentativas. Confira a cobertura das medições antes de comparar totais.

Consulte [como medir chamadas e cache](docs/economia.md) e [como interpretar tokens e custos](docs/consumo.md). A economia varia conforme a tarefa.

## Guias e exemplos

| Quero… | Por onde começar |
| --- | --- |
| Aproveitar meus perfis e ajustar o QA | [Ajuste de equipe](docs/ajuste-de-equipe.md) · [Equipe personalizada](examples/team.json) |
| Selecionar notas e reaproveitar descobertas | [Conhecimento](docs/conhecimento.md) · [Contexto por papel](docs/otimizacao.md) · [Memória aprovada](docs/memoria.md) |
| Escolher modelos e estimar um orçamento | [Modelos](docs/modelos.md) · [Previsão por tarefa](docs/previsao.md) |
| Ajustar o fluxo ao risco | [Modos de execução](docs/modos.md) · [Validação técnica](docs/tester.md) |
| Dividir tarefas e detectar conflitos | [Worktrees e lotes](docs/lotes.md) · [Exemplo em Python](examples/paralelo.py) |
| Testar mudanças juntas e revisar um patch | [Integração e retrabalho](docs/integracao.md) · [Entrega assistida](docs/entrega.md) |

Os testes combinados exigem Git, Linux com Landlock e uma versão compatível de `/usr/bin/setpriv`. Para rodar a suíte local com projetos fictícios, use `python3 -B -m unittest discover -q` na raiz do clone.

## Estado do projeto

A versão **1.0.0** é instalada a partir deste repositório. O MCP Premium é uma extensão opcional planejada, com instalação e uso gratuitos previstos. Consulte a [arquitetura e os próximos passos](docs/roadmap.md).

## Licença

[Apache License 2.0](LICENSE).
