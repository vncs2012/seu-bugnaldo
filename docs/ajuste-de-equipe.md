# Ajuste de equipe salva

Use `bugnaldo team refine` com o mesmo checkout usado no `init` e o JSON salvo por `init --out` ou por uma revisão anterior. Cada chamada revisa um papel. O caminho em `--team` aponta para a versão de partida.

1. Identifique o papel pelo ID e pergunte qual responsabilidade está faltando ou causando sobreposição.
2. Se o problema for o escopo, confirme uma missão substituta ou uma orientação adicional. Se for conhecimento do projeto, confirme qual nota o papel pode consultar. Se for o perfil, confira os agentes elegíveis no inventário local e confirme o vínculo ou a proposta de um perfil próprio.
3. Mostre a prévia e confirme a revisão com o usuário. Se houver mudança no acesso ao código, mostre o novo acesso. Para remoção, confirme também o destino das referências ao papel.
4. Após confirmação, repita os ajustes com `--out` apontando para um arquivo novo. Use a equipe revisada em `plan`, `context` e `team preview`.

## Exemplos

Nos comandos abaixo, `./loja` é o checkout, `/tmp/equipe.json` é a equipe salva e `/tmp/equipe-revisada.json` é uma saída nova.

Confira uma revisão que substitui a missão, acrescenta uma especialidade, adiciona uma orientação e vincula uma nota. A prévia também valida o caminho de saída. Retire `--dry-run` depois de aprovar.

```sh
bugnaldo team refine --repo ./loja --team /tmp/equipe.json --role qa \
  --mission 'Validar cancelamentos e os critérios de aceite' \
  --specialty pedidos --instruction 'Cobrir pedidos cancelados com saldo' \
  --note docs/pedidos.md --note-topic 'Cancelamentos' \
  --out /tmp/equipe-revisada.json --dry-run
```

A nota deve existir no checkout e usar a extensão `.md` ou `.txt`. A equipe guarda o caminho, o assunto e os papéis autorizados. As capacidades `develop`, `frontend`, `backend` e `docs` dão ao papel acesso de edição no escopo.

Confira o nome de um agente local e vincule-o. Use o mesmo `--codex-home` em ambas as chamadas quando o inventário vier de um catálogo específico. Confirme no cliente se o agente está disponível na sessão.

```sh
bugnaldo discover --repo ./loja --kind agent
bugnaldo team refine --repo ./loja --team /tmp/equipe.json --role qa --bind qa-loja
```

Proponha um perfil próprio para um papel que já usa um agente local. A proposta aproveita a missão e as orientações do papel guardadas na equipe. Em equipes com reaproveitamento `only`, confirme a mudança de política com `--reuse complete`.

```sh
bugnaldo team refine --repo ./loja --team /tmp/equipe.json --role dev \
  --alternative --mission 'Implementar ajustes no fluxo de pedidos'
```

Acrescente um papel com `--add`, uma missão e pelo menos uma capacidade. `--require` inclui o papel entre os obrigatórios nos planos e também pode ser usado em papéis existentes.

```sh
bugnaldo team refine --repo ./loja --team /tmp/equipe.json --role dados \
  --add --mission 'Validar a integridade dos dados dos pedidos' --specialty dados --require
```

Remova um papel. Se ele for obrigatório ou tiver notas vinculadas, use `--drop-references` após confirmar. A revisão mantém as autorizações de outros papéis nas notas compartilhadas.

```sh
bugnaldo team refine --repo ./loja --team /tmp/equipe.json --role dados \
  --remove --drop-references
```

Sem `--out`, cada exemplo retorna uma prévia. Com `--json`, o resultado inclui a equipe revisada, as mudanças resumidas e `saved_team`. A única gravação de `team refine` é o JSON novo indicado em `--out`, fora do checkout e dos catálogos.
