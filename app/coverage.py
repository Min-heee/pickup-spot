"""시군구별 데이터 신뢰도 (설계서 4장 "데이터 신뢰도").

DB를 건드리지 않는 계산만 여기 두고, DB 조회는 app/main.py에서 해요.
"""

from __future__ import annotations

# 추천 결과를 믿을 수 있으려면 있어야 하는 데이터
REQUIRED_KINDS = ("parking_cctv", "crosswalk", "hydrant", "bus_stop")

KIND_LABELS = {
    "parking_cctv": "주정차 단속 CCTV",
    "crosswalk": "횡단보도",
    "hydrant": "소방용수시설",
    "bus_stop": "버스정류장",
    "child_zone": "어린이보호구역",
    "intersection": "교차로",
    "parking_lot": "주차장",
    "no_parking_zone": "지정 주정차 금지구역",
}

MESSAGES = {
    "높음": "이 지역은 필요한 정보가 모두 있어요.",
    "보통": "일부 정보가 부족해요.",
    "낮음": "이 지역은 정보가 많이 부족해요. 현장 표지판을 꼭 확인하세요.",
}


def reliability(counts: dict[str, int]) -> tuple[str, list[str]]:
    """종류별 건수로 신뢰도와 빠진 데이터를 정해요.

    - 높음: 필요한 4종이 모두 있음
    - 낮음: 주정차 CCTV와 횡단보도가 둘 다 없음
    - 보통: 그 밖 (하나 이상 빠짐)
    """
    missing = [k for k in REQUIRED_KINDS if counts.get(k, 0) == 0]
    if not missing:
        return "높음", []
    if "parking_cctv" in missing and "crosswalk" in missing:
        return "낮음", missing
    return "보통", missing
