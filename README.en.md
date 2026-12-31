<p align="center">
  <img src="assets/seu-bugnaldo.png" width="152" alt="Seu Bugnaldo in an orange cap, giving a thumbs-up behind a laptop">
</p>

<h1 align="center">Seu Bugnaldo</h1>

<p align="center"><a href="README.md" lang="pt-BR">Português</a> · <strong>English</strong></p>

<p align="center"><strong>Coordinate AI agents, track token usage and see which revision passed the tests.</strong></p>

<p align="center">
  <a href="#quickstart">Quickstart</a> ·
  <a href="#token-usage">Token usage</a> ·
  <a href="#demo">Demo</a> ·
  <a href="#guides">Guides</a> ·
  <a href="docs/guia.md">CLI guide</a> ·
  <a href="LICENSE">Apache 2.0</a>
</p>

**Seu Bugnaldo** is a Python CLI for AI coding agents that can run shell commands and read JSON. You set the project rules and decide who can read each document. Bugnaldo prepares context for each role and records the results.

The goal is to **avoid spending tokens on repeated work**. For example, a tester can review an inventory fix using test results for that exact revision. If the code changes, Bugnaldo flags the evidence as stale.

![Simulated terminal session. Bugnaldo asks about inventory, proposes four roles and Codex assigns the fix to the developer and both checks to the tester.](assets/bugnaldo-en.gif)

*Simulated Codex conversation. [Run the local example without AI](#demo).*

## Quickstart

From your project root, install the CLI and inspect the project. You’ll need Linux, Python 3.11+, Git and [uv](https://docs.astral.sh/uv/).

```sh
uv tool install --link-mode copy git+https://github.com/vncs2012/seu-bugnaldo.git
bugnaldo inspect --repo . --json
```

### Use your preferred AI agent

The inspection identifies technologies, lists documents and suggests tests. To have your agent inspect the project and propose a team, open it in your AI tool and try this prompt.

```text
Run bugnaldo inspect --repo . --json and use the results to propose a team
for this project. Ask which rules and documents each role can access.
Wait for my approval before changing any files.
```

To split work across agents, your tool needs to support delegation directly or through an adapter. In the [CLI workflow](docs/orquestracao.md), the coordinator uses `bugnaldo run dispatch --json` to reserve a step, keeps the `ticket` and sends only the `packet` to the agent. It then records the result and evidence with `bugnaldo run report`.

### Codex integration

Version 1.0.0 uses Codex catalogs for automatic profile discovery. If you use Codex, install the project skill and check the installation.

```sh
bugnaldo install
bugnaldo doctor --project
```

Open the project in Codex and send this prompt.

```text
$seu-bugnaldo Explore this project and reuse the agents I already have.
Ask which rules and documents each role may consult.
Show me the proposed team before changing any files.
```

**What to expect** · The interview helps identify missing roles. Review the proposal and choose which sources each agent can use. Installing the skill leaves existing agents untouched.

Prefer to try it without installing anything? [Run the local demo](#demo). The CLI, sample project and detailed guides are in Portuguese.

<details>
<summary><strong>Codex skill · global installation, updates and removal</strong></summary>

If your shell cannot find `bugnaldo`, add the uv executable directory to the `PATH` used by Codex. Restart the client if the skill still does not appear.

The directory `.agents/skills/seu-bugnaldo-publico/` keeps its original name for compatibility. Invoke the skill with `$seu-bugnaldo`. Review the files before committing them to Git.

If you used uv to install from GitHub, refresh both parts from the project root.

```sh
uv tool install --reinstall --link-mode copy git+https://github.com/vncs2012/seu-bugnaldo.git
bugnaldo update
```

| Goal | Command |
| --- | --- |
| Preview without writing | `bugnaldo install --dry-run` |
| Target another project | `bugnaldo install --project --repo /path/to/project` |
| Install for your user in `~/.agents/skills/` | `bugnaldo install --global` |
| Check the installed files | `bugnaldo doctor --project` |
| Sync the skill with the updated CLI | `bugnaldo update` |
| Remove only the managed skill | `bugnaldo uninstall` |

Choose one scope to avoid duplicates. Use `--global` to check, update or remove a user installation. All write commands support `--dry-run`. The installer refuses collisions, links and manual changes to managed files. `team apply` still targets isolated catalogs only.

</details>

## Token usage

Before delegating, ask your agent for a plan. If you use the Codex skill, start the prompt with `$seu-bugnaldo`.

```text
Use the approved team. Plan a fix for order cancellations
in estoque.py. Only restore inventory if stock was previously deducted.
Show which roles are needed, which notes each role can read and which
tests we need to run. Wait for my approval before editing.
```

| Repeated work | How Bugnaldo helps |
| --- | --- |
| Sending entire documents | [`--auto-context`](docs/otimizacao.md) compares authorized notes with relevant excerpts and reports their sizes in bytes. |
| Repeating instructions when delegating | [`--worker-brief`](docs/economia.md#entrevista-e-tarefa-individual) shortens a single assignment while preserving scope, acceptance criteria and warnings. |
| Running the same suite on unchanged code | An [independent tester](docs/tester.md) can reuse a valid comparison for the same revision and still review the diff and acceptance criteria. |
| Bringing in the entire team for a small fix | [`--mode auto`](docs/modos.md) considers risk, scope and required roles. You can also set a [per-task budget](docs/previsao.md). |

**Did you save tokens?** Compare equivalent tasks and include the coordinator, agents and retries. A shorter message may reduce usage for one step while coordination adds more tokens overall. [Measure the full workflow](docs/economia.md#medir-no-cliente) · [Interpret costs and incomplete measurements](docs/consumo.md)

<details>
<summary><strong>Codex results for the inventory example</strong></summary>

We ran five pairs per scenario. Codex delegated to a developer and an independent tester in both setups. All 20 runs produced the same diff and passed the same tests. Bugnaldo reused the test comparison in all ten of its runs but used more tokens on average.

| Average uncached input + output | Codex alone | With Bugnaldo |
| --- | ---: | ---: |
| First use, including the interview and team setup | 46,615 | 58,730 |
| Repeat use, starting a new chat with the saved team | 37,279 | 45,334 |

We used Codex CLI 0.180.0 with GPT-6.3 Astra Medium and counted the client's automated permission reviews. Provider cache usage varied. One attempt stopped before delegation and used an additional 18,267 tokens outside the completed pairs. This experiment covers one small, repeated fix. Token counts alone do not determine the bill.

</details>

## Demo

> A customer cancels an order for three items. The store adds them back even though it never deducted them. How do we keep the stock count from jumping from four to seven?

Run the [cancellation example](examples/orquestracao.py) in a directory of your choice. It simulates the agents and runs real tests in a temporary store. All you need is Git and Python 3.11+ on Linux. No AI account is required.

```sh
git clone https://github.com/vncs2012/seu-bugnaldo.git
cd seu-bugnaldo
python3 -B examples/orquestracao.py
```

Both tests start with four items in stock. The last three lines show the counts before and after the fix, first with a previous deduction, then without one.

```text
Saldo com e sem baixa · antes [7 7] · depois [7 4]
Etapas da mesma revisão · dev → tester
Alteração posterior detectada · relatos anteriores invalidados.
```

Look for the line starting with `Mesmo turno`. It compares the full interview response with the compact version in **bytes of JSON**. To check for token savings, use your AI tool’s usage counters for the whole task.

**What changed?** If the store had deducted the items, the count returns to seven. Otherwise it stays at four. The example edits the file again after testing. Bugnaldo detects the change and invalidates the reports for the earlier revision.

<details>
<summary><strong>Build the store team in the terminal and teach it the phrase “void sale”</strong></summary>

Continue from the root of the clone created in the demo. The following steps use a temporary team and catalog.

### Install the CLI in an isolated environment

From the root of the clone, use [uv](https://docs.astral.sh/uv/) to install the CLI. Stay in the same terminal for the remaining examples.

```sh
uv venv --python python3 .venv
uv pip install --link-mode copy --python .venv/bin/python .
. .venv/bin/activate
bugnaldo doctor
bugnaldo self-test
```

Copy mode prevents the installer from creating hard links to skill files, which the CLI rejects as a safety precaution. `doctor` checks local tools. `self-test` simulates an interview, a task run and a profile rollback in a temporary directory. The 220 tokens in its output are simulated.

To try the CLI without installing it, run `python3 -B -m bugnaldo self-test`.

**Already using 1.0.0?** The package version is unchanged. After updating your clone, reinstall with `uv pip install --reinstall-package seu-bugnaldo --link-mode copy --python .venv/bin/python .`. Then run `bugnaldo install` for the first skill installation or `bugnaldo update` to refresh a managed copy.

### Build your first team

Start with the [sample store](examples/store/) and an empty catalog. This plan shows how risk affects the choice of roles before you run any agents.

```sh
LAB="$(mktemp -d)"
REPO="$PWD/examples/store"
mkdir "$LAB/origem"

bugnaldo inspect --repo "$REPO"
bugnaldo init --repo "$REPO" --codex-home "$LAB/origem" \
  --strategy quick --out "$LAB/time.json"
bugnaldo plan --repo "$REPO" --team "$LAB/time.json" \
  --task "Fix permissions for viewing orders" \
  --accept "Each store can only see its own orders"
```

The permissions change is high risk. The plan calls for development, technical testing, functional QA and independent review. If availability is pending, check that the profile is accessible in your AI session.

### Customize the team through the interview

Use the answers below to follow the example. Customize them when you set up your own team.

| Interview question | Sample answer |
| --- | --- |
| What does the project do? | Handmade goods store |
| Which rule must agents follow? | Restore stock only if the store deducted it |
| Which project note can agents consult? | `docs/pedidos.md` |
| Who may read it? | `dev,qa` |
| How should Bugnaldo staff the team? | `complete` |
| How much validation do you want? | `balanced` |
| Which roles are always required? | `-` |

```sh
bugnaldo init --repo "$REPO" --codex-home "$LAB/origem" \
  --strategy guided --draft "$LAB/rascunho.json" --out "$LAB/equipe.json"
bugnaldo team preview --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/equipe.json" --dest "$LAB/catalogo"
```

Type `/pausa` to pause the interview. Resume by adding `--resume` to the `init` command. Once the team file exists, run the preview to see the proposed files. The [CLI guide](docs/guia.md) explains how to apply and revert profiles in an isolated catalog.

For your own project, set `REPO` to the root of the checkout and omit `--codex-home` to use your default Codex catalog. List profiles from that catalog and the project with `bugnaldo discover --repo "$REPO" --kind agent`. Keep team files, drafts and run state in a private, persistent directory outside your project. They may contain internal rules in plain text.

### Teach Bugnaldo your team's vocabulary

If your team calls a cancellation “void sale,” link that phrase to line 4 of the [order rules](examples/store/docs/pedidos.md). This example saves a copy of the team from the interview and adds the phrase for the `dev` role.

```sh
bugnaldo team refine --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/equipe.json" --role dev --note docs/pedidos.md \
  --vocabulary "4:void sale" --out "$LAB/vocab.json"
bugnaldo search --repo "$REPO" --codex-home "$LAB/origem" \
  --team "$LAB/vocab.json" --role dev --query "void sale"
```

Local search returns the paragraph containing the rule. A phrase cannot grant additional read access. If the note changes, confirm the reference again. Learn how to [add terms during the interview](docs/conhecimento.md#reutilizar-expressões-da-entrevista).

</details>

<details>
<summary><strong>How Python prepares the queue and your AI tool delegates tasks</strong></summary>

- **In clients that support delegation**, use the [JSON queue](docs/coordenacao.md) to assign each task to an available agent and check its result before moving on.
- **In a Codex conversation**, the [skill](bugnaldo/skill/SKILL.md) guides the interview and delegation. The client checks profile availability, sends each agent its assignment and reviews the evidence.
- **With Codex in the terminal**, the [Codex CLI adapter](docs/codex-exec.md) can run `codex exec` with explicit permission. It uses your configured account and may consume your quota. The planning commands above work offline.

### What Python can prepare

| Situation | Option |
| --- | --- |
| You have several independent tasks | [`coordinate --prepare`](docs/coordenacao.md#preparar-no-python-antes-de-iniciar-o-coordenador) checks revisions and available slots. Start the coordinator only when `ready` is true. |
| Your client can include the queue in its first message | [`--first-message`](docs/coordenacao.md#enviar-a-fila-na-primeira-mensagem) prepares the guide and queue. [`--reports`](docs/coordenacao.md#registrar-resultados-por-recibo) records results using local receipts. |
| Queued agents need shorter assignments | [`--worker-briefs`](docs/coordenacao.md#delegar-com-mensagens-menores) — Enabled by default with `--prepare`. The queue points to a brief for each worker. Full packets remain available for review. Guides scoped lookups and reuse of verified tests on the same revision. |
| A change is simple and low risk | [`--direct`](docs/coordenacao.md#execução-econômica-pelo-coordenador) lets the coordinator edit and test within the authorized scope when the plan allows it. |
| Test evidence already exists | The [tester](docs/tester.md) can reuse valid comparisons for the same revision. [`--reuse-qa`](docs/coordenacao.md#retomar-o-qa) can resume the QA session. [`--adaptive-qa`](docs/coordenacao.md#qa-adaptativo-opcional) accepts functional tests for eligible tasks. |

The client decides when to delegate and verifies the result. Confirm the absolute project directory whenever you start or resume an assignment. Keep receipts out of the conversation and share only the packet authorized for that role.

</details>

## Guides

| Goal | Resources |
| --- | --- |
| Reuse existing profiles and adjust QA | [Team configuration](docs/ajuste-de-equipe.md) · [Custom team](examples/team.json) |
| Select notes and reuse findings | [Knowledge](docs/conhecimento.md) · [Context by role](docs/otimizacao.md) · [Approved memory](docs/memoria.md) |
| Pick models and estimate a budget | [Models](docs/modelos.md) · [Per-task forecasts](docs/previsao.md) |
| Adapt the workflow to risk | [Execution modes](docs/modos.md) · [Technical validation](docs/tester.md) |
| Split tasks and detect conflicts | [Worktrees and batches](docs/lotes.md) · [Python example](examples/paralelo.py) |
| Test changes together and review a patch | [Integration and rework](docs/integracao.md) · [Assisted delivery](docs/entrega.md) |

### Development

Combined tests require Git, Linux with Landlock and a compatible version of `/usr/bin/setpriv`. Run the local test suite with `python3 -B -m unittest discover -q` from the root of the clone. The tests use synthetic projects.

[Architecture and roadmap](docs/roadmap.md) · [Examples](examples/) · **1.0.0** · [Apache License 2.0](LICENSE)
