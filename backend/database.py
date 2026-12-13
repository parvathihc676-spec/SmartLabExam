"""Small SQLite/PostgreSQL compatibility layer used by the Flask app."""
import re

import psycopg
from psycopg.rows import tuple_row


class HybridRow(dict):
    """A dict row that also supports SQLite-style numeric column indexes."""

    def __init__(self, columns, values):
        super().__init__(zip(columns, values))
        self._values = values

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def hybrid_row(cursor):
    # PostgreSQL commands such as CREATE TABLE and INSERT have no result
    # columns. Preserve psycopg's normal tuple handling for those commands.
    if cursor.description is None:
        return tuple_row(cursor)
    columns = [column.name for column in cursor.description]
    return lambda values: HybridRow(columns, values)


class PostgresConnection:
    """Expose the subset of sqlite3.Connection used in app.py."""

    is_postgres = True

    def __init__(self, url):
        self.connection = psycopg.connect(url, row_factory=hybrid_row)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self.connection.commit()
            else:
                self.connection.rollback()
        finally:
            self.connection.close()

    @staticmethod
    def _sql(query):
        query = query.strip().rstrip(';')
        # The app's SQL only uses double quotes for SQLite string literals.
        query = re.sub(r'"([^"]*)"', r"'\1'", query)
        query = query.replace('?', '%s')

        ignore = re.match(r'INSERT\s+OR\s+IGNORE\s+INTO\s+', query, re.IGNORECASE)
        if ignore:
            query = re.sub(r'INSERT\s+OR\s+IGNORE\s+INTO\s+', 'INSERT INTO ', query, count=1, flags=re.IGNORECASE)
            return query + ' ON CONFLICT DO NOTHING'

        replace = re.match(r'INSERT\s+OR\s+REPLACE\s+INTO\s+(\w+)(?:\s*\(([^)]*)\))?\s+', query, re.IGNORECASE)
        if replace:
            table, explicit_columns = replace.groups()
            implicit_columns = {
                'cursors': (['exam_id', 'cursor_usn'], ['exam_id']),
                'hardware_active_exam': (['singleton', 'exam_id'], ['singleton']),
                'program_cycle_state': (['exam_id', 'cycle'], ['exam_id']),
                'pending_reallocations': (['exam_id', 'usn', 'old_program'], ['exam_id', 'usn']),
            }
            conflict_keys = {
                'cursors': ['exam_id'],
                'hardware_active_exam': ['singleton'],
                'program_cycle_state': ['exam_id'],
                'pending_reallocations': ['exam_id', 'usn'],
            }
            if explicit_columns:
                columns = [item.strip() for item in explicit_columns.split(',')]
                conflict_columns = conflict_keys[table.lower()]
            else:
                columns, conflict_columns = implicit_columns[table.lower()]
            query = re.sub(r'INSERT\s+OR\s+REPLACE\s+INTO\s+', 'INSERT INTO ', query, count=1, flags=re.IGNORECASE)
            updates = ', '.join(f'{column}=EXCLUDED.{column}' for column in columns)
            target = ', '.join(conflict_columns)
            return query + f' ON CONFLICT ({target}) DO UPDATE SET {updates}'

        return query

    def execute(self, query, params=()):
        return self.connection.execute(self._sql(query), params)

    def executemany(self, query, rows):
        return self.connection.cursor().executemany(self._sql(query), rows)

    def executescript(self, script):
        cursor = None
        for statement in script.split(';'):
            if statement.strip():
                cursor = self.execute(statement)
        return cursor


INTEGRITY_ERRORS = (psycopg.IntegrityError,)
