"""Background worker for your Mac: picks up "send to Google My Maps" jobs from your phone.

    python automation/mymaps_worker.py            # run in the foreground (Ctrl+C to stop)
    python automation/mymaps_worker.py --install  # start automatically at login (launchd)
    python automation/mymaps_worker.py --uninstall

Needs SUPABASE_URL and SUPABASE_SECRET_KEY in .env, and a one-time
`python automation/mymaps_sync.py login`. The Mac must be awake and logged in.
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)  # so load_dotenv() finds the project's .env

import jobs  # noqa: E402

SYNC = ROOT / "automation" / "mymaps_sync.py"
LABEL = "com.trippilot.mymaps-worker"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
LOG = Path.home() / ".trippilot" / "worker.log"
WORKER = platform.node() or "mac"


def run_job(job: dict, headless: bool) -> tuple[bool, dict]:
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8") as f:
        f.write(job["csv"])
    cmd = [sys.executable, str(SYNC), "--json", "import", f.name, "--title", job["title"]]
    if headless:
        cmd.append("--headless")
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        result = json.loads(proc.stdout.strip().splitlines()[-1])
    except subprocess.TimeoutExpired:
        result = {"ok": False, "message": "My Maps took longer than 10 minutes."}
    except (IndexError, json.JSONDecodeError):
        result = {"ok": False, "message": (proc.stderr or proc.stdout)[-600:]}
    finally:
        os.unlink(f.name)
    return bool(result.get("ok")), result


def loop(interval: int, headless: bool) -> None:
    print(f"TripPilot worker '{WORKER}' polling every {interval}s. Ctrl+C to stop.", flush=True)
    while True:
        try:
            jobs.heartbeat(WORKER, {"status": "idle"})
            jobs.fail_stale()
            job = jobs.claim_next()
            if job:
                print(f"→ {job['title']} ({job['id']})", flush=True)
                jobs.heartbeat(WORKER, {"status": "working", "job": job["id"]})
                ok, result = run_job(job, headless)
                jobs.finish(job["id"], ok, result)
                print(f"  {'done' if ok else 'failed'}: {result.get('map_url') or result.get('message')}", flush=True)
                continue  # check for the next job right away
        except jobs.QueueNotConfigured as e:
            sys.exit(f"{e} in {ROOT / '.env'}")
        except Exception as e:  # network blips etc.: keep running
            print(f"  error: {e}", flush=True)
        time.sleep(interval)


def install() -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    PLIST.parent.mkdir(parents=True, exist_ok=True)
    PLIST.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key><array>
    <string>{sys.executable}</string><string>{Path(__file__).resolve()}</string>
  </array>
  <key>WorkingDirectory</key><string>{ROOT}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>{LOG}</string>
  <key>StandardErrorPath</key><string>{LOG}</string>
</dict></plist>
""")
    subprocess.run(["launchctl", "unload", str(PLIST)], capture_output=True)
    subprocess.run(["launchctl", "load", "-w", str(PLIST)], check=True)
    print(f"Installed. The worker now starts at login. Log: {LOG}")


def uninstall() -> None:
    subprocess.run(["launchctl", "unload", "-w", str(PLIST)], capture_output=True)
    PLIST.unlink(missing_ok=True)
    print("Uninstalled.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--interval", type=int, default=10)
    ap.add_argument("--headless", action="store_true", help="Don't show the Chrome window")
    a = ap.parse_args()
    if a.install:
        install()
    elif a.uninstall:
        uninstall()
    else:
        loop(a.interval, a.headless)
