"""공유 링크 (설계서 5장 화면 흐름 4~5).

- 링크에는 고른 만남 지점만 담아요. 내 위치나 상대 위치는 서버에 남기지 않아요 (설계서 2장 원칙 4).
- 지점 이름은 사용자가 보낸 글이 아니라 서버가 DB에서 다시 찾아요.
  그래서 링크로 아무 글이나 띄울 수 없어요. 사용자가 적는 건 "만날 곳 이름"(40자) 하나뿐이에요.
- 24시간 뒤 만료되고, 만료된 링크는 새 링크를 만들 때 지워요.
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import timedelta
from typing import Literal
from urllib.parse import quote

from pydantic import BaseModel, Field

from app.parking import Lot, kind_label
from app.recommend import curb_side

SHARE_TTL = timedelta(hours=24)
PLACE_NAME_MAX = 40
ROAD_SNAP_M = 15  # 길가를 공유할 때, 보낸 좌표가 그 도로에서 이 거리 안이어야 해요
ID_RE = re.compile(r"^[A-Za-z0-9_-]{8}$")

HEADLINES = {
    "person_first": ("여기서 기다려 주세요", "차가 이 길가에 잠깐 서서 태울게요."),
    "car_first": ("여기로 와 주세요", "차는 이 주차장에서 기다려요."),
}


class ShareIn(BaseModel):
    """공유 링크 만들기 요청."""

    mode: Literal["person_first", "car_first"]
    ref: str = Field(..., max_length=20, description="person_first: 추천의 link_id, car_first: 추천의 lot_id")
    lat: float = Field(..., ge=33, le=39)
    lng: float = Field(..., ge=124, le=132)
    place_name: str | None = Field(None, max_length=200, description="만날 곳 이름 (예: 강남역 11번 출구)")


def new_id() -> str:
    """링크 주소에 넣을 무작위 글자 8개 (64가지 글자 × 8자리 ≈ 281조 가지라 짐작할 수 없어요)."""
    return secrets.token_urlsafe(6)


def clean_place_name(raw: str | None) -> str | None:
    """사용자가 적은 만날 곳 이름을 정리해요. 줄바꿈 같은 제어 문자는 공백으로 바꾸고, 공백은 하나로 줄여요."""
    if raw is None:
        return None
    text = "".join(" " if unicodedata.category(ch)[0] == "C" else ch for ch in raw)
    text = " ".join(text.split())
    if not text:
        return None
    if len(text) > PLACE_NAME_MAX:
        raise ValueError(f"만날 곳 이름은 {PLACE_NAME_MAX}자까지 적을 수 있어요")
    return text


def kakao_links(name: str, lat: float, lng: float) -> dict[str, str]:
    """카카오맵 길찾기·지도 링크. 키 없이 쓸 수 있어요. 링크가 쉼표로 칸을 나눠서 이름의 쉼표는 빼요."""
    label = quote(name.replace(",", " "), safe="")
    return {
        "route": f"https://map.kakao.com/link/to/{label},{lat:.7f},{lng:.7f}",
        "map": f"https://map.kakao.com/link/map/{label},{lat:.7f},{lng:.7f}",
    }


# ── DB ────────────────────────────────────────────────────────────

ROADSIDE_SQL = """
with p as (select ST_SetSRID(ST_MakePoint(%(lng)s, %(lat)s), 4326)::geography as g)
select l.road_name, coalesce(l.lanes, 1), ST_Distance(l.geom, p.g),
       degrees(ST_Azimuth(ST_LineInterpolatePoint(l.geom::geometry, greatest(s.f - s.h, 0))::geography,
                          ST_LineInterpolatePoint(l.geom::geometry, least(s.f + s.h, 1))::geography))
from road_links l
cross join p
cross join lateral (select ST_LineLocatePoint(l.geom::geometry, p.g::geometry) as f,
                           5.0 / greatest(l.length_m, 10) as h) s
where l.link_id = %(ref)s
"""

LOT_SQL = """
select name, owner_type, lot_type, address, ST_Y(geom::geometry), ST_X(geom::geometry)
from parking_lots where id = %s
"""

INSERT_SQL = """
insert into shares (id, mode, place_name, spot_name, spot_detail, geom, expires_at)
values (%(id)s, %(mode)s, %(place_name)s, %(spot_name)s, %(spot_detail)s,
        ST_SetSRID(ST_MakePoint(%(lng)s, %(lat)s), 4326)::geography, now() + %(ttl)s)
on conflict (id) do nothing
returning expires_at
"""

SELECT_SQL = """
select mode, place_name, spot_name, spot_detail, ST_Y(geom::geometry), ST_X(geom::geometry),
       expires_at, expires_at <= now()
from shares where id = %s
"""


class SpotNotFound(ValueError):
    """공유하려는 지점을 DB에서 찾지 못했어요."""


def find_spot(conn, req: ShareIn) -> tuple[str, str | None, float, float]:
    """공유할 지점의 (이름, 설명, 위도, 경도)를 DB에서 찾아요."""
    if req.mode == "car_first":
        if not req.ref.isdigit():
            raise SpotNotFound("주차장 번호가 아니에요")
        row = conn.execute(LOT_SQL, (int(req.ref),)).fetchone()
        if row is None:
            raise SpotNotFound("없는 주차장이에요")
        name, owner_type, lot_type, address, lat, lng = row
        kind = kind_label(Lot(id=0, name=name, lat=lat, lng=lng, dist_m=0, owner_type=owner_type, lot_type=lot_type))
        return name, " · ".join(x for x in (kind, address) if x), lat, lng

    row = conn.execute(ROADSIDE_SQL, {"ref": req.ref, "lat": req.lat, "lng": req.lng}).fetchone()
    if row is None:
        raise SpotNotFound("없는 도로예요")
    road_name, lanes, dist, heading = row
    if dist > ROAD_SNAP_M:
        raise SpotNotFound(f"그 도로에서 {dist:.0f}m 떨어진 곳이에요. 추천 지점을 공유해 주세요")
    side = curb_side(heading)
    road = road_name or "이름 없는 길"
    name = f"{road} {side}쪽 길가" if side else f"{road} 길가"
    return name, f"편도 {lanes}차로", req.lat, req.lng


def create_share(conn, req: ShareIn) -> dict:
    """공유 링크를 만들어요. 만료된 링크는 이때 지워요."""
    place_name = clean_place_name(req.place_name)
    spot_name, spot_detail, lat, lng = find_spot(conn, req)
    conn.execute("delete from shares where expires_at <= now()")
    for _ in range(5):  # 같은 글자가 이미 있으면(거의 없지만) 다시 뽑아요
        share_id = new_id()
        row = conn.execute(
            INSERT_SQL,
            {"id": share_id, "mode": req.mode, "place_name": place_name, "spot_name": spot_name,
             "spot_detail": spot_detail, "lat": lat, "lng": lng, "ttl": SHARE_TTL},
        ).fetchone()
        if row is not None:
            conn.commit()
            return {"id": share_id, "path": f"/s/{share_id}", "expires_at": row[0].isoformat()}
    raise RuntimeError("공유 링크 번호를 만들지 못했어요")


def get_share(conn, share_id: str) -> dict | None | Literal["expired"]:
    """공유 링크 내용. 없으면 None, 만료됐으면 "expired"."""
    if not ID_RE.match(share_id):
        return None
    row = conn.execute(SELECT_SQL, (share_id,)).fetchone()
    if row is None:
        return None
    mode, place_name, spot_name, spot_detail, lat, lng, expires_at, expired = row
    if expired:
        return "expired"
    headline, subline = HEADLINES[mode]
    return {
        "id": share_id,
        "mode": mode,
        "headline": headline,
        "subline": subline,
        "place_name": place_name,
        "spot": {"name": spot_name, "detail": spot_detail, "lat": round(lat, 7), "lng": round(lng, 7)},
        "expires_at": expires_at.isoformat(),
        "kakao": kakao_links(spot_name, lat, lng),
    }
