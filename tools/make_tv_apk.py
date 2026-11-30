#!/usr/bin/env python3
"""Build a TV-sized variant of the optimized APK.

The TV is 32-bit (armeabi-v7a) and its /data partition is nearly full, so the
universal APK cannot be installed. This drops unused ABIs and, optionally, the
VLC engine (the app defaults to Media3/ExoPlayer).

Usage: make_tv_apk.py <in.apk> <out.apk> [--no-vlc]
"""
import os
import sys
import zipfile

DROP_PREFIXES = ("lib/arm64-v8a/", "lib/x86/", "lib/x86_64/")
VLC_LIBS = {"lib/armeabi-v7a/libvlc.so", "lib/armeabi-v7a/libvlcjni.so"}


def main():
    src, dst = sys.argv[1], sys.argv[2]
    no_vlc = "--no-vlc" in sys.argv[3:]

    drop = set(VLC_LIBS) if no_vlc else set()
    zin = zipfile.ZipFile(src)
    with zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            name = info.filename
            if name.startswith(DROP_PREFIXES) or name in drop:
                continue
            if name == "META-INF/MANIFEST.MF" or name.startswith("META-INF/") and name.endswith((".SF", ".RSA", ".DSA")):
                continue  # old signature is re-created by the signer
            data = zin.read(name)
            zi = zipfile.ZipInfo(name, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_STORED if name == "resources.arsc" else info.compress_type
            zi.external_attr = info.external_attr
            zi.create_system = info.create_system
            zout.writestr(zi, data)

    print(f"{dst} {os.path.getsize(dst)} bytes (no_vlc={no_vlc})")


if __name__ == "__main__":
    main()
