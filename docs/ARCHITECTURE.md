# Blood Crush architecture

This document maps the upstream Crush architecture onto Blood modules. It is intentionally written before the implementation is complete so each milestone has a stable integration point.

## Design constraints

- **Blood-native:** runtime code is `.blood`; no Go shim and no wrapping the upstream binary.
- **Typed effects:** file system, process, network, environment, clock, stdio, tasks, and terminal access stay explicit in function signatures.
- **Structured concurrency:** agent loops, MCP clients, LSP clients, file watching, background shell jobs, and server/client communication use Blood tasks and channels rather than ad-hoc threads.
- **Explicit authority:** package capabilities and dependency grants remain visible in `package.blood`.
- **Testable core:** provider protocols, tool execution, config resolution, session storage, permissions, hooks, and agent orchestration are testable without a terminal.
- **Clean implementation:** upstream behavior is treated as a specification; code is original Blood.

## Module map

| Blood module | Responsibility | Upstream counterpart |
| --- | --- | --- |
| `crush.main` | CLI entry and command dispatch | `main.go`, `internal/cmd` |
| `crush.cli` | Typed flags, subcommands, help/version/completion handling | Cobra commands and fang output |
| `crush.config` | `crush.json` loading, validation, merging, env expansion, context discovery | `internal/config`, `internal/shellconfig` |
| `crush.project` | Project/workspace identity, git root discovery, data paths | `internal/projects`, `internal/workspace`, `internal/dirid` |
| `crush.session` | Session model, persistence, resume, summaries | `internal/session`, SQLite schema |
| `crush.message` | User/assistant/tool messages and multimodal content | `internal/message` |
| `crush.provider` | Provider catalog, auth resolution, model metadata, rate/capability handling | `internal/config/provider.go`, Catwalk integration |
| `crush.llm` | OpenAI-compatible, Anthropic-compatible, Gemini, Bedrock and local provider wire protocols | `charm.land/fantasy` usage and provider backends |
| `crush.agent` | Agent loop, prompts, model selection, compaction, cancellation, subagents | `internal/agent` |
| `crush.tool` | Tool registry, schema generation, streaming results, permission-aware execution | `internal/agent/tools` |
| `crush.tool.fs` | view/write/edit/multi-edit/glob/grep/ls tools | filesystem and search tools |
| `crush.tool.shell` | bash execution, process lifecycle, background jobs | bash and background job tools |
| `crush.tool.web` | web fetch/search/download/sourcegraph tools | network tools |
| `crush.tool.lsp` | definitions, symbols, rename, diagnostics, call hierarchy | LSP tools |
| `crush.tool.mcp` | MCP tool/resource exposure | MCP integration |
| `crush.permission` | permission modes, rules, approval prompts, dangerous-command detection | `internal/permission` |
| `crush.hooks` | user hook execution and decision merging | `internal/hooks` |
| `crush.mcp` | stdio/SSE/HTTP MCP clients, OAuth, channels, resource subscriptions | `internal/agent/tools/mcp` |
| `crush.lsp` | server discovery, lifecycle, JSON-RPC client, document sync | `internal/lsp` |
| `crush.server` | local HTTP server, API, client/server workspace sharing | `internal/server`, `internal/client` |
| `crush.acp` | Agent Client Protocol endpoint for editors | `internal/acp` |
| `crush.ui` | terminal interface, rendering, input, dialogs, status, diff display | `internal/ui` |
| `crush.tui` | low-level terminal backend adapters | Bubble Tea/Lip Gloss/terminal packages |
| `crush.plugin` | plugin install/update/lock/digest handling | `internal/plugins` |
| `crush.skills` | skill discovery and injection | `internal/skills` |
| `crush.commands` | custom commands discovery/execution | `internal/commands` |
| `crush.history` | prompt history | `internal/history` |
| `crush.filetracker` | files touched per session | `internal/filetracker` |
| `crush.usage` | cost/token accounting and stats | `internal/usage` |
| `crush.event` | telemetry/event pipeline | `internal/event` |
| `crush.auth` | OAuth flows, token storage, login/logout | `internal/oauth`, login/logout commands |
| `crush.redact` | secret redaction | `internal/redact` |
| `crush.logs` | structured logs and log inspection | `internal/log`, logs command |

## Implementation layering

1. **Foundation:** package, command dispatcher, directory layout, error style, parity ledger, test harness.
2. **Core domain:** config, project discovery, session/message models, permissions, event bus.
3. **Local tools:** file read/write/edit/search/list, shell execution, background jobs, path safety.
4. **Provider runtime:** HTTP/TLS client, OpenAI-compatible protocol, Anthropic protocol, streaming events, auth env expansion.
5. **Agent runtime:** tool schemas, loop, cancellation, retries, compaction, usage accounting.
6. **Persistence:** SQLite-compatible or Blood-native storage behind a repository interface, migrations, resume.
7. **Interactive terminal:** `pkg/tui` application shell, chat/editor/model picker/permission dialogs.
8. **Integrations:** MCP, LSP, hooks, skills, custom commands, plugins.
9. **Distribution surfaces:** server/client mode, ACP, logs/stats/session management, schema/provider updates.
10. **Parity hardening:** golden behavior tests, cross-platform fixes, performance, packaging.

## Storage decision

Upstream uses SQLite through sqlc. Blood has `bsqlite` and `sql.sqlite`, but the first implementation milestone uses append-only JSONL session journals behind a storage interface. This keeps the agent loop testable before database bindings are integrated. The interface is designed so SQLite can replace JSONL without changing sessions, messages, or the agent runtime. Full parity requires SQLite-compatible behavior even if the physical schema is not byte-identical.

## Terminal decision

Upstream uses Bubble Tea v2, Lip Gloss, Glamour, and Catwalk golden tests. Blood's native `tui`/`terminal` packages are the closest fit. The UI will be implemented as a retained-frame application with explicit message types for agent events, tool progress, permission prompts, model selection, editor input, and terminal resize. Visual parity will be handled after behavioral parity; exact ANSI output may differ during intermediate milestones.

## Provider decision

The first wire implementation is OpenAI-compatible chat completions because it covers OpenAI, OpenRouter, many local servers, and custom compatible endpoints. Anthropic messages support follows because it is a first-class upstream provider. Gemini/Bedrock/Copilot/Hyper and provider-specific OAuth are separate parity milestones.

## Security decisions

- Secrets are never written to logs or committed fixtures.
- API keys resolve from environment variables at runtime.
- Dangerous shell commands require the same permission model as upstream before execution.
- Path tools constrain writes to the active project unless explicitly approved.
- MCP/plugin code is trusted user configuration, but installation/update metadata and digests are still recorded.

## Known implementation risks

- Blood is pre-alpha; standard library and package APIs may change before 1.0.
- TLS in the Blood ecosystem is explicitly unaudited and not production-ready.
- Some upstream behaviors depend on terminal emulator edge cases and platform-specific process behavior.
- SQLite compatibility, MCP transport details, OAuth device flows, LSP synchronization, and exact TUI behavior are substantial independent workstreams.
- Native builds require Clang 16+; older system compilers only support VM tests.
