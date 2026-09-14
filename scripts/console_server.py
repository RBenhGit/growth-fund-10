#!/usr/bin/env python3
"""
Fund 10 Console - tiny backend for running this project's scripts from a browser.

Pure Python standard library, no dependencies (mirrors ../AppSelector/server.py).
Jobs here are one-shot processes (a build runs for ~45 min then exits) rather
than long-running servers, so the model is "launch and tail the log", not
AppSelector's on/off switch.

  GET  /                                -> the console page
  GET  /api/state                       -> token check + last-known status of every job slot
  POST /api/run/<job>                   -> launch a job  {..job-specific fields.., "confirm": "RUN"?}
  GET  /api/jobs/<run_id>                -> status (running/exited) + exit code
  GET  /api/jobs/<run_id>/log?since=N    -> log text from byte offset N (for polling/tailing)

Auth: same pattern as AppSelector - a bearer token, passed as ?token=... once,
then remembered by the browser (localStorage) and sent as a header after that.
"""
from __future__ import annotations

import json
import os
import secrets
import shlex
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "scripts" / "console.json"
LOG_DIR = ROOT / "logs" / "console"
RUN_DIR = ROOT / "run" / "console"
PAGE_PATH = ROOT / "scripts" / "console.html"

LOCK = threading.RLock()
RUNS: dict[str, dict] = {}   # run_id -> {job, proc, started, log_path, cmd}

if sys.platform == "win32":
    import codecs
    sys.stdout = codecs.getwriter("utf-8")(sys.stdout.detach())
    sys.stderr = codecs.getwriter("utf-8")(sys.stderr.detach())


# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
DEFAULT_CONFIG = {
    "host": "0.0.0.0",
    "port": 8080,
    "require_token": True,
    "token": "",
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    changed = False
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(18)
        changed = True
    if changed:
        save_config(cfg)
    return cfg


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


CFG = load_config()


# --------------------------------------------------------------------------- #
# Job catalogue - the only commands this server will ever execute.
# Every job is a fixed argv template; user input only fills specific slots,
# each validated below. Nothing here is built from a raw shell string, so
# there is no injection surface via quarter/year/ticker/etc.
# --------------------------------------------------------------------------- #
PY = str(ROOT / "venv" / "bin" / "python") if (ROOT / "venv" / "bin" / "python").exists() else sys.executable

QUARTERS = {"Q1", "Q2", "Q3", "Q4"}
INDEXES = {"SP500", "TASE125"}


def _valid_year(y: str) -> bool:
    return bool(y) and y.isdigit() and 2000 <= int(y) <= 2100


def _valid_ticker(t: str) -> bool:
    return bool(t) and 1 <= len(t) <= 12 and all(c.isalnum() or c == "_" for c in t)


def build_cmd(job: str, params: dict) -> tuple[list[str], bool]:
    """Returns (argv, expensive). Raises ValueError on bad input."""
    index = params.get("index", "SP500")
    if index not in INDEXES:
        raise ValueError("invalid index")

    quarter = params.get("quarter", "")
    if quarter and quarter not in QUARTERS:
        raise ValueError("invalid quarter")
    year = params.get("year", "")
    if year and not _valid_year(str(year)):
        raise ValueError("invalid year")

    def q_year_args():
        args = []
        if quarter:
            args += ["--quarter", quarter]
            if year:
                args += ["--year", str(year)]
        return args

    if job == "build":
        cmd = [PY, "build_fund.py", "--index", index, *q_year_args()]
        if params.get("no_cache"):
            cmd.append("--no-cache")
        if params.get("debug"):
            cmd.append("--debug")
        return cmd, True

    if job == "update":
        cmd = [PY, "build_fund.py", "--index", index, "--update", *q_year_args()]
        dry_run = params.get("dry_run", True)
        if dry_run:
            cmd.append("--dry-run")
        return cmd, not dry_run

    if job == "deploy":
        if not quarter or not year:
            raise ValueError("quarter and year are required for a single-quarter deploy")
        cmd = [PY, "build_fund.py", "--index", index, "--quarter", quarter, "--year", str(year), "--deploy-only"]
        return cmd, False

    if job == "deploy-latest":
        return [str(ROOT / "scripts" / "run_fund.sh"), "deploy"], False

    if job == "deploy-all":
        return [str(ROOT / "scripts" / "run_fund.sh"), "deploy-all"], False

    if job == "rebalance":
        portfolio = params.get("portfolio", "").strip()
        if not portfolio:
            raise ValueError("portfolio path is required")
        portfolio_path = (ROOT / portfolio).resolve()
        if ROOT not in portfolio_path.parents and portfolio_path != ROOT:
            raise ValueError("portfolio path must be inside the project directory")
        cmd = [PY, "rebalance_fund.py", "--portfolio", str(portfolio_path)]
        if params.get("index_scope") in INDEXES:
            cmd += ["--index", params["index_scope"]]
        if quarter:
            cmd += ["--quarter", quarter]
            if year:
                cmd += ["--year", str(year)]
        cash_usd = params.get("cash_usd", "")
        cash_ils = params.get("cash_ils", "")
        if cash_usd:
            cmd += ["--cash-usd", str(float(cash_usd))]
        if cash_ils:
            cmd += ["--cash-ils", str(float(cash_ils))]
        if params.get("allow_partial"):
            cmd.append("--allow-partial")
        return cmd, False

    if job == "lookup":
        ticker = params.get("ticker", "").strip().upper()
        if not _valid_ticker(ticker):
            raise ValueError("invalid ticker")
        mode = params.get("mode", "snapshot")
        script = "stock-snapshot/scripts/generate_snapshot.py" if mode == "snapshot" else "stock-financials-chart/scripts/generate_chart.py"
        suffix = "_snapshot.html" if mode == "snapshot" else "_financials_chart.html"
        out = ROOT / "logs" / "console" / "lookups" / f"{ticker}{suffix}"
        out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [PY, str(ROOT / ".claude" / "skills" / script), ticker, "--output", str(out)]
        return cmd, False

    if job == "tests":
        which = params.get("which", "sources")
        if which == "sources":
            return [PY, "tests/test_all_sources.py"], False
        return [PY, "-m", "pytest", "tests/", "-q"], False

    raise ValueError(f"unknown job '{job}'")


EXPENSIVE_JOBS = {"build", "update"}  # update is only expensive when dry_run=False (checked via build_cmd's 2nd return value)


# --------------------------------------------------------------------------- #
# Process execution + log tailing
# --------------------------------------------------------------------------- #
def _run_log_path(run_id: str) -> Path:
    return LOG_DIR / f"{run_id}.log"


def launch(job: str, cmd: list[str]) -> str:
    run_id = f"{job}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    log_path = _run_log_path(run_id)

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("LANG", "C.UTF-8")
    env.setdefault("LC_ALL", "C.UTF-8")

    with log_path.open("wb") as fh:
        fh.write(f"$ {shlex.join(cmd)}\n\n".encode("utf-8"))
        fh.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    with LOCK:
        RUNS[run_id] = {
            "job": job,
            "proc": proc,
            "cmd": cmd,
            "started": time.time(),
            "log_path": log_path,
            "finished": None,
            "returncode": None,
        }
    (RUN_DIR / f"{run_id}.pid").write_text(str(proc.pid))
    threading.Thread(target=_watch, args=(run_id,), daemon=True).start()
    return run_id


def _watch(run_id: str) -> None:
    with LOCK:
        proc = RUNS[run_id]["proc"]
    rc = proc.wait()
    with LOCK:
        if run_id in RUNS:
            RUNS[run_id]["finished"] = time.time()
            RUNS[run_id]["returncode"] = rc
    (RUN_DIR / f"{run_id}.pid").unlink(missing_ok=True)


def run_status(run_id: str) -> dict | None:
    with LOCK:
        r = RUNS.get(run_id)
        if not r:
            return None
        running = r["finished"] is None
        return {
            "run_id": run_id,
            "job": r["job"],
            "cmd": shlex.join(r["cmd"]),
            "status": "running" if running else ("ok" if r["returncode"] == 0 else "failed"),
            "started": r["started"],
            "elapsed": round((r["finished"] or time.time()) - r["started"]),
            "returncode": r["returncode"],
        }


def tail_log(run_id: str, since: int) -> dict | None:
    with LOCK:
        r = RUNS.get(run_id)
    if not r:
        return None
    path = r["log_path"]
    if not path.exists():
        return {"text": "", "offset": since}
    with path.open("rb") as fh:
        fh.seek(since)
        data = fh.read()
    return {"text": data.decode("utf-8", errors="replace"), "offset": since + len(data)}


# --------------------------------------------------------------------------- #
# HTTP handler
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    server_version = "FundConsole/1.0"

    def log_message(self, fmt, *args):  # quieter default logging
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _error(self, msg, code=400):
        self._json({"error": msg}, code)

    def _authorized(self) -> bool:
        if not CFG.get("require_token"):
            return True
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        token = (qs.get("token") or [None])[0]
        if not token:
            token = self.headers.get("X-Auth-Token")
        if not token:
            auth = self.headers.get("Authorization", "")
            if auth.startswith("Bearer "):
                token = auth[7:]
        return bool(token) and secrets.compare_digest(token, CFG["token"])

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return {}

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            return self._serve_page()

        if not self._authorized():
            return self._error("unauthorized", 401)

        if path == "/api/state":
            return self._json({
                "ok": True,
                "runs": [run_status(rid) for rid in list(RUNS.keys())][-30:],
            })

        if path.startswith("/api/jobs/") and path.endswith("/log"):
            run_id = path[len("/api/jobs/"):-len("/log")]
            since = int((parse_qs(parsed.query).get("since") or ["0"])[0])
            result = tail_log(run_id, since)
            if result is None:
                return self._error("no such run", 404)
            return self._json(result)

        if path.startswith("/api/jobs/"):
            run_id = path[len("/api/jobs/"):]
            status = run_status(run_id)
            if status is None:
                return self._error("no such run", 404)
            return self._json(status)

        self._error("not found", 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if not self._authorized():
            return self._error("unauthorized", 401)

        if path.startswith("/api/run/"):
            job = path[len("/api/run/"):]
            params = self._body()
            try:
                cmd, expensive = build_cmd(job, params)
            except ValueError as e:
                return self._error(str(e), 400)

            if expensive and params.get("confirm") != "RUN":
                return self._error("confirmation required: pass confirm=\"RUN\"", 412)

            try:
                run_id = launch(job, cmd)
            except Exception as e:  # noqa: BLE001
                return self._error(f"failed to launch: {e}", 500)
            return self._json({"ok": True, "run_id": run_id, "cmd": shlex.join(cmd)})

        self._error("not found", 404)

    def _serve_page(self):
        if not PAGE_PATH.exists():
            return self._error("console.html missing", 500)
        body = PAGE_PATH.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _local_ips() -> list[str]:
    import socket as _s
    ips = set()
    try:
        hostname = _s.gethostname()
        for info in _s.getaddrinfo(hostname, None):
            ip = info[4][0]
            if ":" not in ip and not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips) or ["127.0.0.1"]


def main():
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer((CFG["host"], CFG["port"]), Handler)
    print(f"Fund 10 Console on port {CFG['port']}")
    for ip in _local_ips():
        suffix = f"?token={CFG['token']}" if CFG.get("require_token") else ""
        print(f"  http://{ip}:{CFG['port']}/{suffix}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
