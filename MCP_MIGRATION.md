# GaiaMesen C# MCP Migration Guide

This repository now includes an in-process C# MCP server host based on the same UI/Interop runtime.

## Install

Build from source (see [MCP_README.md](MCP_README.md#building-from-source)) and register `dotnet <repo>/McpHost/bin/Release/net10.0/MesenMcpHost.dll` with your MCP client. Step-by-step instructions for Cursor, Claude Desktop, Claude Code, VS Code and Codex CLI are in [MCP_README.md](MCP_README.md#installation).

## Porting notes (mesen2-mcp -> GaiaMesen / MesenCE)

The server was ported from mesen2-mcp 0.6.0 without changing tool names, parameters or result shapes. Differences:

- The host targets .NET 10 (`McpHost/bin/Release/net10.0/`), like MesenCE. Point existing clients (for example `harness/mcp_client.py` `DEFAULT_HOST`) at the new path.
- `get_capabilities.supportsCallStack` is always true: MesenCE dropped `CpuTypeExtensions.SupportsCallStack()` because every CPU (GSU included) now has a call stack.
- `get_dma_state` `hdmaFinished` is derived from the channel's line counter (a channel stops when it loads a line counter of 0): MesenCE removed `DmaChannelConfig.HdmaFinished` from the core state.
- MesenCE splits script log messages longer than 200 characters into several rows. The server uses one log row per message as its data channel (results, writeFile rows, screenshots, breakpoint rows), so it turns the splitting off for its own process (new export `SetScriptLogRowSplitting`); the desktop UI keeps MesenCE's behaviour.
- Each host runs in its own instance folder (below); the default results folder moved from `%LOCALAPPDATA%/Mesen2Mcp/results` to `<instance>/results`, and named-slot state files moved from `<results>/slots` to `<instance>/slots`.
- `get_capabilities` gains an `instance` object (`dir`, `automatic`, `userHomeFolder`, `processId`); `homeFolder` now reports the instance folder.
- `Mesen --mcp-server` works again (reflection-based JSON is enabled for that process) and reports the same `serverInfo.version` as MesenMcpHost (embedded from `mcp-version.txt`).
- The server identifies itself as `gaiamesen-mcp`: `serverInfo.name` (was `mesen2-csharp-mcp`) and `get_capabilities` `serverName` (was `mesen2-mcp`). `.bk2` exports write the core as `GaiaMesen-MCP` (was `Mesen2-MCP`); imports accept both without a foreign-core warning. The name a client gives the server in its own config is unaffected.

## TAS tooling (0.7.0)

Ported from the (then uncommitted) TAS work of mesen2-mcp: an editable per-frame input timeline driven by a new core input provider (`Core/Shared/Movies/TasInputProvider`), per-poll lag bookkeeping in `BaseControlManager`, Lua `emu.getLagCount/getPollCount/isLagFrame/getTasFrame/getTasInput`, and 28 MCP tools (`tas_*`, `ram_search_*`, `watch_*`), including BizHawk `.bk2` import/export. See [MCP_README.md](MCP_README.md#tas-tooling). Input injection is SNES-controller only for now. In GaiaMesen the TAS working files live in the host's instance folder (`<instance>/tas`).

## Start MCP Server Mode

Preferred (stable stdio host):

- `dotnet McpHost/bin/Release/net10.0/MesenMcpHost.dll`

Alternate (UI executable path):

- `Mesen --mcp-server`
- Optional runtime flags:
  - `--mcp-video` to enable video output (required for screenshots)
  - `--mcp-audio` to enable audio
  - `--mcp-input` to enable live input devices
  - `--mcp-rom=<absolute-path>` to preload a ROM
  - `--mcp-savestatepath=<file>` to load a save-state file after the ROM (must exist; a sidecar naming another ROM is refused and reported as `startupWarning`)
  - `--mcp-savestateslot=<1-10>` to load the ROM's numbered save-state slot instead (exclusive with `--mcp-savestatepath`)
  - `--mcp-results-dir=<dir>` sandbox folder for result files and relative output paths (default `<instance folder>/results`)
  - `--mcp-instance-dir=<dir>` this host's private instance folder (its Mesen home: settings snapshot, saves, save states, CDL, Lua data, slot states, temp files). Default: a new unique folder under `<temp>/GaiaMesen-mcp/`. A folder already used by a running host is refused (exit code 3). See [Running several hosts](MCP_README.md#running-several-hosts-per-agent-isolation).
  - `--mcp-lib-dir=<dir>[;<dir>...]` extra folders with Lua kit modules and recipes (repeatable; searched after the server's own `lua/lib` next to the host, else `tools/lua/lib`)

The complete tool reference (all 109 tools with parameters) is in [MCP_README.md](MCP_README.md#tool-reference); the behaviour of the extensions is in [MCP_TOOLS_CONTRACT.md](MCP_TOOLS_CONTRACT.md).

## Compatibility Matrix (Legacy -> C#)

### Emulation
- `load_rom`: implemented
- `get_rom_info`: implemented
- `pause`: implemented
- `resume`: implemented
- `reset`: implemented (modes soft|power, 0.6.0)
- `stop`: implemented (also exits MCP process)
- `get_timing_info`: implemented
- `advance_frame`: implemented
- `step_instruction`: implemented
- `step_scanline`: implemented
- `step_cpu_cycles`: implemented
- `rewind`: implemented (shortcut-based rewind requests)

### Memory
- `read_memory`: implemented
- `write_memory`: implemented
- `read_word`: implemented
- `write_word`: implemented
- `revert_rom_changes`: implemented via debugger undo history
- `get_prg_rom_offset`: implemented
- `get_chr_rom_offset`: implemented for NES

### Debug
- `get_emulator_state`: implemented (CPU/PPU/timing snapshot)
- `set_cpu_state`: implemented (partial CPU/PPU field patching)
- `set_breakpoints`: implemented
- `clear_breakpoints`: implemented
- `save_state_file`: implemented (native state file)
- `load_state_file`: implemented (native state file)

### Input
- `get_input`: implemented (current MCP override state per port)
- `set_input`: implemented (persistent override per port)
- `clear_input`: implemented

### Scripting / Misc
- `load_script`: implemented (native debugger script loader)
- `get_script_log`: implemented
- `get_label_address`: implemented
- `take_screenshot`: implemented (reads generated screenshot file, returns image content)

## Notable Behavior Differences

- Legacy Lua bridge JSON snapshot behavior for `save_state_file`/`load_state_file` is replaced with native save-state files.
- `rewind` uses the native rewind history: whole 10 s / 1 min jumps plus a forward replay of the surplus, so it lands exactly `seconds` (or `frames`) earlier and reports the frames rewound (server 0.5.0). It refuses when there is no history.
- `read_word`, `write_word`, `write_memory` and `get_label_address` return JSON (0.5.0).
- `get_chr_rom_offset` is currently NES-focused and returns unsupported for non-NES systems.

## New Native Tools

Added beyond the legacy contract (see the [MCP_README.md](MCP_README.md#tool-reference) tool reference for parameters):

- Debugger and state: `get_capabilities`, `get_disassembly`, `get_execution_trace`, `get_profiler_data`, `get_callstack`, `get_breakpoint_hits`, `start_trace`, `stop_trace`, `trace_between`, `self_test`
- Code/data log: `get_cdl_statistics`, `get_cdl_data`, `reset_cdl`, `save_cdl`, `load_cdl`
- Video and PPU: `get_palette_info`, `get_tilemap_size`, `get_tilemap_info`, `get_ppu_state`, `get_dma_state`, `get_oam`
- Memory: `list_memory_types`, `dump_memory`, `snapshot_memory`, `diff_snapshots`, `list_snapshots`, `delete_snapshot`, `get_access_summary`, `reset_access_counters`
- Labels: `load_labels`, `list_labels`, `resolve_address`, `resolve_addresses`
- Execution and input: `run_until`, `play_input`, `record_input`, `play_input_file`
- Scripting: `run_script`, `get_script_result`, `list_scripts`, `unload_script`, `list_recipes`, `run_recipe`
- States and slots: `list_states`, `list_slots`, `switch_slot`, `compare_runs`
- Events: `subscribe_events`

## Events

The MCP host emits notification events with method `notifications/mesen/event`. By default (before `subscribe_events` is called): `breakpoint_hit`, `game_loaded`, `game_paused`, `game_resumed`, `emulation_stopped`. `subscribe_events` can also enable `state_loaded`, `frame_end`, `script_log` and `error`, or disable all events. Payloads are listed under `subscribe_events` in [MCP_README.md](MCP_README.md).
