"""지도 범위(bbox) 다루기. DB 없이 테스트할 수 있게 따로 뒀어요."""

from __future__ import annotations

# 한 번에 너무 넓은 범위를 달라고 하면 응답이 커져서 막아요 (경도·위도 0.05도 ≈ 가로 4.4km × 세로 5.5km)
MAX_SPAN_DEG = 0.05


def parse_bbox(raw: str) -> tuple[float, float, float, float]:
    """'서쪽경도,남쪽위도,동쪽경도,북쪽위도' 글자를 숫자 4개로 바꿔요. 문제가 있으면 ValueError."""
    parts = raw.split(",")
    if len(parts) != 4:
        raise ValueError("bbox는 '서쪽경도,남쪽위도,동쪽경도,북쪽위도' 4개 숫자여야 해요")
    try:
        west, south, east, north = (float(p) for p in parts)
    except ValueError:
        raise ValueError("bbox에 숫자가 아닌 값이 있어요") from None
    if not (west < east and south < north):
        raise ValueError("bbox의 서쪽<동쪽, 남쪽<북쪽이어야 해요")
    if not (124 <= west and east <= 132 and 33 <= south and north <= 39):
        raise ValueError("우리나라 범위(경도 124~132, 위도 33~39) 밖이에요")
    if east - west > MAX_SPAN_DEG or north - south > MAX_SPAN_DEG:
        raise ValueError(f"범위가 너무 넓어요 (가로·세로 {MAX_SPAN_DEG}도 이하로 확대해 주세요)")
    return west, south, east, north
