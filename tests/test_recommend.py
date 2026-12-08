"""추천 계산(DB 없이) 테스트. DB를 쓰는 전국 테스트는 test_recommend_db.py에 있어요."""

import math

import pytest

from app.recommend import (
    ALL_BLOCKED_MESSAGE, CHILD_HARD_M, LOOKUP_M, NO_ROAD_MESSAGE, WEIGHTS,
    Candidate, blocking_kinds, curb_side, lateral_margin, pick, reason, recommend, score, walk_minutes,
    warnings,
)

# 위도 0.0001도 ≈ 11.1m
DEG_PER_M = 1 / 111_195


def cand(**kw) -> Candidate:
    base = dict(link_id="L1", road_name="테스트로", lanes=1, lat=37.5, lng=127.0, dist_m=50.0, heading=0.0)
    return Candidate(**{**base, **kw})


# ── 피할 곳에 걸리는지 ────────────────────────────────────────────

def test_lateral_margin_is_lanes_times_lane_width():
    assert lateral_margin(1) == 3.25
    assert lateral_margin(4) == 13.0
    assert lateral_margin(0) == 3.25  # 차로 수가 비어 있어도 1차로로 봐요


@pytest.mark.parametrize("lanes, clearance, blocked", [
    (1, 3.0, True),    # 반경 밖으로 3.0m: 여유 폭 3.25m보다 작아서 빼요
    (1, 3.3, False),
    (2, 5.0, True),    # 편도 2차로면 여유 폭 6.5m
    (2, 6.6, False),
    (1, -2.0, True),   # 반경 안
])
def test_blocking_uses_radius_plus_margin(lanes, clearance, blocked):
    c = cand(lanes=lanes, near={"crosswalk": (20.0, clearance)})
    assert (blocking_kinds(c) == ["crosswalk"]) is blocked


def test_blocking_lists_every_kind():
    c = cand(near={"bus_stop": (5.0, -5.0), "hydrant": (4.0, -1.0), "parking_cctv": (120.0, 70.0)})
    assert blocking_kinds(c) == ["bus_stop", "hydrant"]


def test_child_zone_hard_radius_is_100m_plus_margin():
    assert blocking_kinds(cand(child_m=CHILD_HARD_M + 3.0)) == ["child_zone"]
    assert blocking_kinds(cand(child_m=CHILD_HARD_M + 3.5)) == []
    assert blocking_kinds(cand(child_m=250.0)) == []


# ── 점수 ──────────────────────────────────────────────────────────

def test_weights_sum_to_one():
    assert math.isclose(sum(WEIGHTS.values()), 1.0)


def test_score_range():
    best = cand(dist_m=0.0)
    worst = cand(dist_m=200.0, lanes=6, near={"parking_cctv": (0.0, -50.0)}, child_m=CHILD_HARD_M)
    assert score(best) == 1.0
    assert score(worst) == pytest.approx(WEIGHTS["lanes"] * 0.1)


def test_score_prefers_closer_narrower_and_away_from_cctv_and_child_zone():
    base = cand(dist_m=100.0, lanes=1)
    assert score(cand(dist_m=40.0)) > score(base)
    assert score(base) > score(cand(dist_m=100.0, lanes=2)) > score(cand(dist_m=100.0, lanes=4))
    assert score(base) > score(cand(dist_m=100.0, near={"parking_cctv": (60.0, 10.0)}))
    assert score(base) > score(cand(dist_m=100.0, child_m=180.0))


# ── 고르기 ────────────────────────────────────────────────────────

def test_pick_keeps_30m_apart():
    a = cand(link_id="A", dist_m=10.0)
    b = cand(link_id="B", dist_m=20.0, lat=37.5 + 12 * DEG_PER_M)   # a에서 12m: 빠져야 해요
    c = cand(link_id="C", dist_m=30.0, lat=37.5 + 40 * DEG_PER_M)   # a에서 40m
    d = cand(link_id="D", dist_m=40.0, lat=37.5 + 80 * DEG_PER_M)
    e = cand(link_id="E", dist_m=50.0, lat=37.5 + 120 * DEG_PER_M)
    assert [x.link_id for x in pick([e, d, c, b, a])] == ["A", "C", "D"]


def test_pick_is_deterministic_on_ties():
    xs = [cand(link_id=f"L{i}", lat=37.5 + i * 50 * DEG_PER_M) for i in range(5)]
    assert pick(xs) == pick(list(reversed(xs)))


# ── 이유와 경고 ───────────────────────────────────────────────────

@pytest.mark.parametrize("heading, side", [(0, "동"), (90, "남"), (180, "서"), (270, "북"), (350, "동"), (45, "남동")])
def test_curb_side_is_right_hand_side(heading, side):
    assert curb_side(heading) == side


def test_curb_side_unknown():
    assert curb_side(None) is None


@pytest.mark.parametrize("dist, minutes", [(0, 1), (60, 1), (80, 2), (200, 4)])
def test_walk_minutes(dist, minutes):
    assert walk_minutes(dist) == minutes


def test_reason_mentions_road_side_lanes_hazard_and_walk():
    c = cand(road_name="강남대로61길", heading=69.0, dist_m=120.0,
             near={"crosswalk": (24.4, 10.0), "hydrant": (31.0, 26.0)})
    assert reason(c) == ("강남대로61길 남쪽 길가(편도 1차로)예요. "
                         "가장 가까운 피할 곳(횡단보도)까지 24m예요. 만날 곳에서 걸어서 약 2분이에요.")


def test_reason_without_name_or_hazards():
    text = reason(cand(road_name=None, heading=None))
    assert text.startswith("이름 없는 길 길가(편도 1차로)예요.")
    assert f"{LOOKUP_M}m 안에 피할 곳이 없어요" in text


def test_warnings_for_child_zone_and_cctv():
    ws = warnings(cand(child_m=180.4, child_name="서초초등학교", near={"parking_cctv": (90.2, 40.2)}))
    assert ws[0].startswith("어린이보호구역일 수 있어요(서초초등학교에서 180m)")
    assert ws[1].startswith("90m 거리에 주정차 단속 카메라가 있어요")
    assert warnings(cand()) == []


# ── 전체 흐름 ─────────────────────────────────────────────────────

def test_recommend_no_roads():
    out = recommend([])
    assert out["spots"] == [] and out["message"] == NO_ROAD_MESSAGE and out["suggest_mode"] == "car_first"


def test_recommend_all_blocked():
    out = recommend([cand(near={"intersection": (5.0, -3.0)})])
    assert out["spots"] == [] and out["message"] == ALL_BLOCKED_MESSAGE
    assert out["stats"]["excluded_by"] == [{"kind": "intersection", "label": "교차로", "count": 1}]


def test_recommend_counts_and_spots():
    cands = [
        cand(link_id="A", dist_m=30.0),
        cand(link_id="B", dist_m=60.0, lat=37.5 + 60 * DEG_PER_M, child_m=200.0, child_name="가나유치원"),
        cand(link_id="X", near={"bus_stop": (3.0, -7.0), "hydrant": (2.0, -3.0)}),
        cand(link_id="Y", near={"bus_stop": (8.0, -2.0)}),
    ]
    out = recommend(cands)
    assert [s["link_id"] for s in out["spots"]] == ["A", "B"]
    assert [s["rank"] for s in out["spots"]] == [1, 2]
    assert out["spots"][1]["warnings"][0].startswith("어린이보호구역일 수 있어요(가나유치원에서 200m)")
    assert out["message"] is None and out["suggest_mode"] is None
    stats = out["stats"]
    assert stats["candidates"] == 4 and stats["excluded"] == 2 and stats["child_zone_warned"] == 1
    assert {e["kind"]: e["count"] for e in stats["excluded_by"]} == {"bus_stop": 2, "hydrant": 1}
