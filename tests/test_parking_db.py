"""실제 전국 주차장 자료로 하는 '차가 먼저' 테스트 (4단계).

DB에 접속할 수 없거나 주차장 자료가 없으면 건너뛰어요.
후보 수와 거리는 추천 코드와 따로 쓴 SQL·계산으로 다시 재요.
"""

import itertools
from datetime import datetime, timedelta

import psycopg
import pytest

from app.db import connect
from app.geo import distance_m
from app.main import get_recommend
from app.parking import KST, NO_LOT_MESSAGE, SAME_LOT_M, SEARCH_M, TOP_N, WAIT_MIN

PLACES = {
    "서울 강남역": (37.4979, 127.0276),
    "서울역": (37.5547, 126.9707),
    "부산역": (35.1151, 129.0422),
    "부산 서면": (35.1578, 129.0600),
    "대구 동성로": (35.8690, 128.5950),
    "광주 금남로": (35.1497, 126.9150),
    "대전역": (36.3326, 127.4342),
    "수원역": (37.2664, 127.0001),
    "청주시청": (36.6424, 127.4890),
    "전주시청": (35.8242, 127.1480),
    "춘천 명동": (37.8807, 127.7280),
    "제주시청": (33.4996, 126.5312),
}
TIMES = {
    "평일 저녁": (datetime(2026, 12, 9, 19, 30, tzinfo=KST), "평일"),
    "평일 새벽": (datetime(2026, 12, 10, 3, 0, tzinfo=KST), "평일"),
    "토요일 낮": (datetime(2026, 12, 12, 14, 0, tzinfo=KST), "토요일"),
    "성탄절": (datetime(2026, 12, 25, 12, 0, tzinfo=KST), "공휴일"),
}
NO_LOT_PLACE = (33.3617, 126.5292)  # 한라산 백록담

COUNT_SQL = """
select count(*) from parking_lots
where ST_DWithin(geom, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)
"""


@pytest.fixture(scope="module")
def conn():
    try:
        c = connect()
    except psycopg.OperationalError:
        pytest.skip("DB에 접속할 수 없어서 건너뛰어요")
    with c:
        if c.execute("select count(*) from parking_lots").fetchone()[0] == 0:
            pytest.skip("주차장 자료(parking_lots)가 없어서 건너뛰어요")
        yield c


@pytest.fixture(scope="module")
def results(conn):
    out = {}
    for (name, (lat, lng)), (tname, (when, _)) in itertools.product(PLACES.items(), TIMES.items()):
        out[name, tname] = get_recommend(lat=lat, lng=lng, mode="car_first", at=when)
    return out


CASES = list(itertools.product(PLACES, TIMES))


@pytest.mark.parametrize("name, tname", CASES)
def test_spots_stay_open_while_car_waits(results, name, tname):
    """추천한 주차장은 그 시각에 열려 있고, 적어도 30분은 더 열려 있어야 해요."""
    when, _ = TIMES[tname]
    for s in results[name, tname]["spots"]:
        assert datetime.fromisoformat(s["closes_at"]) - when >= timedelta(minutes=WAIT_MIN), s["name"]


@pytest.mark.parametrize("name, tname", CASES)
def test_spots_within_search_radius(results, name, tname):
    lat, lng = PLACES[name]
    for s in results[name, tname]["spots"]:
        assert distance_m(lat, lng, s["lat"], s["lng"]) <= SEARCH_M + 1, s["name"]


@pytest.mark.parametrize("name", PLACES)
def test_candidate_count_matches_independent_sql(conn, results, name):
    lat, lng = PLACES[name]
    expected = conn.execute(COUNT_SQL, (lng, lat, SEARCH_M)).fetchone()[0]
    for tname in TIMES:
        assert results[name, tname]["stats"]["candidates"] == expected


@pytest.mark.parametrize("name, tname", CASES)
def test_at_most_three_ranked_by_score(results, name, tname):
    spots = results[name, tname]["spots"]
    assert len(spots) <= TOP_N
    assert [s["rank"] for s in spots] == list(range(1, len(spots) + 1))
    scores = [s["score"] for s in spots]
    assert scores == sorted(scores, reverse=True)


@pytest.mark.parametrize("name, tname", CASES)
def test_no_lot_recommended_twice(results, name, tname):
    for a, b in itertools.combinations(results[name, tname]["spots"], 2):
        assert not (a["name"] == b["name"] and distance_m(a["lat"], a["lng"], b["lat"], b["lng"]) < SAME_LOT_M)


@pytest.mark.parametrize("name, tname", CASES)
def test_response_shape(results, name, tname):
    res = results[name, tname]
    _, label = TIMES[tname]
    assert res["mode"] == "car_first"
    assert res["day_type"] == label
    assert res["notice"]
    if res["spots"]:
        assert res["guide"] and res["message"] is None and res["suggest_mode"] is None
    else:
        assert res["message"] and res["suggest_mode"] == "person_first"
    if res["area"] is not None:
        assert "datasets" not in res["area"]
        assert isinstance(res["area"]["parking_lots"], int)


def test_most_cities_have_a_lot_on_weekday_evening(results):
    """테스트가 빈 결과만 보고 통과하지 않도록, 평일 저녁엔 대부분 도시에서 주차장이 나와야 해요."""
    found = sum(bool(results[name, "평일 저녁"]["spots"]) for name in PLACES)
    assert found >= len(PLACES) * 2 // 3


def test_no_lot_nearby_suggests_person_first(conn):
    res = get_recommend(lat=NO_LOT_PLACE[0], lng=NO_LOT_PLACE[1], mode="car_first", at=TIMES["평일 저녁"][0])
    assert res["spots"] == []
    assert res["message"] == NO_LOT_MESSAGE
    assert res["suggest_mode"] == "person_first"


def test_time_without_zone_is_korea_time(conn):
    lat, lng = PLACES["부산역"]
    res = get_recommend(lat=lat, lng=lng, mode="car_first", at=datetime(2026, 12, 9, 19, 30))
    assert res["at"] == "2026-12-09T19:30+09:00"
