"""신뢰도 규칙 테스트 (설계서 4장 표 그대로)."""

from app.coverage import reliability

ALL = {"parking_cctv": 3, "crosswalk": 10, "hydrant": 50, "bus_stop": 20}


def test_high_when_all_present():
    assert reliability(ALL) == ("높음", [])


def test_normal_when_one_missing():
    assert reliability({**ALL, "bus_stop": 0}) == ("보통", ["bus_stop"])


def test_normal_when_only_cctv_missing():
    level, missing = reliability({k: v for k, v in ALL.items() if k != "parking_cctv"})
    assert level == "보통"
    assert missing == ["parking_cctv"]


def test_low_when_cctv_and_crosswalk_missing():
    level, missing = reliability({"hydrant": 50, "bus_stop": 20})
    assert level == "낮음"
    assert set(missing) == {"parking_cctv", "crosswalk"}


def test_extra_kinds_do_not_matter():
    # 주차장·어린이보호구역은 신뢰도 기준이 아니에요
    assert reliability({**ALL, "parking_lot": 0, "child_zone": 0})[0] == "높음"
