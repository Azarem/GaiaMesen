#!/usr/bin/env python3
"""Run the same harness scripts against two MCP hosts and compare what they produce.

The harness (for example gaia-iog-baserom/plans/extracted-audit/mesen2-results/harness) is never run in place: the
script copies the parts of the source tree it needs into one private tree per host (same relative layout, so the
harness's relative paths keep working), points the copy's mcp_client.py at that host, runs every command in both
trees and compares stdout, the exit code and every file the run created or changed.

    python tools/harness_parity.py --src C:/Work/gaia-iog-baserom --commands tools/parity_commands.txt \
        --host gaia=C:/Work/GaiaMesen/McpHost/bin/Release/net10.0/MesenMcpHost.dll \
        --host ref=C:/Work/mesen2-mcp/McpHost/bin/Release/net8.0/MesenMcpHost.dll --out %TEMP%/parity

Commands file: one command per line, `<id> | <timeout s> | <python args>` (run from the harness folder), `#` comments.
The hosts run in parallel (one thread per host); the commands of one host run one after the other, because a host
that is not GaiaMesen may share its home folder between processes.

Comparison: JSON files and stdout are compared after removing values that legitimately differ between runs or hosts
(timings, timestamps, absolute paths, server version, instance info); other files by SHA-1. Writes report.json and
report.md to --out.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

COPY = [
    "rebuilt",
    "artifacts",
    os.path.join("plans", "tas-research"),
]
RESULTS = os.path.join("plans", "extracted-audit", "mesen2-results")
HARNESS = os.path.join(RESULTS, "harness")

# Keys whose values depend on timing, the machine or the host build, not on emulation.
VOLATILE_KEYS = {
    "elapsedMs", "framesPerSecond", "createdUtc", "serverVersion", "version", "instance", "uptimeMs", "wallMs",
    "durationMs", "timestamp", "time", "date", "pid", "processId", "resultsDir", "libDirs", "libDir", "tempDir",
    "path", "file", "romPath", "statePath", "screenshotPath", "outFile", "filesWritten", "elapsed", "ms", "seconds",
    "watchdog", "hostPath", "dll", "serverInfo", "runtime", "framework",
}
NUM_TIME = re.compile(r"(\d+(\.\d+)?\s*(ms|s)\b)|(\b\d{4}-\d{2}-\d{2}[T ][\d:.]+Z?)")


def mirror(src, dst, host):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    for rel in COPY:
        s = os.path.join(src, rel)
        if os.path.isdir(s):
            shutil.copytree(s, os.path.join(dst, rel), ignore=shutil.ignore_patterns("__pycache__"))
    res_src = os.path.join(src, RESULTS)
    for name in os.listdir(res_src):
        if name == "raw":
            continue
        s = os.path.join(res_src, name)
        d = os.path.join(dst, RESULTS, name)
        if os.path.isdir(s):
            shutil.copytree(s, d, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            os.makedirs(os.path.dirname(d), exist_ok=True)
            shutil.copy2(s, d)
    os.makedirs(os.path.join(dst, RESULTS, "raw"), exist_ok=True)
    client = os.path.join(dst, HARNESS, "mcp_client.py")
    with open(client, encoding="utf-8") as f:
        text = f.read()
    text, n = re.subn(r'^DEFAULT_HOST = .*$', "DEFAULT_HOST = " + repr(host), text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit("mcp_client.py has no DEFAULT_HOST line")
    with open(client, "w", encoding="utf-8") as f:
        f.write(text)


def snapshot(root):
    out = {}
    for base, dirs, files in os.walk(root):
        if "__pycache__" in base:
            continue
        if base == root and "_runs" in dirs:
            dirs.remove("_runs")
        for name in files:
            p = os.path.join(base, name)
            st = os.stat(p)
            out[os.path.relpath(p, root).replace("\\", "/")] = (st.st_size, st.st_mtime_ns)
    return out


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_host(name, root, commands, log, repeat=1):
    results = {}
    cwd = os.path.join(root, HARNESS)
    for cid, timeout, args in commands:
        runs = []
        for n in range(repeat):
            runs.append(run_once(name, root, cwd, cid, timeout, args, n, log))
        results[cid] = runs
    return results


def run_once(name, root, cwd, cid, timeout, args, n, log):
    before = snapshot(root)
    t0 = time.time()
    try:
        p = subprocess.run([sys.executable, "-B", *args], cwd=cwd, capture_output=True, timeout=timeout,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        code, out, err = p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as e:
        code = "timeout"
        out = (e.stdout or b"").decode("utf-8", "replace")
        err = (e.stderr or b"").decode("utf-8", "replace")
    after = snapshot(root)
    changed = sorted(k for k, v in after.items() if before.get(k) != v and not k.startswith("_runs/"))
    # keep this run's files: a later run of the same command overwrites them
    keep = os.path.join(root, "_runs", cid, str(n))
    for rel in changed:
        dst = os.path.join(keep, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(os.path.join(root, rel), dst)
    res = dict(code=code, seconds=round(time.time() - t0, 1), stdout=out, stderr=err[-4000:], files=changed, dir=keep)
    log(f"[{name}] {cid} run {n + 1}: exit {code}, {len(changed)} file(s), {res['seconds']} s")
    return res


def normalize(obj, roots):
    if isinstance(obj, dict):
        return {k: normalize(v, roots) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [normalize(v, roots) for v in obj]
    if isinstance(obj, str):
        return normalize_text(obj, roots)
    if isinstance(obj, float):
        return round(obj, 6)
    return obj


def normalize_text(text, roots):
    for r in sorted(roots, key=len, reverse=True):
        # plain, forward slashes, JSON-escaped once and twice (a JSON reply printed inside a JSON string)
        for variant in (r.replace("\\", "\\\\\\\\"), r.replace("\\", "\\\\"), r.replace("\\", "/"), r):
            text = text.replace(variant, "<ROOT>")
    return NUM_TIME.sub("<T>", text)


def all_diffs(a, b, path="$", out=None):
    out = [] if out is None else out
    if type(a) is not type(b):
        out.append(f"{path}: {str(a)[:80]!r} != {str(b)[:80]!r}")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in a or k not in b:
                out.append(f"{path}.{k}: only in {'second' if k not in a else 'first'}")
            else:
                all_diffs(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} != {len(b)}")
        for i, (x, y) in enumerate(zip(a, b)):
            all_diffs(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append(f"{path}: {str(a)[:80]!r} != {str(b)[:80]!r}")
    return out


def png_pixels(path):
    """Decoded image data of a PNG (IHDR + inflated IDAT): two encoders may write different bytes for the same pixels."""
    import struct
    import zlib
    with open(path, "rb") as f:
        data = f.read()
    i, ihdr, idat = 8, b"", b""
    while i + 8 <= len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        kind, body = data[i + 4:i + 8], data[i + 8:i + 8 + n]
        if kind == b"IHDR":
            ihdr = body
        elif kind == b"IDAT":
            idat += body
        i += 12 + n
    return ihdr, zlib.decompress(idat)


def compare_file(rel, ra, rb, roots):
    """Differences of one output file between two run folders, as (key, text) pairs. The key names the place
    (the file, a JSON value path, a line number) so that noise found between two runs on one host can be matched."""
    pa, pb = os.path.join(ra, rel), os.path.join(rb, rel)
    if not os.path.exists(pa) or not os.path.exists(pb):
        return [(rel, f"{rel}: missing in " + ("first" if not os.path.exists(pa) else "second"))]
    if rel.lower().endswith(".json"):
        try:
            with open(pa, encoding="utf-8") as f:
                ja = json.load(f)
            with open(pb, encoding="utf-8") as f:
                jb = json.load(f)
        except (ValueError, UnicodeDecodeError) as e:
            return [(rel, f"{rel}: unreadable JSON: {e}")]
        out = []
        for d in all_diffs(normalize(ja, roots), normalize(jb, roots)):
            path = d.split(":", 1)[0]
            out.append((f"{rel}:{_generic(path)}", f"{rel}: {d}"))
        return out
    if rel.lower().endswith((".txt", ".md", ".rle", ".log", ".csv", ".hex", ".lua")):
        with open(pa, encoding="utf-8", errors="replace") as f:
            ta = normalize_text(f.read(), roots)
        with open(pb, encoding="utf-8", errors="replace") as f:
            tb = normalize_text(f.read(), roots)
        if ta == tb:
            return []
        la, lb = ta.splitlines(), tb.splitlines()
        out = [(f"{rel}:{i + 1}", f"{rel}: line {i + 1}: {x[:120]!r} != {y[:120]!r}") for i, (x, y) in enumerate(zip(la, lb)) if x != y]
        if len(la) != len(lb):
            out.append((f"{rel}:len", f"{rel}: line count {len(la)} != {len(lb)}"))
        return out
    if sha1(pa) == sha1(pb):
        return []
    if rel.lower().endswith(".png"):
        try:
            ha, xa = png_pixels(pa)
            hb, xb = png_pixels(pb)
        except Exception as e:  # noqa: BLE001
            return [(rel, f"{rel}: PNG not decodable: {e}")]
        if ha == hb and xa == xb:
            return []
        n = sum(1 for x, y in zip(xa, xb) if x != y)
        return [(rel, f"{rel}: pixels differ ({n} of {len(xa)} bytes)")]
    return [(rel, f"{rel}: bytes differ (sha1)")]


def _generic(path):
    """$.log.entries[29].text -> $.log.entries[].text: list positions of noisy rows move between runs."""
    return re.sub(r"\[\d+\]", "[]", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", required=True, help="root of the source tree (read only)")
    ap.add_argument("--commands", required=True)
    ap.add_argument("--host", action="append", required=True, help="name=path to MesenMcpHost.dll (exactly two)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", help="comma-separated command ids")
    ap.add_argument("--reuse", action="store_true", help="keep the trees of an earlier run (no re-copy)")
    ap.add_argument("--from-report", action="store_true",
                    help="do not run anything: rebuild report.md from the runs recorded in --out/report.json")
    ap.add_argument("--repeat", type=int, default=2,
                    help="runs per command and host (default 2): a difference that also shows between two runs on one host "
                         "is non-determinism of the scenario, not a host difference")
    a = ap.parse_args()

    hosts = [h.split("=", 1) for h in a.host]
    if len(hosts) != 2:
        raise SystemExit("give exactly two --host name=path")
    commands = []
    with open(a.commands, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            cid, timeout, args = [x.strip() for x in line.split("|", 2)]
            if a.only and cid not in a.only.split(","):
                continue
            commands.append((cid, int(timeout), _split(args)))

    os.makedirs(a.out, exist_ok=True)
    roots = {name: os.path.abspath(os.path.join(a.out, name)) for name, _ in hosts}
    if a.from_report:
        with open(os.path.join(a.out, "report.json"), encoding="utf-8") as f:
            results = json.load(f)["results"]
        a.repeat = max(len(v) for r in results.values() for v in r.values())
    else:
        for name, dll in hosts:
            if not a.reuse:
                mirror(a.src, roots[name], dll)

        def log(msg):
            print(msg, flush=True)

        with concurrent.futures.ThreadPoolExecutor(len(hosts)) as ex:
            futures = {name: ex.submit(run_host, name, roots[name], commands, log, a.repeat) for name, _ in hosts}
            results = {name: fut.result() for name, fut in futures.items()}

    (na, _), (nb, _) = hosts
    allroots = [roots[na], roots[nb], a.src] + [os.path.dirname(os.path.abspath(p)) for _, p in hosts]
    report = []
    for cid, _t, args in commands:
        ra, rb = results[na][cid][0], results[nb][cid][0]
        row = dict(id=cid, args=" ".join(args), exit={na: ra["code"], nb: rb["code"]},
                   seconds={na: ra["seconds"], nb: rb["seconds"]})
        cross = compare_runs(ra, rb, allroots)
        selfd = {}
        for name in (na, nb):
            runs = results[name][cid]
            selfd[name] = compare_runs(runs[0], runs[1], allroots) if len(runs) > 1 else None
        # A cross-host difference at a place (file, JSON path, stdout line) that also differs between two runs on one
        # host is noise of the scenario (timing, random power-on RAM, Lua table order), not a host difference.
        noisy = {k for name in (na, nb) for k, _ in (selfd[name] or [])}
        row["cross"] = [t for _, t in cross]
        row["self"] = {name: None if v is None else [t for _, t in v] for name, v in selfd.items()}
        row["hostOnly"] = [t for k, t in cross if k not in noisy]
        row["files"] = len(set(ra["files"]) | set(rb["files"]))
        row["stderr_tail"] = {na: ra["stderr"][-600:], nb: rb["stderr"][-600:]}
        report.append(row)

    with open(os.path.join(a.out, "report.json"), "w", encoding="utf-8") as f:
        json.dump(dict(hosts=dict(hosts), results=results, report=report), f, indent=1)

    def cell(ds):
        if ds is None:
            return "-"
        if not ds:
            return "identical"
        out = "<br>".join(d.replace("|", "\\|")[:260] for d in ds[:5])
        return out + (f"<br>... {len(ds) - 5} more" if len(ds) > 5 else "")

    lines = [f"# Harness parity: {na} vs {nb}", "",
             f"Each command ran {a.repeat} time(s) per host. *Self* compares two runs on one host; *host-only* lists the "
             "cross-host differences in outputs that were stable on both hosts.", "",
             f"| id | exit {na} | exit {nb} | files | self {na} | self {nb} | {na} vs {nb} | host-only |",
             "|---|---|---|---|---|---|---|---|"]
    for row in report:
        lines.append(f"| {row['id']} | {row['exit'][na]} | {row['exit'][nb]} | {row['files']} | {cell(row['self'][na])} | "
                     f"{cell(row['self'][nb])} | {cell(row['cross'])} | {cell(row['hostOnly'])} |")
    with open(os.path.join(a.out, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))


def compare_runs(ra, rb, roots):
    """Differences between two runs (exit code, stdout, files), as (key, text) pairs."""
    diffs = []
    if ra["code"] != rb["code"]:
        diffs.append(("exit", f"exit: {ra['code']} != {rb['code']}"))
    sa, sb = normalize_text(ra["stdout"], roots), normalize_text(rb["stdout"], roots)
    if sa != sb:
        la, lb = sa.splitlines(), sb.splitlines()
        for i, (x, y) in enumerate(zip(la, lb)):
            if x != y:
                diffs.append((f"stdout:{i + 1}", f"stdout line {i + 1}: {x[:140]!r} != {y[:140]!r}"))
        if len(la) != len(lb):
            diffs.append(("stdout:len", f"stdout: {len(la)} != {len(lb)} lines"))
    for rel in sorted(set(ra["files"]) | set(rb["files"])):
        diffs.extend(compare_file(rel, ra["dir"], rb["dir"], roots))
    return diffs


def _split(args):
    import shlex
    return shlex.split(args, posix=True)


if __name__ == "__main__":
    main()
