"""차가 먼저 기다릴 때의 추천: 가까운 주차장 (설계서 4장 "차가 먼저").

차가 길가에서 5분 넘게 기다리면 법적으로 '주차'예요. 그래서 이 모드에서는 길가 대신 주차장을 추천해요.

순서
  ① 만날 곳 500m 안의 주차장을 찾아요                 ← load_lots (DB)
  ② 지금 열려 있고 30분 넘게 더 여는 곳만 남겨요        ← closes_at
  ③ 걷는 거리와 30분 요금으로 점수를 매겨요            ← score
  ④ 상위 3곳에 이유와 경고를 붙여요                   ← reason, warnings

DB를 쓰는 건 load_lots 하나뿐이에요. 나머지는 DB 없이 테스트할 수 있는 계산이에요.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.geo import distance_m
from app.recommend import walk_minutes

KST = ZoneInfo("Asia/Seoul")

SEARCH_M = 500           # 만날 곳에서 이 거리 안의 주차장만 봐요
WAIT_MIN = 30            # 차가 기다리는 시간으로 어림해요. 이만큼은 더 열려 있어야 추천해요
CLOSING_WARN_MIN = 60    # 이 시간 안에 닫으면 경고해요
FEE_CAP_WON = 3000       # 30분 요금이 이 이상이면 요금 점수 0
UNKNOWN_FEE_SCORE = 0.5  # 요금 정보가 없으면 중간 점수
SAME_LOT_M = 20          # 이름이 같고 이만큼 가까우면 같은 주차장으로 봐요 (중복 등록)
TOP_N = 3
WEIGHTS = {"walk": 0.6, "fee": 0.4}

# 관공서 공휴일 (일요일은 따로 처리해요).
# 한국천문연구원 달력자료로 확인했어요 (2027년은 2026-06-30 생성본, 우주항공청 공식 발표 전).
# 2026년 법 개정으로 2027년부터 노동절·제헌절도 공휴일이에요.
# 해마다 공식 월력요항이 나오면 고쳐야 해요. HOLIDAYS_KNOWN_UNTIL 뒤로는 일요일만 공휴일로 봐요.
HOLIDAYS = frozenset(date.fromisoformat(d) for d in (
    "2026-12-25",
    "2027-01-01", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09", "2027-03-01",
    "2027-05-01", "2027-05-03", "2027-05-05", "2027-05-13", "2027-06-06", "2027-07-17",
    "2027-07-19", "2027-08-15", "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16",
    "2027-10-03", "2027-10-04", "2027-10-09", "2027-10-11", "2027-12-25", "2027-12-27",
))
HOLIDAYS_KNOWN_UNTIL = date(2027, 12, 31)

DAY_LABELS = {"weekday": "평일", "saturday": "토요일", "holiday": "공휴일"}

NO_LOT_MESSAGE = (
    f"만날 곳 {SEARCH_M}m 안에 주차장 자료가 없어요. "
    "지도 앱에서 주변 주차장을 찾아보거나, '사람이 먼저' 모드로 잠깐 서서 태울 길가를 찾아보세요."
)
ALL_CLOSED_MESSAGE = (
    f"만날 곳 {SEARCH_M}m 안의 주차장이 지금 운영하지 않거나 {WAIT_MIN}분 안에 닫아요. "
    "'사람이 먼저' 모드로 잠깐 서서 태울 길가를 찾아보세요."
)
GUIDE = "주차장에 세운 뒤 상대에게 도착했다고 연락해 주세요. 길가에서 5분 넘게 기다리면 주차가 돼요."


@dataclass(frozen=True)
class Lot:
    id: int
    name: str
    lat: float
    lng: float
    dist_m: float
    owner_type: str | None = None   # 공영 / 민영
    lot_type: str | None = None     # 노외 / 노상 / 부설
    address: str | None = None
    spaces: int | None = None
    fee_type: str | None = None     # 무료 / 유료 / 혼합
    base_minutes: int | None = None
    base_fee: int | None = None
    extra_minutes: int | None = None
    extra_fee: int | None = None
    hours: dict[str, list[str]] = field(default_factory=dict)  # {"weekday": ["09:00", "18:00"], ...}
    days: str | None = None         # 운영요일, 예: "평일+토요일"


# ── 운영 시간 ─────────────────────────────────────────────────────

def day_type(d: date) -> str:
    """그날 주차장 운영 시간 중 어느 줄을 볼지: weekday / saturday / holiday (일요일·공휴일)."""
    if d.weekday() == 6 or d in HOLIDAYS:
        return "holiday"
    if d.weekday() == 5:
        return "saturday"
    return "weekday"


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def window(lot: Lot, d: date) -> tuple[int, int] | None:
    """그날 여는 시간을 자정부터 센 분으로 (시작, 끝). 쉬는 날이면 None.

    - 운영요일에 그날이 없으면 쉬어요
    - 시작과 끝이 같으면("00:00~00:00") 쉬는 날로 봐요
    - "23:59"에 닫으면 자정까지, "00:01"에 열면 자정부터 여는 걸로 봐요
      (하루 종일 여는 곳을 1분 모자라게 적은 자료가 많아요. 데이터조사.md 문제 25)
    - 끝이 시작보다 이르면 다음 날 새벽까지 열어요 (예: 18:00~02:00 → 1080~1560)
    """
    dt = day_type(d)
    if lot.days and DAY_LABELS[dt] not in lot.days.split("+"):
        return None
    pair = lot.hours.get(dt)
    if not pair:
        return None
    start, end = _minutes(pair[0]), _minutes(pair[1])
    if start == end:
        return None
    if start == 1:
        start = 0
    if end == 23 * 60 + 59:
        end = 24 * 60
    if end < start:
        end += 24 * 60
    return start, end


def _midnight(d: date) -> datetime:
    return datetime.combine(d, time(), tzinfo=KST)


def closes_at(lot: Lot, at: datetime) -> datetime | None:
    """at에 열려 있으면 닫는 시각, 닫혀 있으면 None. 자정에 이어서 여는 날은 이어 붙여요 (24시간 주차장)."""
    at = at.astimezone(KST)
    today = at.date()
    for d in (today - timedelta(days=1), today):  # 어제 밤부터 새벽까지 여는 경우도 봐요
        w = window(lot, d)
        if w and _midnight(d) + timedelta(minutes=w[0]) <= at < _midnight(d) + timedelta(minutes=w[1]):
            close = _midnight(d) + timedelta(minutes=w[1])
            for _ in range(7):  # 닫는 시각이 자정이고 다음 날이 0시부터 열면 이어서 열려 있어요
                nxt = close.date()
                w2 = window(lot, nxt) if close == _midnight(nxt) else None
                if not w2 or w2[0] != 0:
                    break
                close = _midnight(nxt) + timedelta(minutes=w2[1])
            return close
    return None


def hours_text(lot: Lot, at: datetime) -> str:
    """오늘 운영 시간 한 줄. 예: "24시간", "오늘 09:00~22:00", "오늘 18:00~다음 날 02:00"."""
    at = at.astimezone(KST)
    close = closes_at(lot, at)
    if close is not None and close - at >= timedelta(hours=24):
        return "24시간"
    w = window(lot, at.date())
    if w is None:
        return "오늘 쉬어요"
    s, e = w
    start = f"{s // 60:02d}:{s % 60:02d}"
    end = f"{e % 1440 // 60:02d}:{e % 60:02d}"
    if e == 1440:
        end = "24:00"
    return f"오늘 {start}~{'다음 날 ' if e > 1440 else ''}{end}"


# ── 요금 ──────────────────────────────────────────────────────────

def fee_for(lot: Lot, minutes: int = WAIT_MIN) -> int | None:
    """minutes분 세웠을 때 요금(원). 모르면 None."""
    if lot.fee_type == "무료":
        return 0
    if lot.base_fee is None:
        return None
    base_min = lot.base_minutes or 0
    if minutes <= base_min:
        return lot.base_fee
    if not lot.extra_minutes or lot.extra_fee is None:
        return None  # 기본 시간을 넘으면 얼마인지 몰라요
    return lot.base_fee + math.ceil((minutes - base_min) / lot.extra_minutes) * lot.extra_fee


def fee_text(lot: Lot) -> str:
    fee = fee_for(lot)
    if fee is None:
        if lot.base_fee is not None and lot.base_minutes:
            return f"기본 {lot.base_minutes}분 {lot.base_fee:,}원 (그 뒤 요금은 정보 없음)"
        return "요금 정보 없음"
    if fee == 0:
        return "무료" if lot.fee_type == "무료" else f"{WAIT_MIN}분 무료"
    return f"{WAIT_MIN}분에 약 {fee:,}원"


# ── 점수와 고르기 ─────────────────────────────────────────────────

def score_parts(lot: Lot) -> dict[str, float]:
    fee = fee_for(lot)
    return {
        "walk": max(0.0, 1 - lot.dist_m / SEARCH_M),
        "fee": UNKNOWN_FEE_SCORE if fee is None else 1 - min(fee, FEE_CAP_WON) / FEE_CAP_WON,
    }


def score(lot: Lot) -> float:
    return round(sum(WEIGHTS[k] * v for k, v in score_parts(lot).items()), 4)


def kind_label(lot: Lot) -> str:
    kind = f"{lot.lot_type}주차장" if lot.lot_type else "주차장"
    return f"{lot.owner_type} {kind}" if lot.owner_type else kind


def reason(lot: Lot, at: datetime) -> str:
    spaces = f"(주차면 {lot.spaces}면)" if lot.spaces else ""
    return (f"{kind_label(lot)}이에요{spaces}. {fee_text(lot)}, {hours_text(lot, at)}. "
            f"만날 곳에서 걸어서 약 {walk_minutes(lot.dist_m)}분이에요.")


def warnings(lot: Lot, at: datetime) -> list[str]:
    out = []
    close = closes_at(lot, at)
    if close is not None and close - at.astimezone(KST) < timedelta(minutes=CLOSING_WARN_MIN):
        out.append(f"{close:%H:%M}에 닫아요. 오래 기다리게 되면 다른 곳을 고르세요.")
    if fee_for(lot) is None:
        out.append("요금 정보가 부족해요. 입구에서 요금을 확인하세요.")
    return out


def _spot(rank: int, lot: Lot, at: datetime) -> dict:
    close = closes_at(lot, at)
    return {
        "rank": rank,
        "kind": "parking",
        "lot_id": lot.id,
        "name": lot.name,
        "lat": round(lot.lat, 7),
        "lng": round(lot.lng, 7),
        "owner_type": lot.owner_type,
        "lot_type": lot.lot_type,
        "address": lot.address,
        "spaces": lot.spaces,
        "distance_m": round(lot.dist_m),
        "walk_min": walk_minutes(lot.dist_m),
        "fee_30min": fee_for(lot),
        "fee_text": fee_text(lot),
        "hours_text": hours_text(lot, at),
        "closes_at": close.isoformat() if close else None,
        "score": score(lot),
        "reason": reason(lot, at),
        "warnings": warnings(lot, at),
    }


def recommend_parking(lots: list[Lot], at: datetime) -> dict:
    """주차장 후보 전체와 기준 시각을 받아 추천 결과를 만들어요."""
    at = at.astimezone(KST)
    excluded: Counter[str] = Counter()
    allowed: list[Lot] = []
    for lot in lots:
        close = closes_at(lot, at)
        if close is None:
            excluded["closed"] += 1
        elif close - at < timedelta(minutes=WAIT_MIN):
            excluded["closing_soon"] += 1
        else:
            allowed.append(lot)

    chosen: list[Lot] = []
    for lot in sorted(allowed, key=lambda x: (-score(x), x.dist_m, x.id)):
        if any(o.name == lot.name and distance_m(o.lat, o.lng, lot.lat, lot.lng) < SAME_LOT_M for o in chosen):
            continue  # 같은 주차장이 두 번 등록된 경우
        chosen.append(lot)
        if len(chosen) == TOP_N:
            break

    message = None
    if not lots:
        message = NO_LOT_MESSAGE
    elif not chosen:
        message = ALL_CLOSED_MESSAGE
    labels = {"closed": "지금 운영 안 함", "closing_soon": f"{WAIT_MIN}분 안에 닫음"}
    return {
        "at": at.isoformat(timespec="minutes"),
        "day_type": DAY_LABELS[day_type(at.date())],
        "spots": [_spot(i, lot, at) for i, lot in enumerate(chosen, start=1)],
        "message": message,
        "guide": GUIDE if chosen else None,
        "suggest_mode": "person_first" if not chosen else None,
        "stats": {
            "candidates": len(lots),
            "excluded": sum(excluded.values()),
            "excluded_by": [{"kind": k, "label": labels[k], "count": n} for k, n in excluded.most_common()],
        },
    }


# ── DB ────────────────────────────────────────────────────────────

LOTS_SQL = """
with p as (select ST_SetSRID(ST_MakePoint(%(lng)s, %(lat)s), 4326)::geography as g)
select l.id, l.name, ST_Y(l.geom::geometry), ST_X(l.geom::geometry), ST_Distance(l.geom, p.g),
       l.owner_type, l.lot_type, l.address, l.spaces, l.fee_type,
       l.base_minutes, l.base_fee, l.extra_minutes, l.extra_fee, l.hours, l.attrs->>'days'
from parking_lots l, p
where ST_DWithin(l.geom, p.g, %(search_m)s)
"""


def load_lots(conn, lat: float, lng: float) -> list[Lot]:
    rows = conn.execute(LOTS_SQL, {"lat": lat, "lng": lng, "search_m": SEARCH_M}).fetchall()
    return [Lot(*row) for row in rows]


def now_kst() -> datetime:
    return datetime.now(KST)
