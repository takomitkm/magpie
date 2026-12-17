#!/usr/bin/env python3
"""Download ALL artifacts of a GitHub Actions run (retry on flaky links).

Uses the keyring gho_ token (env -u GITHUB_TOKEN). Each attempt gets a FRESH
signed URL (single-use), streams to .part, validates as a zip, then renames.

Usage: python download_run_artifacts.py <run_id> <out_dir>
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

REPO = "takomitkm/magpie"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_token():
    out = subprocess.check_output(
        ["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
         "S:/apps/llm/agentwork/.tmp/get-gho-token5.ps1"], text=True).strip()
    m = re.search(r"utf8=\[(.*)\]", out)
    return m.group(1) if m else out


def api(path, token):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "zcode",
                 "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def signed_url(art_id, token):
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/actions/artifacts/{art_id}/zip",
        headers={"Authorization": f"Bearer {token}", "User-Agent": "zcode"})
    try:
        urllib.request.build_opener(NoRedirect()).open(req, timeout=30)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return e.headers["Location"]
        raise
    raise RuntimeError("no redirect")


def download(url, path):
    req = urllib.request.Request(url, headers={"User-Agent": "zcode"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(path + ".part", "wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)


def valid_zip(path):
    try:
        with zipfile.ZipFile(path) as z:
            return len(z.namelist()) > 0
    except Exception:  # noqa: BLE001
        return False


def main():
    if len(sys.argv) != 3:
        print("usage: download_run_artifacts.py <run_id> <out_dir>")
        return 2
    run_id, out_dir = sys.argv[1], sys.argv[2]
    os.makedirs(out_dir, exist_ok=True)
    token = get_token()
    arts = api(f"actions/runs/{run_id}/artifacts?per_page=100", token)["artifacts"]
    print(f"{len(arts)} artifacts", flush=True)
    failed = []
    for a in arts:
        name = a["name"]
        path = os.path.join(out_dir, name + ".zip")
        if os.path.exists(path) and valid_zip(path):
            print(f"skip {name}", flush=True)
            continue
        ok = False
        for attempt in range(6):
            try:
                download(signed_url(a["id"], token), path)
                if valid_zip(path + ".part"):
                    os.replace(path + ".part", path)
                    print(f"OK {name} ({os.path.getsize(path)} bytes)", flush=True)
                    ok = True
                    break
            except Exception as e:  # noqa: BLE001
                print(f"retry {name}: {type(e).__name__}: {str(e)[:80]}", flush=True)
            time.sleep(3)
        if not ok:
            failed.append(name)
    if failed:
        print("FAILED: " + ", ".join(failed), flush=True)
        return 1
    print("ALL OK", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
