"""사람이 먼저 기다릴 때의 추천 (설계서 4장 "사람이 먼저").

순서
  ① 만날 곳 200m 안의 도로를 10m 간격 점으로 나눠요 (후보 지점) ← load_candidates (DB)
  ② 피할 곳에 걸리는 후보를 빼요                                 ← blocking_kinds
  ③ 남은 후보에 점수를 매겨요                                     ← score
  ④ 서로 30m 이상 떨어진 상위 3곳을 골라요                         ← pick
  ⑤ 이유와 경고를 붙여요                                          ← reason, warnings

DB를 쓰는 건 load_candidates 하나뿐이에요. 나머지는 DB 없이 테스트할 수 있는 계산이에요.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field

from app.coverage import KIND_LABELS
from app.geo import distance_m
from pipeline.clean import CHILD_ZONE_RADIUS_M, LANE_WIDTH_M

SEARCH_M = 200           # 만날 곳에서 이 거리 안의 도로만 봐요
STEP_M = 10              # 도로를 이 간격의 점으로 나눠요
MAX_SPEED_KMH = 80       # 제한속도가 이 이상인 길은 빼요. 자동차전용도로 표시가 데이터에 없어서 대신 써요
CHILD_HARD_M = 100       # 어린이보호구역 시설에서 이 거리 안은 빼요
CHILD_WARN_M = CHILD_ZONE_RADIUS_M  # 300m. 이 거리 안은 경고를 붙이고 점수를 깎아요
CCTV_FAR_M = 150         # 단속 카메라가 이만큼 떨어져 있으면 감점이 없어요
# 횡단보도 자료가 없는 시군구(230곳 중 171곳)에서는 교차로마다 횡단보도가 있다고 보고 교차로 반경을 넓혀요.
# 교차로 반경은 "가장자리 5m"까지만 덮어요. 횡단보도는 가장자리에 붙어 있고(폭 약 4m) 그 앞뒤 10m가 금지라서,
# 가장자리에서 14m까지 빼야 해요. 정지선 때문에 횡단보도가 조금 물러나 있는 경우까지 덮게 14m를 통째로 더해요.
NO_CROSSWALK_EXTRA_M = 14.0
LOOKUP_M = 150           # 어린이보호구역 말고 피할 곳을 찾는 거리 (가장 큰 반경 + 여유 폭보다 커야 해요)
MIN_GAP_M = 30           # 추천 지점끼리 이만큼은 떨어져 있어야 해요
TOP_N = 3
WALK_DETOUR = 1.3        # 실제 걷는 길은 직선보다 길어요. 직선거리에 이만큼 곱해서 어림해요
WALK_M_PER_MIN = 80      # 걷는 속도 (분당 80m ≈ 시속 4.8km)

LANE_SCORES = {1: 1.0, 2: 0.6, 3: 0.3}  # 4차로 이상은 0.1
WEIGHTS = {"walk": 0.45, "lanes": 0.30, "cctv": 0.15, "child": 0.10}

NO_ROAD_MESSAGE = (
    f"만날 곳 {SEARCH_M}m 안에 차가 잠깐 설 수 있는 도로가 데이터에 없어요. "
    "'차가 먼저' 모드로 가까운 주차장을 찾아보세요."
)
ALL_BLOCKED_MESSAGE = (
    f"만날 곳 {SEARCH_M}m 안의 길가가 모두 교차로·횡단보도·정류장 같은 피할 곳에 걸려요. "
    "'차가 먼저' 모드로 가까운 주차장을 찾아보세요."
)


@dataclass(frozen=True)
class Candidate:
    """후보 지점 하나. 표준노드링크의 링크(한 방향 도로) 위 점이에요."""

    link_id: str
    road_name: str | None
    lanes: int
    lat: float
    lng: float
    dist_m: float                 # 만날 곳까지 직선거리
    heading: float | None         # 차가 가는 방향 (북 = 0도, 시계 방향)
    # 어린이보호구역 말고 피할 곳: 종류 → (가장 가까운 거리, 반경 밖으로 떨어진 거리). 150m 안의 것만 있어요
    near: dict[str, tuple[float, float]] = field(default_factory=dict)
    child_m: float | None = None  # 가장 가까운 어린이보호구역 시설까지 거리 (300m 안일 때만)
    child_name: str | None = None


def lateral_margin(lanes: int) -> float:
    """후보 점과 실제로 차가 서는 길가 사이가 최대 얼마나 어긋날 수 있는지(m).

    표준노드링크는 방향마다 선을 따로 그리고, 마주 보는 두 선을 도로 폭과 상관없이 12m 떨어뜨려 그려요.
    그래서 선 위의 점은 실제 오른쪽 길가와 최대 "차로 수 × 3.25m"까지 어긋나요.
    피할 곳 반경에 이만큼을 더해서 빼면, 차가 길가 어디에 서도 반경 안에 들어가지 않아요.
    (점에서 반경+여유 밖이면, 점에서 여유만큼 옮긴 곳은 반경 밖이에요: 삼각부등식)
    """
    return max(lanes, 1) * LANE_WIDTH_M


def blocking_kinds(c: Candidate) -> list[str]:
    """이 후보를 빼게 만드는 피할 곳 종류들. 빈 목록이면 추천해도 돼요."""
    margin = lateral_margin(c.lanes)
    kinds = [kind for kind, (_, clearance) in c.near.items() if clearance < margin]
    if c.child_m is not None and c.child_m < CHILD_HARD_M + margin:
        kinds.append("child_zone")
    return sorted(kinds)


def _cctv_m(c: Candidate) -> float | None:
    return c.near["parking_cctv"][0] if "parking_cctv" in c.near else None


def _ramp(d: float | None, low: float, high: float) -> float:
    """d가 low 이하면 0, high 이상이면 1, 사이는 비례. 근처에 없으면(None) 1."""
    if d is None:
        return 1.0
    return min(1.0, max(0.0, (d - low) / (high - low)))


def score_parts(c: Candidate) -> dict[str, float]:
    return {
        "walk": max(0.0, 1 - c.dist_m / SEARCH_M),        # 가까울수록
        "lanes": LANE_SCORES.get(c.lanes, 0.1),          # 좁은 길일수록 (큰길에 서면 위험해요)
        "cctv": _ramp(_cctv_m(c), 0, CCTV_FAR_M),        # 단속 구간에서 멀수록
        "child": _ramp(c.child_m, CHILD_HARD_M, CHILD_WARN_M),  # 어린이보호구역에서 멀수록
    }


def score(c: Candidate) -> float:
    """0~1점. 높을수록 좋은 자리예요."""
    parts = score_parts(c)
    return round(sum(WEIGHTS[k] * v for k, v in parts.items()), 4)


def pick(allowed: list[Candidate], n: int = TOP_N, gap_m: float = MIN_GAP_M) -> list[Candidate]:
    """점수 높은 순으로 고르되, 이미 고른 곳과 gap_m 안이면 건너뛰어요.

    점수가 같으면 가까운 곳, 그다음 링크 번호 순이라 같은 입력엔 늘 같은 결과가 나와요.
    """
    chosen: list[Candidate] = []
    for c in sorted(allowed, key=lambda c: (-score(c), c.dist_m, c.link_id, c.lat, c.lng)):
        if all(distance_m(c.lat, c.lng, o.lat, o.lng) >= gap_m for o in chosen):
            chosen.append(c)
            if len(chosen) == n:
                break
    return chosen


SIDES = ("북", "북동", "동", "남동", "남", "남서", "서", "북서")


def curb_side(heading: float | None) -> str | None:
    """차가 서는 쪽(진행 방향의 오른쪽)이 도로의 어느 편인지. 예: 북쪽으로 가는 차 → 동쪽 길가."""
    if heading is None:
        return None
    return SIDES[round(((heading + 90) % 360) / 45) % 8]


def walk_minutes(dist_m: float) -> int:
    return max(1, math.ceil(dist_m * WALK_DETOUR / WALK_M_PER_MIN))


def spot_name(c: Candidate) -> str:
    """예: "강남대로61길 남쪽 길가"."""
    road = c.road_name or "이름 없는 길"
    side = curb_side(c.heading)
    return f"{road} {side}쪽 길가" if side else f"{road} 길가"


def nearest_hazard(c: Candidate) -> dict | None:
    """가장 가까운 피할 곳 (어린이보호구역 빼고, 150m 안)."""
    if not c.near:
        return None
    kind, (d, _) = min(c.near.items(), key=lambda kv: kv[1][0])
    return {"kind": kind, "label": KIND_LABELS.get(kind, kind), "distance_m": round(d)}


def reason(c: Candidate) -> str:
    """추천 이유 한 줄."""
    parts = [f"{spot_name(c)}(편도 {c.lanes}차로)예요."]
    near = nearest_hazard(c)
    if near:
        parts.append(f"가장 가까운 피할 곳({near['label']})까지 {near['distance_m']}m예요.")
    else:
        parts.append(f"{LOOKUP_M}m 안에 피할 곳이 없어요.")
    parts.append(f"만날 곳에서 걸어서 약 {walk_minutes(c.dist_m)}분이에요.")
    return " ".join(parts)


def warnings(c: Candidate) -> list[str]:
    """추천은 하지만 현장에서 꼭 확인할 것들."""
    out = []
    if c.child_m is not None:
        near = f"{c.child_name}에서 {c.child_m:.0f}m" if c.child_name else f"시설에서 {c.child_m:.0f}m"
        out.append(f"어린이보호구역일 수 있어요({near}). 빨간 노면이나 보호구역 표지판이 있으면 세우지 마세요.")
    cctv = _cctv_m(c)
    if cctv is not None:
        out.append(f"{cctv:.0f}m 거리에 주정차 단속 카메라가 있어요. 단속 구간일 수 있으니 현장 표지를 확인하세요.")
    return out


def _spot(rank: int, c: Candidate) -> dict:
    return {
        "rank": rank,
        "kind": "roadside",
        "lat": round(c.lat, 7),
        "lng": round(c.lng, 7),
        "name": spot_name(c),
        "road_name": c.road_name,
        "lanes": c.lanes,
        "side": curb_side(c.heading),
        "heading": None if c.heading is None else round(c.heading),  # 차가 가는 방향 (북 = 0도). 화면의 길 그림에 써요
        "distance_m": round(c.dist_m),
        "walk_min": walk_minutes(c.dist_m),
        "score": score(c),
        "nearest_hazard": nearest_hazard(c),
        "reason": reason(c),
        "warnings": warnings(c),
        "link_id": c.link_id,
    }


def recommend(cands: list[Candidate]) -> dict:
    """후보 전체를 받아 추천 결과(추천 지점, 뺀 이유 통계, 안내 문구)를 만들어요."""
    by_kind: Counter[str] = Counter()
    allowed = []
    for c in cands:
        kinds = blocking_kinds(c)
        if kinds:
            by_kind.update(kinds)
        else:
            allowed.append(c)
    spots = [_spot(i, c) for i, c in enumerate(pick(allowed), start=1)]

    message = None
    if not cands:
        message = NO_ROAD_MESSAGE
    elif not spots:
        message = ALL_BLOCKED_MESSAGE
    return {
        "spots": spots,
        "message": message,
        "suggest_mode": "car_first" if not spots else None,
        "stats": {
            "candidates": len(cands),
            "excluded": len(cands) - len(allowed),
            # 한 후보가 여러 종류에 걸릴 수 있어서, 종류별 합은 excluded보다 클 수 있어요
            "excluded_by": [
                {"kind": k, "label": KIND_LABELS.get(k, k), "count": n} for k, n in by_kind.most_common()
            ],
            "child_zone_warned": sum(1 for c in allowed if c.child_m is not None),
        },
    }


# ── DB ────────────────────────────────────────────────────────────────

CANDIDATES_SQL = """
with p as (
    select ST_SetSRID(ST_MakePoint(%(lng)s, %(lat)s), 4326)::geography as g
),
links as (  -- 만날 곳 200m 안의 도로 중 차가 잠깐 설 수 있는 길만
    select l.link_id, l.road_name, coalesce(l.lanes, 1) as lanes, l.geom::geometry as gm, l.length_m
    from road_links l, p
    where ST_DWithin(l.geom, p.g, %(search_m)s)
      and l.road_rank not in ('101', '102')      -- 고속국도·도시고속도로
      and l.road_type = '000'                    -- 다리·터널·고가도로·지하차도
      and coalesce(l.max_spd, 0) < %(max_speed)s
      and l.length_m >= %(step_m)s
),
cand as (  -- 링크를 10m 간격 점으로 나누고, 점마다 차가 가는 방향을 구해요
    select k.link_id, k.road_name, k.lanes,
           ST_LineInterpolatePoint(k.gm, s.f)::geography as g,
           degrees(ST_Azimuth(ST_LineInterpolatePoint(k.gm, greatest(s.f - s.h, 0))::geography,
                              ST_LineInterpolatePoint(k.gm, least(s.f + s.h, 1))::geography)) as heading
    from links k
    cross join lateral generate_series(1, floor(k.length_m / %(step_m)s)::int) as i
    cross join lateral (select i * %(step_m)s / k.length_m as f, 0.5 * %(step_m)s / k.length_m as h) s
)
select c.link_id, c.road_name, c.lanes, ST_Y(c.g::geometry), ST_X(c.g::geometry),
       ST_Distance(c.g, p.g), c.heading, coalesce(n.near, '{}'::jsonb), z.d, z.name
from cand c
cross join p
left join lateral (  -- 어린이보호구역 말고 피할 곳: 종류별로 가장 가까운 거리와 반경 밖 여유
    select jsonb_object_agg(x.kind, jsonb_build_array(x.d, x.clearance)) as near
    from (select h.kind, min(ST_Distance(h.geom, c.g)) as d,
                 min(ST_Distance(h.geom, c.g) - h.radius_m
                     -- 횡단보도 자료가 없는 시군구의 교차로는 반경을 넓혀요
                     - case when h.kind = 'intersection' and not exists (
                                select 1 from coverage cv
                                where cv.sido = h.sido and cv.sigungu = h.sigungu and cv.kind = 'crosswalk')
                            then %(no_crosswalk_extra_m)s else 0 end) as clearance
          from hazard_points h
          where h.kind <> 'child_zone' and ST_DWithin(h.geom, c.g, %(lookup_m)s)
          group by h.kind) x
) n on true
left join lateral (  -- 가장 가까운 어린이보호구역 시설
    select ST_Distance(h.geom, c.g) as d, h.attrs->>'facility' as name
    from hazard_points h
    where h.kind = 'child_zone' and ST_DWithin(h.geom, c.g, %(child_warn_m)s)
    order by 1
    limit 1
) z on true
where ST_DWithin(c.g, p.g, %(search_m)s)
"""

SQL_PARAMS = {
    "search_m": SEARCH_M, "step_m": STEP_M, "max_speed": MAX_SPEED_KMH,
    "lookup_m": LOOKUP_M, "child_warn_m": CHILD_WARN_M, "no_crosswalk_extra_m": NO_CROSSWALK_EXTRA_M,
}


def load_candidates(conn, lat: float, lng: float) -> list[Candidate]:
    rows = conn.execute(CANDIDATES_SQL, {**SQL_PARAMS, "lat": lat, "lng": lng}).fetchall()
    return [
        Candidate(
            link_id=link_id, road_name=road_name, lanes=lanes, lat=c_lat, lng=c_lng,
            dist_m=dist, heading=heading,
            near={kind: (d, clr) for kind, (d, clr) in near.items()},
            child_m=child_m, child_name=child_name,
        )
        for link_id, road_name, lanes, c_lat, c_lng, dist, heading, near, child_m, child_name in rows
    ]
