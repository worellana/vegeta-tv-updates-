#!/usr/bin/env python3
"""Publish the optimized VegetaTV APKs to a GitHub release.

Credentials are read from the environment or from
 ~/.config/vegeta/github_token   (fine-grained PAT, Contents: Read/Write)
 ~/.config/vegeta/github_repo    ("user/repo")

Usage: publish_github.py <versionCode> <versionName> <apk> [apk...]
"""
import json
import os
import subprocess
import sys
from pathlib import Path

CFG = Path.home() / ".config" / "vegeta"
API = "https://api.github.com"


def cfg(name, env):
    if os.environ.get(env):
        return os.environ[env].strip()
    f = CFG / name
    if f.is_file():
        return f.read_text().strip()
    return ""


TOKEN = cfg("github_token", "GITHUB_TOKEN")
REPO = cfg("github_repo", "VEGETA_GH_REPO")


def curl(args, check=True):
    r = subprocess.run(["curl", "-sS", "-m", "600", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        sys.exit(f"curl failed: {r.stderr.strip()}")
    return r


def api(method, path, body=None):
    args = ["-X", method, f"{API}{path}",
            "-H", f"Authorization: Bearer {TOKEN}",
            "-H", "Accept: application/vnd.github+json",
            "-H", "X-GitHub-Api-Version: 2022-11-28"]
    if body is not None:
        args += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    out = curl(args).stdout
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        sys.exit(f"unexpected API response: {out[:300]}")


def main():
    if not TOKEN or not REPO:
        sys.exit("missing credentials: set ~/.config/vegeta/github_token and github_repo")
    code, name, apks = sys.argv[1], sys.argv[2], sys.argv[3:]
    if not apks:
        sys.exit("no apk given")

    repo_info = api("GET", f"/repos/{REPO}")
    if "full_name" not in repo_info:
        sys.exit(f"repo {REPO} not accessible: {repo_info.get('message')}")

    tag = f"v{code}"
    rel = api("GET", f"/repos/{REPO}/releases/tags/{tag}")
    if "id" not in rel:
        rel = api("POST", f"/repos/{REPO}/releases", {
            "tag_name": tag,
            "name": f"Vegeta TV {name} (optimized)",
            "body": (f"APK parcheado: seeder P2P desactivado, versionCode {code}.\n\n"
                     "- `VegetaTV_*_battery_optimized.apk`: universal (teléfono)\n"
                     "- `*_tv.apk`: variante para TV de 32 bits"),
            "draft": False,
            "prerelease": False,
        })
        if "id" not in rel:
            sys.exit(f"release creation failed: {rel.get('message')}")

    existing = {a["name"]: a["id"] for a in rel.get("assets", [])}
    uploaded = []
    for apk in apks:
        p = Path(apk)
        if not p.is_file():
            sys.exit(f"missing apk: {p}")
        if p.name in existing:
            api("DELETE", f"/repos/{REPO}/releases/assets/{existing[p.name]}")
        up = rel["upload_url"].split("{")[0]
        r = curl(["-X", "POST", f"{up}?name={p.name}",
                  "-H", f"Authorization: Bearer {TOKEN}",
                  "-H", "Content-Type: application/vnd.android.package-archive",
                  "--data-binary", f"@{p}"], check=False)
        resp = json.loads(r.stdout or "{}")
        if "browser_download_url" not in resp:
            sys.exit(f"upload failed for {p.name}: {resp.get('message') or r.stderr[:200]}")
        uploaded.append(resp["browser_download_url"])
        print(f"uploaded {p.name}: {resp['browser_download_url']}")

    print(rel["html_url"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
