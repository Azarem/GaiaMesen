"""BK2 input rows as tas_get_input returns them: one 12-character group per port, in BizHawk's SNES order."""

BK2_ORDER = "UDLRsSYBXAlr"
NAMES = ["up", "down", "left", "right", "select", "start", "y", "b", "x", "a", "l", "r"]


def row_buttons(row, port=0):
    """Set of button names held on `port` (0-based) in a BK2 row such as '...R.....A..|............'."""
    groups = [g for g in row.strip("|").split("|") if len(g) == len(BK2_ORDER)]
    if port >= len(groups):
        raise ValueError(f"row {row!r} has no port {port + 1}")
    return {NAMES[i] for i, ch in enumerate(groups[port]) if ch != "."}


def make_row(buttons_per_port):
    """Inverse of row_buttons: list of button sets, one per port."""
    out = []
    for buttons in buttons_per_port:
        want = {b.lower() for b in buttons}
        out.append("".join(BK2_ORDER[i] if NAMES[i] in want else "." for i in range(len(NAMES))))
    return "|".join(out)
