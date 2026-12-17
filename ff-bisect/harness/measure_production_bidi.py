#!/usr/bin/env python3
"""Attempt production-page measurement with a BiDi document-start preload.

STATUS: the current toolchain (selenium 4.55 + Firefox 162.0.1 +
geckodriver 0.37.1) was tested locally: ``script.addPreloadScript`` registers
successfully but does NOT execute on subsequent navigations (verified with a
controlled page: the author script ran, the preload sentinel did not). THIS
TOOL THEREFORE DOES NOT CLAIM VALID PRODUCTION DATA. It is kept as a documented
attempt; if ``instrumentationValid`` is false the run is invalid by design and
must not be used as evidence.

For locally reconstructed historical pages the validated mechanism is the
serve-harness injection (probe.mjs), which IS proven to run at document-start.
"""

import argparse
import itertools
import json
import os
import subprocess
import sys
import time

import websocket
from selenium import webdriver
from selenium.webdriver.common.bidi.script import Script
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service

HERE = os.path.dirname(os.path.abspath(__file__))


class RawBidi:
    """Minimal BiDi JSON-RPC connection for selenium's Script class."""

    def __init__(self, url):
        self.ws = websocket.create_connection(url, timeout=30, suppress_origin=True)
        self.ids = itertools.count(1)

    def execute(self, cmd):
        payload = next(cmd)
        mid = next(self.ids)
        payload["id"] = mid
        self.ws.send(json.dumps(payload))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == mid:
                result = msg.get("result", {}) if "error" not in msg else {"error": msg["error"]}
                try:
                    cmd.send(result)
                except StopIteration:
                    pass
                return result

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa: BLE001
            pass


def probe_body(window_ms, quiet_ms):
    js = (
        "import {probeScript} from 'file://" + os.path.join(HERE, "probe.mjs").replace("\\", "/") + "';"
        "const s=probeScript(" + str(window_ms) + "," + str(quiet_ms) + ");"
        "const m=s.match(/<script id=\"__ffprobe\">([\\s\\S]*?)<\\/script>/);"
        "process.stdout.write(m?m[1]:'');"
    )
    return subprocess.check_output(["node", "--input-type=module", "-e", js], text=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--firefox", default=r"C:\Program Files\Mozilla Firefox\firefox.exe")
    ap.add_argument("--geckodriver", default=r"C:\Users\takomi\AppData\Local\Temp\geckodriver.exe")
    ap.add_argument("--window-ms", type=int, default=14000)
    ap.add_argument("--quiet-ms", type=int, default=3000)
    ap.add_argument("--watchdog-s", type=float, default=40)
    args = ap.parse_args()

    body = probe_body(args.window_ms, args.quiet_ms)
    os.environ["MOZ_REMOTE_ALLOW_SYSTEM_ACCESS"] = "1"
    opts = Options()
    opts.binary_location = args.firefox
    opts.page_load_strategy = "none"
    opts.add_argument("-private-window")
    opts.enable_bidi = True
    driver = webdriver.Firefox(service=Service(executable_path=args.geckodriver), options=opts)
    result = {
        "name": args.name, "url": args.url,
        "probeMechanism": "WebDriver BiDi script.addPreloadScript (raw websocket)",
        "preloadInstalled": False, "preloadExecuted": False,
        "instrumentationValid": False, "errors": [],
    }
    conn = None
    deadline = time.monotonic() + args.watchdog_s
    try:
        conn = RawBidi(driver.capabilities["webSocketUrl"])
        script = Script(conn, driver=driver)
        script.add_preload_script(function_declaration=body)
        result["preloadInstalled"] = True
        result["observerVersion"] = "probe.mjs@ff-bisect (BiDi preload)"
        result["navigationStartedMonotonic"] = time.monotonic()
        driver.get(args.url)
        result["navigationStarted"] = True
        while time.monotonic() < deadline:
            try:
                done = driver.execute_script(
                    "return !!(window.__ffProbe && window.__ffProbe.done);")
                if done:
                    probe = json.loads(driver.execute_script(
                        "return JSON.stringify(window.__ffProbe);"))
                    result["preloadExecuted"] = True
                    result["instrumentationValid"] = True
                    result["probe"] = probe
                    break
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        else:
            result["errors"].append("probe did not settle within watchdog")
    except Exception as e:  # noqa: BLE001
        result["errors"].append(f"harness: {type(e).__name__}: {e}")
    finally:
        if conn:
            conn.close()
        try:
            driver.quit()
        except Exception:  # noqa: BLE001
            pass

    # Gate: a run with no executed preload is INVALID, never evidence.
    result["validityRule"] = "instrumentationValid == true required; else discard"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    status = "VALID" if result["instrumentationValid"] else "INVALID (discard)"
    print(f"wrote {args.out}: {status} installed={result['preloadInstalled']} "
          f"executed={result['preloadExecuted']}")
    return 0 if result["instrumentationValid"] else 1


if __name__ == "__main__":
    sys.exit(main())
