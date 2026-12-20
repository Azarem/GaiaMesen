"""A 32 KB SNES test ROM built in code, so ROM-free tests (and CI) can still run real emulation.

The program enables NMI and sleeps (WAI). Every NMI:

- increments the 16-bit frame counter at WRAM $0010;
- unless WRAM $0014 is non-zero ("lag switch"), reads joypad 1 serially through $4016 into WRAM $0012/$0013 (same bit
  layout as $4218/$4219; a frame where it is not read is a lag frame) and increments WRAM $0015 when A is held.

So a test can drive input (set_input, tas_step, a movie) and assert on WRAM, force lag frames by writing $0014, and
check determinism, without any commercial ROM. Nothing is committed as a binary: `build()` returns the bytes.
"""
import os

FRAME_COUNTER = 0x10   # u16
PAD_LO = 0x12          # $4218: A X L R (bits 7-4)
PAD_HI = 0x13          # $4219: B Y Select Start Up Down Left Right (bits 7-0)
LAG_SWITCH = 0x14      # non-zero: the NMI handler does not read the joypad
A_COUNT = 0x15         # u8, frames with A held (counted only when the joypad was read)

# Hardware bit of each button in the 16-bit value ($4219 << 8 | $4218).
PAD_BITS = {
    "a": 0x0080, "x": 0x0040, "l": 0x0020, "r": 0x0010,
    "b": 0x8000, "y": 0x4000, "select": 0x2000, "start": 0x1000,
    "up": 0x0800, "down": 0x0400, "left": 0x0200, "right": 0x0100,
}

RESET = 0x8000
_PROGRAM = bytes([
    # reset (emulation mode -> native, 8-bit A/X/Y, stack at $01FF)
    0x78,                    # SEI
    0x18,                    # CLC
    0xFB,                    # XCE
    0xE2, 0x30,              # SEP #$30
    0xA2, 0xFF,              # LDX #$FF
    0x9A,                    # TXS
    0x9C, 0x00, 0x42,        # STZ $4200
    0xA2, 0x0F,              # LDX #$0F
    0x74, 0x10,              # clr: STZ $10,X
    0xCA,                    # DEX
    0x10, 0xFB,              # BPL clr
    0xA9, 0x80,              # LDA #$80 (NMI; the joypad is read by hand in the NMI handler)
    0x8D, 0x00, 0x42,        # STA $4200
    0xCB,                    # loop: WAI
    0x80, 0xFD,              # BRA loop
])
NMI = RESET + len(_PROGRAM)
_NMI = bytes([
    0x48,                    # PHA
    0xDA,                    # PHX
    0xAD, 0x10, 0x42,        # LDA $4210 (acknowledge NMI)
    0xE6, 0x10,              # INC $10
    0xD0, 0x02,              # BNE +2
    0xE6, 0x11,              # INC $11
    0xA5, 0x14,              # LDA $14
    0xD0, 0x1B,              # BNE done
    0xA9, 0x01,              # LDA #1
    0x8D, 0x16, 0x40,        # STA $4016 (latch)
    0x9C, 0x16, 0x40,        # STZ $4016
    0xA2, 0x10,              # LDX #16
    0xAD, 0x16, 0x40,        # rd: LDA $4016 (B Y Select Start Up Down Left Right A X L R, then 4 zeros)
    0x4A,                    # LSR A
    0x26, 0x12,              # ROL $12
    0x26, 0x13,              # ROL $13
    0xCA,                    # DEX
    0xD0, 0xF5,              # BNE rd
    0xA5, 0x12,              # LDA $12
    0x10, 0x02,              # BPL +2 (A is bit 7)
    0xE6, 0x15,              # INC $15
    0xFA,                    # done: PLX
    0x68,                    # PLA
    0x40,                    # RTI
])
RTI = NMI + len(_NMI) - 1


def build():
    rom = bytearray(b"\xFF" * 0x8000)
    code = _PROGRAM + _NMI
    rom[0:len(code)] = code

    header = 0x7FC0
    title = b"GAIAMESEN TEST ROM".ljust(21, b" ")
    rom[header:header + 21] = title
    rom[0x7FD5] = 0x20       # LoROM, slow
    rom[0x7FD6] = 0x00       # ROM only
    rom[0x7FD7] = 0x05       # 32 KB
    rom[0x7FD8] = 0x00       # no SRAM
    rom[0x7FD9] = 0x01       # North America
    rom[0x7FDA] = 0x00
    rom[0x7FDB] = 0x00

    def vec(addr, target):
        rom[addr - 0x8000] = target & 0xFF
        rom[addr - 0x8000 + 1] = target >> 8

    for native in (0xFFE4, 0xFFE6, 0xFFE8, 0xFFEE):   # COP, BRK, ABORT, IRQ
        vec(native, RTI)
    vec(0xFFEA, NMI)
    for emu in (0xFFF4, 0xFFF8, 0xFFFA, 0xFFFE):      # emulation COP, ABORT, NMI, IRQ/BRK
        vec(emu, RTI)
    vec(0xFFFC, RESET)

    rom[0x7FDC:0x7FE0] = b"\xFF\xFF\x00\x00"
    checksum = sum(rom) & 0xFFFF
    rom[0x7FDC] = (checksum ^ 0xFFFF) & 0xFF
    rom[0x7FDD] = (checksum ^ 0xFFFF) >> 8
    rom[0x7FDE] = checksum & 0xFF
    rom[0x7FDF] = checksum >> 8
    return bytes(rom)


def write(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as f:
        f.write(build())
    return path


def pad_value(buttons):
    """16-bit value the program stores at $0012 for a set of buttons."""
    v = 0
    for b in buttons:
        v |= PAD_BITS[b.lower()]
    return v
