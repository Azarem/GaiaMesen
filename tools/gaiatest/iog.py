"""Illusion of Gaia (US) facts and helpers for tests. Addresses are work RAM offsets (see the gaia-iog-baserom notes).

Only facts the tests rely on are here; the harness's a_common.py is the source of quick_warp / wait_banner.
"""
import os

SHA1_US = "38de0c84dd2bc3bdfc0a3d7ab0220c79b70887c3"

SCENE_NEXT = 0x0642        # u16: write a scene id here to request a scene change (quick warp)
SCENE_CURRENT = 0x0644     # u16: scene being played
BANNER = 0x00B4            # u8: non-zero while the scene-name banner is up
PLAYER_X = 0x09A2          # u16 (as in tools/mcp_iog_e2e_test.py)
PLAYER_Y = 0x09A4          # u16
PLAYER_HP = 0x0AB0         # u16
ACTOR_X = 0x1014           # u16: x of the actor in slot $1000 (the player in the harness states)
ACTOR_Y = 0x1016           # u16
PLAYER_SLOT = 0x09AA       # u16: actor slot of the player

SCENE_INTRO = 0x08         # school: first scene reached after the title / diary (lehulk movie: by frame 1500)
SCENE_SOUTH_CAPE = 0x01
SCENE_EDWARDS_CASTLE = 0x0A
SCENE_ITORY = 0x15

BASEROM = os.environ.get("GAIAMESEN_IOG_BASEROM", r"C:\Work\gaia-iog-baserom")
DEFAULT_ROM = os.path.join(BASEROM, "rebuilt", "Illusion of Gaia.smc")
DEFAULT_LABELS = os.path.join(BASEROM, "artifacts", "labels", "iog-original.mlb")
DEFAULT_STATES = os.path.join(BASEROM, "rebuilt", "states")
DEFAULT_BK2 = os.path.join(BASEROM, "rebuilt", "lehulk-illusionofgaia.bk2")
STATE_S01R = "orig_S01r_south-cape-ready.mss"   # South Cape, player has control (scene $01)
STATE_S10 = "orig_S10_combat-room-will.mss"     # scene $0C, Will in a combat room
LEHULK_FRAMES = 383225


def wait_banner(m, tries=40):
    """Dismiss the scene-name banner with A presses (a_common.wait_banner)."""
    for _ in range(tries):
        if m.u8(BANNER) == 0:
            return True
        m.call("set_input", buttons=["a"], frames=2)
        m.call("advance_frame", frames=4)
    return m.u8(BANNER) == 0


def quick_warp(m, scene, frames=300, banner=True, settle=30):
    """sceneNext ($0642) = scene, advance until sceneCurrent == scene, dismiss the banner, settle (a_common.quick_warp).
    Returns the number of frames it took for sceneCurrent to change, or None when it never did."""
    m.poke(SCENE_NEXT, scene)
    done = 0
    while done < frames and m.u16(SCENE_CURRENT) != scene:
        m.call("advance_frame", frames=20)
        done += 20
    reached = m.u16(SCENE_CURRENT) == scene
    m.call("advance_frame", frames=20)
    if banner:
        wait_banner(m)
    m.call("advance_frame", frames=settle)
    return done if reached else None
