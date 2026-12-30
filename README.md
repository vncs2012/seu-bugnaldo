<p align="center">
  <img src="assets/seu-bugnaldo.png" width="240" alt="Seu Bugnaldo de boné laranja, dando um joinha atrás do notebook">
</p>

<h1 align="center">Seu Bugnaldo</h1>

<p align="center">Monte uma equipe de agentes para o seu projeto e coordene o trabalho pelo Codex.</p>

<p align="center">
  <strong>1.0.0</strong> · Python 3.11+ · Linux ·
  <a href="docs/guia.md">Guia da CLI</a> ·
  <a href="docs/orquestracao.md">Uso com o Codex</a> ·
  <a href="examples/">Exemplos</a>
</p>

> “Quando alguém cancela um pedido, a loja está devolvendo estoque até quando não houve baixa. Corrija isso e teste os dois casos.”

O **Codex** interpreta o pedido, chama os agentes e avalia as evidências. O **Bugnaldo** é uma ferramenta de linha de comando em Python. Ele prepara o contexto de cada agente, controla a ordem das etapas e registra qual revisão foi testada. Se o código mudar depois da validação, o Bugnaldo sinaliza quais resultados perderam a validade.

Você pode aproveitar agentes que já usa, criar os papéis que faltam e escolher quem recebe cada nota do projeto. A CLI funciona sem servidor permanente, MCP ou ECC.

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

Para incluir regras de negócio e documentos, crie uma segunda proposta. Experimente informar a nota `docs/pedidos.md` e permitir a leitura pelo desenvolvimento e pelo QA.

```sh
bugnaldo init --repo "$REPO" --codex-home "$LAB/origem" \
  --strategy guided --draft "$LAB/rascunho.json" --out "$LAB/equipe.json"
bugnaldo team preview --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/equipe.json" --dest "$LAB/catalogo"
```

Se precisar interromper, digite `/pausa` e depois retome o `init` com `--resume`. Execute a prévia só depois que a equipe estiver salva. A prévia mostra os arquivos propostos. Para aplicar e reverter os perfis em um catálogo isolado, siga o [guia da CLI](docs/guia.md).

Para usar seu próprio projeto, defina `REPO` com o caminho da raiz do checkout e omita `--codex-home` para consultar o catálogo padrão. Use `bugnaldo discover --repo "$REPO" --kind agent` para listar os agentes existentes. Guarde a equipe, os rascunhos e o estado em uma pasta privada e persistente fora do projeto. Esses arquivos podem conter regras internas em texto claro.

## Passe do plano à execução

- **Na conversa com o Codex**, a [skill](bugnaldo/skill/SKILL.md) orienta a entrevista e a delegação. O cliente confirma os perfis disponíveis, entrega a cada agente o seu pacote e confere as evidências. Veja [como coordenar uma tarefa](docs/coordenacao.md).
- **Pelo terminal**, o [adaptador do Codex CLI](docs/codex-exec.md) pode chamar `codex exec` com autorização explícita. Essa execução usa a conta configurada e pode consumir sua cota. Os comandos de planejamento acima funcionam sem conta de IA.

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

O desenvolvimento está em pausa na versão **1.0.0**. A instalação é feita a partir deste repositório. O MCP Premium é uma extensão opcional planejada, com instalação e uso gratuitos previstos. Consulte a [arquitetura e os próximos passos](docs/roadmap.md).

A licença de distribuição ainda está pendente de definição pelo titular.
