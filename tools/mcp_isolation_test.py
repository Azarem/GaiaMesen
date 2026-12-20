#!/usr/bin/env python3
"""Per-agent isolation test for the MCP host: several hosts on one machine must never share files or state.

usage: mcp_isolation_test.py [--rom PATH] [--host DLL|EXE]

Checks:
  * two hosts started at the same time get different instance folders (= Mesen home folders), results
    folders and temp folders, none of which is the user's own Mesen home folder;
  * emulator state is independent (a WRAM write in one host is not seen by the other);
  * emu.mcp.writeFile output lands in each host's own results folder;
  * a third host asking for an instance folder that is in use is refused (exit code 3), so two hosts can
    never share one by accident; an explicit --mcp-instance-dir is honoured;
  * two hosts sharing one --mcp-results-dir keep their named-slot states in their own instance folders;
  * the user's Mesen home folder is not modified (settings.json and the top-level files are unchanged).
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mcp_iog_e2e_test import Client, DEFAULT_HOST, DEFAULT_ROM  # noqa: E402

WRAM_PROBE = 0x1F00


def user_home_folder():
    """Mirror of ConfigManager.ResolveDefaultHomeFolder for a non-portable install."""
    if os.name == "nt":
        import ctypes.wintypes
        buf = ctypes.create_unicode_buffer(ctypes.wintypes.MAX_PATH)
        ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf)  # CSIDL_PERSONAL (Documents)
        base = buf.value
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    mesence = os.path.join(base, "MesenCE")
    legacy = os.path.join(base, "Mesen2")
    if os.path.exists(os.path.join(legacy, "settings.json")) and not os.path.exists(os.path.join(mesence, "settings.json")):
        return legacy
    return mesence


def snapshot(folder):
    if not os.path.isdir(folder):
        return None
    snap = {}
    for name in os.listdir(folder):
        p = os.path.join(folder, name)
        if os.path.isfile(p):
            st = os.stat(p)
            snap[name] = (st.st_size, st.st_mtime_ns)
        else:
            snap[name + "/"] = None
    settings = os.path.join(folder, "settings.json")
    if os.path.isfile(settings):
        snap["settings.json#sha1"] = hashlib.sha1(open(settings, "rb").read()).hexdigest()
    return snap


def start(host, extra=()):
    c = Client(os.path.abspath(host), extra_args=list(extra))
    return c


def init(c):
    r = c.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                 "clientInfo": {"name": "isolation", "version": "1"}})
    c.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    c.proc.stdin.flush()
    return r


def call_json(c, tool, **kw):
    err, text, _ = c.call(tool, **kw)
    try:
        return err, json.loads(text)
    except json.JSONDecodeError:
        return err, text


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def under(child, parent):
    child, parent = os.path.normcase(os.path.abspath(child)), os.path.normcase(os.path.abspath(parent))
    return child == parent or child.startswith(parent.rstrip("\\/") + os.sep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rom", default=DEFAULT_ROM)
    ap.add_argument("--host", default=DEFAULT_HOST)
    args = ap.parse_args()

    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok)))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))

    home = user_home_folder()
    before = snapshot(home)
    scratch = tempfile.mkdtemp(prefix="mcp_isolation_")
    clients = []
    try:
        # -- two automatic hosts, started together ------------------------------------------------
        a = start(args.host)
        b = start(args.host)
        clients += [a, b]
        check("host A initialize", "result" in init(a))
        check("host B initialize", "result" in init(b))

        _, cap_a = call_json(a, "get_capabilities")
        _, cap_b = call_json(b, "get_capabilities")
        ia, ib = cap_a.get("instance", {}), cap_b.get("instance", {})
        da, db = ia.get("dir", ""), ib.get("dir", "")
        check("instance folders reported", da and db, f"A={da} B={db}")
        check("instance folders differ", da and db and not same(da, db))
        check("instance folders exist", os.path.isdir(da) and os.path.isdir(db))
        check("automatic instance folders", ia.get("automatic") is True and ib.get("automatic") is True)
        check("home folder = instance folder", same(cap_a.get("homeFolder", ""), da) and same(cap_b.get("homeFolder", ""), db),
              f"A home={cap_a.get('homeFolder')}")
        check("user home is not used as home", not same(da, home) and not same(db, home), f"user home={home}")
        ra, rb = cap_a.get("resultsDir", ""), cap_b.get("resultsDir", "")
        check("default results folders differ and are per instance", ra and rb and not same(ra, rb) and under(ra, da) and under(rb, db),
              f"A={ra} B={rb}")

        # -- independent emulator state ---------------------------------------------------------------
        for c in (a, b):
            err, text, _ = c.call("load_rom", path=args.rom)
            check("load_rom", not err, text[:120] if err else "")
            c.call("pause")
        a.call("write_memory", address=WRAM_PROBE, data=[0xA1], type="workRam")
        b.call("write_memory", address=WRAM_PROBE, data=[0xB2], type="workRam")
        _, va = call_json(a, "read_word", address=WRAM_PROBE, type="workRam")
        _, vb = call_json(b, "read_word", address=WRAM_PROBE, type="workRam")
        va = va.get("value", -1) & 0xFF if isinstance(va, dict) else -1
        vb = vb.get("value", -1) & 0xFF if isinstance(vb, dict) else -1
        check("WRAM writes stay in their host", va == 0xA1 and vb == 0xB2, f"A=${va:02X} B=${vb:02X}")

        # -- results files ---------------------------------------------------------------------------
        for c, tag in ((a, "host-A"), (b, "host-B")):
            err, text, _ = c.call("run_script", code=f"emu.mcp.writeFile('iso/who.txt', '{tag}') emu.mcp.done()", frames=2)
            check(f"writeFile via run_script ({tag})", not err, text[:160] if err else "")
        fa, fb = os.path.join(ra, "iso", "who.txt"), os.path.join(rb, "iso", "who.txt")
        ta = open(fa).read() if os.path.isfile(fa) else None
        tb = open(fb).read() if os.path.isfile(fb) else None
        check("results files are separate", ta == "host-A" and tb == "host-B", f"A={ta!r} B={tb!r}")

        # -- a busy instance folder is refused ----------------------------------------------------------
        t0 = time.time()
        p = subprocess.run(([args.host] if args.host.lower().endswith(".exe") else ["dotnet", args.host]) + [f"--mcp-instance-dir={da}"],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        err_text = p.stderr.decode("utf-8", "replace")
        check("second host on a busy instance folder is refused", p.returncode == 3 and "already used" in err_text,
              f"exit={p.returncode} in {time.time() - t0:.1f}s")

        for c, n in ((a, "A"), (b, "B")):
            code = c.close()
            check(f"host {n} clean exit", code == 0, f"exit={code}")
        clients = []

        # -- explicit instance folder + shared results folder -------------------------------------------
        shared = os.path.join(scratch, "shared-results")
        e_dir, f_dir = os.path.join(scratch, "inst-e"), os.path.join(scratch, "inst-f")
        e = start(args.host, [f"--mcp-instance-dir={e_dir}", f"--mcp-results-dir={shared}"])
        f = start(args.host, [f"--mcp-instance-dir={f_dir}", f"--mcp-results-dir={shared}"])
        clients += [e, f]
        init(e)
        init(f)
        _, cap_e = call_json(e, "get_capabilities")
        check("explicit --mcp-instance-dir honoured", same(cap_e.get("instance", {}).get("dir", ""), e_dir)
              and cap_e.get("instance", {}).get("automatic") is False and same(cap_e.get("homeFolder", ""), e_dir))
        check("--mcp-results-dir still wins", same(cap_e.get("resultsDir", ""), shared))
        for c in (e, f):
            c.call("load_rom", path=args.rom, slot="one")
            c.call("load_rom", path=args.rom, slot="two")
            c.call("switch_slot", name="one")
        check("no slot states in the shared results folder", not os.path.exists(os.path.join(shared, "slots")))
        se = os.listdir(os.path.join(e_dir, "slots")) if os.path.isdir(os.path.join(e_dir, "slots")) else []
        sf = os.listdir(os.path.join(f_dir, "slots")) if os.path.isdir(os.path.join(f_dir, "slots")) else []
        check("slot states are kept per instance", len(se) > 0 and len(sf) > 0, f"E={se} F={sf}")
        for c, n in ((e, "E"), (f, "F")):
            code = c.close()
            check(f"host {n} clean exit", code == 0, f"exit={code}")
        clients = []
        # The lock is released on exit: the same instance folder can be reused by a new host.
        g = start(args.host, [f"--mcp-instance-dir={e_dir}"])
        clients.append(g)
        ok = "result" in init(g)
        code = g.close()
        clients = []
        check("instance folder reusable after its host exited", ok and code == 0, f"exit={code}")
    finally:
        for c in clients:
            try:
                c.close()
            except Exception:
                pass

    after = snapshot(home)
    changed = []
    if before is None:
        if after is not None:
            changed.append(f"{home} was created")
    else:
        for k in set(before) | set(after or {}):
            if (after or {}).get(k) != before.get(k):
                changed.append(k)
    check("user Mesen home folder untouched", not changed, ", ".join(changed[:5]) if changed else home)

    shutil.rmtree(scratch, ignore_errors=True)
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
