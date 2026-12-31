# Entrevista guiada

No terminal, `/ajuda` lista atalhos, `/resumo` mostra progresso e `/sugestao` aceita uma sugestão. Solicite confirmação explícita da política de modelos.

Converse em português e avance uma pergunta por vez. Comece com um diagnóstico curto sobre tecnologias, testes, documentos e perfis encontrados. Cite a origem pessoal ou do projeto quando recomendar um perfil. Confirme com o usuário as inferências que mudam a proposta.

## Durante a conversa

1. Entenda quem usa o projeto, o que precisa continuar funcionando e como conferir cada regra. Quando houver termos relacionados a pagamentos, permissões ou outros temas críticos, confirme se esse risco se aplica.
2. Se houver documentos candidatos pelo nome, peça ao usuário para indicar a referência correta. Confirme quem pode consultá-la. Para credenciais, registros pessoais e documentos confidenciais, oriente o usuário a usar o canal autorizado do projeto e trazer uma descrição genérica, um exemplo fictício ou uma nota sanitizada.
3. Explique o que muda entre **completar**, usar **só existentes**, montar um time **independente** e **escolher vínculos**. Mostre quem seria reaproveitado, proposto ou ficaria pendente. Explique o modo de validação sugerido e pergunte quem deve participar de toda tarefa. A entrevista aceita, por exemplo, “equilibrado”, “nenhum” e “desenvolvimento e QA”.
4. No terminal, use `/corrigir chave=valor` para rever uma resposta e `/pausa` para interromper. Para retomar, indique o mesmo checkout, o mesmo `--draft` e `--resume`. Ao trocar a nota, confirme de novo quem pode lê-la.

Após `knowledge` e `readers` na mesma conversa, use `--set 'vocabulary=4:desfazer venda'` só se a pessoa autorizou reusar a expressão para a linha 4. Separe pares por `|`. Em equipe salva, `team refine --role dev --note docs/pedidos.md --vocabulary '4:desfazer venda'` substitui os pares daquele papel na nota. Mantenha o glossário local.

## Modelos opcionais

Ofereça configurar modelos ou manter o padrão do cliente. Para configurar, acrescente `--models` à entrevista, inclusive ao retomar um rascunho antigo. Com um catálogo local aprovado, use `--models "$CATALOGO"`. Se a pessoa já tem uma equipe, use `team models --team "$EQUIPE"` com as mesmas opções de rascunho, respostas e saída em outro arquivo. Os detalhes ficam no [roteiro de modelos](models.md).

Sem arquivo, combine os IDs disponíveis com a pessoa. Pergunte quais modelos ela considera leves, intermediários e avançados, e a previsão de tokens por chamada. Traduza a resposta confirmada para `--set 'models=ID:nível:reserva,...'`. Não invente disponibilidade, preços ou limites. Se a pessoa preferir adiar, responda `padrão` na pergunta de modelos ou preferência.

Explique `next.comparison` para a mesma tarefa e separe a prioridade de custo do modo de validação. Pergunte a preferência e o limite. Mostre `model_preview` e seus avisos. Só envie `--set confirm_models=sim` após confirmação. Para corrigir, volte com `--set preference=...` ou `--set budget=...` e confirme a nova prévia.

## Quando você conduz a conversa pelo cliente

Escolha um caminho de rascunho autorizado fora do checkout e dos catálogos ativos.

```sh
bugnaldo init --repo "$REPO" --strategy guided --draft "$RASCUNHO" --compact --json
```

Com `--compact`, cada turno traz apenas os campos relevantes à decisão atual. Para ver o diagnóstico completo do rascunho, use `--resume --json` sem `--compact`. No resultado, `observed` contém fatos da inspeção, `inferred` aponta sinais de risco e documentos sugeridos pelo nome, e `confirmed` lista as chaves respondidas. Use `preview` para explicar as atribuições. Um perfil local com `available: null` ainda precisa ser verificado na sessão. Guie-se por `next.question` e, quando presentes, `next.context`, `next.recommendation` e `next.options`. Explique `gaps` e `next_steps` conforme a conversa.

Retome com as respostas que o usuário confirmou. Repita `--set` para informar mais de uma resposta.

```sh
bugnaldo init --repo "$REPO" --strategy guided --draft "$RASCUNHO" --resume \
  --set 'reuse=completar' --compact --json
```

Na proposta completa, mostre as atribuições, as notas autorizadas, os papéis obrigatórios e as pendências. Use `--out` quando o usuário pedir para salvar. Antes de oferecer `team apply`, mostre `bugnaldo team preview --repo "$REPO" --team "$EQUIPE" --dest "$LABORATORIO"` com um catálogo isolado.

## Revisão de uma proposta existente

Para revisar as instruções de um papel e associar uma nota autorizada, comece com uma simulação.

```sh
bugnaldo team refine --repo "$REPO" --team "$EQUIPE" --role qa \
  --instruction 'Teste cancelamentos' --note docs/pedidos.md --dry-run
```

Confira o resultado com o usuário. Quando ele pedir para salvar, repita o comando sem `--dry-run` e indique outra proposta em `--out`. Para incluir um papel, use `--add` com `--mission` e `--specialty`.

> A inspeção apontou testes em Python e um perfil de backend. Você mencionou que cada loja só pode ver seus pedidos. Onde essa regra está documentada e quem pode consultar a referência?
