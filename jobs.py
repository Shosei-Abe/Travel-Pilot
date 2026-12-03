"""Phone → Mac job queue for Google My Maps, stored in Supabase (PostgREST over HTTPS).

The app (Streamlit Cloud) enqueues a job; the worker on your Mac (automation/mymaps_worker.py)
claims it, drives Chrome, and writes the result back. Both sides use the project's secret key,
so the tables stay closed to the public (RLS on, no policies).
"""

from datetime import datetime, timezone

import requests

from search import get_secret

TIMEOUT = 15


class QueueNotConfigured(RuntimeError):
    pass


def _cfg() -> tuple[str, dict]:
    url, key = get_secret("SUPABASE_URL"), get_secret("SUPABASE_SECRET_KEY")
    if not url or not key:
        raise QueueNotConfigured("Set SUPABASE_URL and SUPABASE_SECRET_KEY")
    headers = {"apikey": key, "Content-Type": "application/json"}
    if key.startswith("eyJ"):  # legacy service_role JWT also needs the bearer header
        headers["Authorization"] = f"Bearer {key}"
    return url.rstrip("/") + "/rest/v1", headers


def configured() -> bool:
    return bool(get_secret("SUPABASE_URL") and get_secret("SUPABASE_SECRET_KEY"))


def _req(method: str, path: str, *, params=None, json=None, prefer: str | None = None) -> list | dict | None:
    base, headers = _cfg()
    if prefer:
        headers["Prefer"] = prefer
    r = requests.request(method, f"{base}/{path}", params=params, json=json, headers=headers, timeout=TIMEOUT)
    if r.status_code >= 400:
        raise RuntimeError(f"Supabase {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else None


# ---------- app side ----------

def enqueue(title: str, destination: str, csv_text: str) -> dict:
    rows = _req("POST", "mymaps_jobs", json={"title": title, "destination": destination, "csv": csv_text},
                prefer="return=representation")
    return rows[0]


def get_job(job_id: str) -> dict | None:
    rows = _req("GET", "mymaps_jobs", params={"id": f"eq.{job_id}", "select": "id,title,status,result,created_at,updated_at"})
    return rows[0] if rows else None


def recent_jobs(limit: int = 5) -> list[dict]:
    return _req("GET", "mymaps_jobs", params={"select": "id,title,status,result,created_at",
                                              "order": "created_at.desc", "limit": str(limit)}) or []


def worker_seconds_since_seen() -> float | None:
    rows = _req("GET", "worker_heartbeat", params={"select": "last_seen", "order": "last_seen.desc", "limit": "1"})
    if not rows:
        return None
    seen = datetime.fromisoformat(rows[0]["last_seen"].replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - seen).total_seconds()


# ---------- worker side ----------

def heartbeat(worker: str, info: dict | None = None) -> None:
    _req("POST", "worker_heartbeat", params={"on_conflict": "worker"},
         json={"worker": worker, "last_seen": datetime.now(timezone.utc).isoformat(), "info": info or {}},
         prefer="resolution=merge-duplicates,return=minimal")


def claim_next() -> dict | None:
    """Oldest queued job, claimed atomically (the PATCH only matches while it is still queued)."""
    rows = _req("GET", "mymaps_jobs", params={"status": "eq.queued", "select": "id",
                                              "order": "created_at.asc", "limit": "1"})
    if not rows:
        return None
    claimed = _req("PATCH", "mymaps_jobs", params={"id": f"eq.{rows[0]['id']}", "status": "eq.queued"},
                   json={"status": "running"}, prefer="return=representation")
    return claimed[0] if claimed else None


def finish(job_id: str, ok: bool, result: dict) -> None:
    _req("PATCH", "mymaps_jobs", params={"id": f"eq.{job_id}"},
         json={"status": "done" if ok else "failed", "result": result}, prefer="return=minimal")


def fail_stale(minutes: int = 15) -> None:
    """A job left 'running' (worker crashed, Mac slept) is marked failed so the phone isn't stuck."""
    cutoff = datetime.now(timezone.utc).timestamp() - minutes * 60
    stale = datetime.fromtimestamp(cutoff, timezone.utc).isoformat()
    _req("PATCH", "mymaps_jobs", params={"status": "eq.running", "updated_at": f"lt.{stale}"},
         json={"status": "failed", "result": {"ok": False, "message": "Timed out on the Mac. Send again."}},
         prefer="return=minimal")
