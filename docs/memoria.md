# Memória de execução

Registre uma observação que ajude o mesmo papel em tarefas futuras. A memória é opcional e local. Cada entrada pertence a um checkout, à configuração da equipe e ao papel que relatou a etapa.

## Propor e revisar

Use a equipe e o estado de uma execução com um relato `passed`. Confira as etapas em `bugnaldo run status --details`. A proposta exige que o relato ainda corresponda à revisão atual do checkout.

Os exemplos pressupõem que `$repo` aponta para o checkout, `$equipe` e `$estado` apontam para os respectivos JSON, e `$memoria` aponta para uma pasta de sua propriedade fora do checkout e dos catálogos. Crie a pasta com permissão `0700` e guarde os arquivos JSON com permissão `0600`.

```sh
bugnaldo memory propose --repo "$repo" --team "$equipe" --state "$estado" \
  --step s1 --file loja/calculo.py \
  --text "Confira o arredondamento do frete no total do pedido." \
  --out "$memoria/proposta.json"
```

Escreva a observação em uma linha de até 500 caracteres. Use `--file` uma vez para cada arquivo que sustenta a observação. Sem `--file`, a proposta usa todos os arquivos de `--scope` da execução. As notas da equipe autorizadas para o papel também entram na conferência. Referências devem ser arquivos de texto UTF-8 do checkout, com até 512 KiB por arquivo.

Confira o texto, o papel, a etapa, a revisão e as referências exibidas pelo comando. O JSON da proposta guarda esses dados e as impressões digitais das referências e do relato. Se precisar ajustar o texto ou as referências, gere uma nova proposta em outro caminho. O relato bruto permanece no estado da execução.

## Aprovar

```sh
bugnaldo memory approve --repo "$repo" --team "$equipe" \
  --proposal "$memoria/proposta.json" --store "$memoria/aprendizado.json"
```

O comando confirma a proposta revisada e confere de novo os arquivos, notas e regras da equipe. A primeira aprovação cria o arquivo de memória. Aprovar a mesma proposta novamente retorna o mesmo identificador e mantém uma única entrada. O armazenamento é um JSON de até 512 KiB. Mantenha o arquivo e o diretório com acesso restrito à sua conta.

## Consultar

```sh
bugnaldo memory recall --repo "$repo" --team "$equipe" --role dev \
  --query "frete e arredondamento" --store "$memoria/aprendizado.json" --json
```

Para incluir a memória no contexto, passe `--memory "$memoria/aprendizado.json"` em `bugnaldo context`, `bugnaldo run dispatch` ou `bugnaldo run codex`. A opção vale para aquela chamada.

A consulta ordena as entradas por termos compartilhados com o texto da observação, sem distinguir acentos e maiúsculas. Cada item traz `id`, `text` e `source` com a etapa, a revisão e a impressão digital do relato.

A consulta omite entradas cujas referências foram alteradas, removidas ou ficaram inacessíveis. No JSON, `stale` conta essas entradas entre as correspondências do checkout, da configuração de equipe e do papel atuais. Alterar uma regra da equipe, a configuração de um papel ou as permissões das notas faz a consulta usar a nova configuração. `omitted` conta correspondências válidas que ficaram fora de `--limit`, o tamanho máximo da lista JSON em bytes UTF-8, de 2 a 65.536 bytes. O padrão é 1.200 bytes.

Use cada observação como referência para o trabalho atual. Os critérios de aceite, as permissões e as confirmações da execução continuam a vir do pedido e do plano da sessão.
