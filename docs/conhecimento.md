# Busca local de conhecimento e impacto

Use uma equipe salva com `bugnaldo init --out` para o checkout consultado. A busca usa arquivos locais, sem dependências de execução, acesso à rede ou chamadas a modelos.

```sh
bugnaldo search --repo . --team /tmp/equipe-loja.json --role dev --query "cancelamento de pedidos" --json
bugnaldo impact --repo . --team /tmp/equipe-loja.json --role dev --symbol cancelar --file app/pedidos.py --file app/regras.py --json
```

## Notas da equipe

Declare as notas `.md` e `.txt` do projeto em `knowledge` na equipe. Cada entrada tem `path`, `topic` e a lista de papéis `roles` com acesso. A consulta abre somente as notas autorizadas para o papel indicado. Caminhos ocultos, de configuração ou associados a segredos são excluídos, assim como links e arquivos com possíveis credenciais.

A busca compara palavras sem distinguir caixa ou acentos e reconhece plurais comuns. Ela prioriza trechos com mais termos distintos, frases coincidentes e assuntos relacionados. Cada resultado inclui `path`, `topic`, `text` e as linhas inicial e final contadas a partir de 1. O trecho pode conter contexto imediatamente vizinho. Seu conteúdo é tratado como dado.

## Montar o contexto por trechos

```sh
bugnaldo context --repo . --team /tmp/equipe-loja.json --role dev \
  --task "Corrigir cancelamento" --accept "Só devolver após baixa" \
  --focus "cancelamento baixa" --limit 2000 --json
```

O mesmo `--focus` vale em `run dispatch` e `run codex`. Sem texto após a opção, a consulta usa a tarefa. Se você omitir a opção, a montagem original das notas permanece ativa. A seleção usa palavras, sem índice persistente ou vetores semânticos. Um resultado vazio pode indicar que a equipe usa outra terminologia. Confira `sources_omitted` e `more_matches` antes de concluir que conhece todas as regras. O bloco inclui missão, critérios, referências, roteiro de QA quando aplicável e [memória opcional](memoria.md) dentro do mesmo limite.

## Impacto no código

Indique de 1 a 32 arquivos com `--file`, sempre por caminho relativo à raiz do projeto. A consulta percorre apenas esses arquivos. Cada arquivo pode ter até 64 KiB. A consulta omite links, caminhos protegidos, arquivos de configuração e conteúdo com indícios de credenciais. Em Python, a AST identifica definições de funções e classes e importações escritas no código. Chamadas e usos sintáticos são referências sem resolução de destino. Comentários, cadeias de texto e arquivos de outras linguagens oferecem pistas textuais. Python com sintaxe inválida também oferece apenas pistas textuais. O resultado informa quantos desses arquivos perderam a análise sintática.

A busca por símbolo distingue maiúsculas de minúsculas. Use o nome isolado ou a forma pontuada escrita no código. Para métodos, também é possível usar o nome da classe seguido do método. O resultado lista arquivo e linha de cada ocorrência. A leitura não importa nem executa os módulos.

## Limites do resultado

`--limit` limita o resultado serializado em JSON compacto e UTF-8, com padrão de 2.000 bytes. O cabeçalho comum da CLI fica fora desse cálculo. A busca retorna até 12 trechos e informa quantas notas autorizadas ficaram sem trecho, inclusive por falta de relevância. `incomplete` indica um impedimento de leitura ou um limite que deixou todos os trechos encontrados fora da resposta. O impacto retorna até 40 ocorrências e informa quantos arquivos e ocorrências ficaram de fora. `truncated` indica que o volume de ocorrências ou trechos ultrapassou a capacidade da resposta.

## Reutilizar expressões da entrevista

O Bugnaldo pode localizar um parágrafo mesmo quando o pedido e a nota usam palavras diferentes. O usuário confirma que determinada expressão identifica aquele trecho e autoriza o reuso local pelos leitores da nota. A referência continua sendo o texto da nota. A confirmação não autoriza outros papéis nem cria uma regra de negócio.

Esse recurso é opcional. Não há uma pergunta obrigatória, leitura automática de conversas antigas ou gravação de pedidos durante as buscas. Se você não confirmar nenhuma expressão, a equipe continua com a busca habitual.

### Na mesma entrevista

Para testar em uma cópia da loja de exemplo, execute na raiz do pacote. O comando cria uma equipe descartável fora do projeto.

~~~sh
lab="$(mktemp -d)"
python3 -B -m bugnaldo init --repo examples/store --strategy guided \
  --set 'business=Loja' --set 'rules=nenhuma' \
  --set 'knowledge=docs/pedidos.md' --set 'readers=dev,qa' \
  --set 'vocabulary=4:desfazer venda|4:anular compra' \
  --set 'reuse=independent' --set 'mode=balanced' --set 'required=nenhum' \
  --out "$lab/equipe.json" --compact --json
python3 -B -m bugnaldo search --repo examples/store --team "$lab/equipe.json" \
  --role dev --query 'Como desfazer uma venda?' --json
~~~

No terminal, depois de indicar a nota e os leitores, use `/corrigir vocabulary=4:desfazer venda|4:anular compra` enquanto a entrevista estiver aberta. Na conversa assistida, a opção `--set` registra uma resposta já confirmada. Use somente expressões sanitizadas. Argumentos do terminal podem entrar no histórico do shell.

O número é uma linha do parágrafo, contado a partir de 1. A linha 4 do exemplo pertence ao trecho de 3 a 5. Se a nota tiver apenas um parágrafo, o número e os dois-pontos são opcionais. Use pelo menos dois termos significativos por expressão. O limite é de 160 caracteres por expressão, 64 expressões por equipe e 360 caracteres por parágrafo selecionado. Separe parágrafos com uma linha vazia. O valor substitui o conjunto anterior. Para limpar a resposta use `vocabulary=-`. Alterar a nota indicada ou trocar os leitores durante a entrevista retira as confirmações associadas.

### Em uma equipe já salva

Use uma referência já autorizada ao papel. O exemplo altera apenas a proposta de desenvolvimento, preserva a equipe original e mantém os vínculos de QA.

~~~sh
python3 -B -m bugnaldo team refine --repo examples/store \
  --team "$lab/equipe.json" --role dev --note docs/pedidos.md \
  --vocabulary '4:devolver mercadoria' --out "$lab/revisada.json"
python3 -B -m bugnaldo team refine --repo examples/store \
  --team "$lab/revisada.json" --role dev --note docs/pedidos.md \
  --vocabulary - --out "$lab/sem-termos-dev.json"
~~~

Também é possível simular a revisão com `--dry-run`. Cada revisão substitui as expressões daquele papel naquela nota. Para manter uma expressão anterior, inclua-a de novo. Uma equipe pode ter várias notas. Revise cada vínculo no papel correspondente. Acrescentar um leitor à nota não compartilha os vínculos dos outros papéis.

### Durante a busca e a execução

- O rascunho e a equipe salva ficam fora do checkout. Guardam as frases confirmadas, o caminho, a linha inicial do parágrafo, os leitores e a assinatura da nota. O conteúdo do catálogo não acompanha a saída da proposta, os perfis gerados ou os pacotes de delegação. Para reusar depois, salve com `--out`.
- A busca aceita a expressão exata normalizada ou um pedido explícito em português que compartilhe pelo menos dois termos e metade das palavras relevantes dos dois lados. Quando não há uma pista, vale a comparação de palavras original.
- Com `needs_confirmation` em `search`, confirme a intenção e a referência. A busca evita decidir entre referências concorrentes e rejeita sinais de descarte ou negação. Se a nota mudou, confira o texto e refaça o vínculo com `team refine`. Mesmo mudanças fora do parágrafo invalidam a assinatura. Uma frase simples pode ser entendida de maneira incorreta. Revise a evidência.
- `--focus` usa a seleção da busca. `--auto-context` também considera o parágrafo na seleção automática, mantém as proteções para regras e compara o tamanho com o das notas integrais. Ambos podem interromper a reserva para pedir confirmação antes de delegar. Sem seleção, as notas continuam integrais.
- A vantagem depende do texto que deixa de entrar na conversa. O resultado de uma busca isolada pode ficar maior por conter uma evidência que antes faltava. A CLI não chama IA para registrar ou procurar as expressões.
