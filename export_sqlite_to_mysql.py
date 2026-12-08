"""Export an existing SQLite shop database as a sensitive MySQL/MariaDB data script."""
import argparse
import json
import math
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.database_backup import SQLITE_TABLES, ORDERED_TABLES, create_sqlite_schema, schema, table_columns
from app.database import PRIMARY_KEYS

ROOT = Path(__file__).resolve().parent


def literal(value):
    if value is None:
        return 'NULL'
    if isinstance(value, str):
        return "CONVERT(X'" + value.encode('utf-8').hex() + "' USING utf8mb4)"
    if isinstance(value, int):
        if not -(2 ** 63) <= value < 2 ** 63:
            raise ValueError('A numeric value is outside the MySQL BIGINT range.')
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    raise ValueError('The SQLite database contains an unsupported value.')


def export(source_path, output_path):
    source_path = source_path.resolve(strict=True)
    output_path = output_path.resolve()
    if output_path == ROOT or ROOT in output_path.parents:
        raise ValueError('Save the sensitive export outside the repository.')
    if output_path == source_path:
        raise ValueError('The export must not overwrite the source database.')
    with sqlite3.connect(source_path.as_uri() + '?mode=ro', uri=True) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN')
        with sqlite3.connect(':memory:') as template:
            create_sqlite_schema(template)
            expected = schema(template)
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)] or schema(db) != expected:
            raise ValueError('The SQLite database is damaged or has an incompatible schema.')
        created = False
        complete = False
        try:
            with output_path.open('x', encoding='utf-8', newline='\n') as output:
                created = True
                output.write("-- Sensitive shop data. Import into the empty mysql_schema.sql tables.\n")
                output.write("SET SESSION sql_mode='STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION,NO_AUTO_VALUE_ON_ZERO';\nSTART TRANSACTION;\n")
                for table in SQLITE_TABLES:
                    columns = table_columns(db, table)
                    if table in ORDERED_TABLES:
                        columns.insert(0, 'rowid')
                    names = ','.join(f'`{name}`' for name in columns)
                    sqlite_names = ','.join(f'"{name}"' for name in columns)
                    cursor = db.execute(f'SELECT {sqlite_names} FROM "{table}"')
                    for row in cursor:
                        for column, value in zip(columns, row):
                            if column in PRIMARY_KEYS.get(table, ()) and value is None:
                                raise ValueError(f'Table {table} has a null primary key.')
                            indexed = column in PRIMARY_KEYS.get(table, ()) or (table == 'orders' and column in ('employee', 'campaign'))
                            if indexed and value is not None and (not isinstance(value, str) or len(value) > 255):
                                raise ValueError(f'Table {table} has an invalid or overlong indexed value.')
                        output.write(f"INSERT INTO `{table}` ({names}) VALUES ({','.join(literal(value) for value in row)});\n")
                output.write("DELETE FROM login_codes;\n")
                output.write("UPDATE pickup_response_tokens SET revoked=1;\n")
                result = json.dumps(dict(sent=0, failed=0, excluded=0, total=None, error_code='DATABASE_MIGRATED'))
                stamp = datetime.now(timezone.utc).isoformat()
                output.write(f"UPDATE notification_jobs SET status='skipped',updated_at={literal(stamp)},result={literal(result)} WHERE status IN ('queued','processing');\n")
                output.write("INSERT INTO settings (`key`,value) VALUES ('session_generation', UUID()) ON DUPLICATE KEY UPDATE value=UUID();\n")
                output.write(f"INSERT INTO audit VALUES ({literal(stamp)},'database_migration','migrate_database','SQLite data imported and sessions and pending notifications invalidated');\n")
                output.write("COMMIT;\n")
            complete = True
        finally:
            if created and not complete:
                output_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite', required=True, type=Path, help='Existing SQLite database or backup')
    parser.add_argument('--output', required=True, type=Path, help='New SQL file outside the repository')
    args = parser.parse_args()
    try:
        export(args.sqlite, args.output)
    except (OSError, sqlite3.Error, ValueError, UnicodeError) as error:
        print(f'Export failed: {error}', file=sys.stderr)
        return 1
    print('Export created. It contains sensitive data; protect it and remove it when no longer needed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
