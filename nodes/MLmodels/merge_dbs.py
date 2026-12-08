"""Merge several CrowdSieve snapshots into one database with the same schema (data/*.db -> data/merged.db).

The snapshots overlap in time, so the same row can be in several files. Every table is copied without
any filtering, and each row is kept once per primary key (id for alerts and decisions). When a row is
in several snapshots, the copy from the most recent snapshot is kept (it may have been updated since).

Merging loses which period each file covered, so it is written to a CSV (db,start,end): the format of
build_dataset.py --coverage-csv. start/end = first and last date among alerts.start_at and
decisions.created_at of the file (the same estimate as build_dataset.py).

Usage (from the repository root, venv activated):
    python nodes/MLmodels/merge_dbs.py
    python nodes/MLmodels/merge_dbs.py --data-dir data --pattern "crowdsieve*.db" --output data/merged.db
"""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]


def read_only_uri(path: Path) -> str:
    return path.resolve().as_uri() + "?mode=ro"


def parse_dates(series):
    """Same parsing as build_dataset.py."""
    return pd.to_datetime(series, utc=True, errors="coerce", format="mixed")


def table_columns(con, schema: str, table: str) -> list[str]:
    return [row[1] for row in con.execute(f'PRAGMA {schema}.table_info("{table}")')]


def primary_key(con, schema: str, table: str) -> list[str]:
    rows = [row for row in con.execute(f'PRAGMA {schema}.table_info("{table}")') if row[5] > 0]
    return [row[1] for row in sorted(rows, key=lambda row: row[5])]


def estimate_coverage(db_path: Path):
    """(first, last) date among alerts.start_at and decisions.created_at, or None (as build_dataset.py)."""
    dates = []
    with closing(sqlite3.connect(read_only_uri(db_path), uri=True)) as conn:
        for table, column in (("alerts", "start_at"), ("decisions", "created_at")):
            if column in table_columns(conn, "main", table):
                values = pd.read_sql_query(f'SELECT "{column}" FROM "{table}"', conn)[column]
                dates.append(parse_dates(values).dropna())
    dates = pd.concat(dates) if dates else pd.Series(dtype="datetime64[ns, UTC]")
    if dates.empty:
        return None
    return dates.min(), dates.max()


def merge(db_paths: list[Path], output: Path) -> dict:
    """Copy all the tables of db_paths (oldest first) into output. Returns counts per table."""
    tmp = output.with_name(output.name + ".tmp")  # renamed at the end: no half-written output on error
    if tmp.exists():
        tmp.unlink()
    con = sqlite3.connect(tmp.resolve().as_uri() + "?mode=rwc", uri=True)

    # Schema of the most recent snapshot: tables now, indexes after the data (faster)
    con.execute("ATTACH ? AS src", (read_only_uri(db_paths[-1]),))
    schema = con.execute(
        "SELECT type, name, sql FROM src.sqlite_master "
        "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY type DESC, name"
    ).fetchall()
    con.execute("DETACH src")
    tables = [name for kind, name, _ in schema if kind == "table"]
    for kind, _, sql in schema:
        if kind == "table":
            con.execute(sql)
    con.commit()

    counts = {t: {"read": 0, "overlap": 0, "id_conflicts": 0, "missing_columns": set()} for t in tables}
    for path in db_paths:
        con.execute("ATTACH ? AS src", (read_only_uri(path),))
        for table in tables:
            src_columns = table_columns(con, "src", table)
            if not src_columns:  # table absent from this snapshot
                continue
            columns = [c for c in table_columns(con, "main", table) if c in src_columns]
            counts[table]["missing_columns"].update(c for c in src_columns if c not in columns)
            column_list = ", ".join(f'"{c}"' for c in columns)
            c = counts[table]
            c["read"] += con.execute(f'SELECT count(*) FROM src."{table}"').fetchone()[0]

            key = primary_key(con, "main", table)
            if key and all(k in columns for k in key):
                # Rows already copied from an older snapshot are replaced by this (more recent) one
                on = " AND ".join(f's."{k}" = m."{k}"' for k in key)
                c["overlap"] += con.execute(
                    f'SELECT count(*) FROM src."{table}" s JOIN main."{table}" m ON {on}').fetchone()[0]
                if "uuid" in columns:
                    # Same id but another uuid: the ids would not mean the same row in both files
                    c["id_conflicts"] += con.execute(
                        f'SELECT count(*) FROM src."{table}" s JOIN main."{table}" m ON {on} '
                        "WHERE s.uuid IS NOT m.uuid").fetchone()[0]
                con.execute(f'INSERT OR REPLACE INTO main."{table}" ({column_list}) '
                            f'SELECT {column_list} FROM src."{table}"')
            else:
                # No primary key: only rows identical in every column are dropped
                con.execute(f'INSERT INTO main."{table}" ({column_list}) '
                            f'SELECT {column_list} FROM src."{table}" '
                            f'EXCEPT SELECT {column_list} FROM main."{table}"')
            con.commit()
        con.execute("DETACH src")

    for kind, _, sql in schema:
        if kind != "table":
            con.execute(sql)
    con.commit()
    for table in tables:
        counts[table]["kept"] = con.execute(f'SELECT count(*) FROM main."{table}"').fetchone()[0]
    con.close()
    os.replace(tmp, output)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data", help="folder with the snapshots")
    parser.add_argument("--pattern", default="*.db", help="file pattern of the snapshots")
    parser.add_argument("--output", type=Path, default=None, help="merged database (default: <data-dir>/merged.db)")
    parser.add_argument("--coverage", type=Path, default=None,
                        help="coverage CSV (default: <data-dir>/merged_coverage.csv)")
    args = parser.parse_args()
    output = (args.output or args.data_dir / "merged.db").resolve()
    coverage_path = args.coverage or args.data_dir / "merged_coverage.csv"

    # The output itself matches *.db: never read it as a snapshot
    db_paths = sorted(p for p in args.data_dir.glob(args.pattern)
                      if p.is_file() and p.resolve() not in (output, output.with_name(output.name + ".tmp")))
    if not db_paths:
        raise SystemExit(f"No database matching {args.pattern!r} in {args.data_dir}")

    # Oldest snapshot first (by its last date), so that the most recent copy of a row wins
    coverage = {p: estimate_coverage(p) for p in db_paths}
    db_paths.sort(key=lambda p: (coverage[p] is not None, coverage[p][1] if coverage[p] else None, p.name))
    print(f"Snapshots ({len(db_paths)}, oldest first):")
    for p in db_paths:
        print(f"  {p.name}{'' if coverage[p] else '  (no date: coverage unknown)'}")

    counts = merge(db_paths, output)
    pd.DataFrame(
        [{"db": p.name, "start": coverage[p][0].isoformat(), "end": coverage[p][1].isoformat()}
         for p in db_paths if coverage[p]]
    ).to_csv(coverage_path, index=False)

    print("Tables (rows read in all snapshots -> rows kept):")
    for table, c in counts.items():
        line = f"  {table:20} {c['read']:>10,} -> {c['kept']:>10,}  (same key in an older snapshot: {c['overlap']:,})"
        if c["id_conflicts"]:
            line += f"  WARNING: {c['id_conflicts']:,} with the same id but another uuid"
        if c["missing_columns"]:
            line += f"  columns not in the newest schema, dropped: {', '.join(sorted(c['missing_columns']))}"
        print(line)
    print(f"Written to {output} and {coverage_path}")


if __name__ == "__main__":
    main()
