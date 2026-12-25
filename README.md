# Mesen Community Edition

Mesen is a multi-system emulator for Windows, Linux, and macOS. It supports NES, SNES, Game Boy (GB/SGB/GBC), Game Boy Advance, PC Engine, SMS/Game Gear, and WonderSwan (WS/WSC).

This is a community-managed fork, created to maintain and expand this emulator into the future.

## Releases

The latest stable version is available from the [releases page on GitHub](https://github.com/nesdev-org/MesenCE/releases).

## Development Builds

[![Mesen](https://github.com/nesdev-org/MesenCE/actions/workflows/build.yml/badge.svg)](https://github.com/nesdev-org/MesenCE/actions/workflows/build.yml?query=branch%3Amaster)

* [Windows](https://nightly.link/nesdev-org/MesenCE/workflows/build/master/Mesen%20%28Windows%20-%20net10.0%20-%20AoT%29.zip)
  * Windows 7 or higher is required. Windows 7 users must use SP1 and have all updates installed.
* [Linux x64](https://nightly.link/nesdev-org/MesenCE/workflows/build/master/Mesen%20%28Linux%20-%20ubuntu-22.04%20-%20clang_aot%29.zip)  (requires **SDL2**)  
* [Linux ARM64](https://nightly.link/nesdev-org/MesenCE/workflows/build/master/Mesen%20%28Linux%20-%20ubuntu-22.04-arm%20-%20clang_aot%29.zip)  (requires **SDL2**)  
* [macOS - Intel](https://nightly.link/nesdev-org/MesenCE/workflows/build/master/Mesen%20%28macOS%20-%20macos-15-intel%20-%20clang_aot%29.zip)  (requires **SDL2**)  
* [macOS - Apple Silicon](https://nightly.link/nesdev-org/MesenCE/workflows/build/master/Mesen%20%28macOS%20-%20macos-15%20-%20clang_aot%29.zip)  (requires **SDL2**)  

#### <ins>Notes</ins> ####

* Other builds are also available in the [Actions](https://github.com/nesdev-org/MesenCE/actions/workflows/build.yml?query=branch%3Amaster) tab.
* **macOS**: Builds are self-signed and will require approval via Gatekeeper before they are able to be run.  
* **SteamOS**: See [SteamOS.md](SteamOS.md)  

## Compiling

See [COMPILING.md](COMPILING.md)

## GaiaMesen: MCP server

GaiaMesen adds an optional, headless [Model Context Protocol](https://modelcontextprotocol.io) server (about 80 tools for loading ROMs, stepping, memory, breakpoints, traces, screenshots, input and Lua scripting) for AI-driven reverse engineering. The desktop UI is unchanged; the server only runs when started explicitly:

* `dotnet McpHost/bin/Release/net10.0/MesenMcpHost.dll [flags]` (preferred), or
* `Mesen --mcp-server [flags]`.

Every server process gets its own instance folder, so several agents can run servers on one machine at the same time without sharing settings, saves, save states or temp files, and without touching the desktop's home folder. The folder is unique per process by default; set it with `--mcp-instance-dir=<dir>`. `--mcp-results-dir=<dir>` and `--mcp-lib-dir=<dir>` keep working and win when given.

Build: compile the native core (`msbuild Mesen.sln -m -p:Configuration=Release -p:Platform=x64 -t:InteropDLL`), then `dotnet build McpHost/McpHost.csproj -c Release`. Docs: [MCP_README.md](MCP_README.md) (setup, flags, isolation, full tool reference), [MCP_MIGRATION.md](MCP_MIGRATION.md) (porting notes) and [MCP_TOOLS_CONTRACT.md](MCP_TOOLS_CONTRACT.md). Tests live in `tools/` (`mcp_smoke_test.py`, `mcp_isolation_test.py` and the ROM tests).

## GaiaMesen: TAS

The MCP server can build TAS movies on the fly (`tas_*` tools: record, edit, branch, search, import/export BizHawk `.bk2` and Mesen movies); see [MCP_README.md](MCP_README.md). In the desktop app, **Tools > Movies > TAS Player** replays a `.bk2` (BizHawk, or exported by the MCP server) or a native `.mmo`/`.msm` movie from power-on in the running SNES game, with pause, frame advance, a frame counter, a lag-frame counter and the current input, and warns when the loaded ROM's SHA-1 differs from the movie's. A piano-roll editor is not included yet.

## GaiaMesen: releases

Each version tag publishes one GitHub release with the desktop emulator (Windows, Linux AppImage/binary, macOS) and the headless MCP server (`GaiaMesen-MCP-<version>-<rid>.zip`) built from the same commit. The version is `mcp-version.txt`; to release, bump it if needed, commit, then `git tag v<version> && git push origin v<version>` (a suffix such as `v0.7.0-rc1` makes a prerelease). Details: "Releasing" in [MCP_README.md](MCP_README.md). The macOS builds are not signed.

## GaiaMesen: community and support

Questions, ideas or bug reports? Join the [GaiaLabs Discord](https://discord.com/invite/TbeN7YA2F7).

GaiaLabs is free. If you would like to help it along: [GitHub Sponsors](https://github.com/sponsors/GaiaLabsDev), [Patreon](https://www.patreon.com/GaiaLabs) or [Ko-fi](https://ko-fi.com/gaialabs).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md)

## License

Mesen is available under the GPL V3 license.  Full text here: <http://www.gnu.org/licenses/gpl-3.0.en.html>

Copyright (C) 2014-2026 Sour, 2026 contributors

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.

This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
GNU General Public License for more details.

You should have received a copy of the GNU General Public License
along with this program.  If not, see <http://www.gnu.org/licenses/>.
