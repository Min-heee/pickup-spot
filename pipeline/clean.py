"""원본 표준데이터를 DB에 넣기 전에 다듬는 규칙.

여기 함수들은 DB를 전혀 건드리지 않아요. 글자를 받아서 글자를 돌려주기만 해서
테스트(tests/test_clean.py)로 하나하나 확인할 수 있어요.

각 데이터의 clean_xxx(row) 함수는 이렇게 돌려줘요.
- 넣을 수 있으면: Record(값 dict, 고친 내용 목록)
- 버려야 하면: 버린 이유 글자 (예: "좌표 범위 밖")
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date

# ---------------------------------------------------------------------------
# 시도 이름
# ---------------------------------------------------------------------------

# 2026-12 기준 시도 16곳 (2026-07-01 광주광역시 + 전라남도 → 전남광주통합특별시)
SIDO = (
    "서울특별시", "부산광역시", "대구광역시", "인천광역시", "대전광역시", "울산광역시",
    "세종특별자치시", "경기도", "강원특별자치도", "충청북도", "충청남도", "전북특별자치도",
    "경상북도", "경상남도", "제주특별자치도", "전남광주통합특별시",
)

# 옛 이름·줄임말·오타 → 지금 이름
SIDO_ALIASES = {
    "서울": "서울특별시", "서울시": "서울특별시",
    "부산": "부산광역시", "부산시": "부산광역시",
    "대구": "대구광역시", "대구시": "대구광역시",
    "인천": "인천광역시", "인천시": "인천광역시",
    "대전": "대전광역시", "대전시": "대전광역시",
    "울산": "울산광역시", "울산시": "울산광역시",
    "세종": "세종특별자치시", "세종시": "세종특별자치시",
    "경기": "경기도",
    "강원": "강원특별자치도", "강원도": "강원특별자치도",
    "충북": "충청북도", "충남": "충청남도",
    "전북": "전북특별자치도", "전라북도": "전북특별자치도", "전븍특별자치도": "전북특별자치도",
    "경북": "경상북도", "경남": "경상남도", "경상남동": "경상남도",
    "제주": "제주특별자치도", "제주도": "제주특별자치도",
    "광주": "전남광주통합특별시", "광주광역시": "전남광주통합특별시",
    "전남": "전남광주통합특별시", "전라남도": "전남광주통합특별시",
}

# 주소 앞에 붙어 있는 경우("서울특별시도봉구")를 찾을 때 쓰는 이름.
# "광주"처럼 짧은 이름은 빼요. "광주시 오포읍"(경기도 광주시)을 광주광역시로 착각하면 안 되니까요.
_GLUED_PREFIXES = sorted(
    [n for n in (*SIDO, *SIDO_ALIASES) if len(n) >= 4],
    key=len,
    reverse=True,  # 긴 이름부터 맞춰 봐요
)


def normalize_sido(raw: str | None) -> str | None:
    """시도 이름을 지금 쓰는 정식 이름으로 바꿔요. 모르는 이름이면 None."""
    if not raw:
        return None
    s = raw.strip().replace(" ", "")
    if s in SIDO:
        return s
    return SIDO_ALIASES.get(s)


def split_address(addr: str | None) -> tuple[str, list[str]] | None:
    """주소를 (시도, 나머지 낱말들)로 나눠요.

    "서울특별시 종로구 통일로12길 51" → ("서울특별시", ["종로구", "통일로12길", "51"])
    "서울특별시도봉구 ..."            → ("서울특별시", ["도봉구", ...])   붙어 있는 경우
    """
    if not addr:
        return None
    words = addr.split()
    if not words:
        return None
    sido = normalize_sido(words[0])
    if sido:
        return sido, words[1:]
    for prefix in _GLUED_PREFIXES:
        if words[0].startswith(prefix):
            rest = words[0][len(prefix):]
            return normalize_sido(prefix), ([rest] if rest else []) + words[1:]
    return None


# ---------------------------------------------------------------------------
# 시군구 이름
# ---------------------------------------------------------------------------

# (시도, 원본 시군구) → 바른 시군구. 원본 주소와 비교해서 찾은 오타만 넣어요.
SIGUNGU_TYPOS = {
    ("인천광역시", "웅진군"): "옹진군",
}

# 통합·편입으로 없어진 시군 → 지금 (시도, 시군구). 버스정류장 도시명에서 찾았어요.
SIGUNGU_RENAMED = {
    ("경상남도", "마산시"): ("경상남도", "창원시"),          # 2010 창원시 통합
    ("경상남도", "진해시"): ("경상남도", "창원시"),          # 2010 창원시 통합
    ("충청남도", "연기군"): ("세종특별자치시", "세종특별자치시"),  # 2012 세종시 출범
    ("충청북도", "청원군"): ("충청북도", "청주시"),          # 2014 청주시 통합
}

_SIGUNGU_RE = re.compile(r"^(.+?[시군구])")


def sigungu_key(sido: str, raw: str | None) -> str | None:
    """시군구를 비교할 수 있는 한 낱말로 맞춰요.

    - "창원시 마산합포구" → "창원시" (데이터마다 구까지 쓰기도, 시까지만 쓰기도 해서 시로 맞춰요)
    - "제물포구자유공원서로" → "제물포구" (주소가 붙어 있는 경우)
    - 세종특별자치시는 아래에 시군구가 없어서 시도 이름을 그대로 써요
    """
    if sido == "세종특별자치시":
        return sido
    if not raw:
        return None
    s = raw.strip()
    if not s or s == "없음":
        return None
    m = _SIGUNGU_RE.match(s.split()[0])
    if not m:
        return None
    key = m.group(1)
    return SIGUNGU_TYPOS.get((sido, key), key)


# 인천 행정체제 개편 (2026-07-01)
#   중구 → 영종도 쪽은 영종구, 나머지는 제물포구 / 동구 → 제물포구
#   서구 → 검단 쪽은 검단구, 나머지는 서해구
# 동 목록은 새 구 이름이 이미 붙은 행의 지번 주소에서 뽑았어요 (데이터조사.md 참고).
INCHEON_OLD_SIGUNGU = {"중구": "제물포구·영종구", "동구": "제물포구", "서구": "서해구·검단구"}
YEONGJONG_DONGS = ("운서", "운남", "운북", "중산", "을왕", "남북", "덕교", "무의")
GEOMDAN_DONGS = ("금곡", "당하", "마전", "백석", "불로", "오류", "왕길", "원당", "대곡")
# 동 이름이 없을 때만 쓰는 좌표 기준 (새 이름 행들의 좌표 범위 사이)
YEONGJONG_MAX_LON = 126.585   # 영종구 경도 ≤ 126.571, 제물포구 ≥ 126.599
GEOMDAN_MIN_LAT = 37.58       # 검단구 위도 ≥ 37.575, 서해구 ≤ 37.578 (겹쳐서 대략값)


def incheon_reform(sigungu: str, dong: str | None, lat: float, lon: float) -> tuple[str, str | None]:
    """인천 옛 구 이름을 새 구 이름으로 바꿔요. (바꾼 이름, 고친 방법)을 돌려줘요."""
    if sigungu == "동구":
        return "제물포구", "인천 동구 → 제물포구"
    if sigungu == "중구":
        if dong:
            new = "영종구" if dong.startswith(YEONGJONG_DONGS) else "제물포구"
            return new, "인천 중구 → 동 이름으로 새 구"
        new = "영종구" if lon <= YEONGJONG_MAX_LON else "제물포구"
        return new, "인천 중구 → 좌표로 새 구 (대략)"
    if sigungu == "서구":
        if dong:
            new = "검단구" if dong.startswith(GEOMDAN_DONGS) else "서해구"
            return new, "인천 서구 → 동 이름으로 새 구"
        new = "검단구" if lat >= GEOMDAN_MIN_LAT else "서해구"
        return new, "인천 서구 → 좌표로 새 구 (대략)"
    return sigungu, None


def _dong_after(jibun_addr: str | None, sigungu: str) -> str | None:
    """지번 주소에서 시군구 바로 다음 낱말(동 이름)을 꺼내요."""
    parts = split_address(jibun_addr)
    if not parts:
        return None
    _, words = parts
    if len(words) >= 2 and sigungu_key("인천광역시", words[0]) == sigungu:
        return words[1]
    return None


def resolve_area(
    sido_col: str | None,
    sigungu_col: str | None,
    road_addr: str | None,
    jibun_addr: str | None,
    lat: float,
    lon: float,
    agency: str | None = None,
) -> tuple[str, str, list[str]] | None:
    """(시도, 시군구, 고친 내용)을 정해요. 정할 수 없으면 None.

    1. 시도·시군구 칸이 있으면 그걸 먼저 쓰고, 없으면 주소에서 꺼내요.
       주소에도 시군구가 없으면 관리기관명("강원특별자치도삼척시")에서 꺼내요.
    2. 칸의 시도와 주소의 시도가 다르고 시군구 이름은 같으면 주소를 믿어요.
       (예: 시도 칸은 인천인데 주소는 "경기도 시흥시 ..."인 경우)
    3. 인천은 개편 전 구 이름을 새 이름으로 바꿔요.
    """
    fixes: list[str] = []
    # 주소 후보마다 (시도, 시군구)를 뽑아 둬요. 시군구를 못 뽑으면 None.
    from_addr = [
        (s, sigungu_key(s, w[0]) if w else None)
        for s, w in (p for p in map(split_address, (road_addr, jibun_addr, agency)) if p)
    ]
    a_sido, a_sigungu = from_addr[0] if from_addr else (None, None)

    sido = normalize_sido(sido_col) or a_sido
    if not sido:
        return None
    if sido_col and sido_col.strip() != sido:
        fixes.append("시도 이름 맞춤")

    sigungu = sigungu_key(sido, sigungu_col)
    if sigungu_col and (sido, sigungu_col.strip()) in SIGUNGU_TYPOS:
        fixes.append("시군구 오타 고침")
    if a_sido and a_sido != sido and sigungu and a_sigungu == sigungu:
        sido = a_sido
        fixes.append("시도를 주소 기준으로 고침")
    if not sigungu:
        sigungu = next((g for s, g in from_addr if s == sido and g), None)
        if sigungu and from_addr[0][1] is None:
            fixes.append("시군구를 다른 칸(지번주소·관리기관명)에서 찾음")
    if (sido, sigungu) in SIGUNGU_RENAMED:
        sido, sigungu = SIGUNGU_RENAMED[(sido, sigungu)]
        fixes.append("옛 시군 이름 → 지금 이름")
    if sido == "세종특별자치시":
        sigungu = sido
    if not sigungu:
        return None

    if sido == "인천광역시":
        sigungu, how = incheon_reform(sigungu, _dong_after(jibun_addr, sigungu), lat, lon)
        if how:
            fixes.append(how)
    return sido, sigungu, fixes


# ---------------------------------------------------------------------------
# 값 하나하나
# ---------------------------------------------------------------------------

def parse_point(lat_raw: str | None, lon_raw: str | None) -> tuple[float, float] | str:
    """좌표를 숫자로 바꿔요. 문제가 있으면 버릴 이유를 돌려줘요."""
    try:
        lat, lon = float(lat_raw), float(lon_raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "좌표 없음"
    if not (33 <= lat <= 39 and 124 <= lon <= 132):
        return "좌표 범위 밖"
    return lat, lon


def parse_codes(raw: str | None) -> set[str]:
    """'01+02', '1+2', '4 ' 같은 코드 묶음을 {'1', '2'}처럼 바꿔요."""
    if not raw:
        return set()
    out = set()
    for part in raw.split("+"):
        p = part.strip()
        if p:
            out.add(p.lstrip("0") or "0")
    return out


_HHMM_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def normalize_hhmm(raw: str | None) -> str | None:
    """'9:00' → '09:00'. 시각이 아니면 None. 24:00은 하루 끝이라 그대로 둬요."""
    if not raw:
        return None
    m = _HHMM_RE.match(raw.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 24 or mi > 59 or (h == 24 and mi != 0):
        return None
    return f"{h:02d}:{mi:02d}"


def time_pairs(start_raw: str | None, end_raw: str | None) -> list[list[str]] | None:
    """시작·종료 시각 칸을 [["11:30", "13:30"], ...]로 묶어요.

    '11:30+17:00' / '13:30+19:00'처럼 여러 개면 순서대로 짝지어요.
    빈칸이면 [], 짝이 안 맞거나 시각이 아니면 None (문제 있음).
    """
    starts = [s for s in (start_raw or "").split("+") if s.strip()]
    ends = [e for e in (end_raw or "").split("+") if e.strip()]
    if not starts and not ends:
        return []
    if len(starts) != len(ends):
        return None
    pairs = []
    for s, e in zip(starts, ends):
        ns, ne = normalize_hhmm(s), normalize_hhmm(e)
        if ns is None or ne is None:
            return None
        pairs.append([ns, ne])
    return pairs


def parse_date(raw: str | None) -> date | None:
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return None


def parse_int(raw: str | None) -> int | None:
    try:
        return int(float((raw or "").replace(",", "").strip()))
    except ValueError:
        return None


def parse_float(raw: str | None) -> float | None:
    try:
        return float((raw or "").strip())
    except ValueError:
        return None


def _blank_to_none(raw: str | None) -> str | None:
    s = (raw or "").strip()
    return s or None


# ---------------------------------------------------------------------------
# 반경
# ---------------------------------------------------------------------------

CROSSWALK_LEGAL_M = 10      # 도로교통법: 횡단보도로부터 10m 이내 정차·주차 금지
HYDRANT_RADIUS_M = 5        # 소방용수시설 5m (제32조 6호)
BUS_STOP_RADIUS_M = 10      # 버스정류장 표지판·기둥 10m (제32조 4호)
CHILD_ZONE_RADIUS_M = 300   # 가정: 보호구역 범위 데이터가 없어 시설 기준 300m로 근사. 추천은 100m 안만 빼고 나머지는 경고 (app/recommend.py)
PARKING_CCTV_RADIUS_M = 50  # 가정: 촬영 범위 데이터가 없어 50m로 근사 (5단계 현장 검증으로 조정)

CROSSWALK_DEFAULT_WIDTH_M = 4.0    # 폭 값이 이상할 때 (횡단보도 최소 폭)
CROSSWALK_DEFAULT_LENGTH_M = 10.0  # 연장 값이 이상할 때 (전국 중앙값 9.7m)


def crosswalk_radius(width_raw: str | None, length_raw: str | None) -> tuple[float, bool]:
    """횡단보도 점(가운데)에서 쓸 반경. (반경, 기본값을 썼는지)를 돌려줘요.

    법은 "횡단보도에서 10m"인데 데이터의 점은 횡단보도 가운데예요.
    길가에 세운 차는 가운데에서 도로 방향으로 (10 + 폭/2), 옆으로 (연장/2)만큼 떨어져 있어서
    반경을 √((10 + 폭/2)² + (연장/2)²)로 잡아야 10m 안쪽 길가 자리를 놓치지 않아요.
    """
    width = parse_float(width_raw)
    length = parse_float(length_raw)
    used_default = False
    if width is None or not (1 <= width <= 15):
        width, used_default = CROSSWALK_DEFAULT_WIDTH_M, True
    if length is None or not (2 <= length <= 60):
        length, used_default = CROSSWALK_DEFAULT_LENGTH_M, True
    r = math.hypot(CROSSWALK_LEGAL_M + width / 2, length / 2)
    return round(r, 1), used_default


# ---------------------------------------------------------------------------
# 데이터별 정제
# ---------------------------------------------------------------------------

@dataclass
class Record:
    values: dict
    fixes: list[str] = field(default_factory=list)


def _area_and_point(row: dict, sido_col: str | None, sigungu_col: str | None) -> tuple | str:
    pt = parse_point(row.get("위도"), row.get("경도"))
    if isinstance(pt, str):
        return pt
    lat, lon = pt
    area = resolve_area(
        row.get(sido_col) if sido_col else None,
        row.get(sigungu_col) if sigungu_col else None,
        row.get("소재지도로명주소"),
        row.get("소재지지번주소"),
        lat,
        lon,
        agency=row.get("관리기관명"),
    )
    if area is None:
        return "시군구 알 수 없음"
    return lat, lon, *area


def _hazard(kind, source, lat, lon, radius, sido, sigungu, ref, attrs, data_date) -> dict:
    return {
        "kind": kind, "lat": lat, "lon": lon, "radius_m": radius,
        "sido": sido, "sigungu": sigungu, "source": source,
        "source_ref": _blank_to_none(ref), "attrs": attrs, "data_date": parse_date(data_date),
    }


def clean_camera(row: dict) -> Record | str:
    """무인단속카메라: 단속구분에 4(불법주정차)가 있는 것만 넣어요."""
    if "4" not in parse_codes(row.get("단속구분")):
        return "주정차 단속 아님"
    got = _area_and_point(row, "시도명", "시군구명")
    if isinstance(got, str):
        return got
    lat, lon, sido, sigungu, fixes = got
    attrs = {k: v for k, v in {
        "place": _blank_to_none(row.get("설치장소")),
        "road": _blank_to_none(row.get("도로노선명")),
        "codes": sorted(parse_codes(row.get("단속구분"))),
    }.items() if v}
    return Record(_hazard("parking_cctv", "cameras", lat, lon, PARKING_CCTV_RADIUS_M, sido, sigungu,
                          row.get("무인교통단속카메라관리번호"), attrs, row.get("데이터기준일자")), fixes)


def clean_crosswalk(row: dict) -> Record | str:
    got = _area_and_point(row, "시도명", "시군구명")
    if isinstance(got, str):
        return got
    lat, lon, sido, sigungu, fixes = got
    radius, used_default = crosswalk_radius(row.get("횡단보도폭"), row.get("횡단보도연장"))
    if used_default:
        fixes.append("횡단보도 폭·연장 기본값")
    attrs = {k: v for k, v in {
        "lanes": parse_int(row.get("차로수")),
        "width_m": parse_float(row.get("횡단보도폭")),
        "length_m": parse_float(row.get("횡단보도연장")),
        "signal": _blank_to_none(row.get("보행자신호등유무")),
    }.items() if v is not None}
    return Record(_hazard("crosswalk", "crosswalks", lat, lon, radius, sido, sigungu,
                          row.get("횡단보도관리번호"), attrs, row.get("데이터기준일자")), fixes)


def clean_hydrant(row: dict) -> Record | str:
    got = _area_and_point(row, "시도명", "시군구명")
    if isinstance(got, str):
        return got
    lat, lon, sido, sigungu, fixes = got
    attrs = {k: v for k, v in {
        "type_code": _blank_to_none(row.get("시설유형코드")),  # '6 '처럼 뒤 공백이 있어서 다듬어요
        "detail": _blank_to_none(row.get("상세위치")),
    }.items() if v}
    return Record(_hazard("hydrant", "hydrants", lat, lon, HYDRANT_RADIUS_M, sido, sigungu,
                          row.get("시설번호"), attrs, row.get("데이터기준일자")), fixes)


def clean_child_zone(row: dict) -> Record | str:
    """어린이보호구역: 지정여부가 'N'(지정 안 됨)인 것만 빼요. 빈칸이 대부분이라 빈칸은 넣어요."""
    if (row.get("어린이보호구역지정여부") or "").strip().upper() == "N":
        return "보호구역 지정 안 됨"
    got = _area_and_point(row, None, None)  # 이 데이터엔 시도·시군구 칸이 없어서 주소로 정해요
    if isinstance(got, str):
        return got
    lat, lon, sido, sigungu, fixes = got
    attrs = {k: v for k, v in {
        "facility_type": _blank_to_none(row.get("시설종류")),
        "facility": _blank_to_none(row.get("대상시설명")),
        "cctv": _blank_to_none(row.get("CCTV설치여부")),
    }.items() if v}
    return Record(_hazard("child_zone", "child_zones", lat, lon, CHILD_ZONE_RADIUS_M, sido, sigungu,
                          None, attrs, row.get("데이터기준일자")), fixes)


def clean_parking_lot(row: dict) -> Record | str:
    name = _blank_to_none(row.get("주차장명"))
    if not name:
        return "주차장 이름 없음"
    got = _area_and_point(row, None, None)
    if isinstance(got, str):
        return got
    lat, lon, sido, sigungu, fixes = got
    hours = {}
    for key, label in (("weekday", "평일"), ("saturday", "토요일"), ("holiday", "공휴일")):
        s = normalize_hhmm(row.get(f"{label}운영시작시각"))
        e = normalize_hhmm(row.get(f"{label}운영종료시각"))
        if s and e:
            hours[key] = [s, e]
    attrs = {k: v for k, v in {
        "days": _blank_to_none(row.get("운영요일")),
        "payment": _blank_to_none(row.get("결제방법")),
        "note": _blank_to_none(row.get("특기사항")),
    }.items() if v}
    return Record({
        "source_ref": _blank_to_none(row.get("주차장관리번호")),
        "name": name,
        "owner_type": _blank_to_none(row.get("주차장구분")),
        "lot_type": _blank_to_none(row.get("주차장유형")),
        "lat": lat, "lon": lon, "sido": sido, "sigungu": sigungu,
        "address": _blank_to_none(row.get("소재지도로명주소")) or _blank_to_none(row.get("소재지지번주소")),
        "spaces": parse_int(row.get("주차구획수")),
        "fee_type": _blank_to_none(row.get("요금정보")),
        "base_minutes": parse_int(row.get("주차기본시간")),
        "base_fee": parse_int(row.get("주차기본요금")),
        "extra_minutes": parse_int(row.get("추가단위시간")),
        "extra_fee": parse_int(row.get("추가단위요금")),
        "hours": hours,
        "attrs": attrs,
        "data_date": parse_date(row.get("데이터기준일자")),
    }, fixes)


_DAYS = (("weekday", "평일"), ("saturday", "토요일"), ("holiday", "공휴일"))


def clean_no_parking_zone(row: dict) -> Record | str:
    """지정 주정차 금지구역: 좌표가 없어서 시군구와 시간만 정리해요."""
    location = _blank_to_none(row.get("상세위치"))
    if not location:
        return "상세위치 없음"
    sido = normalize_sido(row.get("시도명"))
    if not sido:
        return "시군구 알 수 없음"
    sigungu = sigungu_key(sido, row.get("시군구명"))
    if not sigungu:
        return "시군구 알 수 없음"
    fixes = []
    if row.get("시도명", "").strip() != sido:
        fixes.append("시도 이름 맞춤")
    if sido == "인천광역시" and sigungu in ("중구", "동구", "서구"):
        fixes.append("인천 옛 구 이름 (좌표가 없어 그대로 둠)")

    times: dict = {}
    issues = []
    for key, label in _DAYS:
        ban = time_pairs(row.get(f"{label}주정차금지시작시각"), row.get(f"{label}주정차금지종료시각"))
        allow = time_pairs(row.get(f"일시적주정차허용시작시각({label})"), row.get(f"일시적주정차허용종료시각({label})"))
        if ban is None:
            issues.append(f"{key}_ban")
        if allow is None:
            issues.append(f"{key}_allow")
        times[key] = {"ban": ban or [], "allow": allow or []}
    if issues:
        times["issues"] = issues
        fixes.append("시간 값 문제 (원문 확인 필요)")

    holiday = (row.get("명절허용여부") or "").strip().upper()
    return Record({
        "sido": sido, "sigungu": sigungu,
        "sigungu_code": _blank_to_none(row.get("시군구코드")),
        "road_name": _blank_to_none(row.get("도로명")),
        "location_text": location,
        "direction_code": _blank_to_none(row.get("지정방향구분코드")),
        "length_raw": _blank_to_none(row.get("금지구역총연장")),
        "zone_type_code": _blank_to_none(row.get("주정차금지유형코드")),
        "times": times,
        "holiday_allowed": True if holiday == "Y" else False if holiday == "N" else None,
        "start_date": parse_date(row.get("시행일자")),
        "end_date": parse_date(row.get("해제일자")),
        "agency": _blank_to_none(row.get("관리기관명")),
        "data_date": parse_date(row.get("데이터기준일자")),
    }, fixes)


_NOT_A_STOP_RE = re.compile(r"미정차|가상정류장|\(가상\)")


def clean_bus_stop(row: dict) -> Record | str:
    """버스정류장 (국토교통부 전국 버스정류장 위치정보, CP949).

    도시명("경상북도 안동시")은 정류장이 있는 곳이 아니라 그 정류장을 관리하는 BIS의 도시예요.
    (예: 전주 BIS가 완주군 정류장도 관리해요. 도시명으로 정하면 13%가 틀려요)
    그래서 시도·시군구는 비워 두고, 적재할 때 가장 가까운 소화전 기준으로 정해요.
    """
    name = _blank_to_none(row.get("정류장명"))
    if not name:
        return "정류장 이름 없음"
    if _NOT_A_STOP_RE.search(name):
        return "버스가 서지 않는 점 (미정차·가상)"
    pt = parse_point(row.get("위도"), row.get("경도"))
    if isinstance(pt, str):
        return pt
    lat, lon = pt
    attrs = {k: v for k, v in {
        "name": name,
        "system": _blank_to_none(row.get("관리도시명")),
        "system_city": _blank_to_none(row.get("도시명")),
    }.items() if v}
    return Record(_hazard("bus_stop", "bus_stops", lat, lon, BUS_STOP_RADIUS_M, None, None,
                          row.get("정류장번호"), attrs, row.get("정보수집일")))


# ---------------------------------------------------------------------------
# 교차로 (표준노드링크의 노드)
# ---------------------------------------------------------------------------
# 노드 유형: 101 교차로, 102 도로 시·종점, 103 속성변화점, 104 다리·터널 시·종점,
#           105 행정경계, 106 IC·JC 연결, 107 최소노드배치점 (노드 이름과 비교해서 확인)
# 도로 등급: 101 고속국도, 102 도시고속도로, 103 일반국도, 104 특별·광역시도,
#           105 국가지원지방도, 106 지방도, 107 시군구도 (도로 이름과 비교해서 확인)

INTERSECTION_LEGAL_M = 5        # 교차로 가장자리·도로 모퉁이 5m (제32조 2호)
LANE_WIDTH_M = 3.25             # 차로 하나 폭 (도시부 일반 3.0~3.5m)
INTERSECTION_NODE_TYPES = ("101", "106")
EXPRESSWAY_RANKS = frozenset({"101", "102"})


def intersection_radius(max_lanes: int | None) -> float:
    """교차로 가운데 점에서 쓸 반경.

    링크의 차로 수는 한 방향 기준이라, 도로 폭 = 차로 수 × 2방향 × 3.25m로 어림해요.
    교차로 가장자리는 가운데에서 (폭/2)만큼 떨어져 있고, 길가에 선 차는 옆으로 (폭/2)만큼 떨어져 있어서
    반경 = √((폭/2 + 5)² + (폭/2)²). 일방통행이면 폭을 넉넉하게 잡게 되는데, 피할 곳은 넉넉한 쪽이 안전해요.
    """
    lanes = max_lanes if max_lanes and max_lanes > 0 else 1
    half = lanes * 2 * LANE_WIDTH_M / 2
    return round(math.hypot(half + INTERSECTION_LEGAL_M, half), 1)


def clean_intersection(row: dict, data_date: date) -> Record | str:
    """노드 하나를 교차로로 넣을지 정해요.

    교차로로 보는 경우 (안전한 쪽으로 넉넉하게):
    - 노드 유형이 101(교차로)·106(IC·JC 연결)이거나
    - 실제로 서로 다른 노드 3개 이상과 이어져 있을 때 (도로 3갈래 이상)
    101인데 2갈래뿐인 노드도 넣어요. 지도에 없는 작은 골목이 붙은 교차로일 수 있어서요.
    """
    neighbors = row.get("neighbors") or 0
    if row.get("node_type") not in INTERSECTION_NODE_TYPES and neighbors < 3:
        return "교차로 아님"
    ranks = set(row.get("ranks") or [])
    if ranks and ranks <= EXPRESSWAY_RANKS:
        return "고속도로에만 붙은 노드"
    pt = parse_point(row.get("lat"), row.get("lon"))
    if isinstance(pt, str):
        return pt
    lat, lon = pt
    name = _blank_to_none(row.get("node_name"))
    attrs = {k: v for k, v in {
        "name": name,
        "node_type": row.get("node_type"),
        "neighbors": neighbors,
        "max_lanes": row.get("max_lanes"),
    }.items() if v is not None}
    return Record({
        "kind": "intersection", "lat": lat, "lon": lon,
        "radius_m": intersection_radius(row.get("max_lanes")),
        "sido": None, "sigungu": None, "source": "nodelink",
        "source_ref": row.get("node_id"), "attrs": attrs, "data_date": data_date,
    })
