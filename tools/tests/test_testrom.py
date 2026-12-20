"""ROM-free tests: MCP + TAS against the generated test ROM (gaiatest.testrom). These run in CI.

The test ROM reads joypad 1 once per frame in its NMI handler, so a movie row's input is in WRAM one frame later;
A presses are counted at $0015; writing $0014 turns the joypad read off (lag frames).
"""
import os

import pytest

from gaiatest import asserts as A
from gaiatest import testrom as T
from gaiatest.client import McpError


# -- the library itself (no host) -----------------------------------------------------------------------------------

def test_testrom_header_and_vectors():
    rom = T.build()
    assert len(rom) == 0x8000
    assert rom[0x7FC0:0x7FD2] == b"GAIAMESEN TEST ROM"
    checksum = rom[0x7FDE] | rom[0x7FDF] << 8
    complement = rom[0x7FDC] | rom[0x7FDD] << 8
    assert checksum ^ complement == 0xFFFF
    assert rom[0x7FFC] | rom[0x7FFD] << 8 == T.RESET
    assert rom[0x7FEA] | rom[0x7FEB] << 8 == T.NMI


def test_bk2_row_helpers():
    from gaiatest.tasrow import make_row, row_buttons
    row = make_row([["a", "right"], []])
    assert row == "...R.....A..|............"
    assert row_buttons(row, 0) == {"a", "right"}
    assert row_buttons("|" + row + "|", 1) == set()


# -- host basics ----------------------------------------------------------------------------------------------------

def test_host_lists_core_and_tas_tools(mesen):
    names = {t["name"] for t in mesen.tools()}
    for tool in ("load_rom", "read_memory", "set_breakpoints", "run_script", "take_screenshot",
                 "tas_new", "tas_step", "tas_verify", "tas_import_bk2", "tas_export_bk2"):
        assert tool in names, f"tool {tool} missing from tools/list"


def test_tools_need_a_rom(mesen):
    with pytest.raises(McpError):
        mesen.call("read_memory", address=0, length=1)


def test_each_host_has_its_own_instance_folder(start_mesen):
    a, b = start_mesen(), start_mesen()
    ia = a.call("get_capabilities").get("instance", {})
    ib = b.call("get_capabilities").get("instance", {})
    assert ia.get("dir") and ib.get("dir"), f"no instance info: {ia} / {ib}"
    assert os.path.normcase(ia["dir"]) != os.path.normcase(ib["dir"]), "two hosts share an instance folder"
    assert os.path.normcase(ia["dir"]) == os.path.normcase(a.instance_dir)


# -- emulation, memory and input ------------------------------------------------------------------------------------

def test_frame_counter_advances_once_per_frame(test_game):
    A.advance_to_frame(test_game, 5)
    with A.memory_change(test_game, T.FRAME_COUNTER, size=2) as c:
        test_game.call("advance_frame", frames=60)
    c.assert_changed(by=60)


def test_set_input_reaches_wram(test_game):
    test_game.call("advance_frame", frames=10)
    test_game.call("set_input", buttons=["a", "right", "start"], frames=5)
    A.assert_u16(test_game, T.PAD_LO, T.pad_value(["a", "right", "start"]), msg="joypad mirror")
    A.assert_u8(test_game, T.A_COUNT, 5, msg="frames with A held")


def test_assert_reaches_and_its_failure_message(test_game):
    taken = A.assert_reaches(test_game, T.FRAME_COUNTER, 100, within=150, size=2)
    assert 95 <= taken <= 105, taken  # the counter is written in the NMI, after the frame boundary
    with pytest.raises(AssertionError) as e:
        A.assert_reaches(test_game, T.A_COUNT, 1, within=20)
    assert "did not reach $01 within 20 frames" in str(e.value)


def test_write_memory_and_assert_bytes(test_game):
    test_game.call("write_memory", address=0x100, data=[1, 2, 3, 4])
    A.assert_bytes(test_game, 0x100, b"\x01\x02\x03\x04")
    with pytest.raises(AssertionError) as e:
        A.assert_bytes(test_game, 0x100, b"\x01\x02\x09\x04")
    assert "differ first at +2" in str(e.value)


def test_breakpoint_counts_nmi_once_per_frame(test_game):
    test_game.call("advance_frame", frames=2)
    A.counting_breakpoint(test_game, "nmi", T.NMI)
    with A.memory_change(test_game, T.FRAME_COUNTER, size=2) as c:
        test_game.call("advance_frame", frames=30)
    # one NMI per frame; the NMI runs after the frame boundary, so count the handler's own frame counter
    nmis = (c.after - c.before) & 0xFFFF
    assert 29 <= nmis <= 30
    A.assert_breakpoint_hit(test_game, "nmi", count=nmis)


def test_write_breakpoint_logs_the_counter(test_game):
    # the CPU writes $0010 (bank 0 mirror of WRAM); breakpoints match the CPU address
    A.counting_breakpoint(test_game, "fc", 0x0010, kind="write", log=True)
    test_game.call("advance_frame", frames=10)
    fc = A.read_value(test_game, T.FRAME_COUNTER, 2)
    # the reset code clears $0010 once (STZ), then every NMI increments it
    n = A.assert_breakpoint_hit(test_game, "fc", count=fc + 1)
    hits = test_game.call("get_breakpoint_hits")["hits"]
    assert len(hits) == n, f"{len(hits)} logged hits for a count of {n}"
    assert hits[0]["value"] == 0 and hits[-1]["value"] == fc & 0xFF, (hits[0], hits[-1])


def test_script_result(test_game):
    test_game.call("advance_frame", frames=20)
    code = ("local fc = emu.read16(0x10, emu.memType.snesWorkRam) "
            "emu.mcp.result({fc = fc, twice = fc * 2}) emu.mcp.done()")
    got = A.assert_script_result(test_game, code, {"twice": 40}, frames=5)
    assert got["fc"] == 20


def test_script_error_is_reported(test_game):
    from gaiatest.client import ScriptRunError
    with pytest.raises(ScriptRunError):
        test_game.run_script_checked("error('boom')", frames=5)


def test_screenshot_hash_is_reproducible(start_mesen, test_rom):
    hashes = []
    for _ in range(2):
        m = start_mesen()
        m.call("load_rom", path=test_rom, paused=True)
        m.call("advance_frame", frames=30)
        digest, reply = A.screenshot_hash(m, label="testrom")
        assert reply["width"] == 256 and os.path.exists(reply["path"])
        hashes.append(digest)
    assert hashes[0] == hashes[1]
    A.assert_screenshot_hash(m, hashes[0], label="again")


# -- TAS ------------------------------------------------------------------------------------------------------------

def test_tas_authored_timeline_drives_the_game(test_game, movie):
    movie.new(start="power", name="timeline")
    movie.timeline([(10, []), (5, ["a"]), (4, ["right"]), (3, [])])
    A.assert_u8(test_game, T.A_COUNT, 5, msg="A rows recorded")
    for f in range(10, 15):
        A.assert_tas_input(test_game, f, ["a"])
    A.assert_tas_input(test_game, 15, ["right"])
    A.assert_tas_input(test_game, 21, [])

    # replay from the start: the movie, not the recording session, drives the game
    movie.seek(0)
    A.assert_u8(test_game, T.A_COUNT, 0, msg="after seeking to frame 0")
    r = movie.play()
    assert r["frame"] == 22 and r.get("atEnd") is True, r
    A.assert_u8(test_game, T.A_COUNT, 5, msg="A rows replayed")


def test_tas_replays_are_deterministic(test_game, movie):
    movie.new(start="power")
    movie.timeline([(30, []), (10, ["a", "b"]), (20, ["left"]), (30, [])])
    r = A.assert_tas_deterministic(test_game, checkpoint_every=10, runs=3)
    assert r["frames"] == 90


def test_tas_lag_frames_are_logged(test_game, movie):
    movie.new(start="power")
    movie.step(frames=10)
    test_game.call("write_memory", address=T.LAG_SWITCH, data=[1])
    movie.step(frames=4)
    test_game.call("write_memory", address=T.LAG_SWITCH, data=[0])
    movie.step(frames=4)
    log = test_game.call("tas_lag_log", start=0, count=18)
    assert log["lagFrames"] == 4, log
    # the read happens in the NMI, after the frame boundary: the lag rows start one row before the switch
    assert log["log"].find("LLLL") in (9, 10), log["log"]


def test_tas_bk2_export_imports_in_another_host(start_mesen, test_rom, tmp_path):
    a = start_mesen()
    a.call("load_rom", path=test_rom, paused=True)
    a.call("tas_new", start="power", name="roundtrip", author="gaiatest")
    for frames, buttons in [(12, []), (6, ["a"]), (6, ["x", "up"]), (6, [])]:
        a.call("tas_step", frames=frames, buttons=buttons)
    a.call("tas_verify", runs=1, record=True, checkpointEvery=10, turbo=True)
    st_a = a.call("tas_status")
    path = str(tmp_path / "roundtrip.bk2")
    a.call("tas_export_bk2", path=path)
    assert os.path.getsize(path) > 0

    b = start_mesen()
    b.call("load_rom", path=test_rom, paused=True)
    imp = b.call("tas_import_bk2", path=path)
    assert imp["movieFrames"] == st_a["movieFrames"] == 30, imp
    assert b.call("tas_status")["inputHash"] == st_a["inputHash"]
    b.call("tas_play", turbo=True)
    A.assert_u8(b, T.A_COUNT, 6, msg="A rows after import")
    A.assert_tas_matches_checkpoints(b, checkpoint_every=10)
