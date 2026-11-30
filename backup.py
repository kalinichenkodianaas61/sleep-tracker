import datetime
import pathlib
import sqlite3
import sys

# paths are built from the script location, so it works from any current folder
# (Task Scheduler starts programs in a different folder)
BASE = pathlib.Path(__file__).resolve().parent
DB = BASE / "data" / "data.db"          # Docker layout: ./data is mounted into the container
if not DB.exists() and (BASE / "data.db").exists():
    DB = BASE / "data.db"               # old layout without Docker
if not DB.exists():
    sys.exit(f"database not found: {DB}")

# create the backups folder if needed
backups = BASE / "backups"
backups.mkdir(exist_ok=True)

src = sqlite3.connect(DB)
dst = sqlite3.connect(backups / f"data-{datetime.date.today()}.db")
# safe online copy of a working database
src.backup(dst)
dst.close()
src.close()
print("backup done")
