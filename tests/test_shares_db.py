"""공유 링크를 실제 DB에 저장하고 읽는 테스트 (4단계).

API 함수(post_share, read_share)를 직접 불러요. 테스트가 만든 링크는 끝나면 지워요.
DB에 접속할 수 없거나 shares 표가 없으면 건너뛰어요 (sql/schema.sql을 먼저 적용해요).
"""

from datetime import datetime, timedelta

import psycopg
import pytest
from fastapi import HTTPException

from app.db import connect
from app.main import get_recommend, post_share, read_share
from app.parking import KST
from app.shares import HEADLINES, SHARE_TTL, ShareIn

GANGNAM = (37.4979, 127.0276)
BUSAN_STATION = (35.1151, 129.0422)
WED_EVENING = datetime(2026, 12, 9, 19, 30, tzinfo=KST)


@pytest.fixture(scope="module")
def conn():
    try:
        c = connect()
    except psycopg.OperationalError:
        pytest.skip("DB에 접속할 수 없어서 건너뛰어요")
    with c:
        if c.execute("select to_regclass('shares')").fetchone()[0] is None:
            pytest.skip("shares 표가 없어서 건너뛰어요 (psql -d pickup_spot -f sql/schema.sql)")
        c.commit()
        yield c


@pytest.fixture
def made(conn):
    """테스트가 만든 링크 번호를 모았다가 끝나면 지워요."""
    ids: list[str] = []
    yield ids
    conn.execute("delete from shares where id = any(%s)", (ids,))
    conn.commit()


def share(made, **kw) -> dict:
    out = post_share(ShareIn(**kw))
    made.append(out["id"])
    return out


def status_of(fn, *args) -> int:
    with pytest.raises(HTTPException) as e:
        fn(*args)
    return e.value.status_code


@pytest.fixture(scope="module")
def roadside_spots(conn):
    spots = get_recommend(lat=GANGNAM[0], lng=GANGNAM[1], mode="person_first", at=None)["spots"]
    assert spots, "강남역에서 길가 추천이 나와야 해요"
    return spots


@pytest.fixture(scope="module")
def parking_spot(conn):
    spots = get_recommend(lat=BUSAN_STATION[0], lng=BUSAN_STATION[1], mode="car_first", at=WED_EVENING)["spots"]
    assert spots, "부산역에서 주차장 추천이 나와야 해요"
    return spots[0]


# ── 사람이 먼저: 길가 ─────────────────────────────────────────────

@pytest.mark.parametrize("i", range(3))
def test_roadside_share_roundtrip(made, roadside_spots, i):
    """공유 화면의 지점 이름이 추천 카드의 이름과 같아요 (서버가 DB에서 다시 만들어요)."""
    if i >= len(roadside_spots):
        pytest.skip("추천이 3곳보다 적어요")
    spot = roadside_spots[i]
    out = share(made, mode="person_first", ref=spot["link_id"], lat=spot["lat"], lng=spot["lng"],
                place_name="강남역 11번 출구")
    assert out["path"] == f"/s/{out['id']}"
    left = datetime.fromisoformat(out["expires_at"]) - datetime.now(KST)
    assert SHARE_TTL - timedelta(minutes=1) < left <= SHARE_TTL

    got = read_share(out["id"])
    assert (got["headline"], got["subline"]) == HEADLINES["person_first"]
    assert got["place_name"] == "강남역 11번 출구"
    assert got["spot"]["name"] == spot["name"]
    assert got["spot"]["detail"] == f"편도 {spot['lanes']}차로"
    assert (got["spot"]["lat"], got["spot"]["lng"]) == (spot["lat"], spot["lng"])
    assert got["kakao"]["route"].startswith("https://map.kakao.com/link/to/")
    assert got["notice"]


def test_roadside_share_rejects_point_away_from_road(made, roadside_spots):
    """도로에서 15m 넘게 떨어진 좌표는 공유하지 않아요 (추천 지점이 아닌 곳을 띄우지 못하게)."""
    spot = roadside_spots[0]
    req = ShareIn(mode="person_first", ref=spot["link_id"], lat=spot["lat"] + 0.0005, lng=spot["lng"])
    assert status_of(post_share, req) == 422


def test_roadside_share_rejects_unknown_road():
    req = ShareIn(mode="person_first", ref="없는도로", lat=GANGNAM[0], lng=GANGNAM[1])
    assert status_of(post_share, req) == 422


# ── 차가 먼저: 주차장 ─────────────────────────────────────────────

def test_parking_share_uses_name_and_position_from_db(made, parking_spot):
    """보낸 좌표가 엉뚱해도 주차장 이름과 위치는 DB 값을 써요."""
    out = share(made, mode="car_first", ref=str(parking_spot["lot_id"]), lat=33.5, lng=126.5)
    got = read_share(out["id"])
    assert (got["headline"], got["subline"]) == HEADLINES["car_first"]
    assert got["place_name"] is None
    assert got["spot"]["name"] == parking_spot["name"]
    assert (got["spot"]["lat"], got["spot"]["lng"]) == (parking_spot["lat"], parking_spot["lng"])
    assert "주차장" in got["spot"]["detail"]


@pytest.mark.parametrize("ref", ["999999999", "abc", "-1"])
def test_parking_share_rejects_unknown_lot(ref):
    req = ShareIn(mode="car_first", ref=ref, lat=BUSAN_STATION[0], lng=BUSAN_STATION[1])
    assert status_of(post_share, req) == 422


def test_place_name_too_long_is_rejected(parking_spot):
    req = ShareIn(mode="car_first", ref=str(parking_spot["lot_id"]), lat=35.1, lng=129.0, place_name="가" * 41)
    assert status_of(post_share, req) == 422


def test_place_name_is_stored_as_plain_text(made, parking_spot):
    """꺾쇠 같은 글자도 그대로 저장해요. 화면이 글자로만 넣어서(esc, textContent) HTML로 실행되지 않아요."""
    out = share(made, mode="car_first", ref=str(parking_spot["lot_id"]), lat=35.1, lng=129.0,
                place_name="<b>부산역</b> & 광장")
    assert read_share(out["id"])["place_name"] == "<b>부산역</b> & 광장"


# ── 없는 링크·만료된 링크 ─────────────────────────────────────────

@pytest.mark.parametrize("share_id", ["AAAAAAAA", "../etc/p", "짧음"])
def test_unknown_link_is_404(share_id):
    assert status_of(read_share, share_id) == 404


def test_expired_link_is_410_and_removed_on_next_create(conn, made, parking_spot):
    ref = str(parking_spot["lot_id"])
    old = share(made, mode="car_first", ref=ref, lat=35.1, lng=129.0)["id"]
    conn.execute("update shares set expires_at = now() - interval '1 minute' where id = %s", (old,))
    conn.commit()
    assert status_of(read_share, old) == 410

    share(made, mode="car_first", ref=ref, lat=35.1, lng=129.0)  # 새 링크를 만들 때 만료된 링크를 지워요
    assert conn.execute("select count(*) from shares where id = %s", (old,)).fetchone()[0] == 0
    conn.commit()
    assert status_of(read_share, old) == 404
