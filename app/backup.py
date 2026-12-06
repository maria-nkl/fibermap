"""Резервная копия базы SQLite (онлайн, через backup API) с хранением N дней.

    python -m app.backup                # копия в data/backups, хранить 30 дней
    python -m app.backup --keep 60
Запускать по расписанию (cron / планировщик задач) раз в сутки.
"""
from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta

from app.config import DATA_DIR, DATABASE_URL


def main() -> None:
    keep = int(sys.argv[sys.argv.index("--keep") + 1]) if "--keep" in sys.argv else 30
    src_path = DATABASE_URL.removeprefix("sqlite:///")
    out_dir = DATA_DIR / "backups"
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"fibermap-{datetime.now():%Y%m%d-%H%M%S}.sqlite3"
    with sqlite3.connect(src_path) as src, sqlite3.connect(dst) as out:
        src.backup(out)
        ok = out.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        raise SystemExit(f"Проверка копии не пройдена: {ok}")
    border = datetime.now() - timedelta(days=keep)
    for f in out_dir.glob("fibermap-*.sqlite3"):
        if datetime.fromtimestamp(f.stat().st_mtime) < border:
            f.unlink()
    print(f"Копия: {dst}")


if __name__ == "__main__":
    main()
