"""정제 규칙 테스트. 예시는 모두 실제 원본 데이터에서 본 모양이에요.

실행: .venv/bin/pytest
"""

import pytest

from pipeline import clean


# --- 시도 -------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    ("서울특별시", "서울특별시"),
    ("광주광역시", "전남광주통합특별시"),     # 2026-07-01 통합
    ("전라남도", "전남광주통합특별시"),
    ("강원도", "강원특별자치도"),
    ("전븍특별자치도", "전북특별자치도"),      # 오타
    ("경상남동", "경상남도"),                # 오타
    ("경북", "경상북도"),                    # 줄임말
    (" 경기도 ", "경기도"),
    ("없는도", None),
    ("", None),
    (None, None),
])
def test_normalize_sido(raw, expected):
    assert clean.normalize_sido(raw) == expected


def test_split_address_normal():
    assert clean.split_address("서울특별시 종로구 통일로12길 51") == ("서울특별시", ["종로구", "통일로12길", "51"])


def test_split_address_glued():
    # 시도와 시군구가 붙어 있는 주소
    assert clean.split_address("서울특별시도봉구 방학로 1") == ("서울특별시", ["도봉구", "방학로", "1"])


def test_split_address_does_not_mistake_gyeonggi_gwangju():
    # 경기도 광주시를 광주광역시로 착각하면 안 돼요
    assert clean.split_address("광주시 오포읍 문형리 1") is None


# --- 시군구 -----------------------------------------------------------------

@pytest.mark.parametrize("sido, raw, expected", [
    ("경상남도", "창원시 마산합포구", "창원시"),  # 구까지 쓴 경우 → 시로 맞춤
    ("경상남도", "창원시", "창원시"),
    ("인천광역시", "제물포구자유공원서로", "제물포구"),  # 주소가 붙은 경우
    ("대구광역시", "군위군", "군위군"),
    ("경기도", "구리시", "구리시"),               # '구'로 시작해도 '구리시'
    ("세종특별자치시", "없음", "세종특별자치시"),   # 세종은 아래에 시군구가 없어요
    ("인천광역시", "웅진군", "옹진군"),            # 오타
    ("경기도", "없음", None),
    ("세종특별자치시", "조치원읍", "세종특별자치시"),
    ("경기도", "조치원읍", None),                 # 읍은 시군구가 아니에요
    ("경기도", "", None),
])
def test_sigungu_key(sido, raw, expected):
    assert clean.sigungu_key(sido, raw) == expected


# --- 인천 개편 ---------------------------------------------------------------

@pytest.mark.parametrize("old, dong, lat, lon, expected", [
    ("중구", "운서동", 37.49, 126.49, "영종구"),
    ("중구", "운서동3087-7", 37.49, 126.49, "영종구"),  # 지번이 붙은 동 이름
    ("중구", "신포동", 37.47, 126.62, "제물포구"),
    ("중구", None, 37.49, 126.45, "영종구"),           # 동 이름이 없으면 좌표로
    ("중구", None, 37.47, 126.63, "제물포구"),
    ("동구", "송림동", 37.47, 126.64, "제물포구"),
    ("서구", "마전동", 37.60, 126.66, "검단구"),
    ("서구", "청라동", 37.53, 126.64, "서해구"),
    ("서구", None, 37.60, 126.66, "검단구"),
    ("남동구", None, 37.44, 126.73, "남동구"),          # 바뀌지 않은 구는 그대로
])
def test_incheon_reform(old, dong, lat, lon, expected):
    assert clean.incheon_reform(old, dong, lat, lon)[0] == expected


# --- 시도·시군구 정하기 --------------------------------------------------------

def test_resolve_area_trusts_address_when_sido_column_is_wrong():
    # 시도 칸은 인천인데 주소와 시군구는 경기도 시흥시
    got = clean.resolve_area("인천광역시", "시흥시", "경기도 시흥시 정왕동 1", None, 37.34, 126.73)
    assert got[:2] == ("경기도", "시흥시")
    assert "시도를 주소 기준으로 고침" in got[2]


def test_resolve_area_from_address_only():
    got = clean.resolve_area(None, None, "서울특별시 강남구 강남대로 396", None, 37.49, 127.02)
    assert got == ("서울특별시", "강남구", [])


def test_resolve_area_falls_back_to_agency():
    # 실제 행: 주소에 시군구가 빠져 있고 관리기관명에만 있어요
    got = clean.resolve_area(None, None, "강원특별자치도 도계읍 도계로 265", "강원특별자치도 도계읍 도계로 265",
                             37.23, 129.04, agency="강원특별자치도삼척시")
    assert got[:2] == ("강원특별자치도", "삼척시")


def test_resolve_area_incheon_old_name_by_dong():
    got = clean.resolve_area("인천광역시", "중구", None, "인천광역시 중구 운서동 2850", 37.49, 126.49)
    assert got[:2] == ("인천광역시", "영종구")


def test_resolve_area_unknown():
    assert clean.resolve_area(None, None, "어딘가 123", None, 37.5, 127.0) is None


# --- 값 ---------------------------------------------------------------------

@pytest.mark.parametrize("lat, lon, expected", [
    ("37.4979", "127.0276", (37.4979, 127.0276)),
    ("", "", "좌표 없음"),
    ("0", "0", "좌표 범위 밖"),
    ("127.0276", "37.4979", "좌표 범위 밖"),  # 위도·경도가 바뀐 경우
])
def test_parse_point(lat, lon, expected):
    assert clean.parse_point(lat, lon) == expected


@pytest.mark.parametrize("raw, expected", [
    ("4", {"4"}),
    ("04", {"4"}),
    ("01+04", {"1", "4"}),
    ("1+2", {"1", "2"}),
    ("4 ", {"4"}),
    ("", set()),
])
def test_parse_codes(raw, expected):
    assert clean.parse_codes(raw) == expected


@pytest.mark.parametrize("raw, expected", [
    ("9:00", "09:00"),
    ("09:00", "09:00"),
    ("24:00", "24:00"),
    ("25:00", None),
    ("12:60", None),
    ("오전9시", None),
    ("", None),
])
def test_normalize_hhmm(raw, expected):
    assert clean.normalize_hhmm(raw) == expected


@pytest.mark.parametrize("start, end, expected", [
    ("11:30", "13:30", [["11:30", "13:30"]]),
    ("11:00 + 18:00", "14:30 + 21:00", [["11:00", "14:30"], ["18:00", "21:00"]]),  # 하루에 두 번
    ("0:00", "23:59", [["00:00", "23:59"]]),
    ("", "", []),                          # 빈칸 = 해당 없음
    ("11:00+18:00", "", None),             # 짝이 안 맞음 → 문제 있음
    ("18:00+20:00", "9:00", None),
])
def test_time_pairs(start, end, expected):
    assert clean.time_pairs(start, end) == expected


# --- 반경 -------------------------------------------------------------------

def test_crosswalk_radius_covers_curb_10m_away():
    # 폭 4m, 길이 12m 횡단보도: 가운데에서 도로 방향 12m, 옆으로 6m 떨어진 길가 자리까지 덮어야 해요
    r, used_default = clean.crosswalk_radius("4", "12")
    assert r == pytest.approx(13.4, abs=0.05)
    assert not used_default


def test_crosswalk_radius_uses_default_for_strange_values():
    r, used_default = clean.crosswalk_radius("839", "12")  # 폭 839m는 말이 안 돼요
    assert used_default
    assert r == pytest.approx(13.4, abs=0.05)


# --- 데이터별 ---------------------------------------------------------------

CAMERA = {
    "무인교통단속카메라관리번호": "C1", "시도명": "서울특별시", "시군구명": "강남구",
    "소재지도로명주소": "서울특별시 강남구 강남대로 396", "소재지지번주소": "",
    "위도": "37.4979", "경도": "127.0276", "설치장소": "강남역 앞", "도로노선명": "강남대로",
    "단속구분": "04", "데이터기준일자": "2026-11-02",
}


def test_clean_camera_keeps_parking_enforcement():
    rec = clean.clean_camera(CAMERA)
    assert isinstance(rec, clean.Record)
    assert rec.values["kind"] == "parking_cctv"
    assert rec.values["radius_m"] == clean.PARKING_CCTV_RADIUS_M
    assert str(rec.values["data_date"]) == "2026-11-02"


def test_clean_camera_drops_speed_camera():
    assert clean.clean_camera({**CAMERA, "단속구분": "2"}) == "주정차 단속 아님"


def test_clean_camera_keeps_mixed_codes():
    assert isinstance(clean.clean_camera({**CAMERA, "단속구분": "01+04"}), clean.Record)


CHILD = {
    "시설종류": "유치원", "대상시설명": "린덴바움유치원",
    "소재지도로명주소": "서울특별시 종로구 통일로12길 51", "소재지지번주소": "",
    "위도": "37.57476954", "경도": "126.9615739", "관리기관명": "서울특별시 종로구청",
    "어린이보호구역지정여부": "Y", "데이터기준일자": "2026-10-15",
}


@pytest.mark.parametrize("flag, kept", [("Y", True), ("", True), (" ", True), ("N", False)])
def test_clean_child_zone_only_drops_n(flag, kept):
    out = clean.clean_child_zone({**CHILD, "어린이보호구역지정여부": flag})
    assert isinstance(out, clean.Record) is kept


def test_clean_no_parking_zone_flags_time_problem():
    row = {
        "시도명": "경기도", "시군구명": "여주시", "시군구코드": "41670", "도로명": "이포로",
        "상세위치": "영빈관 앞 ~ 금사참약국 앞",
        "평일주정차금지시작시각": "08:00", "평일주정차금지종료시각": "18:00",
        "일시적주정차허용시작시각(평일)": "11:30+17:00", "일시적주정차허용종료시각(평일)": "13:30",
        "명절허용여부": "Y",
    }
    rec = clean.clean_no_parking_zone(row)
    assert rec.values["times"]["weekday"]["ban"] == [["08:00", "18:00"]]
    assert rec.values["times"]["issues"] == ["weekday_allow"]
    assert rec.values["holiday_allowed"] is True
