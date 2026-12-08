# 픽업스팟 (가칭)

친구·연인·가족을 차로 데리러 갈 때, **어디서 만나면 합법적이고 안전하게 태울 수 있는지** 알려 주는 전국 모바일 웹 서비스예요.

> 진행 중인 포트폴리오 프로젝트예요.
> 설계: [docs/DESIGN.md](docs/DESIGN.md) · 데이터 조사: [docs/데이터조사.md](docs/데이터조사.md) · 단계별 확인: [docs/검증기록.md](docs/검증기록.md)

## 준비물

- Python 3.12
- PostgreSQL 18 + PostGIS 3.7 (macOS는 Homebrew로 설치)

```bash
brew install postgresql@18 postgis
brew services start postgresql@18
/opt/homebrew/opt/postgresql@18/bin/createdb pickup_spot
/opt/homebrew/opt/postgresql@18/bin/psql -d pickup_spot -c "CREATE EXTENSION postgis;"
```

## 실행 방법

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8001
```

- http://127.0.0.1:8001/docs : API 설명서
- http://127.0.0.1:8001/health/db : DB와 PostGIS 연결 확인

DB 주소를 바꾸려면 환경변수 `DATABASE_URL`을 설정해요. (기본값: `postgresql://localhost:5432/pickup_spot`)

## 공공데이터 받기

```bash
python3 -I scripts/fetch_standard.py 15028200 data/raw/cameras
```

데이터별 번호와 폴더는 [docs/데이터조사.md](docs/데이터조사.md)에 있어요.

## DB에 넣기

```bash
.venv/bin/python -m pipeline.load              # 6종 모두 (약 11초)
.venv/bin/python -m pipeline.load hydrants     # 하나만
```

테이블이 없으면 `sql/schema.sql`로 만들고, 같은 출처의 행을 지운 뒤 다시 넣어요. 여러 번 실행해도 괜찮아요.

버스정류장(`bus_stops`)은 소화전 다음에 넣어야 해요. 시군구를 가장 가까운 소화전 기준으로 정하거든요.

도로·교차로 (표준노드링크, ITS 국가교통정보센터 `NODELINKDATA.zip`을 풀어 둔 폴더와 기준일):

```bash
unzip -q data/raw/nodelink/NODELINKDATA_20261201.zip -d data/raw/nodelink/extracted
.venv/bin/python -m pipeline.nodelink data/raw/nodelink/extracted 2026-12-01   # 약 4분
```

GDAL(`ogr2ogr`)이 필요해요: `brew install gdal`

## 써 보기

- http://127.0.0.1:8001/api/recommend?lat=37.4979&lng=127.0276 : 강남역에서 사람이 먼저 기다릴 때 추천 1~3곳 (이유·경고·신뢰도)
- http://127.0.0.1:8001/debug/map : 도로와 피할 곳을 실제 반경으로 그린 확인용 지도. **지도를 클릭하면 그 자리에서 추천해요**
  - 다른 곳에서 시작하려면 `?lat=35.8151&lng=127.1530` 처럼 붙여요
- http://127.0.0.1:8001/api/coverage?sido=서울특별시&sigungu=강남구 : 그 지역 데이터 신뢰도
- http://127.0.0.1:8001/api/coverage/summary : 전국 현황

## 테스트

```bash
.venv/bin/pytest
```

`tests/test_recommend_db.py`는 실제 전국 데이터로 12개 도시에서 추천해 보고, **추천 지점이 피할 곳과 0건 겹치는지** 추천 코드와 따로 쓴 SQL로 다시 재요. DB에 접속할 수 없으면 건너뛰어요.

## 폴더 구조

```
pickup-spot/
├── app/             서버 코드
│   ├── main.py      서버 시작점, API
│   ├── recommend.py 추천 (후보 만들기 → 빼기 → 점수 → 고르기 → 이유)
│   ├── coverage.py  신뢰도 규칙
│   ├── geo.py       지도 범위(bbox) 검사, 거리 계산
│   ├── static/      확인용 지도 화면
│   └── db.py        DB 연결
├── pipeline/        데이터 정제·적재
│   ├── clean.py     정제 규칙 (DB를 건드리지 않아서 테스트하기 쉬워요)
│   ├── load.py      CSV를 DB에 넣기
│   └── nodelink.py  표준노드링크(SHP) → 도로·교차로
├── sql/schema.sql   테이블 정의
├── tests/           자동 테스트
├── scripts/         공공데이터 받기
├── data/raw/        받은 원본 (git에 올리지 않음)
└── docs/            설계서, 데이터 조사, 검증 기록
```
