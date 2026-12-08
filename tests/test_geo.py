import pytest

from app.geo import distance_m, parse_bbox


def test_parse_bbox_ok():
    assert parse_bbox("127.02,37.49,127.04,37.51") == (127.02, 37.49, 127.04, 37.51)


@pytest.mark.parametrize("raw, msg", [
    ("127.02,37.49,127.04", "4개"),
    ("a,37.49,127.04,37.51", "숫자가 아닌"),
    ("127.04,37.49,127.02,37.51", "서쪽<동쪽"),
    ("0,0,0.01,0.01", "우리나라 범위"),
    ("126.9,37.4,127.1,37.6", "너무 넓어요"),
])
def test_parse_bbox_errors(raw, msg):
    with pytest.raises(ValueError, match=msg):
        parse_bbox(raw)


def test_distance_gangnam_to_yeoksam():
    # PostGIS(/health/db)로 잰 강남역~역삼역 거리와 1% 안으로 맞아야 해요
    d = distance_m(37.4979, 127.0276, 37.5006, 127.0364)
    assert 820 < d < 845


def test_distance_basics():
    assert distance_m(37.5, 127.0, 37.5, 127.0) == 0
    a = distance_m(37.5, 127.0, 37.5009, 127.0)  # 위도 0.0009도 ≈ 100m
    assert 99 < a < 101
    assert a == pytest.approx(distance_m(37.5009, 127.0, 37.5, 127.0))
