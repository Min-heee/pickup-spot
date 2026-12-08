"""서버의 시작점이에요. uvicorn이 이 파일의 `app`을 찾아서 실행해요."""

from fastapi import FastAPI, HTTPException

from app.db import connect

app = FastAPI(
    title="픽업스팟 (가칭)",
    description="데리러 갈 때 합법적이고 안전하게 태울 수 있는 지점을 추천하는 서버예요.",
    version="0.0.1",
)


@app.get("/health")
def health() -> dict[str, str]:
    """서버가 살아 있는지 확인해요. DB는 보지 않아요."""
    return {"status": "ok"}


@app.get("/health/db")
def health_db() -> dict[str, str]:
    """DB에 접속되는지, 위치 기능(PostGIS)이 켜져 있는지 확인해요."""
    try:
        with connect() as conn:
            postgres = conn.execute("SHOW server_version").fetchone()[0]
            postgis = conn.execute("SELECT postgis_lib_version()").fetchone()[0]
            # PostGIS가 진짜 계산을 하는지도 한 번 확인해요:
            # 강남역과 역삼역 사이 거리(m)를 구해 봐요. 약 800m가 나와야 해요.
            meters = conn.execute(
                """
                SELECT ST_Distance(
                    ST_SetSRID(ST_MakePoint(127.0276, 37.4979), 4326)::geography,
                    ST_SetSRID(ST_MakePoint(127.0364, 37.5006), 4326)::geography
                )
                """
            ).fetchone()[0]
    except Exception as e:  # DB가 꺼져 있거나 주소가 틀리면 여기로 와요
        # 503 = "서버는 살아 있지만 지금 일을 할 수 없어요"
        raise HTTPException(status_code=503, detail=f"DB 접속 실패: {type(e).__name__}") from e
    return {
        "status": "ok",
        "postgres": postgres,
        "postgis": postgis,
        "gangnam_to_yeoksam_m": f"{meters:.0f}",
    }
