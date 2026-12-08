"""실제 전국 데이터로 하는 추천 테스트 (3단계 성공 기준).

DB에 접속할 수 없거나 도로 데이터가 없으면 건너뛰어요.
겹침 검사는 추천 코드와 따로 쓴 SQL로 다시 재요. 같은 코드로 재면 같은 실수를 못 찾으니까요.
"""

import itertools
import time

import psycopg
import pytest

from app.db import connect
from app.geo import distance_m
from app.main import get_recommend
from app.recommend import (
    CHILD_HARD_M, CHILD_WARN_M, LOOKUP_M, MAX_SPEED_KMH, MIN_GAP_M, NO_CROSSWALK_EXTRA_M, SEARCH_M,
    lateral_margin,
)

# 전국 여러 도시의 만날 곳 (역·시청·번화가)
PLACES = {
    "서울 강남역": (37.4979, 127.0276),
    "서울시청": (37.5663, 126.9779),
    "서울 홍대입구역": (37.5572, 126.9245),
    "서울 잠실역": (37.5133, 127.1001),
    "부산 서면": (35.1578, 129.0600),
    "대구 동성로": (35.8690, 128.5950),
    "광주 금남로": (35.1497, 126.9150),
    "대전역": (36.3324, 127.4346),
    "수원역": (37.2659, 127.0000),
    "춘천 명동": (37.8807, 127.7280),
    "전주 한옥마을": (35.8151, 127.1530),
    "제주시청": (33.4996, 126.5312),
}
NO_ROAD_PLACE = (33.3617, 126.5292)  # 한라산 백록담: 200m 안에 도로가 없어요

# 추천 지점에서 (반경 + 여유 폭) 안에 있는 피할 곳. 0건이어야 해요
# 반경: 어린이보호구역은 100m, 횡단보도 자료가 없는 시군구의 교차로는 14m를 더해요
OVERLAP_SQL = """
with s as (select ST_SetSRID(ST_MakePoint(%(lng)s, %(lat)s), 4326)::geography as g),
     crosswalk_areas as (select sido, sigungu from coverage where kind = 'crosswalk')
select h.kind, h.source_ref, round(ST_Distance(h.geom, s.g)::numeric, 1) as d, h.radius_m
from hazard_points h, s
where ST_DWithin(h.geom, s.g, 400)
  and ST_Distance(h.geom, s.g) < %(margin)s + case
        when h.kind = 'child_zone' then %(child)s
        when h.kind = 'intersection' and (h.sido, h.sigungu) not in (select sido, sigungu from crosswalk_areas)
            then h.radius_m + %(extra)s
        else h.radius_m end
"""


@pytest.fixture(scope="module")
def conn():
    try:
        c = connect()
    except psycopg.OperationalError:
        pytest.skip("DB에 접속할 수 없어서 건너뛰어요")
    with c:
        if c.execute("select count(*) from road_links").fetchone()[0] == 0:
            pytest.skip("도로 데이터(road_links)가 없어서 건너뛰어요")
        yield c


@pytest.fixture(scope="module")
def results(conn):
    get_recommend(lat=37.4979, lng=127.0276, mode="person_first")  # 첫 호출은 DB 캐시를 데우느라 느려서 빼요
    out = {}
    for name, (lat, lng) in PLACES.items():
        t = time.perf_counter()
        res = get_recommend(lat=lat, lng=lng, mode="person_first")
        out[name] = (res, time.perf_counter() - t)
    return out


@pytest.mark.parametrize("name", PLACES)
def test_no_overlap_with_hazards(conn, results, name):
    """성공 기준: 추천 지점이 데이터상 피할 곳과 겹치는 건수 0건."""
    res, _ = results[name]
    for s in res["spots"]:
        params = {"lat": s["lat"], "lng": s["lng"], "child": CHILD_HARD_M, "extra": NO_CROSSWALK_EXTRA_M,
                  "margin": lateral_margin(s["lanes"])}
        overlaps = conn.execute(OVERLAP_SQL, params).fetchall()
        assert overlaps == [], f"{name} {s['rank']}번 자리가 피할 곳과 겹쳐요: {overlaps}"


@pytest.mark.parametrize("name", PLACES)
def test_spots_are_near_and_apart(results, name):
    res, _ = results[name]
    spots = res["spots"]
    lat, lng = PLACES[name]
    assert 1 <= len(spots) <= 3, f"{name}: 추천이 {len(spots)}곳이에요"
    assert [s["rank"] for s in spots] == list(range(1, len(spots) + 1))
    assert [s["score"] for s in spots] == sorted((s["score"] for s in spots), reverse=True)
    for s in spots:
        assert distance_m(lat, lng, s["lat"], s["lng"]) <= SEARCH_M + 1
        assert s["reason"] and s["walk_min"] >= 1
    for a, b in itertools.combinations(spots, 2):
        assert distance_m(a["lat"], a["lng"], b["lat"], b["lng"]) >= MIN_GAP_M - 0.5


@pytest.mark.parametrize("name", PLACES)
def test_spots_are_on_allowed_roads(conn, results, name):
    res, _ = results[name]
    for s in res["spots"]:
        rank, rtype, spd = conn.execute(
            "select road_rank, road_type, max_spd from road_links where link_id = %s", (s["link_id"],)
        ).fetchone()
        assert rank not in ("101", "102"), "고속도로에 추천했어요"
        assert rtype == "000", "다리·터널·고가·지하차도에 추천했어요"
        assert (spd or 0) < MAX_SPEED_KMH


@pytest.mark.parametrize("name", PLACES)
def test_area_and_notice(results, name):
    res, _ = results[name]
    assert res["area"]["reliability"] in ("높음", "보통", "낮음")
    assert "현장" in res["notice"]


def test_response_time_under_1s(results):
    """성공 기준: 추천 응답 1초 이내 (전국 데이터 기준)."""
    slow = {name: round(sec, 2) for name, (_, sec) in results.items() if sec >= 1.0}
    assert slow == {}


def test_no_road_suggests_car_first(conn):
    res = get_recommend(lat=NO_ROAD_PLACE[0], lng=NO_ROAD_PLACE[1], mode="person_first")
    assert res["spots"] == [] and res["suggest_mode"] == "car_first"
    assert res["stats"]["candidates"] == 0


def test_lookup_distance_covers_every_radius(conn):
    """피할 곳을 찾는 거리(LOOKUP_M)가 '가장 큰 반경 + 가장 넓은 길의 여유 폭'보다 커야 빠뜨리지 않아요."""
    max_radius = conn.execute(
        "select max(radius_m + case when kind = 'intersection' then %s else 0 end) "
        "from hazard_points where kind <> 'child_zone'", (NO_CROSSWALK_EXTRA_M,)
    ).fetchone()[0]
    max_lanes = conn.execute("select max(lanes) from road_links").fetchone()[0]
    assert max_radius + lateral_margin(max_lanes) <= LOOKUP_M
    assert CHILD_HARD_M + lateral_margin(max_lanes) <= CHILD_WARN_M
