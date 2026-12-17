from __future__ import annotations

import sqlite3

from telethon.sessions import SQLiteSession


class BusySQLiteSession(SQLiteSession):
    def _cursor(self):
        if self._conn is None:
            self._conn = sqlite3.connect(self.filename, check_same_thread=False, timeout=15)
            self._conn.execute("PRAGMA busy_timeout=15000")
            self._conn.execute("PRAGMA journal_mode=WAL")
        return self._conn.cursor()

    def _execute(self, stmt, *values):
        c = self._cursor()
        try:
            return c.execute(stmt, values).fetchone()
        finally:
            c.close()
            self._conn.commit()

    def _update_session_table(self):
        super()._update_session_table()
        self.save()

    def process_entities(self, tlo):
        super().process_entities(tlo)
        self.save()
