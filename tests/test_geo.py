import pytest

from app.geo import parse_bbox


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
