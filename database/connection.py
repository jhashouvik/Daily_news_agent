"""Database bootstrap and bounded retry while MySQL starts."""
from contextlib import contextmanager
import logging
import time
import mysql.connector
from config import ROOT, Settings

log = logging.getLogger(__name__)


def connect(settings: Settings, attempts: int = 6):
    for attempt in range(1, attempts + 1):
        try:
            conn = mysql.connector.connect(
                host=settings.db_host, port=settings.db_port,
                database=settings.db_name, user=settings.db_user,
                password=settings.db_password,
                connection_timeout=5, read_timeout=20, write_timeout=20,
                autocommit=True, charset="utf8mb4", time_zone="+00:00",
            )
            log.info("Connected to MySQL at %s:%d", settings.db_host, settings.db_port)
            return conn
        except mysql.connector.Error as exc:
            # MySQL error numbers distinguish access denied from hostname/network errors.
            log.warning("MySQL connection failed (host=%s:%d, error=%s, attempt=%d/%d): %s",
                        settings.db_host, settings.db_port, exc.errno, attempt, attempts, exc.msg)
            if attempt == attempts:
                raise
            time.sleep(3)


@contextmanager
def database_session(settings: Settings, attempts: int = 6):
    conn = connect(settings, attempts)
    try:
        yield conn
    finally:
        conn.close()


def initialise_schema(conn) -> None:
    sql = (ROOT / "database" / "schema.sql").read_text(encoding="utf-8")
    # Only our static schema file is split; application queries use parameters.
    with conn.cursor() as cursor:
        for statement in sql.split(";"):
            if statement.strip():
                cursor.execute(statement)
    log.info("MySQL schema ready")
