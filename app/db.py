"""데이터베이스 연결을 한곳에서 관리해요."""

import os

import psycopg

# 접속 주소는 환경변수 DATABASE_URL에서 읽어요.
# 없으면 내 맥에 설치한 PostgreSQL 18의 pickup_spot DB로 접속해요.
# (배포할 때는 서버의 환경변수에 실제 주소를 넣어요. 코드에 비밀번호를 쓰지 않아요.)
DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://localhost:5432/pickup_spot")


def connect() -> psycopg.Connection:
    """DB 연결 하나를 열어요. `with connect() as conn:` 처럼 써서 다 쓰면 자동으로 닫혀요."""
    return psycopg.connect(DATABASE_URL, connect_timeout=5)
