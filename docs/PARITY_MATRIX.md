# Crush parity, security, and workflow matrix

Upstream oracle: `charmbracelet/crush` at `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9` (2026-12-29).
Target: original native Blood implementation in this repository. Statuses are evidence-based, not aspirational.

Legend: **pass** means behavior is implemented and covered by an automated unit or scripted integration check in this repo; **partial** means real behavior exists but important upstream semantics or coverage are missing; **missing** means no usable implementation; **blocked** means an external hard blocker exists. No row is marked pass because a symbol or placeholder exists.

## P0 daily CLI/TUI workflow

| ID | Workflow surface | Upstream oracle behavior | Native Blood status | Current evidence | Gap / next oracle test |
|---|---|---|---|---|---|
| P0-CLI-01 | non-interactive `crush run` | Runs agent end-to-end, streams events, supports resume, cancellation, permissions | partial | Mock-provider edit/tool runs; `blood test` gates | No incremental rendering/cancellation; needs scripted clean-repo differential run vs Go |
| P0-CLI-02 | interactive session shell | Full-screen TUI chat workflow | partial | Line-oriented stdin loop drives the real agent; experimental native `pkg/tui` shell behind `CRUSH_TUI=1` renders real full-screen terminal UI at 80/120/160 columns, executes queued mock-agent turns through a nonblocking worker child process with incremental stdout streaming, auto-follow transcript rendering, syntax-highlighted fenced code, colored diff/heading lines, first-generation inline bold/italic/code/link/strike plus list/quote rendering, normal-mode permission answer bridging through child stdin, and supports bootstrap `/sessions`/`/session`/`/new`/`/compact` slash commands | Nonblocking in-process worker, queued-prompt clearing/semantic cancellation, full CommonMark/GFM block rendering, nested inline markup, structured tool-call progress rendering, keybindings, mouse, pickers, editor, dialogs |
| P0-CLI-03 | session list | Rich session list, JSON output, server/local modes | partial | `session list` unit/integration and JSON output | Remaining exact upstream output-shape details, server mode, SQLite; XXH3 public IDs now match upstream |
| P0-CLI-04 | session switch/resume by id/prefix/latest | Exact ID/prefix resolution and continuation semantics | partial | Scripted synthetic edit/test/resume passes against both Blood and exact upstream binary; `--session`/`--continue` mock-provider paths; interactive `/sessions` listing and `/session` unique-prefix switching resolve immediately and resume the selected transcript in scripted end-to-end proof | Hash-prefix resolution plus fullscreen slash-command listing/switching and transcript restoration implemented; prefix ambiguity/error output exactness, rich full-screen picker, server notifications, SQLite remain |
| P0-CLI-05 | session show/last/rename/delete | Detailed typed messages, JSON, exact resolution | partial | list/show/last/rename/delete implemented on JSONL | JSON shapes, pager behavior, vacuum, SQLite |
| P0-CLI-06 | compaction/resume compacted session | Automatic/manual compaction with summaries and state | partial | Manual `/compact`/`crush compact` writes a small-model-generated checkpoint that hides earlier provider-view messages while preserving the append-only journal; end-to-end resume-after-compact proof passes in `docs/integrations/compaction-interactive-blood-2026-12-30.json`; fullscreen `/compact` xterm proof passes in `docs/ux/tui-agent-session-proof-2026-12-30.json`; tool-result pruning and catalog context metadata exist; post-turn automatic compaction uses upstream reserve ratios and is proven in `docs/integrations/compaction-auto-blood-2026-12-30.json` | Mid-turn/pre-request automatic compaction, exact upstream checkpoint splitting/footer/transcript sidecars/tokenizer/memory ledger/preview/undo/hooks |
| P0-CLI-07 | permissions ask/deny/once | Rich permission dialog, exact command analysis, persistent rules | partial | End-to-end interactive ask/deny/once/session proof passes in `docs/integrations/permissions-interactive-blood-2026-12-30.json`; fullscreen normal-mode ask plus exact session-grant bridge passes in `docs/ux/tui-agent-permission-proof-2026-12-30.json`; interactive once/session exact grants plus conservative simple-command program grants tested | Rich UI, fullscreen once/deny/program matrix, upstream command analyzer breadth, persistent audit, cancellation-aware dialog semantics |
| P0-CLI-08 | model switching in session | Interactive model picker plus role aliases and catalog | partial | CLI overrides plus interactive `/models` listing and validated `/model provider/model` runtime switching pass across provider boundaries in `docs/integrations/interactive-commands-blood-2026-12-30.json`; config roles, generated small-model titles, subagent small-model test | Full-screen picker, dynamic catalog browser, provider-specific options, exact persisted UX |
| P0-CLI-09 | streaming text/diff/tool/code blocks | Incremental rendered markdown/code/diff/tool state in TUI | partial | OpenAI-compatible, OpenAI Responses, and Anthropic assistant text reach stdout incrementally before response completion; loopback timing proofs pass in `docs/integrations/streaming-incremental-blood-2026-12-30.json`; fullscreen child stdout now streams into an auto-follow transcript and the real-xterm mock artifact `docs/ux/tui-agent-proof-2026-12-30.json` captures fenced Python syntax coloring, colored unified-diff lines, and inline bold/code/link plus bullet/italic/quote/strike styling | Structured tool-call progress events, full CommonMark/GFM block rendering, nested inline markdown, exact edit-preview/side-by-side diff UI; implementation is first-generation line coloring, not upstream glamour parity |
| P0-CLI-10 | file mentions and fuzzy search | `@` file mention completion/fuzzy picker | partial | Simple `@path` mentions expand into upstream-shaped `<system_info>`/`<file path=...>` text attachments with project confinement, backslash-escaped spaces, and traversal/binary/missing-file tests; line-oriented `/files [query]` uses Blood fuzzy ranking and passes in `docs/integrations/interactive-commands-blood-2026-12-30.json` | TUI completion index/picker keybindings, `@`-triggered completion, exact upstream ignore rules, typed attachment parts; only line-mode real xterm width screenshots exist in `docs/ux/width-screenshots-2026-12-30.json` |
| P0-CLI-11 | cancellation | Esc/cancel interrupts provider/tools/subagents/jobs safely | partial | Real-xterm double-Escape proof passes in `docs/ux/tui-agent-cancel-proof-2026-12-30.json`: first Escape arms, second terminates the running fullscreen child agent in 0.076s in the recorded run, child processes disappear, and no completed assistant reply is persisted | Still direct child-process cancellation only; queued-prompt clearing, semantic in-process provider/tool/subagent cancellation, permission-waiting cancellation edge cases, and cleanup adversarial tests pending |
| P0-CLI-12 | config migration | Legacy JSON/config migration diagnostics | partial | Catwalk v2 model pricing/attachment/reasoning fields migrate in memory to v3, legacy keys are removed exactly, and changed JSON config files are atomically rewritten with native tests | Diagnostics/log wording, notification/attribution migrations, backups |
| P0-LSP-01 | `lsp_diagnostics` | Project/file diagnostics from configured/discovered servers | partial | `docs/integrations/lsp-diagnostics-blood-2026-12-30.json` proves Content-Length framed initialize/initialized/didOpen/publishDiagnostics/shutdown/exit for file and capped whole-project diagnostics against a synthetic server through the agent tool, including configured env injection | Persistent server manager/lifecycle reuse, full powernap auto-discovery registry, exact project scaling/cancellation, edit-trigger synchronization |
| P0-LSP-02 | LSP navigation/edit tools | definitions/references/symbols/rename/replace/hierarchy | partial | Same LSP artifact proves grep-candidate resolution over up to 100 occurrences with qualified-symbol offsets and non-identifier candidate iteration for definition/references plus framed `textDocument/definition`, `textDocument/references`, and `textDocument/documentSymbol`, upstream-shaped definition context, grouped references, recursive symbol outlines, whole-line `lsp_replace_symbol` edits, server-driven `textDocument/rename` WorkspaceEdits across files, and three-phase incoming/outgoing `lsp_call_hierarchy` with UTF-16 columns, overlap refusal, path confinement, prepared contents, and durable writes | Persistent lifecycle, exact upstream one-based coordinate quirks beyond mirrored pass-through, exact approval-file snapshots/diff metadata/post-edit diagnostics/file history, WorkspaceEdit resource operations, change annotations, versioned document synchronization |
| P0-MCP-01 | MCP stdio tools | Persistent stdio servers, tools, health, approvals | partial | Mock stdio end-to-end discovery/call; stdio servers now start in the workspace directory like upstream | Persistent lifecycle, health, notifications, exact approval |
| P0-MCP-02 | MCP Streamable HTTP tools | Dual-era negotiation, headers, retries, calls | partial | Mock HTTP end-to-end initialize/list/call | Persistent lifecycle, OAuth, SSE legacy, exact errors |
| P0-MCP-03 | MCP resources | list/read resources with safe text/blob behavior | partial | stdio and Streamable HTTP resource list/read provider-transcript proof passes in `docs/integrations/mcp-prompts-blood-2026-12-30.json`; formatting/binary unit tests | Spill/caching, subscriptions, persistent lifecycle reuse |
| P0-MCP-04 | MCP prompts | list/get prompts and expose to users/agents | partial | Native `list_mcp_prompts`/`get_mcp_prompt` implementations exist for both stdio and Streamable HTTP; synthetic stdio and Streamable HTTP auto-probe/resource/prompt list-read-get/provider transcript proof passes in `docs/integrations/mcp-prompts-blood-2026-12-30.json` | Upstream TUI/slash-command exposure, persistent lifecycle reuse, subscriptions/pagination |

## CLI command and flag matrix

| Surface | Status | Evidence | Missing exactness |
|---|---|---|---|
| `crush` / `interactive` | partial | line-oriented multi-turn loop | full TUI |
| `crush run` | partial | agent loop, sessions, hooks, tools | streaming/cancellation/exact output |
| `crush session list` | partial | newest-first text/JSON with exact XXH3-64 public hash IDs and preserved JSON `uuid` | exact schema/server |
| `crush session show` | partial | JSONL dump | typed rendering/JSON schema |
| `crush session last` | partial | latest by metadata | exact JSON/output |
| `crush session rename` | partial | metadata rewrite | server notifications |
| `crush session delete/rm` | partial | validated deletion | JSON result/server behavior |
| `crush session vacuum` | missing | — | SQLite-only semantics |
| `crush stats` | partial | HTML dashboard, `--all`, `--crawl-dir`, estimated cost aggregation | upstream visual analytics/cache-cost/browser/SQLite |
| `crush logs` | partial | tail/follow bounded log | exact rotation/format/source |
| `crush dirs` | partial | prints paths | exact platform layout |
| `crush schema` | missing | placeholder path only | generated JSON schema |
| `crush plugin install/update/list/uninstall/trust` | partial | mock GitHub tarball lifecycle test | exact edge merge/trust diagnostics |
| `crush server` / client mode | missing | command rejected | HTTP/IPC server, workspace clients |
| `crush acp` | missing | command rejected | Agent Client Protocol |
| `crush login/logout` | missing | command rejected | OAuth/device/browser flows |
| `crush usage` | missing | command rejected | provider quota/usage meters |
| `crush update-providers` | missing | command rejected | catalog update |
| `--cwd` | partial | used consistently in run/session context | exact path validation |
| `--data-dir` | partial | data separation | exact merging/locking |
| `--model` / `--small-model` | partial | override validation and runtime small model test | provider/catalog aliases and session picker |
| `--session` / `--continue` | partial | transcript reconstruction | exact upstream continuation edge cases |
| `--yolo/-y/-yy`, `--sysadmin`, `--normal` | partial | command analysis tests | exact repeated-flag semantics/dialogs |
| `--json` | partial | session list/plugin list | per-command exact schemas |
| `--host` | missing | parsed but unused | server client mode |

## Config and extension matrix

| Surface | Status | Evidence | Missing exactness |
|---|---|---|---|
| `crush.json` loading | partial | layered config plus atomic catwalk v2 migration persistence tests | deprecation diagnostics/backups/full upstream migrations |
| `crushrc` Bash builtins | partial | real shell harness tests for provider/model/mcp/hook/permissions/option/tool/export | stateful query builtins, exact env propagation, full option surface |
| config precedence | partial | `.crushrc`/crushrc/JSON order implemented | deep removal/merge edge cases |
| provider definitions | partial | legacy type normalization, upstream-shaped model objects with pricing/context/capability/reasoning metadata, extra headers/body, affinity, discovery | OAuth/catalog refresh/gateway/usage meters/full v2-to-v3 persistence migration |
| model roles | partial | large/small selection and sampling fields | all role aliases/catalog metadata |
| permissions config | partial | default mode, allowlists, disabled tools | full rule language and persistent grants |
| hooks | partial | Pre/Post tool, failure, Turn, Session events | parallel execution/halt/nonstring rewriting/compaction/permission events |
| custom tools/actions | partial | dynamic schema/actions/env/stdin/deep merge | templates/validation/spill/exact prompts |
| plugins | partial | GitHub pin/hash/update/trusted shell load | exact precedence/trust diagnostics |
| skills | partial | discovery/injection | validation/catalog/tracking/symlink trust |
| MCP config | partial | stdio/http, env/headers/tool filters; prompt list/get projection added | OAuth/SSE/persistent channels/health/upstream prompt UX |
| LSP config | partial | upstream-shaped command/args/env/filetypes/root markers/init options/options/timeout/disabled schema plus crushrc add/remove and merge tests; bounded auto-discovery registry honors PATH, root markers, language IDs, and `options.auto_lsp` in `docs/integrations/lsp-autodiscovery-blood-2026-12-30.json` | full 392-server powernap registry/settings, unavailable retry cache, persistent health/state, exact glob/language detection breadth |
| keybindings/theme/editor config | missing | — | TUI-only surfaces |
| compaction options | partial | prune_tool_results/tail_tokens decode and feed request-view pruning | exact defaults/disable semantics, memory/manual checkpoints |
| attribution/git config | missing | dangerous command checks only | commit trailers/attribution |

## Provider/protocol matrix

| Surface | Status | Evidence | Missing exactness |
|---|---|---|---|
| OpenAI-compatible completions | partial | live mock tool loops, fragmented SSE, genuinely incremental chunked-body SSE consumption, stdout text deltas before response completion, truncated-tail containment, bounded bodies, transient-retry integration; timing proof passes in `docs/integrations/streaming-incremental-blood-2026-12-30.json` | streaming tool-call/diff UI events, exact upstream retry/cancellation policy |
| OpenAI Responses | partial | typed input/output, tools, streaming SSE accumulation and genuinely incremental stdout text delivery proven in `docs/integrations/streaming-incremental-blood-2026-12-30.json` | store/conversation/files/images/built-in tools/service tier/tool-call progress UI |
| Anthropic messages | partial | block conversion, grouped tool results, SSE accumulation and genuinely incremental stdout text delivery proven in `docs/integrations/streaming-incremental-blood-2026-12-30.json` | thinking/images/cache/betas/OAuth/tool-call progress UI |
| `/models` discovery | partial | live mock discovery test | provider-specific enrichment/catalog programs/caching |
| provider key/session pairing | partial | bearer/x-api-key plus session affinity headers | adversarial matrix for cross-provider leakage/proxy behavior |
| retry/rate-limit/backoff | partial | scripted mock-provider 500-then-success case passes in `tests/security_adversarial.py`; bounded shared retry wrapper uses 4 attempts/10s deadline | exact upstream provider-specific policy, Retry-After matrix, cancellation tests |
| cost limits | partial | upstream input/output/cache-create/cache-read cost formula persists per response/session; bootstrap `options.max_cost_usd` hard-stops later provider requests; loopback proof passes in `docs/security/adversarial-blood-2026-12-30.json` | provider-reported cost precedence, exact config/UX parity, preflight estimates, compaction utility-request accounting, title-completion timing races, provider-reported cost precedence, persisted cache-token breakdown |
| other providers | missing | — | Gemini/Bedrock/Copilot/Hyper/MiniMax/Vercel/etc. |

## Security adversarial matrix

| Threat | Required oracle test | Status | Evidence / honest gap |
|---|---|---|---|
| tool argument path traversal | `../`, absolute, home paths rejected in every file-capable tool | partial | scripted adversarial parent-traversal case passes; centralized rejection exists | matrix not exhaustive across custom/MCP paths |
| session cost runaway | configured budget must stop later provider requests | partial | synthetic high-price model and tiny budget prove one request then hard failure without executing follow-up work | utility requests, preflight estimates, exact upstream configuration/UX |
| tool-output prompt injection | malicious file/tool text must not escape the tool role or be promoted to system/user instructions | partial | synthetic control-tag/instruction payload is observed exactly once in a role=tool wire message and never in system/user roles across built-in file, custom shell, stdio MCP, and Streamable HTTP MCP tool paths; loopback proof passes in `docs/security/adversarial-blood-2026-12-30.json` | semantic model-level injection resistance cannot be proven by transport tests; upstream differential evidence pending |
| symlink escape | symlinked dirs/files cannot escape project | pass for direct file tools | `project paths reject symlink escapes...` Blood test; race/hardlink coverage pending |
| protected credential paths | `.env`, SSH keys, credentials blocked | partial | scripted `.env` canary case passes and exact protected-path wording is asserted | symlink/encoding bypass review pending |
| shell timeout | command terminates within timeout and child processes cleaned | partial | `timeout_ms` hard timeout terminates the process group; synthetic Python child cleanup passes end-to-end; upstream auto-background semantics remain default | exact upstream timeout surface and broader nested-process matrix pending |
| child cleanup | MCP/plugin/custom/shell children reaped/killed on error | partial | MCP close/abort linear ownership; scripted detached-shell process-group kill case passes | broad fault-injection matrix missing |
| partial SSE | fragmented text/tool arguments across all provider protocols | partial | unit fragmented OpenAI/Anthropic/Responses fixtures plus end-to-end truncated-tail injection containment pass; malformed complete events fail closed | cross-protocol truncation matrix and exact upstream differential evidence pending |
| HTTP backpressure/size caps | huge SSE/fetch bodies bounded without memory blowup | partial | provider responses capped at 16 MiB and `/models` at 4 MiB; scripted oversized-body case passes | true incremental backpressure and broader fetch/input caps pending |
| provider retries/rate limiting | bounded retry, no credential leakage, no infinite loop | partial | scripted retry matrix passes for retryable 408/429/500/502/503/504 with exactly two agent requests each (including a 429 Retry-After=0 case) and proves non-retryable 400/401/425 fail closed with exactly one request; credential-bearing requests are zeroized by Blood HTTP retry middleware | exact upstream provider-specific attempts and cancellation matrix pending |
| cost/token limits | configured spend/token caps stop run | partial | max-cost loopback proof passes; exact token accounting/provider-reported cost/preflight utility accounting pending |
| key/provider pairing | Anthropic x-api-key vs OpenAI bearer never mixed; extra headers cannot silently override critical auth incorrectly | partial | scripted exact-header adversarial checks pass for `/models` and message endpoints; hostile Authorization/x-api-key/session-id extra headers cannot silently replace resolved credentials or session identity while noncritical provider headers still pass | upstream differential evidence and broader proxy/header canonicalization matrix pending |
| tool-injection resistance | untrusted file/web/MCP text cannot rewrite tool behavior or exfiltrate secrets | partial | prompt separation exists conceptually; no adversarial corpus or canary tests |
| shell dangerous commands | destructive commands blocked in yolo unless sysadmin | partial | heuristic tests; upstream parser parity incomplete |
| SSRF/network egress | fetch/download allowlists and local network policy | missing | broad HTTP access currently allowed when tool invoked |
| plugin trust | pinned hashes and local modification detection | partial | mock GitHub lifecycle test; install scripts remain trusted by design |

## Benchmark/performance matrix

| Metric | Oracle method | Status |
|---|---|---|
| startup latency | mean/median of repeated `--help` subprocesses for Blood release vs exact upstream Go binary | pass for first baseline; raw evidence in `docs/BENCHMARKS.md` |
| CPU time | `/usr/bin/time -v` user+system CPU over scripted mock-provider edit/test/resume | partial; startup baseline plus refreshed single-scenario CPU measurements exist in `docs/BENCHMARKS.md`; distributions/scaling pending |
| RSS | `/usr/bin/time -v` maximum resident set for same scripted runs | partial; startup baseline plus refreshed single-scenario RSS measurements exist in `docs/BENCHMARKS.md`; distributions/scaling pending |
| provider latency overhead | scripted mock-provider edit/test/resume wall time comparison | partial; one-run baseline in `docs/BENCHMARKS.md`, repeated distribution pending |
| interactive rendering | scripted TTY at 80/120/160 columns with screenshots and frame timing | partial: real full-screen shell screenshots exist in `docs/ux/tui-width-screenshots-2026-12-30.json`; agent-integrated frames and timing pending |
| memory scaling | synthetic transcript sizes 10/100/1000 messages | pending |

## Current honest summary

- Blood test gate currently passes all in-repo Blood tests; exact count is reported with each milestone commit.
- P0 workflow parity is far below the 95% target because full-screen TUI, persistent/navigation LSP, semantic cancellation, exact compaction, server/ACP, and structured incremental rendering are missing.
- The first startup and one-run synthetic scenario baseline exists in `docs/BENCHMARKS.md`; no broad performance superiority is claimed because the implementations do not yet have equivalent feature load or repeated distributions.
- No upstream feature is considered verified unless either a Blood unit/integration test or a scripted synthetic mock-provider scenario is recorded. Manual exploratory behavior is not counted as pass.
