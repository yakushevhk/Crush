# Crush (Blood rewrite)

A clean-room, incremental rewrite of [charmbracelet/crush](https://github.com/charmbracelet/crush) in [Blood](https://blood-lang.org/).

The upstream Go implementation is a large terminal AI coding assistant: multi-provider LLM access, session persistence, a Bubble Tea terminal UI, non-interactive runs, an Agent Client Protocol server, MCP and LSP integrations, hooks, plugins, permissions, shell/file tools, OAuth, client/server operation, and project/context discovery. This repository is being built toward full behavioral parity rather than being a thin wrapper around the Go binary.

## Current state

This is the first executable Blood scaffold. It currently includes:

- a Blood package and native CLI entry point;
- command dispatch for `help`, `version`, `dirs`, `models`, `schema`, `run`, and initial `session list/show`;
- typed `crush.json` loading, context-file discovery, and environment credential expansion;
- JSONL bootstrap session persistence with intermediate tool transcripts and `run --session` / `run --continue` resume;
- OpenAI-compatible non-streaming responses and buffered streaming-SSE accumulation over Blood `http`/`tls`;
- a bounded function-calling coder loop with `view`, `write`, `edit`, atomic `multiedit`, `ls`, recursive glob, recursive regex `grep`, synchronous `bash`, `fetch`, and `download`;
- XDG/Crush directory resolution;
- an initial parity ledger in [`docs/PARITY.md`](docs/PARITY.md);
- architectural notes in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

Most runtime behavior is still incomplete, although `run` can already execute a bounded tool-using completion loop when an OpenAI-compatible endpoint is configured. The ledger is the source of truth for implemented, partial, planned, and blocked parity areas.

## Build and test

Install Blood 0.0.27 or newer, then:

```sh
export PATH="$HOME/.blood/bin:$PATH"
blood test --engine vm
blood check
blood lint
blood run -- --help
```

This development machine has Clang 14, while Blood native code generation requires Clang 16+. Until that toolchain is available, use `--engine vm` for tests. `blood check` and `blood lint` still perform the normal static gates.

## Parity reference

Upstream reference revision: `b97e2cce1646ced0bcce9429ddc1ac8035cd56e9` (2026-12-29). The upstream tree contains roughly 337k lines of Go across 1.5k files, so parity is being implemented as a series of small, tested, independently committable milestones.

## License and provenance

The target behavior is derived from the upstream project's public interface and documentation. Implementation in this repository is original Blood code. Upstream Crush is licensed FSL-1.1-MIT; this repository does not vendor upstream Go source.
