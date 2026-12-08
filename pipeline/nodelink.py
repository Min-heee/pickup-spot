"""표준노드링크(ITS 국가교통정보센터)를 넣어요: 링크 → 도로(road_links), 노드 → 교차로(hazard_points).

실행:
    .venv/bin/python -m pipeline.nodelink data/raw/nodelink/extracted 2026-12-01

순서:
1. ogr2ogr로 SHP 원본을 임시 표(nodelink_*_raw)에 넣어요. 좌표계도 여기서 바꿔요.
   (원본은 우리나라 평면 좌표 ITRF2000 중부원점 → 위도·경도 EPSG:4326)
2. 링크 → road_links
3. 노드마다 몇 갈래 도로가 만나는지 세고, clean.clean_intersection 규칙으로 교차로를 골라요
4. 교차로의 시군구는 가장 가까운 소화전 기준으로 채워요 (load.copy_hazards)
5. 다 넣으면 임시 표는 지워요 (DB 용량 절약)
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from psycopg.rows import dict_row

from app.db import DATABASE_URL, connect
from pipeline import clean
from pipeline.load import apply_schema, copy_hazards, rebuild_coverage, record_run

RAW_TABLES = {"MOCT_NODE.shp": ("nodelink_nodes_raw", "POINT"),
              "MOCT_LINK.shp": ("nodelink_links_raw", "PROMOTE_TO_MULTI")}


def load_raw(shp_dir: Path) -> None:
    for shp, (table, geom_type) in RAW_TABLES.items():
        path = shp_dir / shp
        if not path.exists():
            raise SystemExit(f"{path} 가 없어요. NODELINKDATA.zip을 풀어 둔 폴더를 알려 주세요.")
        subprocess.run([
            "ogr2ogr", "-f", "PostgreSQL", f"PG:{DATABASE_URL}", str(path),
            "-oo", "ENCODING=CP949",           # 속성(도로 이름 등)이 옛 한글 인코딩이에요
            "-nln", table, "-overwrite",
            "-t_srs", "EPSG:4326",              # 평면 좌표 → 위도·경도
            "-nlt", geom_type,
            "-lco", "GEOMETRY_NAME=geom", "-lco", "SPATIAL_INDEX=NONE", "-lco", "PRECISION=NO",
            "--config", "PG_USE_COPY", "YES",
        ], check=True, env={**os.environ, "PGCLIENTENCODING": "UTF8"})


BUILD_ROAD_LINKS = """
truncate road_links;
insert into road_links (link_id, f_node, t_node, road_rank, road_type, road_name, lanes, max_spd, geom, length_m)
select link_id, f_node, t_node, road_rank, road_type,
       nullif(nullif(trim(road_name), ''), '-'),
       lanes, nullif(max_spd, 0),
       ST_GeometryN(geom, 1)::geography,           -- 원본은 모두 한 조각이라 첫 조각만 써요
       ST_Length(ST_GeometryN(geom, 1)::geography)
from nodelink_links_raw;
"""

# 노드마다: 이어진 서로 다른 노드 수(갈래), 가장 넓은 링크의 차로 수, 붙은 도로 등급들
NODE_ROWS = """
with ends as (
  select f_node as node_id, t_node as other, lanes, road_rank from nodelink_links_raw
  union all
  select t_node, f_node, lanes, road_rank from nodelink_links_raw
), agg as (
  select node_id, count(distinct other) as neighbors, max(lanes) as max_lanes,
         array_agg(distinct road_rank) as ranks
  from ends group by node_id
)
select n.node_id, n.node_type, n.node_name, ST_X(n.geom) as lon, ST_Y(n.geom) as lat,
       coalesce(a.neighbors, 0) as neighbors, a.max_lanes, a.ranks
from nodelink_nodes_raw n left join agg a using (node_id)
"""


def intersections(rows, data_date: date, counts: Counter, rejects: Counter):
    """노드를 한 줄씩 받아 교차로 Record 값만 내보내요. 버린 이유는 rejects에 세요."""
    for row in rows:
        counts["rows_in"] += 1
        out = clean.clean_intersection(row, data_date)
        if isinstance(out, str):
            rejects[out] += 1
        else:
            yield out.values


def main(argv: list[str]) -> None:
    if len(argv) != 2:
        raise SystemExit("사용법: python -m pipeline.nodelink <SHP 폴더> <기준일 YYYY-MM-DD>")
    shp_dir, data_date = Path(argv[0]), date.fromisoformat(argv[1])

    t0 = time.perf_counter()
    load_raw(shp_dir)
    print(f"원본 SHP → 임시 표 ({time.perf_counter() - t0:.0f}초)")

    # 읽는 연결과 쓰는 연결을 나눠요: 노드를 서버에서 조금씩(1만 개씩) 읽으면서 바로 COPY로 써요
    with connect() as conn, connect() as read_conn:
        apply_schema(conn)

        started = datetime.now(timezone.utc)
        with conn.transaction():
            conn.execute(BUILD_ROAD_LINKS)
            n_links = conn.execute("select count(*) from road_links").fetchone()[0]
            with conn.cursor() as cur:
                record_run(cur, "nodelink_links", started, n_links, n_links, Counter(), Counter())
        print(f"[도로] 링크 {n_links:,}개 ({time.perf_counter() - t0:.0f}초)")

        started = datetime.now(timezone.utc)
        counts: Counter[str] = Counter()
        rejects: Counter[str] = Counter()
        fixes: Counter[str] = Counter()
        with read_conn.cursor(name="node_rows", row_factory=dict_row) as rows, \
                conn.transaction(), conn.cursor() as cur:
            rows.itersize = 10_000
            rows.execute(NODE_ROWS)
            cur.execute("delete from hazard_points where source = 'nodelink'")
            loaded = copy_hazards(cur, intersections(rows, data_date, counts, rejects), fixes, rejects)
            record_run(cur, "nodelink_nodes", started, counts["rows_in"], loaded, rejects, fixes)
        read_conn.commit()
        print(f"[교차로] 노드 {counts['rows_in']:,} → 교차로 {loaded:,} ({time.perf_counter() - t0:.0f}초)")
        print(f"    버림: {dict(rejects)}")
        print(f"    고침: {dict(fixes)}")

        n_areas = rebuild_coverage(conn)
        conn.execute("drop table nodelink_nodes_raw; drop table nodelink_links_raw")
        conn.execute("analyze road_links; analyze hazard_points; analyze coverage")
        conn.commit()
        print(f"신뢰도 표: 시군구 {n_areas}곳, 임시 표 지움 ({time.perf_counter() - t0:.0f}초)")


if __name__ == "__main__":
    main(sys.argv[1:])
