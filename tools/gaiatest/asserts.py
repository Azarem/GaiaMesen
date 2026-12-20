"""Assertion helpers for MCP tests. Each raises AssertionError with a message that says what was expected, what was
found, where (address, memory type) and when (emulator frame), so a failing test explains itself without a debugger.

All helpers take the client (`gaiatest.client.Mesen`) first. Addresses default to work RAM offsets (memory type
`workRam`), like the harness helpers.
"""
import base64
import hashlib

from .client import McpError


def frame(m):
    """Current emulator frame (get_timing_info.frameCount)."""
    try:
        return m.call("get_timing_info").get("frameCount")
    except McpError:
        return None


def _where(m, addr, type):
    return f"{type} ${addr:04X} at frame {frame(m)}"


def _hex(v, width=2):
    return f"${v:0{width}X}" if isinstance(v, int) else repr(v)


def read_bytes(m, addr, length, type="workRam"):
    r = m.call("read_memory", address=addr, length=length, type=type, format="base64")
    return base64.b64decode(r["data"])


def read_value(m, addr, size=1, type="workRam"):
    b = read_bytes(m, addr, size, type)
    return int.from_bytes(b, "little")


# -- memory ----------------------------------------------------------------------------------------------------------

def assert_u8(m, addr, expected, type="workRam", msg=""):
    v = read_value(m, addr, 1, type)
    assert v == expected, f"{msg + ': ' if msg else ''}u8 {_where(m, addr, type)} is {_hex(v)}, expected {_hex(expected)}"
    return v


def assert_u16(m, addr, expected, type="workRam", msg=""):
    v = read_value(m, addr, 2, type)
    assert v == expected, (f"{msg + ': ' if msg else ''}u16 {_where(m, addr, type)} is {_hex(v, 4)}, "
                           f"expected {_hex(expected, 4)}")
    return v


def assert_bytes(m, addr, expected, type="workRam", msg=""):
    expected = bytes(expected)
    got = read_bytes(m, addr, len(expected), type)
    if got != expected:
        i = next(i for i, (x, y) in enumerate(zip(got, expected)) if x != y)
        raise AssertionError(
            f"{msg + ': ' if msg else ''}{len(expected)} bytes at {_where(m, addr, type)} differ first at +{i} "
            f"(${addr + i:04X}): {got[i]:02X} != expected {expected[i]:02X}; got {got.hex(' ')}, expected {expected.hex(' ')}")
    return got


class MemoryChange:
    """Records a value before an action; `assert_changed` / `assert_unchanged` / `assert_now` check it afterwards.

        with memory_change(m, 0x10, size=2) as c:
            m.call("advance_frame", frames=10)
        c.assert_changed(by=10)
    """

    def __init__(self, m, addr, size=1, type="workRam"):
        self.m, self.addr, self.size, self.type = m, addr, size, type
        self.before = self.after = None

    def __enter__(self):
        self.before = read_value(self.m, self.addr, self.size, self.type)
        return self

    def __exit__(self, *exc):
        self.after = read_value(self.m, self.addr, self.size, self.type)
        return False

    def _desc(self):
        w = self.size * 2
        return f"{self.type} ${self.addr:04X} ({self.size} byte(s)): {_hex(self.before, w)} -> {_hex(self.after, w)}"

    def assert_changed(self, by=None, to=None):
        assert self.after != self.before, f"expected a change, value stayed: {self._desc()}"
        if by is not None:
            delta = (self.after - self.before) % (1 << (8 * self.size))
            assert delta == by % (1 << (8 * self.size)), f"expected a change by {by}, got {delta}: {self._desc()}"
        if to is not None:
            assert self.after == to, f"expected the new value {_hex(to, self.size * 2)}: {self._desc()}"
        return self

    def assert_unchanged(self):
        assert self.after == self.before, f"expected no change: {self._desc()}"
        return self


def memory_change(m, addr, size=1, type="workRam"):
    return MemoryChange(m, addr, size, type)


# -- reaching a frame / a value ---------------------------------------------------------------------------------------

def advance_to_frame(m, target, turbo=True):
    """Advance until the emulator frame counter is `target` (it must not be past it already)."""
    now = frame(m)
    assert now is not None and now <= target, f"cannot advance to frame {target}: the emulator is at frame {now}"
    if target > now:
        m.call("advance_frame", frames=target - now, turbo=turbo)
    now = frame(m)
    assert now == target, f"advance_frame stopped at frame {now}, expected {target}"
    return now


def assert_reaches(m, addr, value, within, size=1, type="workRam", mask=None, msg=""):
    """Run (run_until memoryEquals) until `addr` holds `value`; fail after `within` frames. Returns frames taken."""
    cond = {"type": "memoryEquals", "address": addr, "value": value, "size": size, "memType": type}
    if mask is not None:
        cond["mask"] = mask
    start = frame(m)
    r = m.call("run_until", condition=cond, maxFrames=within, turbo=True)
    if not r.get("met"):
        last = read_value(m, addr, size, type)
        raise AssertionError(
            f"{msg + ': ' if msg else ''}{type} ${addr:04X} did not reach {_hex(value, size * 2)} within {within} frames "
            f"(from frame {start}; stopReason {r.get('stopReason')}, now frame {r.get('frame')}, value {_hex(last, size * 2)})")
    return r.get("framesAdvanced")


def assert_lua_condition(m, expr, within, includes=(), msg=""):
    """run_until a Lua expression is true at the end of a frame."""
    start = frame(m)
    r = m.call("run_until", condition={"type": "lua", "expr": expr}, includes=list(includes), maxFrames=within, turbo=True)
    assert r.get("met"), (f"{msg + ': ' if msg else ''}Lua condition `{expr}` not true within {within} frames "
                          f"(from frame {start}; stopReason {r.get('stopReason')}, now frame {r.get('frame')})")
    return r.get("framesAdvanced")


# -- breakpoints ------------------------------------------------------------------------------------------------------

def counting_breakpoint(m, name, address, kind="exec", end=None, condition=None, mem_type=None, log=False):
    """Install one non-halting breakpoint (action count, or log) replacing the active list."""
    bp = {"callbackType": kind, "startAddress": address, "action": "log" if log else "count", "name": name}
    if end is not None:
        bp["endAddress"] = end
    if condition:
        bp["condition"] = condition
    if mem_type:
        bp["memType"] = mem_type
    m.call("set_breakpoints", breakpoints=[bp])
    return bp


def breakpoint_count(m, name):
    hits = m.call("get_breakpoint_hits")
    counts = {c["name"]: c["count"] for c in hits.get("counts", [])}
    assert name in counts, f"no breakpoint named {name!r}; active: {sorted(counts)}"
    return counts[name], hits


def assert_breakpoint_hit(m, name, count=None, at_least=None, at_most=None):
    """Check the hit count of a count/log breakpoint (see counting_breakpoint)."""
    n, hits = breakpoint_count(m, name)
    where = f"breakpoint {name!r} at frame {hits.get('frame')}"
    if count is not None:
        assert n == count, f"{where} hit {n} time(s), expected exactly {count}"
    if at_least is not None:
        assert n >= at_least, f"{where} hit {n} time(s), expected at least {at_least}"
    if at_most is not None:
        assert n <= at_most, f"{where} hit {n} time(s), expected at most {at_most}"
    if count is None and at_least is None and at_most is None:
        assert n > 0, f"{where} was never hit"
    return n


# -- scripts ----------------------------------------------------------------------------------------------------------

def script_result(m, code, frames=600, **kw):
    """run_script_checked (Lua errors, a missing result or a frame budget that ran out raise) and return `result`."""
    reply = m.run_script_checked(code, frames=frames, **kw)
    return reply.get("result")


def assert_script_result(m, code, expected, frames=600, subset=True, **kw):
    """Run a script and compare its emu.mcp.result: with subset=True only the keys of `expected` are compared."""
    got = script_result(m, code, frames=frames, **kw)
    if subset and isinstance(expected, dict) and isinstance(got, dict):
        bad = {k: (got.get(k, "<missing>"), v) for k, v in expected.items() if got.get(k, "<missing>") != v}
        assert not bad, "script result differs: " + ", ".join(f"{k}: got {g!r}, expected {e!r}" for k, (g, e) in bad.items())
    else:
        assert got == expected, f"script result {got!r} != expected {expected!r}"
    return got


# -- screenshots ------------------------------------------------------------------------------------------------------

def screenshot_hash(m, label="test", **kw):
    """SHA-1 of the decoded screen pixels (independent of the PNG encoder), plus the reply."""
    r = m.call("take_screenshot", label=label, returnImage=False, **kw)
    path = r.get("path")
    digest = None
    if path:
        from .png import pixels_sha1
        digest = pixels_sha1(path)
    return digest, r


def assert_screenshot_hash(m, expected, label="test", **kw):
    digest, r = screenshot_hash(m, label=label, **kw)
    assert digest == expected, f"screenshot pixels at frame {r.get('frame')} hash {digest}, expected {expected} ({r.get('path')})"
    return digest


# -- TAS --------------------------------------------------------------------------------------------------------------

def assert_tas_deterministic(m, to=None, checkpoint_every=60, runs=2, timeout_ms=300000):
    """tas_verify with runs >= 2: every replay of the movie must hash the machine state identically."""
    args = dict(runs=runs, checkpointEvery=checkpoint_every, turbo=True, timeoutMs=timeout_ms)
    if to is not None:
        args["to"] = to
    r = m.call("tas_verify", **args)
    ok = r.get("deterministic", r.get("ok"))
    assert ok is True and r.get("stopReason") in (None, "done"), (
        f"movie replays differ (tas_verify to {to}, {runs} runs): deterministic={ok}, stopReason={r.get('stopReason')}, "
        f"first divergence {r.get('firstDivergence') or r.get('divergence')}; reply {str(r)[:400]}")
    return r


def assert_tas_matches_checkpoints(m, to=None, checkpoint_every=60):
    """tas_verify compare=true: the replay must match the checkpoints stored in the movie."""
    args = dict(runs=1, compare=True, checkpointEvery=checkpoint_every, turbo=True)
    if to is not None:
        args["to"] = to
    r = m.call("tas_verify", **args)
    cmp = r.get("compare") or {}
    assert cmp.get("matches") is True, f"replay does not match the movie's checkpoints: {str(cmp)[:400]}"
    return r


def assert_tas_input(m, frame_no, buttons, port=0):
    """The movie row `frame_no` holds exactly `buttons` on `port` (BK2 row text from tas_get_input)."""
    from .tasrow import row_buttons
    r = m.call("tas_get_input", start=frame_no, count=1)
    rows = r.get("rows", [])
    assert rows, f"movie has no row {frame_no} ({str(r)[:200]})"
    got = row_buttons(rows[0]["input"], port)
    want = {b.lower() for b in buttons}
    assert got == want, f"movie row {frame_no} port {port + 1} holds {sorted(got)}, expected {sorted(want)} ({rows[0]['input']})"
    return got


def sha1_bytes(data):
    return hashlib.sha1(data).hexdigest()
