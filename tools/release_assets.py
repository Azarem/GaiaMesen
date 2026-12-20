"""Turn the build artifacts of a release run into the GitHub release assets.

    python tools/release_assets.py <artifacts-dir> <version> <out-dir>

<artifacts-dir> holds one folder per artifact, named as the build workflows upload them (actions/download-artifact
without merge-multiple). Each wanted artifact becomes one asset with a stable name:

    GaiaMesen-<version>-<platform>.zip / .AppImage    the desktop emulator (build.yml)
    GaiaMesen-MCP-<version>-<rid>.zip                 the headless MCP server (mcp.yml)

plus SHA256SUMS.txt. A wanted artifact that is missing fails the script; other artifacts (the JIT Linux and macOS
builds) are listed and left out.
"""
import hashlib
import os
import shutil
import stat
import sys
import zipfile

# artifact name -> asset name (without "GaiaMesen-<version>-"). "zip" packs the artifact's files into a zip; "copy"
# takes its only file as it is (already a zip, or an AppImage).
DESKTOP = {
    "Mesen (Windows - net10.0)": ("win-x64.zip", "zip"),
    "Mesen (Windows - net10.0 - AoT)": ("win-x64-aot.zip", "zip"),
    "Mesen (Linux x64 - AppImage)": ("linux-x64.AppImage", "copy"),
    "Mesen (Linux ARM64 - AppImage)": ("linux-arm64.AppImage", "copy"),
    "Mesen (Linux - ubuntu-22.04 - clang_aot)": ("linux-x64-aot.zip", "zip"),
    "Mesen (Linux - ubuntu-22.04-arm - clang_aot)": ("linux-arm64-aot.zip", "zip"),
    "Mesen (macOS - macos-15 - clang_aot)": ("macos-arm64.zip", "copy"),
    "Mesen (macOS - macos-15-intel - clang_aot)": ("macos-x64.zip", "copy"),
}
MCP_RIDS = ["win-x64", "linux-x64", "linux-arm64", "osx-arm64", "osx-x64"]

EXECUTABLE_NAMES = {"Mesen"}  # artifacts lose the executable bit; put it back in the zip


def files_in(folder):
    out = []
    for root, _, names in os.walk(folder):
        for name in names:
            out.append(os.path.join(root, name))
    return sorted(out)


def pack(folder, dest):
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for path in files_in(folder):
            rel = os.path.relpath(path, folder).replace(os.sep, "/")
            info = zipfile.ZipInfo.from_file(path, rel)
            mode = 0o755 if os.path.basename(path) in EXECUTABLE_NAMES else 0o644
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(path, "rb") as f:
                z.writestr(info, f.read())


def only_file(folder):
    paths = files_in(folder)
    if len(paths) != 1:
        raise SystemExit(f"{folder}: expected one file, found {len(paths)}")
    return paths[0]


def main(argv):
    if len(argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    src, version, out = argv[1:]
    os.makedirs(out, exist_ok=True)
    present = {d for d in os.listdir(src) if os.path.isdir(os.path.join(src, d))}
    wanted = dict((name, (f"GaiaMesen-{version}-{asset}", how)) for name, (asset, how) in DESKTOP.items())
    for rid in MCP_RIDS:
        wanted[f"gaiamesen-mcp-{rid}"] = (f"GaiaMesen-MCP-{version}-{rid}.zip", "copy")

    missing = sorted(set(wanted) - present)
    if missing:
        print("missing artifacts:", *missing, sep="\n  ", file=sys.stderr)
        return 1
    for name in sorted(present - set(wanted)):
        print(f"not released: {name}")

    assets = []
    for name, (asset, how) in wanted.items():
        folder = os.path.join(src, name)
        dest = os.path.join(out, asset)
        if how == "zip":
            pack(folder, dest)
        else:
            shutil.copyfile(only_file(folder), dest)
            if asset.endswith(".AppImage"):
                os.chmod(dest, 0o755)
        if os.path.getsize(dest) == 0:
            raise SystemExit(f"{asset} is empty")
        assets.append(asset)
        print(f"{asset}  <-  {name}")

    with open(os.path.join(out, "SHA256SUMS.txt"), "w", encoding="utf-8", newline="\n") as f:
        for asset in sorted(assets):
            h = hashlib.sha256()
            with open(os.path.join(out, asset), "rb") as a:
                for block in iter(lambda: a.read(1 << 20), b""):
                    h.update(block)
            f.write(f"{h.hexdigest()}  {asset}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
