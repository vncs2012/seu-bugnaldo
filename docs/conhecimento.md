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
