"""pytest plugin: options, markers and fixtures for MCP + TAS tests.

Enabled with `-p gaiatest.plugin` in tools/pytest.ini, so its options are known when pytest parses the command line.

Options (or environment variables):
    --mcp-host / GAIAMESEN_MCP_HOST      MesenMcpHost.dll or Mesen.exe (default: this repo's Release McpHost)
    --iog-rom / GAIAMESEN_IOG_ROM        Illusion of Gaia (US) ROM; tests marked `iog` skip when it is missing
    --iog-labels / GAIAMESEN_IOG_LABELS  .mlb label file
    --iog-states / GAIAMESEN_IOG_STATES  folder of save states (read only)
    --iog-bk2 / GAIAMESEN_IOG_BK2        BizHawk movie for the playback tests
    --keep-instances                     keep the host instance folders (screenshots, TAS sessions) after the run

Markers:
    iog   needs the Illusion of Gaia ROM (deselect with -m "not iog"; CI runs the rest)
    slow  takes more than about 30 seconds

Every `mesen` fixture is a separate host process with its own instance folder under the session's temporary directory
(GaiaMesen isolates each host), so tests never share emulator state and can run while other agents use MCP.
"""
import os
import shutil

import pytest

from . import iog, testrom
from .client import DEFAULT_HOST, Mesen

def pytest_addoption(parser):
    g = parser.getgroup("gaiatest", "GaiaMesen MCP tests")
    g.addoption("--mcp-host", default=os.environ.get("GAIAMESEN_MCP_HOST", DEFAULT_HOST))
    g.addoption("--iog-rom", default=os.environ.get("GAIAMESEN_IOG_ROM", iog.DEFAULT_ROM))
    g.addoption("--iog-labels", default=os.environ.get("GAIAMESEN_IOG_LABELS", iog.DEFAULT_LABELS))
    g.addoption("--iog-states", default=os.environ.get("GAIAMESEN_IOG_STATES", iog.DEFAULT_STATES))
    g.addoption("--iog-bk2", default=os.environ.get("GAIAMESEN_IOG_BK2", iog.DEFAULT_BK2))
    g.addoption("--keep-instances", action="store_true")


def pytest_configure(config):
    config.addinivalue_line("markers", "iog: needs the Illusion of Gaia (US) ROM (skipped when it is missing)")
    config.addinivalue_line("markers", "slow: takes more than about 30 seconds")


def pytest_report_header(config):
    rom = config.getoption("--iog-rom")
    return [f"gaiatest: host {config.getoption('--mcp-host')}",
            f"gaiatest: IoG ROM {rom if os.path.exists(rom) else '(missing: iog tests skip)'}"]


# -- host ---------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="session")
def mcp_host(pytestconfig):
    host = pytestconfig.getoption("--mcp-host")
    if not os.path.exists(host):
        pytest.fail(f"MCP host not found: {host} (build McpHost, or pass --mcp-host / set GAIAMESEN_MCP_HOST)",
                    pytrace=False)
    return host


@pytest.fixture(scope="session")
def instance_root(tmp_path_factory, pytestconfig):
    root = tmp_path_factory.mktemp("mcp-instances")
    yield root
    if not pytestconfig.getoption("--keep-instances"):
        shutil.rmtree(root, ignore_errors=True)


class HostFactory:
    """Starts hosts with a private instance folder each; closes them all at teardown."""

    def __init__(self, host, root, name):
        self.host, self.root, self.name = host, root, name
        self.started = []

    def __call__(self, **kw):
        n = len(self.started)
        inst = os.path.join(str(self.root), f"{self.name}-{n}")
        m = Mesen(host=self.host, instance_dir=inst, **kw)
        m.instance_dir = inst
        m.results_dir = kw.get("results_dir") or os.path.join(inst, "results")
        self.started.append(m)
        return m

    def close(self):
        codes = []
        for m in self.started:
            codes.append(m.close())
        return codes


def _safe_name(request):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in request.node.name)[:60]


@pytest.fixture
def start_mesen(mcp_host, instance_root, request):
    """Factory: start_mesen(**Mesen kwargs) -> a new host (closed at teardown)."""
    f = HostFactory(mcp_host, instance_root, _safe_name(request))
    yield f
    f.close()


@pytest.fixture
def mesen(start_mesen):
    """A fresh MCP host with its own instance folder, no ROM loaded."""
    return start_mesen()


# -- ROMs ---------------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="session")
def test_rom(tmp_path_factory):
    """Path of the generated test ROM (gaiatest.testrom)."""
    return testrom.write(str(tmp_path_factory.mktemp("rom") / "gaiatest.sfc"))


@pytest.fixture
def test_game(mesen, test_rom):
    """Host with the generated test ROM loaded and paused at frame 0."""
    mesen.call("load_rom", path=test_rom, paused=True)
    return mesen


@pytest.fixture(scope="session")
def iog_paths(pytestconfig):
    rom = pytestconfig.getoption("--iog-rom")
    if not os.path.exists(rom):
        pytest.skip(f"Illusion of Gaia ROM not found: {rom} (pass --iog-rom or set GAIAMESEN_IOG_ROM)")
    return dict(rom=rom, labels=pytestconfig.getoption("--iog-labels"), states=pytestconfig.getoption("--iog-states"),
                bk2=pytestconfig.getoption("--iog-bk2"))


@pytest.fixture
def iog_game(mesen, iog_paths):
    """Host with Illusion of Gaia loaded (paused), its identity checked and the labels loaded when available."""
    info = mesen.call("load_rom", path=iog_paths["rom"], paused=True)["rom"]
    assert info["fileSha1"] == iog.SHA1_US, f"not the US ROM: SHA-1 {info['fileSha1']}"
    if os.path.exists(iog_paths["labels"]):
        mesen.call("load_labels", path=iog_paths["labels"], replace=True)
    mesen.rom_info = info
    return mesen


@pytest.fixture
def load_state(iog_paths):
    """load_state(m, name): load a save state from the states folder (skips when the file is missing)."""

    def load(m, name):
        path = name if os.path.isabs(name) else os.path.join(iog_paths["states"], name)
        if not os.path.exists(path):
            pytest.skip(f"save state not found: {path}")
        r = m.call("load_state_file", path=path)
        m.call("pause")
        return r

    return load


@pytest.fixture
def iog_bk2(iog_paths):
    if not os.path.exists(iog_paths["bk2"]):
        pytest.skip(f"BizHawk movie not found: {iog_paths['bk2']}")
    return iog_paths["bk2"]


# -- TAS ----------------------------------------------------------------------------------------------------------------

class Movie:
    """Thin TAS session helper bound to one host: new / import / step / play / verify / export."""

    def __init__(self, m):
        self.m = m

    def new(self, start="power", **kw):
        return self.m.call("tas_new", start=start, **kw)

    def import_bk2(self, path, **kw):
        return self.m.call("tas_import_bk2", path=path, **kw)

    def step(self, buttons=(), frames=1, **kw):
        return self.m.call("tas_step", buttons=list(buttons), frames=frames, **kw)

    def timeline(self, steps):
        """Append a timeline: [(frames, [buttons]), ...] (each held for `frames` frames). Returns the last reply."""
        r = None
        for frames, buttons in steps:
            r = self.step(buttons, frames=frames)
        return r

    def play(self, **kw):
        kw.setdefault("turbo", True)
        return self.m.call("tas_play", **kw)

    def seek(self, frame_no, **kw):
        return self.m.call("tas_seek", frame=frame_no, **kw)

    def status(self):
        return self.m.call("tas_status")

    def export_bk2(self, path, **kw):
        return self.m.call("tas_export_bk2", path=path, **kw)


@pytest.fixture
def movie(mesen):
    """TAS helper for the `mesen` host (load a ROM first, e.g. with test_game or iog_game)."""
    return Movie(mesen)
