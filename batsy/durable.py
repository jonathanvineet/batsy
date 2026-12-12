"""Batsy's data must survive anything: a crash, a dead disk, a reinstall. (The Fedora laptop died once and took
everything with it; this is so that never happens again.)

Four layers, from the inside out:
  1. harden()     every SQLite database Batsy opens is put in WAL mode with synchronous=FULL and a busy timeout:
                  a commit is on the disk before Batsy carries on, and a crash mid-write can't tear the file
                  (writes go to the -wal file and are applied atomically, much like shadow paging).
  2. litestream   (batsy-litestream.service) streams every change of every database to the HP (10.10.10.4)
                  within about a second. Point-in-time restore from any moment of the last week.
  3. snapshot()   (batsy-backup.timer, hourly) consistent copies of every database (SQLite's backup API), then
                  restic: deduplicated, encrypted, versioned snapshots of all of Batsy's data, config, ~/Batsy and
                  the source, kept twice: on this laptop (outside Batsy's folder) and on the HP.
                  Kept: 48 hourly, 30 daily, 12 weekly, 24 monthly.
  4. heal()       at every start: each database is checked; a damaged one is moved to DATA_DIR/damaged/ and
                  restored from the HP's live replica (or the newest snapshot), so Batsy starts on good data.

Failover: the HP watches this laptop (batsy/failover.py runs there). If Batsy here stops answering for 3 minutes,
the HP restores the newest data and runs Batsy itself. reclaim() runs before Batsy starts here: if the HP took
over, it is stopped and everything it did is brought home first, so nothing is lost either way.

  python -m batsy.durable config | snapshot | heal | reclaim | status
"""
import datetime as dt
import json
import logging
import os
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

from batsy.config import CONFIG_DIR, DATA_DIR, HOME, WORKSPACE

log = logging.getLogger("batsy.durable")

HP = "jonathan@10.10.10.4"
HP_HOST = "10.10.10.4"
STANDBY = "/home/jonathan/batsy-standby"  # on the HP
BIN = HOME / ".local" / "bin"
LITESTREAM = str(BIN / "litestream")
RESTIC = str(BIN / "restic")
LS_CONFIG = CONFIG_DIR / "litestream.yml"
PASS = CONFIG_DIR / "restic.pass"
LOCAL_REPO = HOME / ".local" / "share" / "batsy-backup" / "restic"  # outside DATA_DIR: a wiped data folder keeps it
HP_REPO = f"sftp:{HP}:{STANDBY}/restic"
SNAP = DATA_DIR / ".snapshot"
KEY = HOME / ".ssh" / "id_ed25519"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", HP]
EXCLUDES = ["venv", "models", "cloud_thumbs", "orca-profiles", "*.db-wal", "*.db-shm", "*.lock", "*.sock",
            "__pycache__", ".git/objects/pack/tmp_*", str(WORKSPACE / "batman")]


# --- 1. every database written safely ------------------------------------------------------------------------------
_orig_connect = sqlite3.connect


def _hardened(database, *args, **kwargs):
    conn = _orig_connect(database, *args, **kwargs)
    try:
        path = os.path.abspath(os.fspath(database)) if not str(database).startswith(("file:", ":memory:")) else ""
        if path.startswith(str(DATA_DIR)):
            conn.execute("PRAGMA busy_timeout=15000")
            if (conn.execute("PRAGMA journal_mode").fetchone() or [""])[0].lower() != "wal":
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=FULL")
    except (sqlite3.Error, TypeError, ValueError):
        pass
    return conn


def harden() -> None:
    if sqlite3.connect is not _hardened:
        sqlite3.connect = _hardened


def databases() -> list[Path]:
    return sorted(p for p in DATA_DIR.rglob("*.db") if p.is_file() and SNAP not in p.parents
                  and "damaged" not in p.parts and "venv" not in p.parts)


# --- 2. litestream: every change to the HP -------------------------------------------------------------------------
def write_litestream_config() -> Path:
    """One entry per database (new ones included): streamed to the HP over SFTP, the HP's host key checked."""
    known = HOME / ".ssh" / "known_hosts_hp"
    try:
        keys = subprocess.run(["ssh-keyscan", "-t", "ed25519", HP_HOST], capture_output=True, text=True, timeout=10).stdout
        if keys.strip():
            known.write_text(keys)
    except (OSError, subprocess.SubprocessError):
        pass
    lines = ["# Batsy: every database streamed to the HP as it changes. Written by batsy/durable.py: don't edit.", "dbs:"]
    for db in databases():
        rel = db.relative_to(DATA_DIR)
        lines += [f"  - path: {db}", "    replica:", "      type: sftp", f"      host: {HP_HOST}:22", "      user: jonathan",
                  f"      key-path: {KEY}", f"      path: {STANDBY}/litestream/{rel}", "      sync-interval: 1s"]
        if known.exists():
            lines.append(f"      host-key-path: {known}")
    LS_CONFIG.write_text("\n".join(lines) + "\n")
    return LS_CONFIG


# --- 3. snapshots: versioned, here and on the HP ---------------------------------------------------------------------
def _password() -> str:
    if not PASS.exists():
        PASS.write_text(secrets.token_urlsafe(32) + "\n")
        PASS.chmod(0o600)
    pw = PASS.read_text().strip()
    # the HP keeps a copy: if this laptop dies, its snapshots can still be opened there
    subprocess.run(SSH + [f"umask 077; mkdir -p {STANDBY}; cat > {STANDBY}/restic.pass"], input=pw + "\n", text=True,
                   capture_output=True, timeout=20)
    return pw


def _restic(repo: str, *args: str, timeout: int = 3600) -> subprocess.CompletedProcess:
    env = {**os.environ, "RESTIC_REPOSITORY": repo, "RESTIC_PASSWORD_FILE": str(PASS)}
    return subprocess.run([RESTIC, *args], capture_output=True, text=True, timeout=timeout, env=env)


def _repos() -> list[str]:
    LOCAL_REPO.parent.mkdir(parents=True, exist_ok=True)
    return [str(LOCAL_REPO), HP_REPO]


def copy_databases() -> list[str]:
    """A consistent copy of every database (SQLite's online backup: safe while Batsy writes). Damaged ones are
    reported, not copied over the last good copy."""
    bad = []
    for db in databases():
        out = SNAP / db.relative_to(DATA_DIR)
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            src = _orig_connect(f"file:{db}?mode=ro", uri=True, timeout=30)
            if (src.execute("PRAGMA quick_check").fetchone() or [""])[0] != "ok":
                bad.append(str(db))
                src.close()
                continue
            tmp = out.with_suffix(".db.tmp")
            dst = _orig_connect(tmp)
            src.backup(dst)
            dst.close()
            src.close()
            os.replace(tmp, out)  # atomic: the previous copy stays whole until the new one is complete
        except sqlite3.Error as e:
            log.warning("snapshot of %s: %s", db.name, e)
            bad.append(str(db))
    return bad


def snapshot(prune: bool | None = None) -> dict:
    _password()
    bad = copy_databases()
    paths = [str(p) for p in (DATA_DIR, CONFIG_DIR, WORKSPACE, HOME / "batsy") if p.exists()]
    args = ["backup", "--tag", "batsy", "--host", "batsy", *paths]
    for x in EXCLUDES:
        args += ["--exclude", x]
    for db in databases():  # the live databases: their consistent copies in .snapshot are what's kept
        args += ["--exclude", str(db)]
    if prune is None:
        prune = dt.datetime.now().hour == 3
    result = {"damaged": bad, "repos": {}}
    for repo in _repos():
        if _restic(repo, "cat", "config", timeout=60).returncode != 0:
            r = _restic(repo, "init", timeout=120)
            if r.returncode != 0:
                result["repos"][repo] = "can't open: " + (r.stderr.strip().splitlines() or ["?"])[-1]
                continue
        _restic(repo, "unlock", timeout=60)
        r = _restic(repo, *args)
        result["repos"][repo] = "ok" if r.returncode == 0 else "failed: " + (r.stderr.strip().splitlines() or ["?"])[-1]
        if r.returncode == 0 and prune:
            _restic(repo, "forget", "--tag", "batsy", "--keep-hourly", "48", "--keep-daily", "30", "--keep-weekly", "12",
                    "--keep-monthly", "24", "--prune")
    (DATA_DIR / "backup_status.json").write_text(json.dumps({"t": time.time(), **result}, indent=1))
    if bad:
        _notify("Batsy found a damaged database", ", ".join(Path(b).name for b in bad) + ": repairing it at the next start.")
    return result


# --- the Brain (Obsidian vault): as precious as the databases ------------------------------------------------------
# Kept four ways: GitHub (Batsy's own git sync, every 10 min, full history), a mirror on the HP every 5 minutes (this),
# the hourly versioned snapshots, and the HP uses the mirror when it stands in. The mirror never loses anything:
# a file changed or deleted here is kept on the HP under .versions/<time>/, and a vault that suddenly lost most of its
# notes (a wipe, a broken disk) is NOT mirrored at all: the HP keeps the good copy and you're told.
BRAIN_MIRROR = f"{STANDBY}/brain"


def brain_path() -> Path:
    try:
        from batsy.config import Config

        return Path(Config.load().get("vault.path")).expanduser()
    except Exception:
        return WORKSPACE / "Brain"


def mirror_brain() -> str:
    src = brain_path()
    notes = sum(1 for _ in src.rglob("*.md")) if src.exists() else 0
    r = subprocess.run(SSH + [f"mkdir -p {BRAIN_MIRROR} && find {BRAIN_MIRROR} -path '*/.versions' -prune -o -name '*.md' -print | wc -l"],
                       capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        return "the HP isn't reachable: mirrored next time"
    there = int((r.stdout.strip() or "0").splitlines()[-1])
    if there >= 10 and notes < there * 0.5:
        _notify("Batsy didn't mirror your Brain", f"It has {notes} notes here but {there} on the HP: it looks wiped "
                "or damaged, so the HP keeps the good copy. Nothing was overwritten.")
        return f"refused: {notes} notes here, {there} on the HP"
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    r = subprocess.run(["rsync", "-a", "--delete", "--backup", f"--backup-dir=.versions/{stamp}",
                        "--exclude", ".versions", "--exclude", ".trash", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=5",
                        f"{src}/", f"{HP}:{BRAIN_MIRROR}/"], capture_output=True, text=True, timeout=600)
    if r.returncode:
        return "failed: " + r.stderr.strip()[-200:]
    try:  # the vault's own history must be readable too (it's what GitHub gets)
        fs = subprocess.run(["git", "-C", str(src), "fsck", "--no-progress", "--connectivity-only"], capture_output=True,
                            text=True, timeout=120)
        if fs.returncode:
            _notify("Batsy's Brain history is damaged", "The notes are safe (mirrored and snapshotted), but its git "
                    "history needs a look: " + fs.stderr.strip()[-150:])
    except (OSError, subprocess.SubprocessError):
        pass
    return f"mirrored {notes} notes"


def heal_brain() -> str:
    """At start: a Brain that's gone or lost most of its notes comes back from the HP's mirror (else GitHub). The
    damaged one is kept aside, never deleted."""
    src = brain_path()
    notes = sum(1 for _ in src.rglob("*.md")) if src.exists() else 0
    r = subprocess.run(SSH + [f"find {BRAIN_MIRROR} -path '*/.versions' -prune -o -name '*.md' -print 2>/dev/null | wc -l"],
                       capture_output=True, text=True, timeout=30)
    there = int((r.stdout.strip() or "0").splitlines()[-1]) if r.returncode == 0 else 0
    if there < 10 or notes >= there * 0.5:
        return f"Brain fine ({notes} notes)"
    if src.exists():
        aside = DATA_DIR / "damaged" / ("Brain-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
        aside.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(aside))
    src.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["rsync", "-a", "--exclude", ".versions", "-e", "ssh -o BatchMode=yes -o ConnectTimeout=5",
                        f"{HP}:{BRAIN_MIRROR}/", f"{src}/"], capture_output=True, text=True, timeout=600)
    if r.returncode:
        subprocess.run(["git", "clone", "-q", "https://github.com/jonathanvineet/brain.git", str(src)],
                       capture_output=True, timeout=300)
    _notify("Batsy restored your Brain", f"It had {notes} notes; {there} came back from the HP. "
            "The damaged copy is kept in Batsy's data folder under damaged/.")
    return f"Brain restored ({there} notes)"


# --- 4. heal: start on good data -------------------------------------------------------------------------------------
def _check(db: Path) -> bool:
    try:
        c = _orig_connect(f"file:{db}?mode=ro", uri=True, timeout=30)
        ok = (c.execute("PRAGMA quick_check").fetchone() or [""])[0] == "ok"
        c.close()
        return ok
    except sqlite3.Error:
        return False


def heal() -> list[str]:
    """Check every database; restore a damaged one from the HP's live replica, else from the newest snapshot."""
    fixed = []
    for db in databases():
        if _check(db):
            continue
        log.error("database %s is damaged: restoring it", db)
        aside = DATA_DIR / "damaged" / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        aside.mkdir(parents=True, exist_ok=True)
        subprocess.run(["systemctl", "--user", "stop", "batsy-litestream"], capture_output=True)
        for f in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
            if f.exists():
                shutil.move(str(f), aside / f.name)
        how = ""
        r = subprocess.run([LITESTREAM, "restore", "-config", str(LS_CONFIG), "-o", str(db), str(db)],
                           capture_output=True, text=True, timeout=600) if LS_CONFIG.exists() else None
        if r is not None and r.returncode == 0 and _check(db):
            how = "the HP's live copy"
        else:
            copy = SNAP / db.relative_to(DATA_DIR)
            if copy.exists():
                shutil.copy2(copy, db)
                how = "the last hourly snapshot"
        fixed.append(f"{db.name} ({how or 'NOT restored: see ' + str(aside)})")
        subprocess.run(["systemctl", "--user", "start", "batsy-litestream"], capture_output=True)
    if fixed:
        _notify("Batsy repaired its data", "; ".join(fixed))
    return fixed


# --- failover: bring home what the HP did while it ran Batsy ---------------------------------------------------------
def hp_active() -> bool:
    try:
        r = subprocess.run(SSH + [f"test -f {STANDBY}/ACTIVE"], capture_output=True, timeout=10)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def reclaim() -> bool:
    """The HP ran Batsy while this laptop was down: stop it there, copy its data back here, then carry on."""
    if socket.gethostname() == "jonathanlen" or not hp_active():
        return False
    log.warning("the HP has been running Batsy: taking over again and bringing its data home")
    _notify("Batsy is moving back to the laptop", "Copying what the HP did while the laptop was down.")
    subprocess.run(SSH + ["systemctl --user stop batsy-standby"], capture_output=True, timeout=60)
    subprocess.run(["systemctl", "--user", "stop", "batsy-litestream"], capture_output=True)
    # each database whole on the HP (its WAL folded in), and no stale WAL here to be replayed onto the newer file
    fold = ("import sqlite3,pathlib\nfor p in pathlib.Path.home().joinpath('.local/share/batsy').rglob('*.db'):\n"
            " if 'venv' in p.parts or not p.is_file(): continue\n"
            " c=sqlite3.connect(p); c.execute('PRAGMA wal_checkpoint(TRUNCATE)'); c.execute('PRAGMA journal_mode=DELETE'); c.close()\n")
    subprocess.run(SSH + ["~/.local/share/batsy/venv/bin/python -"], input=fold, text=True, capture_output=True, timeout=300)
    for db in databases():  # fold this side's WAL in too, so nothing of it is lost, then no WAL is left
        try:
            c = _orig_connect(db, timeout=30)
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            c.close()
        except sqlite3.Error as e:
            log.warning("checkpoint %s: %s", db.name, e)
        for f in (Path(str(db) + "-wal"), Path(str(db) + "-shm")):
            f.unlink(missing_ok=True)
    ok = True
    for src, dst, extra in ((".local/share/batsy/", DATA_DIR, ["--exclude", "venv", "--exclude", "models"]),
                            (".config/batsy/", CONFIG_DIR, ["--exclude", "config.jonathanlen.toml", "--exclude", "litestream.yml"]),
                            ("Batsy/", WORKSPACE, [])):
        if shutil.which("rsync"):
            r = subprocess.run(["rsync", "-a", "--update", *extra, "--exclude", "*.lock", "--exclude", "*.sock",
                                f"{HP}:{src}", f"{dst}/"], capture_output=True, text=True, timeout=1800)
        else:  # no rsync here: the HP's copy wins (it was the one running)
            ex = " ".join(f"--exclude='{x}'" for x in [e for e in extra if e != "--exclude"] + ["*.lock", "*.sock"])
            Path(dst).mkdir(parents=True, exist_ok=True)
            r = subprocess.run(" ".join(SSH) + f" 'cd ~/{src} && tar cf - {ex} .' | tar xf - -C '{dst}'", shell=True,
                               capture_output=True, text=True, timeout=1800)
        if r.returncode != 0:
            ok = False
            log.error("bringing %s home failed: %s", src, r.stderr.strip()[-300:])
    if ok:
        subprocess.run(SSH + [f"mv {STANDBY}/ACTIVE {STANDBY}/handed-back-$(date +%Y%m%d-%H%M%S)"], capture_output=True)
    write_litestream_config()
    subprocess.run(["systemctl", "--user", "start", "batsy-litestream"], capture_output=True)
    return ok


def status() -> dict:
    st = {}
    try:
        st["backup"] = json.loads((DATA_DIR / "backup_status.json").read_text())
    except (OSError, ValueError):
        st["backup"] = None
    st["litestream"] = subprocess.run(["systemctl", "--user", "is-active", "batsy-litestream"], capture_output=True,
                                      text=True).stdout.strip()
    st["hp_running_batsy"] = hp_active()
    st["databases"] = {db.name: _check(db) for db in databases()}
    return st


def _notify(title: str, body: str) -> None:
    subprocess.run(["notify-send", "-a", "Batsy", title, body], capture_output=True, check=False)
    try:
        from batsy import push

        push.notify(title, body, tag="batsy-data")
    except Exception:
        pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s durable %(levelname)s: %(message)s")
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "config":
        print(write_litestream_config())
    elif what == "snapshot":
        print(json.dumps(snapshot(prune="--prune" in sys.argv), indent=1))
    elif what == "brain":
        print(mirror_brain())
    elif what == "heal":
        print(heal() or "all databases fine")
    elif what == "reclaim":
        print("brought home" if reclaim() else "nothing to bring home")
    else:
        print(json.dumps(status(), indent=1, default=str))


if __name__ == "__main__":
    main()
