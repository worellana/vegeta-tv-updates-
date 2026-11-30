#!/usr/bin/env python3
"""Decode an official VegetaTV APK, disable the P2P catalog seeder, rebuild.

Usage: patch_apk.py <official.apk> <workdir> <output.apk>
Exit 0 on success; prints patched details.
"""
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APKTOOL = ROOT / "tools" / "apktool.jar"

SERVICE_RE = re.compile(r"^\s*<service[^>]*CatalogPeerSeederService[^>]*/>\s*$")
GATE_METHOD = ".method public static f(Landroid/content/Context;)V"
APK_URL_KEY = '"apk_url"'
SHA_MSG = "APK SHA-256 mismatch"
# move-result feeding the digest comparison that throws on mismatch
SHA_CMP_RE = re.compile(r"move-result (v\d+)(\s*\n\s*\.line \d+\s*\n\s*if-eqz \1)")


def run(cmd):
    subprocess.run(cmd, check=True)


def main():
    args = sys.argv[1:]
    update_url = ""
    if "--update-url" in args:
        i = args.index("--update-url")
        update_url = args[i + 1]
        del args[i : i + 2]
    official, workdir, out = Path(args[0]), Path(args[1]), Path(args[2])
    dec = workdir / "dec"

    if dec.exists():
        shutil.rmtree(dec)
    run(["java", "-jar", str(APKTOOL), "d", "-f", "-o", str(dec), str(official)])

    # 1) Drop the foreground service declaration: without a registered component
    #    the start attempt fails fast and the battery-draining WebRTC peer
    #    seeder never runs.
    manifest = dec / "AndroidManifest.xml"
    lines = manifest.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [ln for ln in lines if not SERVICE_RE.match(ln)]
    if len(kept) == len(lines):
        sys.exit("ERROR: CatalogPeerSeederService <service> not found in manifest")
    manifest.write_text("".join(kept), encoding="utf-8")

    # 2) Neutralise the one-time auto-enable gate (class name is obfuscated and
    #    changes between releases, so locate it by its preference key).
    gate_patched = False
    for smali in dec.rglob("*.smali"):
        text = smali.read_text(encoding="utf-8", errors="ignore")
        if '"vegeta_catalog_peer_distribution"' not in text:
            continue
        if GATE_METHOD not in text:
            continue
        idx = text.index(GATE_METHOD)
        end = text.find(".locals", idx)
        if end == -1:
            continue
        nl = text.find("\n", end)
        text = text[: nl + 1] + "\n    return-void\n" + text[nl + 1 :]
        smali.write_text(text, encoding="utf-8")
        gate_patched = True
        print(f"gate patched: {smali.relative_to(dec)}")
        break

    if not gate_patched:
        print("WARN: auto-enable gate not found; manifest patch alone still stops the service")

    # 3) Point the in-app update download at the user's own release asset and
    #    skip the server-sha check (our build differs from the official APK).
    #    Both anchors are string literals, so this survives class renaming.
    if update_url:
        url_patched = sha_patched = False
        for smali in dec.rglob("*.smali"):
            text = smali.read_text(encoding="utf-8", errors="ignore")
            changed = False
            if APK_URL_KEY in text:
                idx = text.index(APK_URL_KEY)
                m = re.search(r"move-result-object (v\d+)", text[idx:])
                if m:
                    at = idx + m.end()
                    reg = m.group(1)
                    text = text[:at] + f'\n\n    const-string {reg}, "{update_url}"' + text[at:]
                    changed = url_patched = True
            if SHA_MSG in text:
                head = text[: text.index(SHA_MSG)]
                matches = list(SHA_CMP_RE.finditer(head))
                if matches:
                    m = matches[-1]
                    text = (
                        head[: m.start()]
                        + f"const/4 {m.group(1)}, 0x1"
                        + m.group(2)
                        + head[m.end() :]
                        + text[len(head) :]
                    )
                    changed = sha_patched = True
            if changed:
                smali.write_text(text, encoding="utf-8")
                print(f"updater patched: {smali.relative_to(dec)}")
        if not (url_patched and sha_patched):
            sys.exit(f"ERROR: updater patch incomplete (url={url_patched}, sha={sha_patched})")

    run(["java", "-jar", str(APKTOOL), "b", str(dec), "-o", str(out)])
    shutil.rmtree(dec)
    print(f"patched apk: {out}")
    print(f"service removed: True, gate patched: {gate_patched}, updater patched: {bool(update_url)}")


if __name__ == "__main__":
    main()
