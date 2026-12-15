# filesystem-mcp — Agent Guide

## Overview
FastMCP 3.2+ server for file system, Docker, system monitoring, and host context operations.

## Tools
24 tools across 11 modules. Portmanteau tools use an `operation` enum parameter.

| Tool | Category | Mutates |
|------|----------|---------|
| `file_ops` | File read/write/edit/delete/move/copy | Yes |
| `dir_ops` | Directory list/create/remove | Some |
| `search_ops` | Grep, search, compare, find duplicates | No |
| `container_ops` | Docker container lifecycle | Yes |
| `infra_ops` | Docker images, networks, volumes | Yes |
| `compose_up/down/ps/logs/config/restart` | Docker Compose | Some |
| `monitor_get_*` (8 tools) | System metrics | No |
| `host_ops` | Host info and environment | No |
| `agentic_file_workflow` | LLM sampling-based file ops | Yes |
| `get_lock_status` | Concurrency lock diagnostics | No |

## Ports
- Backend: 10742
- Frontend: 10743

## Key Standards
- Concurrency-safe writes: per-path `asyncio.Lock` + atomic `os.replace()`
- Structured responses: `_success_response`, `_error_response`, `_clarification_response`
- Dual transport: stdio (Claude Desktop) + HTTP (webapp)

Install docs: follow mcp-central-docs/standards/AGENT_INSTALL_REFERENCE.md


## Fleet rules: line endings and branches

- Line endings are LF only (UTF-8, no BOM); only `.bat` and `.cmd` keep CRLF. The repo's
  `.gitattributes` (`* text=auto eol=lf`) and `.editorconfig` enforce this; do not remove or
  loosen them. If a tool wrote CRLF, convert your own files back to LF before committing, and
  never commit a whole-file line-ending diff.
- One trunk: work on the default branch. Do not leave `agent/*`, feature or WIP branches behind.
  If a risky change needs isolation, use a short-lived branch or worktree, rebase it onto the
  trunk, merge it and delete it before you finish.
- Before pushing, `git fetch` and rebase onto the remote trunk. Never force-push the trunk.
- Full rules: `mcp-central-docs/templates/agent_kit/AGENTS.md` and
  `mcp-central-docs/standards/GIT_AND_GITHUB.md`.
