

## 2026-10-06 - NSIS build (0.1.0), first release build

Output: `native/target/release/bundle/nsis/Filesystem MCP_0.1.0_x64-setup.exe` (36.7 MB), also staged to `dist/`. Backend 34.4 MB, frozen-binary smoke test PASSED.
Built from a dirty working tree (other uncommitted WIP in `src/`); installer contains that code.

Phase 1 audit (TAURI_PRODUCTION_PITFALLS A-J) fixes:

| Gap | Fix |
|-----|-----|
| Spec `noarchive=False`, `upx=True` | `noarchive=True`, `upx=False` |
| Spec missing `_strptime/_datetime/cachetools/joserfc*/mcp.types/key_value` | Added to hiddenimports |
| `run_server.py` no eager stdlib/mcp imports | Added `_datetime`, `_strptime`, `mcp.types` |
| `backend.rs` bare-name resolve first (#19) | `resources/` first |
| `backend.rs` blind port-PID kill (sec 15) | Image-scoped `taskkill /IM`; attach to responsive holder via `/health` |
| `main.rs` backend not killed on `ExitRequested` | Added, plus `wait()` |
| 3 relative `/api/...` fetches (chat.tsx, settings.tsx) break in WebView | `API_BASE` (`webapp/src/shared/api-base.ts`): absolute in PROD, relative in dev |
| TS6133 in `mcp-client.ts` blocked the tsc gate | Removed dead `isProduction`, `_expectResult` |

Not fixed: operator port == dev port (10742), violates side-by-side rule (needs claim_ports.py). Not run: CUA NSIS smoke test (no `cua-nsis-test` recipe in justfile; scripts exist; dev backend PID holds 10742), installed-app verify (sec M).

## 2026-12-01 - NSIS build (3.1.0), first release WITH assets (fixes empty v3.0.1)

Output: `native/target/release/bundle/nsis/Filesystem MCP_3.1.0_x64-setup.exe` (36.8 MiB),
staged to `dist/`. Backend 34.6 MB, frozen-binary smoke test PASSED. tsc + Vite clean.
MCPB `dist/filesystem-mcp-v3.1.0.mcpb` (102 KB) + stable `filesystem-mcp.mcpb` + `install.ps1`
packed same day: 3-4-100 gate green (system.md=3340, user.md=4690, examples.json=107).

Root cause of the empty v3.0.1 release: code was already 3.1.0 (pyproject/manifest/CHANGELOG)
but the release pipeline never ran `mcpb-pack` or the Tauri build, so zero assets shipped.
Also fixed pre-build: `assets/prompts/examples.json` (6 stale groups referencing removed
pre-portmanteau tool names -> 107 portmanteau tool-call examples), Tauri/Cargo version
0.1.0 -> 3.1.0, `native/Cargo.lock` bump.

Phase 1 follow-ups from this build (fixes beyond the 2026-10-06 audit):

| Gap | Fix |
|-----|-----|
| `native/windows/hooks.nsh:4` comment ended in `\`, NSIS line-continuation swallowed line 5 (`!include "mcp-clients.nsh"`), so `McpClientsRegister` was undefined and makensis aborted at `NSIS_HOOK_POSTINSTALL` | Reworded comment (no trailing backslash) |
| `!include "mcp-clients.nsh"` resolved against Tauri's generated `nsis/x64/` dir, file not found (fleet canonical is `"${__FILEDIR__}\mcp-clients.nsh"`, cf. onenote-mcp) | Switched to `${__FILEDIR__}` form; verified with system makensis compile (only benign warnings: Tauri `choowHowToInstall` typo, unused Mcp* vars since `NSIS_HOOK_PAGES` template patch not applied) |
| Build orphan: take1 smoke-test backend survived the server restart that cancelled the run and locked `dist/*.exe` (take2 PyInstaller `PermissionError`) | Killed orphan PID; re-ran clean (take3 EXIT 0) |

Fleet fallout (same defects elsewhere, found by read-only audit, NOT fixed here):
FATAL (next NSIS build fails the same way): `yahboom-mcp/native/windows/hooks.nsh:24`.
LATENT (bare include, breaks when rebuilt): arr, arxiv, beyondcompare, gimp, jtag-swd,
mcp-central-docs, plex, speech, system-admin, universal-actuator, virtualization, vla-mcp.
