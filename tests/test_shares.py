"""공유 링크 계산 테스트. DB 없이 돌아가요. DB에 저장하고 읽는 테스트는 test_shares_db.py에 있어요."""

import pytest
from pydantic import ValidationError

from app.shares import ID_RE, PLACE_NAME_MAX, ShareIn, clean_place_name, kakao_links, new_id


# ── 만날 곳 이름 정리 ─────────────────────────────────────────────

@pytest.mark.parametrize("raw, expected", [
    (None, None),
    ("", None),
    ("   ", None),
    ("강남역 11번 출구", "강남역 11번 출구"),
    ("  강남역   11번\t출구 ", "강남역 11번 출구"),
    ("강남역\n11번 출구", "강남역 11번 출구"),       # 줄바꿈은 붙이지 않고 띄어요
    ("출구‮요세주", "출구 요세주"),               # 글자 방향을 뒤집는 숨은 문자는 지워요
])
def test_clean_place_name(raw, expected):
    assert clean_place_name(raw) == expected


def test_clean_place_name_length_limit():
    assert clean_place_name("가" * PLACE_NAME_MAX) == "가" * PLACE_NAME_MAX
    with pytest.raises(ValueError):
        clean_place_name("가" * (PLACE_NAME_MAX + 1))


def test_clean_place_name_counts_after_squeezing_spaces():
    """공백을 줄인 뒤의 길이로 재요. 띄어쓰기를 많이 했다고 거절하지 않아요."""
    assert clean_place_name("가" + " " * 100 + "나") == "가 나"


# ── 카카오맵 링크 ─────────────────────────────────────────────────

def test_kakao_links_format():
    links = kakao_links("서울역", 37.5547, 126.9707)
    assert links["route"] == "https://map.kakao.com/link/to/%EC%84%9C%EC%9A%B8%EC%97%AD,37.5547000,126.9707000"
    assert links["map"] == "https://map.kakao.com/link/map/%EC%84%9C%EC%9A%B8%EC%97%AD,37.5547000,126.9707000"


def test_kakao_links_cannot_break_out_of_the_name_slot():
    """링크는 쉼표로 이름·위도·경도를 나눠요. 이름의 쉼표나 / 가 칸을 망가뜨리면 안 돼요."""
    route = kakao_links("A/B,C?D", 35.0, 129.0)["route"]
    assert route == "https://map.kakao.com/link/to/A%2FB%20C%3FD,35.0000000,129.0000000"
    assert route.count(",") == 2


# ── 링크 번호 ─────────────────────────────────────────────────────

def test_new_id_shape_and_randomness():
    ids = {new_id() for _ in range(2000)}
    assert len(ids) == 2000
    assert all(ID_RE.match(i) for i in ids)


@pytest.mark.parametrize("bad", ["", "abc", "abcdefghi", "abc/defg", "../../ab", "가나다라마바사아"])
def test_id_pattern_rejects_other_shapes(bad):
    assert not ID_RE.match(bad)


# ── 요청 검사 ─────────────────────────────────────────────────────

def test_share_request_accepts_valid():
    req = ShareIn(mode="car_first", ref="123", lat=35.1, lng=129.0, place_name="부산역")
    assert req.mode == "car_first"


@pytest.mark.parametrize("kw", [
    dict(mode="walk_first"),     # 없는 모드
    dict(lat=40.0),              # 한국 밖
    dict(lng=120.0),
    dict(ref="1" * 21),          # 번호가 너무 길어요
    dict(place_name="가" * 201),  # 원문이 너무 길어요 (정리 전 상한)
])
def test_share_request_rejects_invalid(kw):
    base = dict(mode="car_first", ref="123", lat=35.1, lng=129.0)
    with pytest.raises(ValidationError):
        ShareIn(**{**base, **kw})
