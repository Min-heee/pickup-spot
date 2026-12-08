"""서버의 시작점이에요. uvicorn이 이 파일의 `app`을 찾아서 실행해요."""

import json
from collections import Counter, defaultdict
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

from app.coverage import KIND_LABELS, MESSAGES, REQUIRED_KINDS, reliability
from app.db import connect
from app.geo import parse_bbox
from app.recommend import load_candidates, recommend
from pipeline.clean import INCHEON_OLD_SIGUNGU, normalize_sido, sigungu_key

app = FastAPI(
    title="픽업스팟 (가칭)",
    description="데리러 갈 때 합법적이고 안전하게 태울 수 있는 지점을 추천하는 서버예요.",
    version="0.1.0",
)


@app.get("/health")
def health() -> dict[str, str]:
    """서버가 살아 있는지 확인해요. DB는 보지 않아요."""
    return {"status": "ok"}


@app.get("/health/db")
def health_db() -> dict[str, str]:
    """DB에 접속되는지, 위치 기능(PostGIS)이 켜져 있는지 확인해요."""
    try:
        with connect() as conn:
            postgres = conn.execute("SHOW server_version").fetchone()[0]
            postgis = conn.execute("SELECT postgis_lib_version()").fetchone()[0]
            # PostGIS가 진짜 계산을 하는지도 한 번 확인해요:
            # 강남역과 역삼역 사이 거리(m)를 구해 봐요. 약 800m가 나와야 해요.
            meters = conn.execute(
                """
                SELECT ST_Distance(
                    ST_SetSRID(ST_MakePoint(127.0276, 37.4979), 4326)::geography,
                    ST_SetSRID(ST_MakePoint(127.0364, 37.5006), 4326)::geography
                )
                """
            ).fetchone()[0]
    except Exception as e:  # DB가 꺼져 있거나 주소가 틀리면 여기로 와요
        # 503 = "서버는 살아 있지만 지금 일을 할 수 없어요"
        raise HTTPException(status_code=503, detail=f"DB 접속 실패: {type(e).__name__}") from e
    return {
        "status": "ok",
        "postgres": postgres,
        "postgis": postgis,
        "gangnam_to_yeoksam_m": f"{meters:.0f}",
    }


def _db_unavailable(e: Exception) -> HTTPException:
    return HTTPException(status_code=503, detail=f"DB 접속 실패: {type(e).__name__}")


def _kind_item(kind: str, **extra) -> dict:
    return {"kind": kind, "label": KIND_LABELS.get(kind, kind), **extra}


@app.get("/api/coverage")
def get_coverage(
    sido: str = Query(..., examples=["서울특별시"]),
    sigungu: str = Query(..., examples=["강남구"]),
) -> dict:
    """한 시군구의 데이터 현황과 신뢰도를 알려줘요.

    옛 이름이나 줄임말도 받아요. 예: 광주광역시 → 전남광주통합특별시, 창원시 의창구 → 창원시
    """
    sido_n = normalize_sido(sido)
    if not sido_n:
        raise HTTPException(status_code=422, detail=f"모르는 시도예요: {sido}")
    sigungu_n = sigungu_key(sido_n, sigungu)
    if not sigungu_n:
        raise HTTPException(status_code=422, detail=f"시군구 이름을 알 수 없어요: {sigungu}")

    try:
        with connect() as conn:
            report = _area_report(conn, sido_n, sigungu_n)
    except psycopg.OperationalError as e:
        raise _db_unavailable(e) from e

    if report is None:
        if sido_n == "인천광역시" and sigungu_n in INCHEON_OLD_SIGUNGU:
            raise HTTPException(
                status_code=404,
                detail=f"인천 {sigungu_n}는 2026-07-01에 {INCHEON_OLD_SIGUNGU[sigungu_n]}(으)로 바뀌었어요",
            )
        raise HTTPException(status_code=404, detail=f"데이터가 하나도 없는 지역이에요: {sido_n} {sigungu_n}")
    return report


def _area_report(conn: psycopg.Connection, sido: str, sigungu: str) -> dict | None:
    """한 시군구의 신뢰도와 데이터 현황. 데이터가 하나도 없으면 None."""
    rows = conn.execute(
        "select kind, row_count, latest_date from coverage where sido = %s and sigungu = %s",
        (sido, sigungu),
    ).fetchall()
    if not rows:
        return None
    loaded_kinds = {r[0] for r in conn.execute("select distinct kind from coverage")}

    counts = {kind: n for kind, n, _ in rows}
    level, missing = reliability(counts)
    return {
        "sido": sido,
        "sigungu": sigungu,
        "reliability": level,
        "message": MESSAGES[level],
        "missing": [
            # 전국에 아직 안 넣은 데이터와, 이 지역만 자료가 없는 데이터를 구분해요
            _kind_item(k, reason="이 지역 자료 없음" if k in loaded_kinds else "아직 넣지 않음 (전국)")
            for k in missing
        ],
        "datasets": [
            _kind_item(kind, count=n, latest_date=latest)
            for kind, n, latest in sorted(rows, key=lambda r: r[0])
        ],
    }


@app.get("/api/coverage/summary")
def coverage_summary() -> dict:
    """전국 시군구의 데이터 현황을 한눈에 봐요."""
    try:
        with connect() as conn:
            rows = conn.execute("select sido, sigungu, kind, row_count from coverage").fetchall()
    except psycopg.OperationalError as e:
        raise _db_unavailable(e) from e

    by_area: dict[tuple[str, str], dict[str, int]] = defaultdict(dict)
    rows_by_kind: Counter[str] = Counter()
    for sido, sigungu, kind, n in rows:
        by_area[(sido, sigungu)][kind] = n
        rows_by_kind[kind] += n

    levels = Counter(reliability(counts)[0] for counts in by_area.values())
    kinds = list(REQUIRED_KINDS) + sorted(k for k in rows_by_kind if k not in REQUIRED_KINDS)
    return {
        "areas": len(by_area),
        "by_reliability": {lv: levels.get(lv, 0) for lv in ("높음", "보통", "낮음")},
        "by_kind": [
            _kind_item(
                k,
                required=k in REQUIRED_KINDS,
                areas_with_data=sum(1 for c in by_area.values() if c.get(k, 0) > 0),
                rows=rows_by_kind.get(k, 0),
            )
            for k in kinds
        ],
    }


NOTICE = "앱은 참고용이에요. 현장의 표지판과 노면 표시(황색 실선 등)가 앱보다 우선이에요."

# 좌표가 속한 시군구: 가장 가까운 소화전의 시군구를 써요 (주소가 있는 데이터와 96.6~98.7% 일치, 데이터조사.md 문제 13)
AREA_OF_POINT_SQL = """
select sido, sigungu from hazard_points
where kind = 'hydrant'
order by geom <-> ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography
limit 1
"""


@app.get("/api/recommend")
def get_recommend(
    lat: float = Query(..., ge=33, le=39, description="만날 곳 위도", examples=[37.4979]),
    lng: float = Query(..., ge=124, le=132, description="만날 곳 경도", examples=[127.0276]),
    mode: str = Query("person_first", pattern="^(person_first|car_first)$",
                      description="person_first = 사람이 먼저 기다려요, car_first = 차가 먼저 기다려요"),
) -> dict:
    """만날 곳 주변에서 차가 잠깐 서서 태울 수 있는 길가 1~3곳을 이유와 함께 추천해요."""
    if mode == "car_first":
        raise HTTPException(status_code=501, detail="'차가 먼저' 모드(주차장 추천)는 4단계에서 만들어요")
    try:
        with connect() as conn:
            cands = load_candidates(conn, lat, lng)
            area_row = conn.execute(AREA_OF_POINT_SQL, (lng, lat)).fetchone()
            area = _area_report(conn, *area_row) if area_row else None
    except psycopg.OperationalError as e:
        raise _db_unavailable(e) from e

    if area is not None:
        area.pop("datasets")  # 추천 화면엔 신뢰도와 빠진 데이터만 있으면 돼요
    return {
        "mode": mode,
        "meeting_point": {"lat": lat, "lng": lng},
        "area": area,
        **recommend(cands),
        "notice": NOTICE,
    }


MAX_FEATURES = 5000
ENVELOPE = "ST_MakeEnvelope(%s, %s, %s, %s, 4326)"


def _bbox_or_422(bbox: str) -> tuple[float, float, float, float]:
    try:
        return parse_bbox(bbox)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


def _hazard_name(kind: str, attrs: dict) -> str | None:
    return attrs.get("name") or attrs.get("place") or attrs.get("facility") or attrs.get("detail")


@app.get("/api/hazards")
def get_hazards(bbox: str = Query(..., examples=["127.024,37.495,127.031,37.500"])) -> dict:
    """지도 화면 범위 안의 피할 곳을 GeoJSON으로 돌려줘요. 반경(m)도 함께 줘요."""
    west, south, east, north = _bbox_or_422(bbox)
    try:
        with connect() as conn:
            rows = conn.execute(
                f"""select kind, ST_X(geom::geometry), ST_Y(geom::geometry), radius_m, sigungu, attrs
                    from hazard_points
                    where geom && {ENVELOPE}::geography
                    limit %s""",
                (west, south, east, north, MAX_FEATURES + 1),
            ).fetchall()
    except psycopg.OperationalError as e:
        raise _db_unavailable(e) from e
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "kind": kind, "label": KIND_LABELS.get(kind, kind), "radius_m": radius,
                "sigungu": sigungu, "name": _hazard_name(kind, attrs),
            },
        }
        for kind, lon, lat, radius, sigungu, attrs in rows[:MAX_FEATURES]
    ]
    return {"type": "FeatureCollection", "truncated": len(rows) > MAX_FEATURES, "features": features}


@app.get("/debug/roads", include_in_schema=False)
def debug_roads(bbox: str) -> dict:
    """확인용: 지도 범위 안의 도로(표준노드링크 링크)."""
    west, south, east, north = _bbox_or_422(bbox)
    try:
        with connect() as conn:
            rows = conn.execute(
                f"""select link_id, road_rank, road_type, road_name, lanes, ST_AsGeoJSON(geom, 6)
                    from road_links
                    where geom && {ENVELOPE}::geography
                    limit %s""",
                (west, south, east, north, MAX_FEATURES + 1),
            ).fetchall()
    except psycopg.OperationalError as e:
        raise _db_unavailable(e) from e
    features = [
        {
            "type": "Feature",
            "geometry": json.loads(geom),
            "properties": {"link_id": link_id, "road_rank": rank, "road_type": rtype,
                           "road_name": name, "lanes": lanes},
        }
        for link_id, rank, rtype, name, lanes, geom in rows[:MAX_FEATURES]
    ]
    return {"type": "FeatureCollection", "truncated": len(rows) > MAX_FEATURES, "features": features}


DEBUG_MAP = Path(__file__).parent / "static" / "debug_map.html"


@app.get("/debug/map", response_class=HTMLResponse, include_in_schema=False)
def debug_map() -> str:
    """확인용 지도: 도로와 피할 곳을 실제 반경 그대로 그려요."""
    return DEBUG_MAP.read_text(encoding="utf-8")
