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

## 폴더 구조

```
pickup-spot/
├── app/             서버 코드
│   ├── main.py      서버 시작점
│   └── db.py        DB 연결
├── scripts/         공공데이터 받기·정제 스크립트
├── data/raw/        받은 원본 (git에 올리지 않음)
└── docs/            설계서, 데이터 조사, 검증 기록
```
