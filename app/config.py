"""Настройки приложения. Всё переопределяется переменными окружения."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("FIBERMAP_DATA", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("FIBERMAP_DATABASE_URL", f"sqlite:///{(DATA_DIR / 'fibermap.sqlite3').as_posix()}")
SECRET_KEY = os.getenv("FIBERMAP_SECRET", "dev-secret-change-me")
SESSION_MAX_AGE = int(os.getenv("FIBERMAP_SESSION_MAX_AGE", str(8 * 3600)))
HTTPS_ONLY = os.getenv("FIBERMAP_HTTPS_ONLY", "0") == "1"

# Радиусы привязки на карте, метры
SNAP_PLACE_M = 30.0   # конец линии к муфте/кроссу
SNAP_SEGMENT_M = 25.0  # муфта к линии
SNAP_POLE_M = 15.0    # муфта к опоре
POLE_ON_LINE_M = 2.0  # опора считается точкой излома линии
AUTO_POLE_SNAP_M = 5.0  # воздушная линия: вершина ближе этого к опоре привязывается к ней, иначе ставится новая
