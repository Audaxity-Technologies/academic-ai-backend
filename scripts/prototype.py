"""The presentation copy of Audaxity: one command, one address, its own data.

    python -m scripts.prototype            # set up whatever is missing, then start
    python -m scripts.prototype reset      # back to the opening state, then start
    python -m scripts.prototype check      # can the AI answer right now?

It never touches the database in `.env`. It keeps a second one beside it, named with
`_demo` on the end, and its own folder of files, so practising the demonstration cannot
change real work and a stray test course cannot appear on stage. `reset` empties only
that copy: run it just before presenting, because the sample term is counted back from
the day it is seeded, and because approving a note in rehearsal uses it up.

The website and the API are served together from http://localhost:8080, so there is one
window to keep open and nothing to line up. It listens on this computer only.
"""
import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
FRONTEND = BACKEND.parent / "audaxity_frontend"
SITE = FRONTEND / "build-prototype" / "client"
FILES = BACKEND / "storage" / "prototype"
PORT = 8080
ADDRESS = f"http://localhost:{PORT}"
SUFFIX = "_demo"
# In this order: each builds on the ones before it.
SEEDS = ("seed_demo", "seed_demo_note", "seed_teaching_demo", "seed_jee_physics",
         "seed_delivery_demo", "seed_student_progress_demo", "seed_daa_demo",
         "seed_presentation")

sys.path.insert(0, str(BACKEND))


def demo_url(url: str):
    """The address of the demonstration database that sits beside the real one."""
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    if not parsed.drivername.startswith("postgresql") or not parsed.database:
        raise SystemExit("The prototype needs PostgreSQL. Check DATABASE_URL in .env.")
    if parsed.database.endswith(SUFFIX):
        return parsed
    return parsed.set(database=parsed.database + SUFFIX)


def use_demo_settings():
    """Point this process, and everything it starts, at the demonstration copy."""
    from app.core.config import settings

    target = demo_url(settings.DATABASE_URL)
    os.environ.update(
        DATABASE_URL=target.render_as_string(hide_password=False),
        STORAGE_BACKEND="local", STORAGE_LOCAL_ROOT=str(FILES), REDIS_URL="",
        CORS_ORIGINS=f"{ADDRESS},http://127.0.0.1:{PORT}",
        # The meaning-search model is already on this machine. Asking its website
        # for updates would make a presentation depend on the room's wifi.
        HF_HUB_OFFLINE="1", PYTHONIOENCODING="utf-8")
    return target


def server(target):
    """A connection to the PostgreSQL server itself, outside any transaction."""
    from sqlalchemy import create_engine

    return create_engine(target.set(database="postgres"),
                         isolation_level="AUTOCOMMIT",
                         connect_args={"connect_timeout": 5}).connect()


def exists(target) -> bool:
    from sqlalchemy import text

    with server(target) as connection:
        return bool(connection.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": target.database}))


def run(*arguments: str, cwd: Path = BACKEND) -> None:
    finished = subprocess.run(arguments, cwd=cwd, env=os.environ, text=True,
                              encoding="utf-8", errors="replace",
                              capture_output=True)
    if finished.returncode:
        print((finished.stdout + finished.stderr)[-3000:])
        raise SystemExit(f"Stopped: {' '.join(arguments[-2:])} did not finish.")


def drop(target) -> None:
    if not target.database.endswith(SUFFIX):
        raise SystemExit(f"Refusing to empty {target.database}: not a demo database.")
    from sqlalchemy import text

    with server(target) as connection:
        if connection.scalar(text("SELECT count(*) FROM pg_stat_activity "
                                  "WHERE datname = :name"), {"name": target.database}):
            raise SystemExit("The prototype is still running. Close its window "
                             "(Ctrl+C) and run this again.")
        connection.execute(text(f'DROP DATABASE IF EXISTS "{target.database}"'))
    shutil.rmtree(FILES, ignore_errors=True)


def seeded(target) -> bool:
    """Whether the last seed finished. The others would put back what it tidied."""
    from sqlalchemy import create_engine, text

    with create_engine(target).connect() as connection:
        return bool(connection.scalar(
            text("SELECT 1 FROM courses WHERE code = 'COL-DAA'")))


def prepare(target) -> None:
    from sqlalchemy import text

    if not exists(target):
        print(f"Creating the demonstration database {target.database} ...")
        with server(target) as connection:
            connection.execute(text(f'CREATE DATABASE "{target.database}"'))
    print("Checking the tables and sample data ...")
    run(sys.executable, "-m", "alembic", "upgrade", "head")
    if seeded(target):
        return
    for seed in SEEDS:
        run(sys.executable, "-m", f"scripts.{seed}")


def newest(folder: Path) -> float:
    return max((item.stat().st_mtime for item in folder.rglob("*") if item.is_file()),
               default=0.0)


def build_site() -> None:
    index = SITE / "index.html"
    if index.exists() and index.stat().st_mtime > max(
            newest(FRONTEND / "app"), newest(FRONTEND / "public")):
        return
    print("Building the website (about a minute) ...")
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("Node.js is not installed, so the website cannot be built.")
    os.environ.update(VITE_API_URL=ADDRESS, AUDAXITY_BUILD_DIR="build-prototype")
    run(npm, "run", "build", cwd=FRONTEND)


def check() -> int:
    """One tiny question to each service, to know before an audience does."""
    from app.ai.llm.llm_client import llm_client, record_calls

    working = 0
    for name, purpose in (("gemini", "writing notes"), ("groq", "the AI tutor")):
        with record_calls() as calls:
            try:
                llm_client.generate_content('Reply with {"ok": true}', provider=name,
                                            max_retries=1)
                print(f"  READY      {name}: {purpose}")
                working += 1
            except Exception as error:  # noqa: BLE001
                status = calls[-1]["http_status"] if calls else None
                reason = ("its request limit is used up" if status == 429
                          else type(error).__name__)
                print(f"  NOT READY  {name}: {purpose} ({reason})")
    return 0 if working == 2 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", nargs="?", default="start",
                        choices=("start", "reset", "prepare", "check"))
    parser.add_argument("--no-start", action="store_true", help="set up, but do not start")
    options = parser.parse_args()
    command = options.command
    target = use_demo_settings()
    if command == "check":
        return check()
    if command == "reset":
        print("Returning the demonstration to its opening state ...")
        drop(target)
    prepare(target)
    build_site()
    if command == "prepare" or options.no_start:
        print("Ready. Start it with: python -m scripts.prototype")
        return 0
    print(f"\n  Audaxity is at {ADDRESS}\n  Press Ctrl+C in this window to stop it.\n")
    return subprocess.call([sys.executable, "-m", "uvicorn", "scripts.prototype_app:app",
                            "--host", "127.0.0.1", "--port", str(PORT),
                            "--log-level", "warning"], cwd=BACKEND, env=os.environ)


if __name__ == "__main__":
    raise SystemExit(main())
