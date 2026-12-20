"""Illusion of Gaia (US) checks that combine MCP debugging tools, TAS movies and assertions.

Needs the ROM (--iog-rom / GAIAMESEN_IOG_ROM, default C:\\Work\\gaia-iog-baserom\\rebuilt\\Illusion of Gaia.smc); the
save states, labels and the BizHawk movie come from the same baserom checkout and are only read. Every test skips when
what it needs is missing.
"""
import hashlib
import os

import pytest

from gaiatest import asserts as A
from gaiatest import iog

pytestmark = pytest.mark.iog

# FR10 leg 1 (harness/fr10_legs/leg1.lua), as a TAS timeline: from the title state S06, Start, then three A presses
# through the diary menu; the game then loads the school (scene $08) by itself.
TITLE_TO_SCHOOL = [(500, []), (4, ["start"]), (330, []), (4, ["a"]), (40, []), (4, ["a"]), (40, []), (4, ["a"])]
STATE_TITLE = "orig_S06_title.mss"


def wram_digest(m, length=0x2000):
    return hashlib.sha1(m.mem(0, length)).hexdigest()


# -- MCP: memory, breakpoints, scripts ------------------------------------------------------------------------------

def test_edwards_castle_quick_warp(start_mesen, iog_paths, load_state):
    """sceneNext ($0642) = $0A from the South Cape state reaches Edward's Castle; the write to sceneCurrent ($0644) is
    seen by a logging breakpoint; two hosts end in the same RAM and on the same picture."""
    results = []
    for _ in range(2):
        m = start_mesen()
        m.call("load_rom", path=iog_paths["rom"], paused=True)
        load_state(m, iog.STATE_S01R)
        A.assert_u16(m, iog.SCENE_CURRENT, iog.SCENE_SOUTH_CAPE, msg="S01r is South Cape")

        A.counting_breakpoint(m, "scene", iog.SCENE_CURRENT, kind="write", mem_type="snesWorkRam", log=True)
        m.poke(iog.SCENE_NEXT, iog.SCENE_EDWARDS_CASTLE)
        A.assert_reaches(m, iog.SCENE_CURRENT, iog.SCENE_EDWARDS_CASTLE, within=300, size=2, msg="quick warp")
        A.assert_breakpoint_hit(m, "scene", at_least=1)
        hits = m.call("get_breakpoint_hits")["hits"]
        assert any(h["value"] == iog.SCENE_EDWARDS_CASTLE for h in hits), f"no write of $0A to $0644: {hits[:3]}"
        m.call("clear_breakpoints")

        iog.wait_banner(m)
        m.call("advance_frame", frames=60, turbo=True)
        A.assert_u16(m, iog.SCENE_CURRENT, iog.SCENE_EDWARDS_CASTLE, msg="still in the castle after the banner")
        digest, shot = A.screenshot_hash(m, label="edwards_castle")
        results.append((wram_digest(m), digest, shot["frame"]))
    assert results[0] == results[1], f"two runs differ (WRAM hash, screen hash, frame): {results}"


def test_nmi_handler_runs_once_per_frame(iog_game, load_state):
    """Exec breakpoint on the NmiHandler label (labels file): one NMI per frame in the South Cape state."""
    try:
        addr = iog_game.call("get_label_address", label="NmiHandler")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"labels not available: {e}")
    assert addr["memoryType"] == "snesPrgRom", addr
    load_state(iog_game, iog.STATE_S01R)
    iog_game.call("advance_frame", frames=2)
    # a PRG ROM breakpoint matches every CPU mirror the code runs from (the vector enters through a FastROM bank)
    A.counting_breakpoint(iog_game, "nmi", addr["address"], mem_type="snesPrgRom")
    iog_game.call("advance_frame", frames=120)
    A.assert_breakpoint_hit(iog_game, "nmi", at_least=119, at_most=121)


def test_script_reads_the_same_ram_as_read_memory(iog_game, load_state):
    load_state(iog_game, iog.STATE_S01R)
    iog_game.call("advance_frame", frames=10)
    scene = iog_game.u16(iog.SCENE_CURRENT)
    x, y = iog_game.u16(iog.PLAYER_X), iog_game.u16(iog.PLAYER_Y)
    code = ("local function w(a) return emu.read16(a, emu.memType.snesWorkRam) end "
            f"emu.mcp.result({{scene = w({iog.SCENE_CURRENT}), x = w({iog.PLAYER_X}), y = w({iog.PLAYER_Y})}}) emu.mcp.done()")
    A.assert_script_result(iog_game, code, {"scene": scene, "x": x, "y": y}, frames=5)


def test_holding_a_direction_moves_the_player(iog_game, load_state):
    """From S01r (state reloaded for each direction) a wall is east of Will; west and north are open: 40 frames of
    input move him by the walking speed."""
    expected = {"right": (0, 0), "left": (-80, 0), "up": (0, -64)}
    for button, (dx, dy) in expected.items():
        load_state(iog_game, iog.STATE_S01R)
        x0, y0 = iog_game.u16(iog.PLAYER_X), iog_game.u16(iog.PLAYER_Y)
        iog_game.call("set_input", buttons=[button], frames=40)
        x1, y1 = iog_game.u16(iog.PLAYER_X), iog_game.u16(iog.PLAYER_Y)
        assert (x1 - x0, y1 - y0) == (dx, dy), f"holding {button}: moved by {(x1 - x0, y1 - y0)}, expected {(dx, dy)}"


# -- TAS: authored on the fly ---------------------------------------------------------------------------------------

def test_tas_authored_title_to_school(start_mesen, iog_paths, tmp_path):
    """Author a movie from the title state (Start, then A through the diary menu), run it until the school (scene $08)
    loads, prove two replays hash the same, then export it and replay the .bk2 in another host to the same scene."""
    state = os.path.join(iog_paths["states"], STATE_TITLE)
    if not os.path.exists(state):
        pytest.skip(f"save state not found: {state}")
    m = start_mesen()
    m.call("load_rom", path=iog_paths["rom"], paused=True)
    m.call("tas_new", start="state", statePath=state, name="title-to-school", author="gaiatest")
    for frames, buttons in TITLE_TO_SCHOOL:
        m.call("tas_step", frames=frames, buttons=buttons)
    authored = sum(f for f, _ in TITLE_TO_SCHOOL)
    frames = 0
    while m.u16(iog.SCENE_CURRENT) != iog.SCENE_INTRO and frames < 600:
        m.call("tas_step", frames=20)
        frames += 20
    A.assert_u16(m, iog.SCENE_CURRENT, iog.SCENE_INTRO, msg=f"scene after the authored input + {frames} frames")
    end = m.call("tas_status")["movieFrames"]
    assert end == authored + frames

    A.assert_tas_deterministic(m, checkpoint_every=120, runs=2)
    A.assert_tas_input(m, 500, ["start"])
    A.assert_tas_input(m, 834, ["a"])
    path = str(tmp_path / "title_to_school.bk2")
    m.call("tas_verify", runs=1, record=True, checkpointEvery=120, turbo=True)
    m.call("tas_export_bk2", path=path, includeStartState=True)

    b = start_mesen()
    b.call("load_rom", path=iog_paths["rom"], paused=True)
    imp = b.call("tas_import_bk2", path=path)
    assert imp["movieFrames"] == end, imp
    r = b.call("tas_play", turbo=True, until={"address": iog.SCENE_CURRENT, "size": 2, "op": "==", "value": iog.SCENE_INTRO})
    assert r.get("frame", 0) <= end, f"the imported movie did not reach scene $08 by frame {end}: {r}"
    A.assert_u16(b, iog.SCENE_CURRENT, iog.SCENE_INTRO, msg="imported movie")
    A.assert_tas_matches_checkpoints(b, checkpoint_every=120)


# -- TAS: BizHawk movie ---------------------------------------------------------------------------------------------

@pytest.mark.slow
def test_lehulk_bk2_reaches_the_intro_in_sync(iog_game, iog_bk2):
    """The BizHawk run imports with its full length, boots with plausible lag, reaches the school (scene $08) before
    its first Start press would matter, and two replays to frame 1500 hash identically."""
    imp = iog_game.call("tas_import_bk2", path=iog_bk2, greenzoneInterval=600)
    assert imp["movieFrames"] == iog.LEHULK_FRAMES, imp
    iog_game.call("tas_play", frames=120, turbo=True)
    lag = iog_game.call("tas_status")["lag"]["lagFrames"]
    assert 60 <= lag <= 110, f"{lag} lag frames in the first 120 (boot)"
    r = iog_game.call("tas_play", turbo=True, frames=1380,
                      until={"address": iog.SCENE_CURRENT, "size": 2, "op": "==", "value": iog.SCENE_INTRO})
    A.assert_u16(iog_game, iog.SCENE_CURRENT, iog.SCENE_INTRO, msg=f"lehulk movie at frame {r.get('frame')}")
    A.assert_tas_deterministic(iog_game, to=1500, checkpoint_every=300, runs=2)
