"""Native local infrastructure for machines without Docker.

    python scripts/devstack.py up        # PostgreSQL 16 + pgvector on :54329, Garnet (Redis protocol) on :63790
    python scripts/devstack.py status
    python scripts/devstack.py down
    python scripts/devstack.py install-garnet   # optional: dotnet tool install into .devstack/tools

PostgreSQL binaries come from the `pgserver` wheel (bundles PostgreSQL 16 and pgvector).
Garnet is Microsoft's MIT-licensed Redis-protocol server. Redis is optional for DocuMind: without it the
worker polls the database. Docker Compose users do not need this script.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STACK = ROOT / ".devstack"
PGDATA = STACK / "pgdata"
PGLOG = STACK / "postgres.log"
PG_PORT = int(os.environ.get("DEVSTACK_PG_PORT", "54329"))
REDIS_PORT = int(os.environ.get("DEVSTACK_REDIS_PORT", "63790"))
GARNET_PID = STACK / "garnet.pid"
GARNET_LOG = STACK / "garnet.log"
DATABASES = ("documind", "documind_test")


def pg_bin(name: str) -> str:
    try:
        import pgserver  # type: ignore[import-untyped]
    except ImportError:
        sys.exit("pgserver is not installed. Run: pip install -r backend/requirements-dev.txt")
    base = Path(pgserver.__file__).parent / "pginstall" / "bin"
    exe = base / (name + (".exe" if os.name == "nt" else ""))
    return str(exe)


def run(cmd: list[str], check: bool = True, **kw: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, text=True, capture_output=True, **kw)  # type: ignore[call-overload]


def pg_running() -> bool:
    if not PGDATA.exists():
        return False
    return run([pg_bin("pg_ctl"), "-D", str(PGDATA), "status"], check=False).returncode == 0


def psql(sql: str, db: str = "postgres") -> str:
    import psycopg

    with psycopg.connect(host="127.0.0.1", port=PG_PORT, user="postgres", dbname=db, autocommit=True,
                         connect_timeout=5) as conn:
        cur = conn.execute(sql)
        row = cur.fetchone() if cur.description else None
        return "" if row is None else str(row[0])


def pg_up() -> None:
    STACK.mkdir(exist_ok=True)
    if not (PGDATA / "PG_VERSION").exists():
        print("initialising PostgreSQL cluster in .devstack/pgdata")
        run([pg_bin("initdb"), "-D", str(PGDATA), "-U", "postgres", "-A", "trust", "-E", "UTF8",
             "--no-locale"])
    if not pg_running():
        print(f"starting PostgreSQL on 127.0.0.1:{PG_PORT}")
        # No captured pipes here: the postmaster inherits them and would keep run() waiting forever.
        subprocess.run([pg_bin("pg_ctl"), "-D", str(PGDATA), "-l", str(PGLOG), "-w", "-t", "60",
                        "-o", f"-p {PG_PORT} -c listen_addresses=127.0.0.1 -c max_connections=100", "start"],
                       check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
    for db in DATABASES:
        if psql(f"select 1 from pg_database where datname = '{db}'") != "1":
            psql(f"create database {db}")
        psql("create extension if not exists vector", db=db)
    print(f"PostgreSQL ready: postgresql+psycopg://postgres@127.0.0.1:{PG_PORT}/documind (trust auth, local only)")


def garnet_exe() -> str | None:
    local = STACK / "tools" / ("garnet-server.exe" if os.name == "nt" else "garnet-server")
    if local.exists():
        return str(local)
    return shutil.which("garnet-server")


def garnet_running() -> bool:
    try:
        import redis
    except ImportError:
        return False
    try:
        return bool(redis.Redis(port=REDIS_PORT, socket_connect_timeout=0.5).ping())
    except Exception:
        return False


def garnet_up() -> None:
    if garnet_running():
        print(f"Redis-protocol server already answering on :{REDIS_PORT}")
        return
    exe = garnet_exe()
    if not exe:
        print("Garnet not installed - the worker will fall back to database polling.\n"
              "  optional: python scripts/devstack.py install-garnet")
        return
    env = dict(os.environ)
    dotnet = shutil.which("dotnet")
    if dotnet and "DOTNET_ROOT" not in env:
        env["DOTNET_ROOT"] = str(Path(dotnet).resolve().parent)
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    with open(GARNET_LOG, "w") as log:
        proc = subprocess.Popen([exe, "--port", str(REDIS_PORT), "--bind", "127.0.0.1"], stdout=log,
                                stderr=subprocess.STDOUT, env=env, creationflags=flags)
    GARNET_PID.write_text(str(proc.pid))
    for _ in range(40):
        if garnet_running():
            print(f"Garnet ready on 127.0.0.1:{REDIS_PORT} (pid {proc.pid})")
            return
        time.sleep(0.25)
    print("Garnet did not answer within 10 s; see .devstack/garnet.log. Worker will poll the database.")


def garnet_down() -> None:
    if not GARNET_PID.exists():
        return
    pid = int(GARNET_PID.read_text())
    try:
        if os.name == "nt":
            run(["taskkill", "/PID", str(pid), "/F"], check=False)
        else:
            os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    GARNET_PID.unlink(missing_ok=True)
    print("Garnet stopped")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "up":
        pg_up()
        garnet_up()
    elif cmd == "down":
        if pg_running():
            run([pg_bin("pg_ctl"), "-D", str(PGDATA), "-m", "fast", "stop"])
            print("PostgreSQL stopped")
        garnet_down()
    elif cmd == "status":
        print(f"postgres: {'running' if pg_running() else 'stopped'} (:{PG_PORT})")
        print(f"redis-protocol: {'running' if garnet_running() else 'stopped'} (:{REDIS_PORT})")
    elif cmd == "install-garnet":
        subprocess.run(["dotnet", "tool", "install", "--tool-path", str(STACK / "tools"), "garnet-server"],
                       check=True)
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
