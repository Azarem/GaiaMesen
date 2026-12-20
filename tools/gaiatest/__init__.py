"""gaiatest: a small pytest library for MCP + TAS tests against the GaiaMesen MCP host.

    client   stdio client, API-compatible with the gaia-iog-baserom harness's mcp_client.py (Mesen, McpError, ...)
    asserts  assertion helpers with explicit failure messages (memory, reach a value, breakpoints, scripts,
             screenshots, TAS determinism)
    testrom  a generated 32 KB SNES test ROM for ROM-free tests (frame counter, joypad mirror, lag switch)
    iog      Illusion of Gaia addresses and helpers (quick_warp, wait_banner)
    plugin   pytest options, markers (iog, slow) and fixtures (mesen, test_game, iog_game, load_state, movie, ...)

See MCP_README.md, "Testing with pytest".
"""
from .client import DEFAULT_HOST, McpError, Mesen, ScriptRunError  # noqa: F401
