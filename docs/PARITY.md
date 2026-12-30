# Crush parity ledger

Reference: `charmbracelet/crush` at `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9` (2026-12-29).

Statuses:

- **done** — implemented and covered by tests in this repository
- **partial** — useful subset implemented; known gaps listed
- **planned** — not yet implemented
- **blocked** — waiting on a Blood toolchain/package/platform capability

## Scoreboard

| Area | Status | Notes |
| --- | --- | --- |
| Blood package scaffold | partial | Package, CLI entry, smoke test, initial command dispatch |
| CLI surface | partial | Persistent global flag parser, mutual-exclusion validation, `help`, `version`, `dirs`, `models`, `schema`, `run`, session list/show/last/rename/delete with RFC3339 JSON list timestamps and newest-first ordering, plugin lifecycle, stats, and logs; server/ACP/login/usage/update-providers, exact show/mutation schemas, and remaining output schemas still missing |
| Directory resolution | partial | XDG/data/config/cache resolution without full upstream compatibility or `--data-dir` merging |
| Agent runtime | partial | Bounded streaming-wire coder loop exists with OpenAI-compatible function calling and the growing local/network/job/task tool surface plus synchronous subagents. Fullscreen in-process provider and managed bash subprocess cancellation are now proven for narrow synthetic workflows; mid-turn/exact upstream compaction, detached subagents, complete cancellation propagation through every tool/hook/MCP/LSP operation, and full multi-agent orchestration remain pending |
| Provider runtime | partial | HTTP/TLS dependencies locked; OpenAI-compatible chat-completions streaming, streaming OpenAI Responses and streaming Anthropic messages wire protocols, fragmented SSE accumulation for all three, env/config provider selection, upstream object-shaped provider model catalogs plus legacy string lists, `/models` auto-discovery when no configured model exists, configured extra HTTP headers, large/small role selection, max_tokens/reasoning/sampling defaults, provider system_prompt_prefix, bootstrap session-affinity headers, provider extra_body merging, response decoding, usage model bootstrap, and small-model session-title generation implemented; exact retry/cancellation policy, cache-token/provider-reported cost precedence, cost-limit integration for title/compaction utility requests, exact cost-limit UX, and broad provider catalog pending |
| Interactive TUI | partial | Line-oriented interactive loop drives the real agent and session continuation, with slash-command model selection and validated session switching, fuzzy `/files` search, manual compaction, and incremental assistant-text output. The native `pkg/tui` fullscreen shell now executes normal prompts in-process by default through typed structured agent events; streaming text, usage, tool starts, permissions, warnings, completion metadata, and double-Escape cancellation no longer use stdout scraping. notifications, queue clearing, editor/dialog/mouse model, full CommonMark/GFM/Glamour rendering, structured tool-output rendering, exact upstream dialogs/layout/themes/interactions, complete preview/confirm compaction semantics, and many lifecycle details remain pending |
| Non-interactive run | partial | Executes a bounded tool-using streaming-wire coder loop, persists intermediate transcript events, and can resume by explicit or latest session; tool-call/markdown streaming rendering, exact upstream continuation semantics, and full permissions missing |
| Session persistence | partial | JSONL bootstrap persists user, assistant tool-call, tool-result, and final-assistant messages with resumable metadata; assistant metadata records per-response prompt/completion/total token usage while legacy raw tool-call arrays still decode; small-model generated session titles are saved for new sessions; public session identifiers now use the exact upstream XXH3-64 hash of the UUID for list output and hash-prefix resolution while retaining the UUID internally/in JSON `uuid`; list/show/last/rename/delete exist; per-session estimated cost aggregates persist; manual and post-turn automatic compaction write small-model-generated system checkpoints that hide earlier messages from future provider requests while preserving the append-only journal; fullscreen models now include an upstream-shaped Switch Model picker for the measured fixture with large/small radio toggle, correct placeholders/help, configured local first row, small-mode provider info/configured group layout, and a compact embedded Catwalk v3.14.11 catalog covering 52 providers and 2102 model entries with MIT license attribution; machine-owned global large-model/recent-model preferences are merged, restart loading matches the measured project-precedence fixture, same-process recents are deduplicated newest-first and capped at five, scroll-to-selection/proportional scrollbar behavior is reproduced, small tab selection uses the actual configured/recent rows without artificial provider-labelled fallback rows, small selection updates only the small runtime role while preserving the visible large model, machine-owned small preference/recent JSON is persisted, and the next in-process turn uses the picked small model for title generation while the large model continues serving agent requests in the measured fixture; large selections now update the effective global preference while pinning the current session, executing turns pin their effective selection, existing sessions stick to their last available assistant reply when no in-memory pin exists, non-interactive resumed runs reconstruct the same sticky model across process restarts and fall back to the configured default when that reply model is no longer offered, and switching back to an earlier fullscreen session restores its original model in a measured two-session workflow, and measured `prism` filtering reproduces upstream Hyper/AIHubMix/OpenRouter rows plus conditional ctrl+e help; fullscreen sessions now include an upstream-shaped rich picker with newest-first metadata ordering, humanized timestamps, fuzzy title filtering, wrapping keyboard navigation, direct ctrl+s opening, silent selection/new-session reset, ctrl+r rename with persisted metadata, ctrl+x delete confirmation with persisted removal, and measured central-row equality against upstream for a deterministic three-session fixture; fullscreen compaction now stages preview checkpoints, renders the scissors/session-summary card with machine-generated counts and transcript pointer, writes a pre-compaction transcript sidecar, supports keep/discard plus a first-generation redo-with-notes path, preserves replaced rows in the visible transcript while using the checkpoint as the future provider-context boundary, keeps the collapsed inline checkpoint prompt visible but unfocused with normal editor input suppressed, and exposes palette Keep/Discard/Restore actions; SQLite, mid-turn/exact upstream checkpointing, memory ledgers, cut planning/token budgets, exact restore metadata semantics, streaming checkpoint progress, exact sidecar lifecycle, and exact preview presentation pending |
| Built-in tools | partial | Ten core local/network tools exist; file-mutating and view/download schemas now use upstream file_path names, and fetch can save file_path bodies with legacy path input accepted internally; registry coverage, upstream edge semantics, grep include/literal_text implemented, comprehensive capping, file tracking, and remaining tool families pending |
| Permissions | partial | Read-only tools are allowed in normal mode; safe shell subset, configured exact simple safe_commands plus command/write/tool allowlists, credential-path protection, canonical project-root confinement against symlink escapes, tool-output role containment, yolo dangerous-command blocking, sysadmin override, interactive once/session prompts for bash/write/network/custom tools, exact per-session grant persistence, and a fullscreen normal-mode permission-answer bridge exist; full upstream command analysis, rich dialogs, broad program-level/persistent approvals, once/deny fullscreen matrix, cancellation-aware dialog semantics, and audit state pending |
| MCP | partial | Stdio MCP servers connect through Blood `mcp.process`, and Streamable HTTP MCP servers connect through Blood `mcp.http` with dual-era negotiation, static headers, retries, discovery, and calls; both project tools as namespaced model tools and flatten text/resource-link results. Persistent lifecycle, deprecated HTTP+SSE, prompts, OAuth, approvals, health, channels, and resource spill semantics pending |
| LSP | partial | Bounded synchronous Content-Length framed client powers diagnostics and grep-candidate definition/references/symbols/replace/rename/call hierarchy for configured/discovered servers; persistent manager/lifecycle reuse, full auto-discovery registry, exact whole-project scaling/cancellation, approval snapshots/diff metadata/file history, resource operations, and edit synchronization pending |
| Server/client mode | planned | HTTP API and workspace sharing pending |
| ACP | planned | Editor protocol pending |
| Hooks | partial | PreToolUse/PostToolUse/PostToolUseFailure plus SessionStart/SessionEnd and top-level TurnStart/TurnEnd/StopFailure execution, tolerant event-name lookup, stdin payloads, allow/deny decisions, exit 2/49 handling, timeout, and on_error=deny implemented; TurnEnd carries last_assistant_message, SessionStart carries startup/resume source, SessionEnd carries exit reason, and lifecycle payloads omit tool fields; parallel execution, halt propagation, non-string output rewriting, hookSpecificOutput compatibility, compaction/permission/interrupt events, precise app-exit ordering, and exact non-interactive semantics pending |
| Plugins | planned | Install/update/lock/digest behavior pending |
| Skills/custom commands | partial | Agent Skill discovery in conventional project/global roots, metadata parsing, deduplication, disabled filtering, and available_skills prompt injection implemented; full YAML validation, builtins, tracking, invocation, and instructions loading pending |
| OAuth/login | planned | Provider-specific flows pending |
| Stats/logs/history | planned | Storage and commands pending |
| Cross-platform packaging | planned | Native Linux/macOS/Windows builds and installers pending |

## Evidence matrix

The explicit feature/command/config/security/performance matrix lives in [PARITY_MATRIX.md](PARITY_MATRIX.md). Raw synthetic mock-provider and startup benchmark evidence lives in [BENCHMARKS.md](BENCHMARKS.md) and [docs/benchmarks/](benchmarks/). Those documents are stricter than the summary rows below: no invented parity is counted there.

## CLI command parity

| Upstream command/flag | Status | Blood implementation notes |
| --- | --- | --- |
| `crush` interactive root | partial | Starts a line-oriented interactive loop; full terminal UI pending |
| `crush run PROMPT` | partial | Executes a bounded tool-using coder loop when a provider is configured; positional prompts plus piped/redirected stdin work, while cancellation of never-closing pipes and exact stdin file-type behavior are pending |
| `crush --cwd/-c` | partial | Parsed globally before or after subcommands and used as the project root |
| `crush --data-dir/-D` | partial | Parsed globally and used for session storage; full upstream merging semantics missing |
| `crush --debug/-d` | planned | Debug logging pipeline missing |
| `crush --host/-H` | planned | Client/server connection missing |
| `crush --yolo/-y`, `-yy` | partial | CLI parsing, mode derivation, and first non-interactive enforcement rules implemented |
| `crush --sysadmin` | partial | CLI parsing, mode derivation, and first non-interactive enforcement rules implemented |
| `crush --normal` | partial | CLI parsing, mode derivation, and first non-interactive enforcement rules implemented |
| `crush --clean` | planned | Clean-state isolation missing |
| `crush --channels` | planned | MCP channels missing |
| `crush --prompt` | planned | Prompt flag injection missing |
| `crush --session/-s` | partial | Parsed and implemented for transcript reconstruction in `run` |
| `crush --continue/-C` | partial | Parsed and implemented for transcript reconstruction in `run` |
| `crush run --quiet` | planned | Spinner/output mode missing |
| `crush run --verbose` | partial | Tool call start/completion diagnostics stream to stderr; full provider/event/log streaming pending |
| `crush run --model/-m` | partial | Bare and provider-qualified overrides affect the outbound model; catalog disambiguation, validation, and small-model coupling pending |
| `crush run --small-model` | partial | Flag parses, overrides session metadata, and falls back to models.small metadata, and is used by session titles plus manual compaction; exact secondary-model lifecycle remains pending |
| `crush compact` | partial | Compacts latest/selected session through a small-model summary checkpoint; post-turn automatic compaction uses upstream reserve ratios; exact pre-request trigger/preview/splitting/footer/undo/memory behavior pending |
| `crush run --reasoning-effort` | partial | Value is sent as OpenAI-compatible `reasoning_effort` or Responses reasoning effort; provider/model capability validation pending |
| `crush acp` | planned | Agent Client Protocol endpoint missing |
| `crush dirs` | partial | Prints data/config/cache paths; upstream exact layout still needs verification |
| `crush projects` | planned | Project list/prune operations missing |
| `crush update-providers` | planned | Catwalk/provider catalog refresh missing |
| `crush logs` | partial | Reads bootstrap crush.log, supports --tail and polling --follow; upstream structured log formatting, redaction, rotation, and exact follow behavior pending |
| `crush login` | planned | OAuth/API key flow missing |
| `crush logout` | planned | Credential removal missing |
| `crush schema` | partial | Bootstrap schema only; complete generated schema missing |
| `crush stats` | partial | Generates `<data>/stats/index.html` with total sessions/messages/token cards, message-aware UTC usage-by-day, assistant-model counts, hourly activity bars, and tool-use counts; supports `--all` project-registry aggregation and recursive `--crawl-dir` discovery of session stores; cost estimation, local-time grouping, exact SQLite precision, response-time analytics, heatmap/interactive upstream dashboard, browser opening, and precise project semantics pending |
| `crush session` subcommands | partial | `list` and `show` work against the bootstrap JSONL store; delete/export/resume missing |
| `crush server` | planned | Daemon/socket/HTTP lifecycle missing |
| `crush plugin` subcommands | partial | install, update, list/ls, uninstall/remove/rm, and trust are implemented with GitHub commit resolution, tarball download, root-shell extraction, SHA-256 manifests, local-modification detection, scope flags, force, and JSON list output; exact output styling, update-all partial failure details, atomic rollback hardness, private-registry configurability, and every upstream edge diagnostic pending |
| shell completion/manpages | planned | Not yet scoped |

## Built-in tool parity

Each row corresponds to a tool implementation or closely related tool family in upstream `internal/agent/tools`.

| Tool/family | Status | Required behavior |
| --- | --- | --- |
| `bash` | partial | Shell commands start through background-job machinery with upstream sequential uppercase-hex shell IDs, finish synchronously when fast, migrate after `auto_background_after` (default 60 seconds), use a one-second fast-failure wait for explicit background jobs, and emit upstream `<cwd>` framing, `no output`, `Exit code N`, and next-step wording; synchronous and `job_output` results use upstream-shaped 50 KiB/2000-line middle-preserving truncation, ANSI stripping, omitted-line notes, and spill files. Fullscreen cancellation now cooperatively terminates the active managed shell process group in a narrow in-process xterm proof. Live completion reports, separate stderr/exit metadata, job-list duration/accounting details, pruning/retention, cancellation of explicit user background jobs at session exit, exact command analysis/permissions, and full job lifecycle pending. `timeout_ms` remains a deliberate security extension absent upstream |
| `view` | partial | UTF-8 reads now use upstream `<file>` framing, six-column pipe line numbers, 200-line default windows, 2000-byte line truncation, 200 KiB section caps, more-lines hints, CR trimming, and strict project/symlink validation; image/binary typed content, exact secret redaction windows, resource metadata, and diagnostics pending |
| `write` | partial | Create/overwrite UTF-8 files with parent creation, project confinement, first permission checks, and session-scoped read/freshness enforcement for existing files; exact timestamp formatting, diff metadata/file history, secret redaction, and post-edit diagnostics pending |
| `edit` / `edit_batch` | partial | Exact replacement, upstream-style empty-`old_string` file creation, atomic `edits`/retired `multiedit` batches, whole-line whitespace-normalized fallback with indentation adaptation, upstream correction notes, and CRLF-majority line-ending preservation exist; Unicode-whitespace exactness, mismatch diagnostic hints, per-line mixed-ending restoration, exact file-history snapshots/diff metadata, secret redaction, and post-edit diagnostics pending |
| `ls` | partial | Sorted recursive-independent directory listing with directory markers; ignore handling and metadata formatting pending |
| `glob` | partial | Deterministic recursive matching for `*`, `**`, and `?`; bracket classes and full glob edge semantics pending |
| `grep` / ripgrep integration | partial | Recursive regex search using Blood regex with result limits and non-UTF-8 skipping; context, binary behavior, ignore files, and rg parity pending |
| `fetch` / `web_fetch` | partial | `fetch` now exposes upstream schema fields (`format`, `timeout`, `file_path`), exact URL/format validation, 200-only status handling, 100 KiB truncation wording, and markdown code-fence wrapping; save responses use upstream byte-count/content-type wording. HTML-to-markdown/text extraction, body-only HTML mode, timeout enforcement, secret redaction/token-boundary slack, permissions by origin, and separate nested `web_fetch` behavior pending |
| `web_search` | planned | Search provider integration and result formatting |
| `download` | legacy | Not advertised as a current standalone tool, matching upstream; binary saving is folded into `fetch(file_path)` with canonical-confined writes, parent creation, symlink-escape rejection, upstream success wording, and write-permission gating. Resume/progress/streaming large-file behavior pending |
| `diagnostics` | planned | LSP diagnostic aggregation |
| `lsp_definition` | partial | Grep-candidate iteration over multiple occurrences with qualified-symbol offsets and non-identifier rejection, framed one-shot LSP definition, and source context; persistent lifecycle and exact upstream coordinate behavior pending |
| `lsp_call_hierarchy` | partial | Grep-candidate prepare/incoming/outgoing sequence in one framed server lifecycle with upstream-shaped caller/callee output; persistent lifecycle and multi-item trees pending |
| `lsp_rename` | partial | Grep-candidate rename requests plus confined `changes`/TextDocumentEdit workspace edits, UTF-16 position conversion, overlap refusal, prepared multi-file contents, and durable writes; approval snapshots/diff metadata/resource operations/persistent sync pending |
| `lsp_restart` | partial | Advertised with upstream schema and exact no-running-client responses for the current one-shot lifecycle; persistent client restart/reset and unavailable-server lifecycle pending |
| `list_mcp_resources` | partial | Lists resources from one named stdio or Streamable HTTP MCP server, formats title/URI/description/MIME/size in sorted upstream shape, applies permission prompts, and treats unsupported `resources/list` as no resources; persistent manager cache, exact health state, and spill semantics pending |
| `read_mcp_resource` | partial | Reads one resource URI from stdio or Streamable HTTP MCP, passes text through, decodes NUL-free UTF-8 blobs, replaces other binary blobs with safe placeholders, and applies permission prompts; persistent lifecycle, exact spill/truncation, and rich binary metadata pending |
| MCP dynamic tools | partial | Stdio and Streamable HTTP tools are projected as `mcp__<server>__<tool>` with upstream schemas, enabled/disabled tool filtering, and text/resource-link result flattening; persistent sessions, approvals, annotations, structured output, binary tool content, resource spill/caching, and channel events pending |
| `todos` | partial | Full-list replacement validates statuses, persists per session, and returns upstream-style progress summary; exact transition metadata and TUI rendering pending |
| `question` | partial | Interactive line-oriented structured questions support 1-5 yes_no/single_choice/multi_choice/free_text entries, numbered choice mapping, cancellation, and answer feedback; tabbed TUI confirmation, rich markdown, keyboard multi-select, metadata, cancellation propagation, and ACP forms pending |
| `recall` | planned | Prior-session/context recall |
| `lsp_replace_symbol` | partial | DocumentSymbol-driven replace/add_before/add_after/delete over whole spanned lines with durable writes and normal write-permission integration; approval snapshots, diff metadata, post-edit diagnostics, and exact workspace-edit engine pending |
| `lsp_symbols` | partial | Framed one-shot `textDocument/documentSymbol` recursive outlines with upstream kind names and one-based line labels; persistent lifecycle pending |
| `lsp_references` | partial | Grep-candidate iteration skipping server-rejected non-identifiers and empty project-wide results, framed one-shot LSP references grouped by file; persistent lifecycle pending |
| `references` | planned | Context reference insertion |
| `sourcegraph` | planned | Remote code search integration |
| `terminal` | planned | Terminal/session interaction support |
| `crush_info` | partial | Reports active model/provider, small model, permission mode, hooks, custom tools, sorted configured LSP/MCP server sections, skill count, optional logs/models sections; runtime MCP/LSP health/state, config staleness, exact upstream formatting, and subagent catalog pending |
| `crush_logs` | planned | Log retrieval tool |
| `job_output`, `job_kill` | partial | Filesystem-backed session jobs can be listed/read with optional bounded wait and terminated; terminal-state reattachment, progress events, completion reports, redaction, and exact output formatting pending |
| custom configured tools | partial | Shell-backed custom_tools decode, expose dynamic schemas to the model, support named actions with per-action commands/params/required/skip_permission, pass params as shell variables plus JSON stdin, export CRUSH_TOOL_* context, honor timeout/env, and deep-merge later overrides with plugin declarations; display templates, full schema+action merging, validation diagnostics, output spilling, and exact permission prompts pending |

## Terminal evidence

Real local X11 xterm screenshots at exact 80, 120, and 160 column geometry are stored in `docs/ux/`. Current fullscreen evidence proves in-process mock-provider execution, queued input while a turn is running, markdown/code/diff styling, typed normal-mode permission continuation, rich sessions picker/filter/silent switching plus compact bootstrap behavior, and double-Escape cancellation. `tui-agent-cancel-proof-2026-12-30.json` records the in-process provider cancellation proof: no child agent process, no completed reply, and peer close/write failure about 22 ms after cancellation in the latest recorded run. `tui-agent-tool-cancel-proof-2026-12-30.json` records cancellation during an active managed bash subprocess: the process group disappeared in about 73 ms in the repeated post-fix run, no second agent step occurred, and no completed reply was persisted; before the fix the same harness left the shell/sleep process group running and failed. These are narrow synthetic workflow proofs, not complete upstream cancellation or UX parity. `/compact` is now native in-process in the default worker and has upstream-shaped instructions collection, transcript sidecar, checkpoint card, a basic keep/discard/redo-with-notes preview lifecycle, measured commands-palette routing for preview/direct compaction, palette Keep/Discard/Restore actions, and measured collapsed-inline focus semantics; sessions mouse/highlighting nuances, exact restore metadata, memory/cut budgeting, streaming checkpoint progress, most command actions/categories, and rich dialog presentation beyond the measured compaction rows remain pending.

## Configuration parity

| Feature | Status | Notes |
| --- | --- | --- |
| `crush.json` loading | partial | Typed decode, system/user-config discovery, upward project discovery to the git boundary, crush.json/.crush.json precedence, and provider/model map merging implemented; validation, full deep-merge semantics, machine-owned data config and exact migration behavior pending |
| `crushrc` Bash config | partial | crushrc/.crushrc files execute through Bash with shell semantics and Crush-shaped builtins for provider/model/mcp/hook/permissions/option/tool/export records; user stdout is separated from the config wire, values may use shell expansion and multiline quoting, and shell files override JSON in the same directory; full builtin surface, removal merging nuances, stateful query builtins, LSP/OAuth/gateway/prompt/compaction options, exact export application, diagnostics, and custom-tool precedence exception pending |
| `.crush` project config | partial | `.crush.json` participates in upward project merging and overrides `crush.json` in the same directory; `.crushrc` is also executed and takes precedence over JSON; `.crush` plugin shell loading/install scope implemented, skills directories pending |
| user config directory | partial | crush.json discovery implemented; XDG/CRUSH_CONFIG_DIR layering is partial |
| environment variable expansion | partial | `$VAR` and `${VAR}` expansion implemented for credential templates; command substitution and full shell semantics pending |
| provider definitions | partial | Legacy/v3 type normalization maps openai/azure to Responses, openai-compat/OpenRouter/Vercel/Google/local types to completions, and anthropic/bedrock to messages; OAuth, catalog programs/enrichment, usage meters, gateways, and full schema pending |
| model discovery | partial | Providers with `discover_models` enabled fetch OpenAI-style `/models` when no configured model is available, use the first discovered id, send bearer/extra headers, and treat discovery failure as non-fatal; merging full model metadata, provider-specific enrichment endpoints, catalog jq programs, caching, update-providers, and validation remain pending |
| model selection aliases | partial | `models.large` provider precedence and `models.small` runtime resolution are implemented; synchronous subagents use the small model selection, `--small-model` overrides it with validation, and absent small configuration falls back to the effective large selection; broader aliases/default roles, catalog metadata, and exact CLI validation diagnostics pending |
| permissions config | partial | default_mode selects normal/yolo/sysadmin when no explicit mode flag is present, allowed_commands exact/prefix rules allow otherwise-denied bash commands in normal mode, safe_commands exact simple command lines skip bash prompts after whitespace normalization, and allowed_write_paths exact/directory-boundary rules allow otherwise-denied write/edit/multiedit/download paths in normal mode, allowed_tools preapproves named builtin/custom tools and custom tool:action pairs in normal mode, and options.disabled_tools removes tools from the schema plus defensively rejects direct calls; full rule language, broad persistent prompt approvals, rich prompt UI, cancellation, and audit state pending; interactive ask/deny/once/session decisions are end-to-end tested in docs/integrations/permissions-interactive-blood-2026-12-30.json |
| MCP server config | partial | `mcp` maps decode and merge command/args/type/disabled/enabled_tools/disabled_tools/timeout/tool_timeout/url/env/headers shapes; stdio command/args/filtering/timeouts and HTTP URL/headers/timeouts are used, while env expansion, deprecated SSE, and OAuth remain pending |
| LSP server config | partial | JSON and crushrc command/args/env/filetypes/root markers/init/options/timeout decode and merge; runtime applies command/args/env/filetypes/options/timeout and bounded auto-discovery for common PATH servers with non-recursive root-marker matching; full powernap registry/user lifecycle/settings pending |
| hooks config | partial | Tool and turn hook entries decode/merge with name, matcher, command, timeout, and on_error; event lookup accepts case/underscore/hyphen spelling variants |
| keybindings/themes/options | planned | TUI integration dependent |
| plugins as trusted shell config | partial | Non-hidden *.sh files in global and project plugins directories, including exactly one directory down, are discovered in upstream path order and executed through the crushrc Bash harness before project config; custom-tool precedence exception and exact trust diagnostics pending |
| schema generation | partial | Placeholder schema output only |
| context files (`AGENTS.md`, `CRUSH.md`, etc.) | partial | Root-file discovery in upstream precedence order and project_context XML injection into the system prompt implemented; recursive rules, symlink deduplication, and exact path expansion semantics pending |

## Provider/model parity

| Provider area | Status | Notes |
| --- | --- | --- |
| OpenAI-compatible chat completions | partial | Non-streaming `/chat/completions` plus streaming SSE with function-call accumulation work against mock servers; incremental rendering, vision, provider extensions, and exact per-provider quirks missing |
| Anthropic messages | partial | Config/env provider selection, bare-host or already-versioned base URL normalization, `/messages` requests, x-api-key/version headers, system extraction, alternating block transcript conversion, grouped tool results, tool_use adaptation, sampling/max_tokens, usage adaptation, and extra_body merge work; incremental SSE callbacks, thinking blocks, images/files, cache control, betas, OAuth, and exact model capabilities pending |
| Hyper | planned | Auth and catalog behavior required |
| OpenAI first-party | partial | Streaming Responses API requests, instructions extraction, typed input history, flat function tools, output-item/text/argument SSE accumulation, function_call/function_call_output adaptation, reasoning effort, max_output_tokens, sampling, usage adaptation, legacy openai type mapping, and env selection implemented; incremental callbacks, store/conversation state, images/files, built-in tools, service tiers, and exact model metadata pending |
| Gemini | planned | Wire format and OAuth/API-key variants |
| OpenRouter | planned | OpenAI-compatible plus catalog details |
| AWS Bedrock | planned | SigV4/auth refresh/model specifics |
| Vertex AI | planned | Google auth and endpoint construction |
| GitHub Copilot | planned | OAuth/device flow and headers |
| local Ollama/LM Studio compatible servers | planned | Discovery and OpenAI-compatible paths |
| custom providers | partial | User-configured base URLs, completions/responses/messages type normalization, headers, body, affinity, and model defaults work for configured providers; full catalog provider types, OAuth, discovery, gateways, and rewrite programs pending |
| model discovery `/v1/models` | planned | Merge/override semantics missing |
| Catwalk catalog update | planned | `update-providers` missing |
| streaming responses | partial | OpenAI-compatible chat-completions SSE, OpenAI Responses SSE, and Anthropic messages SSE parse fragmented text/tool deltas into final internal responses; fullscreen in-process streaming and provider-connection cancellation are proven in narrow loopback workflows, while exact retry/cancellation matrix and UI/server event normalization remain pending |
| tool calling | planned | Provider-specific schema/result conversion |
| vision/audio/file inputs | planned | Multimodal content normalization |
| reasoning/thinking controls | planned | Effort validation and redaction |
| cost/token accounting | partial | Chat-completions, Anthropic, and Responses usage counts feed session metadata; prompt/completion counters now mirror upstream latest-step context semantics while total tokens/cost accumulate; full cost/model metadata and per-message accounting pending |

## Agent runtime parity

| Feature | Status | Notes |
| --- | --- | --- |
| main coder agent | planned | Core conversational coding loop |
| plan agent/mode | planned | Read-only planning behavior and handoff |
| task subagent | partial | Synchronous `agent` tool delegates a self-contained prompt to a bounded child run using the resolved small-model provider selection when configured, with read/write tool filtering and no nested delegation; separate child sessions, detached dispatch/send/status/stop lifecycle, parallel events, usage aggregation, plan-mode rules, and exact task prompt pending |
| system prompt templates | partial | Base prompt, provider prefix, permission mode, and project context injection implemented; full Go-template environment/git/tools/skills rendering pending |
| project context files | partial | AGENTS/CRUSH/CLAUDE/GEMINI root variants plus configured options.context_paths load into the coder prompt; global defaults/configured paths also load into user_preferences; recursive forms pending |
| message compaction | partial | Request-view pruning replaces stale large tool outputs once estimated context reaches 60%, preserving the persisted transcript and newest tool observation; exact tokenizer, pre-request/mid-turn automatic compaction, exact checkpoint splitting/footer/sidecar/memory ledger/preview/undo, and exact continuation state pending; bootstrap manual model-generated checkpoints now exist |
| cancellation/interruption | partial | Fullscreen double-Escape performs in-process scope cancellation, closes a live mock provider connection in about 22-25 ms in recorded runs, terminates an active managed bash process group in about 73-129 ms, suppresses completed replies, and avoids child agent processes; upstream queue clearing, Ctrl-C/ACP/server cancellation, cancellation of hooks/MCP/LSP/subagents/custom tools/explicit background jobs, and exact UI semantics remain pending |
| parallel tool execution | planned | Upstream semantics need mirror tests |
| permission prompts | partial | Interactive line prompts can approve once, persist exact session grants, and persist conservative simple-command program grants; fullscreen normal mode renders an upstream-shaped bash permission dialog/tool card with direct allow/session/deny keys, typed in-process decisions, and exact session-grant continuation; deterministic paired tmux workflows reach zero canonical visually significant cell+SGR mismatches at 60x20, 80x24, 120x30, and 160x40 for prompt and post-completion frames; other tools, fullscreen once/deny matrix, upstream analyzer breadth, diffs, audit state, cancellation-while-dialog semantics, and ACP forms pending |
| hook pre-tool decisions | partial | Allow/deny plus shallow updated_input rewriting implemented; rich ask flow, halt propagation, exact Claude compatibility, and non-string output rewriting pending |
| file tracking | planned | Files touched per session |
| usage tracking | partial | Token usage is tracked; upstream-shaped pricing metadata now decodes into provider selections, but cost calculation and budget enforcement are pending |
| queued user messages | planned | Interactive steering while running |
| structured output/streaming events | planned | UI/server/ACP event bus |

## Persistence parity

| Feature | Status | Notes |
| --- | --- | --- |
| SQLite schema/migrations | planned | Upstream uses SQLite + sqlc |
| sessions CRUD | planned | Required for resume/list/show/delete |
| messages/tool results persistence | planned | Large content and binary metadata |
| prompt history | planned | Shell-like history behavior |
| background job records | partial | Per-session detached job metadata/output/exit files persist under the data directory; cross-process reattachment is file-based, but upstream in-memory terminal state and event lifecycle remain pending |
| file tracker records | planned | Session diff/file list |
| usage ledger | planned | Costs and tokens by model/session |
| logs | planned | Structured ring/file logging |
| data-directory migration | planned | Compatibility/upgrade behavior; catwalk v2 model fields already migrate in memory but are not atomically persisted yet |

## Integration parity

| Integration | Status | Notes |
| --- | --- | --- |
| MCP stdio | partial | Uses Blood `mcp.process` for bounded newline JSON-RPC startup in the workspace directory, auto/legacy negotiation, list/call, resources, prompts, stderr tails, and clean close; connections are currently short-lived per discovery/call rather than persistent session children |
| MCP HTTP/SSE | partial | Streamable HTTP discovery/calls/resources/prompts use `mcp.http` with modern/legacy negotiation, static request headers, response decoding, retries, and bounded per-call sessions; deprecated HTTP+SSE, reconnecting persistent sessions, and unsolicited channels pending |
| MCP OAuth | planned | Remote server sign-in |
| MCP channels | planned | Server-initiated events into sessions |
| LSP auto-discovery | planned | Per-language server detection |
| LSP document synchronization | partial | One-shot didOpen plus publishDiagnostics wait and clean shutdown/exit for file or capped project scans; persistent open/change/save/workspace state pending |
| hooks | partial | Sequential tool/turn stdin payloads and first decision parsing implemented; parallel execution, halt propagation, non-string output rewrites, and compaction/permission/interrupt events pending |
| skills | partial | Project/global recursive discovery and prompt metadata injection implemented; full spec validation, builtin catalog, repo toggles, tracking, and invocation pending |
| LSP server discovery/config | partial | Configured servers plus bounded auto-discovery for common powernap servers with PATH/root-marker/filetype gating; persistent lifecycle and full registry pending |
| custom commands | planned | Markdown/command definitions and execution |
| plugins | partial | Trusted shell loading/order plus GitHub install/update/list/uninstall/trust, commit pinning, SHA-256 digest locks, local edit detection, and project/global scopes implemented; atomic rollback hardness, exact CLI polish/diagnostics, private endpoint configurability, and custom-tool precedence exception pending |
| clipboard/terminal hyperlinks | planned | Platform terminal integration |
| pinentry/ssh-askpass | planned | Native credential prompts and security key notices |

## Interface parity

| Interface | Status | Notes |
| --- | --- | --- |
| interactive chat TUI | partial | Basic prompt/response loop and question prompts exist with typeahead-safe unbuffered line input; simple `@path` mentions expand to upstream-shaped text attachments; line-oriented `/model` validated cross-provider runtime switching and `/session` selection commands exist; native full-screen shell behind `CRUSH_TUI=1` now implements ctrl+b/palette sidebar compact mode with machine-owned `options.tui.compact_mode` persistence verified across restart in `tests/tui_sidebar_toggle.py`, plus measured transparency/mouse palette actions with machine-owned `options.tui.transparent`/`mouse`, restart label decoding, exact initial button-motion+SGR tmux mouse-capture flags with full capture release after Disable Mouse, and OSC background ownership/restore in `tests/tui_options_toggle.py`, and uses upstream-shaped Charm header/logo landing with the source-compatible letterform composition, cached random stretch selection, version truncation, and stepped diagonal field, user/assistant spacing, YOLO banner, `:::` editor, key-hint footer, ANSI-256 colors, and assistant metadata; paired tmux cell evidence at 80x24, 120x30, and 160x40 has zero plain-cell row mismatches for the deterministic simple prompt workflow in `docs/visual-parity/`, including the 32-column noncompact sidebar; canonical visually significant cell+SGR is zero for that narrow workflow while raw encoder bytes still differ; nonblocking in-process agent integration, exact glamour/tool rendering, model picker/fuzzy completion/permission dialogs still pending |
| markdown/syntax rendering | partial | Full-screen transcript uses native `pkg/syntax` for fenced code tokens, semantic colors for heading/diff lines, upstream-shaped block spacing, ANSI-256 bold/italic/code/link/strike plus list/quote rendering; the deterministic 80x24/120x30/160x40 visual workflow now matches upstream plain cells exactly for simple inline markdown, while nested inline markup, full CommonMark/GFM blocks, Unicode/grapheme-aware narrow wrapping, tables, raw encoder-identical blank-cell SGR state, and glamour-compatible styling pending; ASCII intraword underscore words such as `drop_blood_x` now remain literal instead of being falsely emphasized, and wide-chat unbroken lines use the measured upstream content-width wrapping row shape rather than clipping away tail output |
| diff rendering | partial | Unified-diff context and +/- lines receive semantic colors in fullscreen transcript; exact edit-preview cards, side-by-side/word diffs, and structured tool diff events pending |
| spinner/progress/elapsed time | planned | Agent/tool progress |
| mouse/keyboard bindings | planned | Terminal input decoder |
| model picker/login flow | partial | Fullscreen picker lists configured provider models and compact Catwalk catalog, filters/navigates like upstream, and configured selection updates runtime model/sidebar/success notice in a paired physical two-model proof; provider authentication/edit actions, exact selection build-validation/error UX, cross-provider custom-provider grouping nuances, mouse, and broader built-in provider availability semantics remain pending |
| server HTTP API | planned | Shared project backend |
| ACP stdio protocol | planned | Zed/JetBrains editor integration |
| machine-readable logs/events | planned | Client and debugging support |


## Paired visual terminal evidence, 2026-12-30

`tests/visual_parity.py` now runs the exact upstream Go oracle `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9` and the Blood binary against the same synthetic project and deterministic loopback OpenAI-compatible provider in paired tmux terminals. It captures plain cells plus SGR state without font dependence. Raw artifacts live in `docs/visual-parity/`.

Current honest result:

| Grid | Plain-cell final workflow | SGR final workflow | Initial landing | Main responsive gap |
| --- | --- | --- | --- | --- |
| 80x24 | 0/24 row mismatches for the simple deterministic markdown prompt | raw capture not matching; canonical visually significant cell+SGR mismatches are 0/80x24 cells for this workflow | letterforms/spacing/version truncation now follow the upstream algorithm, but rows can still differ in a pair because each process draws independent random stretch values | upstream random logo stretch is intentionally process-random; exact paired initial captures require retrying until the same random variant is drawn |
| 120x30 | 0/30 row mismatches for the simple deterministic markdown prompt | raw capture not matching; canonical visually significant cell+SGR mismatches are 0/120x30 cells for this workflow | letterforms/spacing/version truncation now follow the upstream algorithm, but rows can still differ in a pair because each process draws independent random stretch values | upstream random logo stretch is intentionally process-random; exact paired initial captures require retrying until the same random variant is drawn |
| 160x40 | 0/40 row mismatches for the simple deterministic markdown prompt | raw capture not matching; canonical visually significant cell+SGR mismatches are 0/160x40 cells for this workflow | letterforms/spacing/version truncation now follow the upstream algorithm, but rows can still differ in a pair because each process draws independent random stretch values | upstream random logo stretch is intentionally process-random; exact paired initial captures require retrying until the same random variant is drawn |
| 60x20 | 0/20 row mismatches for the simple deterministic markdown prompt | raw capture not matching; canonical visually significant cell+SGR mismatches are 0/60x20 cells for this workflow | letterforms/spacing/version truncation now follow the upstream algorithm, but rows can still differ in a pair because each process draws independent random stretch values | narrow style-preserving ASCII inline markdown wrapping is matched for this workflow; Unicode/grapheme wrapping remains incomplete; random initial variants require retry-matched comparison |

The 80x24/120x30/160x40/60x20 plain-cell matches are narrow milestones, not UI parity: they cover one simple prompt and inline markdown response. It does not include tool cards, permission dialogs, scrollback interaction, completions, mouse, resize transitions, themes, or repeated upstream randomized logo variants. The Blood landing logo now implements the upstream C/R/U/S/H letterforms, horizontal stretch ranges, cached index/width coupling, version truncation, and stepped diagonal field; remaining initial mismatch is random variant selection plus SGR/color state. SGR state is compared explicitly in two ways. Raw tmux captures still differ because Blood's terminal encoder intentionally treats foreground/bold/italic on plain blank cells as visually irrelevant pen state and because its reset/run byte encoding differs; `tests/cell_sgr_compare.py` therefore also reports a canonical visually significant cell comparison that preserves all nonblank style state plus blank background/underline/strike/reverse. That canonical comparison is currently zero-mismatch for the one deterministic simple markdown workflow at all four grid sizes. This is important evidence, but it is not full raw-encoder parity and not proof of other workflows.

## Paired permission-dialog terminal evidence, 2026-12-30

`tests/visual_permission_parity.py` runs the same exact upstream oracle and Blood binary sequentially against identical synthetic loopback provider traffic, terminal dimensions, environment shape, and project fixture. The harness is paired but not literally simultaneous: each side gets its own loopback server instance with the same deterministic response bytes and tmux geometry. It captures the pending permission frame and post-completion frame in `docs/visual-permission-parity/`.

Current measured permission-dialog result:

| Grid | Pending canonical cell+SGR | Final canonical cell+SGR | Raw pending mismatch | Raw final mismatch |
| --- | --- | --- | --- | --- |
| 60x20 | 0 rows / 0 cells | 0 rows / 0 cells | 10 rows / 41 cells | 10 rows / 46 cells |
| 80x24 | 0 rows / 0 cells | 0 rows / 0 cells | 17 rows / 69 cells | 15 rows / 46 cells |
| 120x30 | 0 rows / 0 cells | 0 rows / 0 cells | 19 rows / 90 cells | 20 rows / 77 cells |
| 160x40 | 0 rows / 0 cells | 0 rows / 0 cells | 23 rows / 96 cells | 21 rows / 87 cells |

The canonical comparison preserves every nonblank cell's character and SGR state plus blank-cell background/underline/strike/reverse. It normalizes random working/ready placeholder text, elapsed-second digits, and clock digits because the two processes independently randomize placeholders and are measured sequentially. Raw captures still differ primarily because Blood's terminal encoder treats foreground/bold/italic on plain blanks as visually irrelevant pen state and emits different SGR reset/run bytes; raw encoder parity remains open.

Dynamic resize lifecycle now has paired physical evidence in `tests/tui_dynamic_resize.py` and `docs/ux/tui-dynamic-resize-proof-2026-12-30.json`: one deterministic markdown turn starts at 80x24, resizes to 120x30 and then 60x20, and canonical tmux cell+SGR comparison is zero rows/zero cells at every stage. This proof also covers upstream-shaped compact-header detail truncation and custom-provider sidebar display when the configured model has no display name. It remains narrow evidence for that transcript path; raw encoder bytes, pixel rendering, mouse/scroll resize interaction, and other workflows remain open.

Chat focus and keyboard scrolling now have paired physical evidence in `tests/tui_focus_chat.py` and `docs/ux/tui-focus-chat-proof-2026-12-30.json`: at 80x24 the upstream and Blood normalized full plain rows match exactly for base, focused, two upward scroll states, downward/`j`/`k` restoration states, and editor return. Focus mode renders the upstream-shaped green assistant gutter, preserves user-message/metadata gutters, changes the editor prompt and footer labels, scrolls one visual row per Up/Down/`j`/`k`, and returns to editor focus without losing scroll position. Multi-message focus ownership, markdown/tool-card gutter variants, selection/copy shortcuts, mouse integration, SGR/pixel equality, and broad terminal sizes remain open.

Editor help lifecycle now has paired physical evidence in `tests/tui_help_toggle.py` and `docs/ux/tui-help-toggle-proof-2026-12-30.json`: direct `ctrl+g` collapses/expands/collapses the upstream-shaped help footer at 120x30, including exact key/description column rows and responsive column-suppression logic for narrower widths. The measured footer rows match upstream exactly. Narrow-height landing compression, transcript-focus variants, mouse/copy/selection shortcut behavior, and complete upstream help packing remain open.

Transcript mouse-wheel scrolling now has paired physical evidence in `tests/tui_mouse_wheel.py` and `docs/ux/tui-mouse-wheel-proof-2026-12-30.json`: wheel-up events over editor/header/chat move a deterministic numbered transcript by the same visible rows as upstream, wheel-down restores bottom positions, the custom narrow scrollbar track/thumb geometry and persistence match the measured upstream capture, and normalized full final plain rows match exactly. Click/drag/double-click, hover-dependent capture changes, horizontal scrolling, wide-layout scrollbar evidence, SGR/pixel equality, and resize/interaction combinations remain open.

This milestone now covers upstream source-shaped responsive permission behavior measured in the harness: force-fullscreen at 60x20, simple dialog sizing at larger widths, exact `Allow` / `Allow printf for Session` / `Deny` direct keys, centered stacked buttons in forced fullscreen, right-aligned horizontal buttons otherwise, title slash gradient, bash command/description/path rows, token/cost status, bottom-follow transcript scrolling without a fixture-visible scrollbar, width-aware header truncation, and upstream `keyhint` short-help packing through the status width. It remains narrow evidence for one synthetic bash permission workflow only. Other tool types, diff permission views, scrolling inside large permission content, fullscreen toggle, mouse/wheel behavior, danger styling, all responsive transitions, and complete upstream `fitChrome` degradation remain open. The default implementation now uses in-process structured events, including native `/compact` execution; complete upstream compaction preview/confirm semantics remain open.

## Structured agent-event core, 2026-12-30

`src/events.blood` defines typed in-process agent events (`TextDelta`, `Usage`, `ToolStart`, `ToolEnd`, `PermissionRequest`, `Done`, `CompactDone`, `Error`, and `Warning`) plus linear agent/UI bridge endpoints. OpenAI-compatible, OpenAI Responses, and Anthropic SSE streaming can emit text deltas into that typed channel instead of stdout; the agent emits per-provider-step usage and tool lifecycle events; built-in, custom, and MCP permission gates can send a structured permission request and wait for a typed `PermissionDecision` instead of scraping a stdin/stdout prompt. `run_cmd` executes with such a bridge and suppresses terminal stdout when structured events are present. Fatal `run_cmd` startup/session/provider failures are now emitted as structured failed `Done` events rather than being written directly to the fullscreen terminal, and warning/auto-compaction notices are routed through typed `Warning` events. The stdout usage sentinel and bracket-encoded permission description remain only in the compatibility child bridge and are still not accepted as final parity.

## Default in-process fullscreen agent execution, 2026-12-30

The fullscreen shell now uses native in-process execution by default. A persistent worker task calls `run_cmd` directly in the same process; `CRUSH_TUI_CHILD=1` is a temporary compatibility fallback for the old child bridge. A separate forwarder task consumes typed `AgentEvent` values and translates them into fullscreen UI messages, so streaming text, usage, structured tool-start cards, permission requests, warnings, and final `Done` metadata no longer traverse stdout sentinel scraping. Permission answers are typed `PermissionDecision` values (`Once`, `SessionExact`, `SessionProgram`, `Deny`) rather than child stdin characters; `Allow ... for Session` uses the upstream-shaped program grant for bash commands when a program key exists and exact-command session grants otherwise. `main` serves environment lookups through `std.sys.Env.Snapshot`, matching the intended thread-safe startup-environment semantics required for in-process worker execution.

In-process cancellation is real scope cancellation rather than process-group termination of a child: the fullscreen shell writes the same cancellation token, the worker observes it, cancels the nested task scope, waits for scope exit, suppresses the completed assistant reply, and emits a structured cancelled `Done`. `/compact` now runs through the same in-process worker as normal prompts when structured mode is active: `run_cmd` resolves the current/latest session without appending a synthetic user prompt, writes the checkpoint through the native compaction path, and emits a typed `CompactDone` event. The old child CLI path remains only when the whole fullscreen shell is deliberately started with `CRUSH_TUI_CHILD=1`. Exact upstream restore metadata, memory/cut budgeting, streaming progress, exact sidecar permissions/pruning, and commands-palette breadth beyond measured compaction routing remain open; basic preview keep/discard/redo and palette restore now exist, collapsed inline focus is retained upstream-style, and adopted checkpoints preserve visible transcript rows while bounding future provider context.

Measured paired oracle proof at the exact upstream reference revision (`b97e2cce1646ced0bcce9429ddc1ac8035cd56e9`), synthetic fragmented-SSE permission workflow, default in-process mode:

| Grid | Pending canonical cell+SGR | Final canonical cell+SGR | Provider interaction |
| --- | --- | --- | --- |
| 60x20 | 0 rows / 0 cells | 0 rows / 0 cells | upstream and Blood both 3 total requests / 2 agent requests |
| 80x24 | 0 rows / 0 cells | 0 rows / 0 cells | upstream and Blood both 3 total requests / 2 agent requests |
| 120x30 | 0 rows / 0 cells | 0 rows / 0 cells | upstream and Blood both 3 total requests / 2 agent requests |
| 160x40 | 0 rows / 0 cells | 0 rows / 0 cells | upstream and Blood both 3 total requests / 2 agent requests |

The permission-dialog table covers upstream-shaped responsive behavior measured in the harness: force-fullscreen at 60x20, simple dialog sizing at larger widths, exact `Allow` / `Allow printf for Session` / `Deny` direct keys, centered stacked buttons in forced fullscreen, right-aligned horizontal buttons otherwise, title slash gradient, bash command/description/path rows, token/cost status, bottom-follow transcript scrolling without a fixture-visible scrollbar, width-aware header truncation, and upstream `keyhint` short-help packing through the status width. It remains narrow evidence for one synthetic bash permission workflow only. Other tool types, diff permission views, scrolling inside large permission content, fullscreen toggle, mouse/wheel behavior, danger styling, all responsive transitions, and complete upstream `fitChrome` degradation remain open.

Default-mode functional harness evidence:

- streaming mock-provider workflow: passed, with provider prompts `other`, `hello`, `second`, both replies present, and screenshots captured
- permission workflow: passed, with three provider requests, two agent requests, typed session permission continuation, and prompt/final screenshots captured
- session list/switch/compact workflow: passed in default in-process mode, including compact checkpoint and reopened transcript evidence; the `CRUSH_TUI_CHILD=1` compatibility fallback also passed the same harness
- double-Escape cancellation: passed with no child agent process observed, no completed reply in the transcript, and mock-provider peer close/write failure about 22-25 ms after cancellation; this is evidence that the in-process HTTP operation is cancellation-aware, not merely hidden output
- double-Escape cancellation during an active bash tool: passed after the cooperative cancellation fix; the final9 tracked-process proof recorded process-group disappearance 71.8 ms after cancellation, one agent provider step, no second step, no completed reply, no surviving tracked PIDs, and no unreaped zombie PIDs. The pre-fix baseline failed the same harness with the shell/sleep process group still present after cancellation

Raw byte/SGR mismatch remains nonzero because terminal blank-cell/state encoding differs. Canonical zero means visually significant cell+SGR equality: every nonblank character plus its SGR state and blank-cell background/underline/strike/reverse match; visually irrelevant foreground/bold/italic pen state on blank cells and independently randomized/dynamic placeholder digits are normalized as documented in `tests/cell_sgr_compare.py`. Raw encoder parity and the rest of the upstream UI/event surface remain open.

## Terminal default background and real-pixel side-by-side evidence, 2026-12-30

Upstream `UI.View` sets `tea.View.BackgroundColor` to `styles.Background` when transparency is disabled; for the default Charmtone theme that is Pepper `#201f26`. Bubble Tea emits OSC 11 with that color while the fullscreen view is active and OSC 111 on renderer shutdown. The Blood fullscreen shell now first lets the terminal answer the OSC 11 background query, stores the exact original RGB when the terminal provides it, applies Pepper through the same terminal-exit cleanup snapshot used for abnormal terminal restoration, and writes the exact original RGB back on normal exit. `tests/terminal_background_restore.py` proves the lifecycle in real xterm with a custom `#ffffaa` original background: the dominant pixel color is Crush dark `#201f26` while running and returns to exactly `#ffffaa` after both the ctrl-c key quit path and an external SIGINT. Apple Terminal currently follows the upstream auto-transparency detection by not applying the dark default. This matters because tmux cell+SGR captures do not represent terminal-level default background as per-cell state: a cell comparator can report zero encoded-cell mismatches while real xterm pixels still show a light/default background behind one application.

`tests/visual_side_by_side_xterm.py` now captures real simultaneous xterm windows for the exact upstream oracle and the current in-process Blood binary at 80x24, 120x30, 160x40, and 60x20. It uses the same project fixture, font, terminal type, deterministic stateless loopback provider, and permission workflow; Pillow only concatenates and labels the two real captures rather than rendering terminal content. For each size the shared provider observed 6 total requests and 4 agent requests (3/2 per side). Captures and hashes live in `docs/visual-side-by-side/`; after the OSC 11 fix the pending and final permission frames show the same dark terminal ground in real pixels. Random working/ready placeholder variants remain intentionally process-random, and this evidence still covers only the synthetic bash-permission workflow. Theme selection, transparency, light/dark adaptive themes, crash/signal restoration of OSC 111, mouse, scrolling, dialogs beyond this permission form, and full raw encoder parity remain open.


## Queued prompt pill and lifecycle evidence, 2026-12-30

`tests/visual_queue_parity.py` drives the exact upstream oracle and the default in-process Blood shell through a deterministic busy-provider queue workflow at 120x30. A first prompt is held busy by the provider, a second prompt is submitted while busy, the queue frame is captured, one Escape is sent, and the final frame is captured. The current measured behavior is upstream-shaped in the scoped row: the second prompt is not echoed into the transcript while busy, the rounded `1 Queued` pill with the gradient triangle, `ctrl+t open` hint, border, and quantized 256-color state matches upstream canonically with 0 row/cell mismatches, the status hint changes to `esc clear queue`, the first Escape clears the queue before cancellation arming, and no second agent provider request is made. The post-completion canonical full frame is 0 rows / 0 cells in the refreshed final9 validation, including title-generation usage accounting. Full transient queue and cleared frames are still honestly nonzero (1 row / 17 canonical cells each in the measured final9 run) because upstream's deterministic animated assistant-response shimmer/scramble is only first-generation in Blood: a 20fps animated 15-cell scrambled/gradient pending line now exists, but the exact xxh3/Go-PCG rune schedule, HCL gradient, cache/birth/label semantics, and byte-level frames do not yet match. That exactness remains an open parity gap, not normalized away as implemented behavior.

The implementation also dequeues a queued prompt after a non-cancelled completion and echoes it only when execution actually starts, clears queue state on `/new` and `/session` switches, supports ctrl+t expansion state, and auto-expands queue items at terminal heights of at least 40 rows. Per-session independent server queues, queue fetch/settle generations, expanded-list upstream visual parity across widths, and multi-item gradient quantization still require broader lifecycle work.

## Paired performance benchmark evidence, 2026-12-30

`tests/benchmark_parity.py` compares the exact upstream oracle with the Blood release candidate on the same host, terminal geometry, unrestricted CPU affinity, synthetic project, and deterministic loopback provider. It first requires identical visible final-token counts plus exact total/provider-agent request counts, then measures 15 interleaved repeats. Raw before/after JSON and the generated report are committed in `docs/benchmarks/paired-2026-12-30/`. The measured after binary is SHA-256 `0f64d7fde52e5eeed43dfffdfe875360cbf1e47a618cc3962513529fa28a8739` (6,463,272 bytes), versus upstream SHA-256 `f4285c3a7292c56ace066b30ff61cbe3c3969f30c7e180069be5dfab7faa184f` (163,650,782 bytes). The pre-optimization Blood binary was SHA-256 `a9a24d97e02e33e428d3f9263f9caf95e81e1e77c54ea98f66c290faf481ac3e`.

Headline final9 results are narrow evidence, not universal speedup claims: warm startup-to-usable p95 94.7 ms upstream / 8.3 ms Blood; first-touch approximation 225.8 ms / 2.6 ms (n=1, OS cache not dropped); idle RSS 90.6 MiB / 6.6 MiB; idle CPU 0.00 s in one second on both; binary footprint 163,650,782 / 6,463,272 bytes. Streaming sustained end-to-end rows completed for both sides at offered 1/s, 10/s, and 100/s (100/s measured 96.38/s upstream, 96.78/s Blood). Provider cancellation, bash cancellation, and close-before-response reconnection each passed 15/15 rows on both sides; reconnection p95 was 5042.8 ms upstream / 5032.8 ms Blood with exactly two provider attempts per row. Negative results are explicit: input-to-visible p95 was 3.2 ms upstream / 6.4 ms Blood in the final9 run; bash cancel p95 was statistically comparable but slightly slower (110.2 / 110.9 ms); startup and idle RSS improved massively versus upstream but regressed versus the much smaller pre-optimization Blood baseline across separate paired runs. The 30-minute mixed workload is still pending and is not claimed.

The measured Blood-side bottleneck fixes were real functional/throughput fixes rather than microbenchmark-only tuning: wide unbroken transcript lines are wrapped at the measured upstream content width instead of clipped, structured event forwarding batches/coalesces text deltas, cancelled agents emit the terminal typed cancellation event even when internal cancellation wins the race, close-before-response provider opens retry with upstream-shaped 5/10/20 second backoff, and managed background-job zombie reaping was added. These changes are why 10/s and 100/s stream rows now complete and bash cancellation/reconnect rows pass; they do not prove full feature parity.

## Provider transport hardening

Provider chat, Responses, Anthropic, and model-discovery calls now share bounded response limits (16 MiB provider bodies, 4 MiB catalogs) and a bounded transient retry wrapper for stream-open failures and retryable statuses. The wrapper now uses upstream fantasy's default budget shape (three retries/four attempts with 5s, 10s, then 20s exponential backoff); it still does not implement upstream retry notifications, Retry-After header extraction, credential refresh, exact mid-stream retry/reset semantics, or upstream error classification. Blood deliberately retries interrupted POST stream opens before a response exists as a bootstrap approximation. OpenAI-compatible SSE parsing preserves complete events before a syntactically truncated final event while malformed complete events fail closed, preventing a partial tail from erasing valid prior output or becoming an injected tool call. Scripted loopback evidence for that truncation case, oversized bodies, the upstream retry status matrix 408/429/500/502/503/504 with 400/401/425 deliberately non-retried, key pairing and critical-header override containment, traversal, symlink escape, credential canaries, and process-group cleanup, and hard-timeout child cleanup is stored in `docs/integrations/security-adversarial-blood-2026-12-30.json`; the refreshed 2026-12-30 run passes 17/17 cases for the Blood binary. These are bootstrap safety controls, not proof of exact upstream policy parity.

## Immediate milestone sequence

1. Establish repo scaffold, parity ledger, architecture, and testable CLI skeleton. **(this commit)**
2. Implement config model/discovery/merge for `crush.json`, context-file discovery, and global flag parsing. **(partially landed)**
3. Implement session/message domain types and JSONL journal persistence behind a storage trait/layer. **(bootstrap landed)**
4. Implement local file tools (`view`, `write`, `edit`, `ls`, `glob`, `grep`) with permission hooks. **(first recursive/atomic versions landed)**
5. Implement shell execution and background jobs. **(synchronous execution, first filesystem-backed detached jobs, and upstream-shaped output spill landed; report lifecycle pending)**
6. Add HTTP/TLS dependencies and implement OpenAI-compatible non-streaming then streaming calls.
7. Implement a minimal coder agent loop using tool schemas and OpenAI-compatible providers. **(bounded function-calling loop landed)**
8. Implement `run` end-to-end. **(single-turn provider-only path landed; full agent loop pending)**
9. Implement session resume/list/show and usage accounting. **(journal transcript persistence, basic resume, and per-response usage accounting landed)**
10. Implement the first interactive terminal shell.

This sequence is dependency-driven rather than claim-driven: a row is only marked **done** when its behavior is implemented in Blood and covered by tests or golden fixtures.


### Upstream security differential, 2026-12-30

The same synthetic loopback harness was also run against the exact upstream Go oracle at `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9`; raw output is preserved in `docs/integrations/security-adversarial-upstream-b97e2cce-2026-12-30.json`. It is a differential baseline, not a vulnerability proof or a target to copy blindly. Important observations:

- Upstream retries 408, 429, and 5xx statuses but does not retry 425; Blood now matches that matrix.
- Upstream Anthropic uses `Authorization` for catalog discovery and `x-api-key` plus Anthropic SDK/session headers for `/v1/messages`; the harness assertion crashed after capturing that correct pairing, so the raw case needs manual interpretation.
- Under `--yolo`, upstream tool output exposed synthetic parent-traversal, symlink-escape, and `.env` canaries to the mock provider. Blood intentionally keeps canonical workspace confinement and credential-file filtering as hardening rather than replicating that exposure.
- Upstream accepted a multi-megabyte mock response without the Blood implementation's 16 MiB/4 MiB provider-body bounds in the tested path. Blood intentionally keeps bounded response memory as hardening.
- Upstream accepted an extra header overriding a critical authentication header in the tested path. Blood intentionally contains such overrides.
- Upstream has no bash `timeout_ms` parameter or `options.max_cost_usd`; those remain deliberate Blood security extensions rather than parity rows.
