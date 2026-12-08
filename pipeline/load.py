"""정제한 표준데이터를 PostGIS에 넣어요.

실행:
    .venv/bin/python -m pipeline.load              # 6종 모두
    .venv/bin/python -m pipeline.load hydrants     # 하나만

여러 번 실행해도 결과가 같아요. 넣기 전에 같은 데이터에서 온 행을 지우고 새로 넣어요.
한 데이터를 넣는 일은 트랜잭션 하나라서, 중간에 실패하면 이전 상태 그대로 남아요.
"""

from __future__ import annotations

import csv
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import psycopg

from app.db import connect
from pipeline import clean

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
SCHEMA = ROOT / "sql" / "schema.sql"

# 데이터 이름 → (넣을 테이블, 정제 함수)
DATASETS = {
    "cameras": ("hazard_points", clean.clean_camera),
    "crosswalks": ("hazard_points", clean.clean_crosswalk),
    "hydrants": ("hazard_points", clean.clean_hydrant),
    "child_zones": ("hazard_points", clean.clean_child_zone),
    "parking_lots": ("parking_lots", clean.clean_parking_lot),
    "no_parking_zones": ("no_parking_zones_raw", clean.clean_no_parking_zone),
}

COLUMNS = {
    "hazard_points": ("kind", "geom", "radius_m", "sido", "sigungu", "source", "source_ref", "attrs", "data_date"),
    "parking_lots": ("source_ref", "name", "owner_type", "lot_type", "geom", "sido", "sigungu", "address",
                     "spaces", "fee_type", "base_minutes", "base_fee", "extra_minutes", "extra_fee",
                     "hours", "attrs", "data_date"),
    "no_parking_zones_raw": ("sido", "sigungu", "sigungu_code", "road_name", "location_text", "direction_code",
                             "length_raw", "zone_type_code", "times", "holiday_allowed", "start_date",
                             "end_date", "agency", "data_date"),
}
JSON_COLUMNS = {"attrs", "hours", "times"}


def _csv_path(name: str) -> Path:
    files = sorted((RAW_DIR / name).glob("*.csv"))
    if not files:
        raise SystemExit(f"{RAW_DIR / name} 에 CSV가 없어요. scripts/fetch_standard.py로 먼저 받으세요.")
    return files[0]


def _to_copy_row(values: dict, columns: tuple[str, ...]) -> list:
    row = []
    for col in columns:
        if col == "geom":
            # PostGIS가 읽는 글자 모양: 경도(x) 먼저, 위도(y) 나중
            row.append(f"SRID=4326;POINT({values['lon']} {values['lat']})")
        elif col in JSON_COLUMNS:
            row.append(json.dumps(values[col], ensure_ascii=False))
        else:
            row.append(values[col])
    return row


def apply_schema(conn: psycopg.Connection) -> None:
    conn.execute(SCHEMA.read_text(encoding="utf-8"))
    conn.commit()


def load_dataset(conn: psycopg.Connection, name: str) -> dict:
    table, clean_fn = DATASETS[name]
    columns = COLUMNS[table]
    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()

    rows_in = 0
    rejects: Counter[str] = Counter()
    fixes: Counter[str] = Counter()
    records = []
    with _csv_path(name).open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            rows_in += 1
            out = clean_fn(row)
            if isinstance(out, str):
                rejects[out] += 1
                continue
            fixes.update(out.fixes)
            records.append(out.values)

    with conn.transaction(), conn.cursor() as cur:
        if table == "hazard_points":
            cur.execute("delete from hazard_points where source = %s", (name,))
        else:
            cur.execute(f"truncate {table}")
        # COPY: 한 줄씩 insert하는 것보다 훨씬 빠르게 한꺼번에 넣어요
        with cur.copy(f"copy {table} ({', '.join(columns)}) from stdin") as copy:
            for values in records:
                copy.write_row(_to_copy_row(values, columns))
        cur.execute(
            """insert into pipeline_runs
                 (dataset, started_at, finished_at, rows_in, rows_loaded, rows_rejected, reject_reasons, fixes)
               values (%s, %s, now(), %s, %s, %s, %s, %s)""",
            (name, started, rows_in, len(records), sum(rejects.values()),
             json.dumps(rejects, ensure_ascii=False), json.dumps(fixes, ensure_ascii=False)),
        )

    return {
        "dataset": name, "rows_in": rows_in, "loaded": len(records),
        "rejects": dict(rejects), "fixes": dict(fixes), "seconds": round(time.perf_counter() - t0, 1),
    }


REBUILD_COVERAGE = """
truncate coverage;
insert into coverage (sido, sigungu, kind, row_count, latest_date)
select sido, sigungu, kind, count(*), max(data_date) from hazard_points group by sido, sigungu, kind
union all
select sido, sigungu, 'parking_lot', count(*), max(data_date) from parking_lots group by sido, sigungu
union all
select sido, sigungu, 'no_parking_zone', count(*), max(data_date) from no_parking_zones_raw group by sido, sigungu;
"""


def rebuild_coverage(conn: psycopg.Connection) -> int:
    with conn.transaction():
        conn.execute(REBUILD_COVERAGE)
    return conn.execute("select count(distinct (sido, sigungu)) from coverage").fetchone()[0]


def main(argv: list[str]) -> None:
    names = argv or list(DATASETS)
    unknown = [n for n in names if n not in DATASETS]
    if unknown:
        raise SystemExit(f"모르는 데이터: {unknown}. 고를 수 있는 것: {list(DATASETS)}")

    with connect() as conn:
        apply_schema(conn)
        for name in names:
            r = load_dataset(conn, name)
            print(f"[{r['dataset']}] 원본 {r['rows_in']:,} → 넣음 {r['loaded']:,} ({r['seconds']}초)")
            if r["rejects"]:
                print(f"    버림: {r['rejects']}")
            if r["fixes"]:
                print(f"    고침: {r['fixes']}")
        n_areas = rebuild_coverage(conn)
        conn.execute("analyze hazard_points; analyze parking_lots; analyze no_parking_zones_raw; analyze coverage")
        conn.commit()
        print(f"신뢰도 표: 시군구 {n_areas}곳")


if __name__ == "__main__":
    main(sys.argv[1:])
