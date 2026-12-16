
import sqlite3
from pathlib import Path

from elowen.config import DATABASE_PATH


def get_connection(
    db_path: Path = DATABASE_PATH
) -> sqlite3.Connection:

    db_path = Path(db_path)

    db_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    connection = sqlite3.connect(
        str(db_path),
        timeout=10
    )

    connection.row_factory = sqlite3.Row

    connection.execute("PRAGMA foreign_keys = ON")

    return connection