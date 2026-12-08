"""공공데이터포털의 '전국 ○○ 표준데이터'를 내려받아 CSV로 저장해요.

포털의 다운로드 버튼이 내부에서 쓰는 방식과 똑같이 동작해요.
1) /download/columList.json 으로 열 이름과 전체 건수를 받고
2) /download/standard.json 을 1만 건씩 여러 번 불러서 모은 뒤
3) UTF-8 CSV 한 파일로 저장해요.

사용법: python -I fetch_standard.py <publicDataPk> <저장할 폴더>
"""

import csv
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://www.data.go.kr"
PER_PAGE = 10000
MAX_PAGES = 200  # 혹시 끝이 안 나는 경우를 막는 안전장치 (최대 200만 건)
HEADERS = {"User-Agent": "Mozilla/5.0"}


def get_json(path: str, params: list[tuple[str, str]]) -> dict:
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch(pk: str, out_dir: Path) -> None:
    header = get_json("/download/columList.json", [("pk", pk), ("ext", "CSV")])
    total = int(header["totalCount"])
    table = header["tableVO"]["svcTableNm"]
    col_codes = header["tableVO"]["colNmList"]
    # 열 코드 → 한글 열 이름 (포털 화면과 같은 이름으로 저장)
    names = {c["columCode"]: c["columNm"] for c in header["columList"]}
    # 주의: 포털이 알려 주는 totalCount는 50,000에서 잘려요(2026-12-08 확인).
    # 그래서 건수를 믿지 않고, 빈 페이지가 나올 때까지 계속 받아요.
    rows: list[dict] = []
    page = 1
    while page <= MAX_PAGES:
        params = [("colNmList", c) for c in col_codes] + [
            ("totalCount", str(max(total, PER_PAGE * MAX_PAGES))),
            ("svcTableNm", table),
            ("perPage", str(PER_PAGE)),
            ("page", str(page)),
        ]
        data = get_json("/download/standard.json", params)
        # 응답 모양이 데이터셋마다 다를 수 있어서, 목록이 든 키를 찾아요
        batch = data if isinstance(data, list) else next(
            (v for v in data.values() if isinstance(v, list)), []
        )
        if not batch:
            break
        rows.extend(batch)
        print(f"  {page} 페이지: {len(batch)}건", flush=True)
        page += 1
        time.sleep(0.5)  # 포털에 부담을 주지 않게 잠깐 쉬어요

    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / f"{header['fileName']}.csv"
    with out_file.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([names.get(c, c) for c in col_codes])
        for r in rows:
            # 키 대소문자가 섞여 올 수 있어서 둘 다 찾아요
            writer.writerow([r.get(c, r.get(c.lower(), "")) for c in col_codes])

    print(f"{header['fileName']}: 포털 표기 {total}건, 받은 행 {len(rows)}건 → {out_file.name}")


if __name__ == "__main__":
    fetch(sys.argv[1], Path(sys.argv[2]))
