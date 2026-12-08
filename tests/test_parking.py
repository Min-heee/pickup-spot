"""차가 먼저(주차장) 추천 계산 테스트. DB 없이 돌아가요. 전국 데이터로 하는 테스트는 test_parking_db.py에 있어요."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app.parking import (
    ALL_CLOSED_MESSAGE, FEE_CAP_WON, GUIDE, HOLIDAYS, HOLIDAYS_KNOWN_UNTIL, KST, NO_LOT_MESSAGE, SEARCH_M,
    UNKNOWN_FEE_SCORE, WAIT_MIN, Lot, closes_at, day_type, fee_for, fee_text, hours_text, now_kst,
    recommend_parking, score, score_parts, warnings, window,
)

WED = date(2026, 12, 9)    # 수요일
THU = date(2026, 12, 10)
FRI = date(2026, 12, 11)
SAT = date(2026, 12, 12)
SUN = date(2026, 12, 13)
XMAS = date(2026, 12, 25)  # 금요일이지만 공휴일

DAYS = ("weekday", "saturday", "holiday")
ALL_DAY = {k: ["00:00", "23:59"] for k in DAYS}  # 자료에서 가장 흔한 "24시간" 표기


def at(d: date, hhmm: str) -> datetime:
    h, m = hhmm.split(":")
    return datetime(d.year, d.month, d.day, int(h), int(m), tzinfo=KST)


def lot(**kw) -> Lot:
    base = dict(id=1, name="테스트주차장", lat=37.5, lng=127.0, dist_m=100.0,
                hours={k: ["09:00", "22:00"] for k in DAYS})
    return Lot(**{**base, **kw})


def test_test_dates_are_the_weekdays_we_think():
    assert [d.weekday() for d in (WED, THU, FRI, SAT, SUN, XMAS)] == [2, 3, 4, 5, 6, 4]


# ── 평일·토요일·공휴일 ─────────────────────────────────────────────

@pytest.mark.parametrize("d, expected", [
    (WED, "weekday"),
    (SAT, "saturday"),
    (SUN, "holiday"),
    (XMAS, "holiday"),
    (date(2027, 3, 1), "holiday"),   # 삼일절 (월요일)
    (date(2027, 2, 8), "holiday"),   # 설날 (월요일)
    (date(2027, 5, 1), "holiday"),   # 노동절: 2027년부터 공휴일 (토요일이지만 공휴일 줄을 봐요)
    (date(2027, 7, 17), "holiday"),  # 제헌절: 2027년부터 다시 공휴일
    (date(2027, 3, 2), "weekday"),
])
def test_day_type(d, expected):
    assert day_type(d) == expected


def test_holiday_list_is_up_to_date():
    """공휴일 목록이 끝나면 실패해요. 새해 월력요항이 나오면 HOLIDAYS를 채우라는 알림이에요."""
    assert all(d <= HOLIDAYS_KNOWN_UNTIL for d in HOLIDAYS)
    assert now_kst().date() <= HOLIDAYS_KNOWN_UNTIL


# ── 그날 여는 시간 ────────────────────────────────────────────────

def test_window_normal_day():
    assert window(lot(), WED) == (9 * 60, 22 * 60)


def test_window_same_start_and_end_means_closed():
    """자료에서 "00:00~00:00"은 그날 쉰다는 뜻이에요 (공휴일 1,494곳)."""
    assert window(lot(hours={"weekday": ["09:00", "18:00"], "holiday": ["00:00", "00:00"]}), SUN) is None


def test_window_2359_and_0001_mean_midnight():
    assert window(lot(hours=ALL_DAY), WED) == (0, 24 * 60)
    assert window(lot(hours={"weekday": ["00:01", "23:59"]}), WED) == (0, 24 * 60)


def test_window_overnight_runs_into_next_day():
    assert window(lot(hours={"weekday": ["18:00", "02:00"]}), WED) == (18 * 60, 26 * 60)


def test_window_missing_day_row_means_closed():
    assert window(lot(hours={"weekday": ["09:00", "18:00"]}), SAT) is None


def test_window_respects_operating_days():
    weekdays_only = lot(days="평일")
    assert window(weekdays_only, WED) is not None
    assert window(weekdays_only, SAT) is None
    assert window(lot(days="평일+토요일"), SAT) is not None


# ── 언제 닫는지 ───────────────────────────────────────────────────

def test_closes_at_when_open():
    assert closes_at(lot(), at(WED, "12:00")) == at(WED, "22:00")


@pytest.mark.parametrize("hhmm", ["08:59", "22:00", "23:30"])
def test_closes_at_is_none_when_closed(hhmm):
    assert closes_at(lot(), at(WED, hhmm)) is None  # 닫는 22:00 정각은 이미 닫혀 있어요


def test_closes_at_overnight_seen_from_after_midnight():
    """수요일 18:00~02:00이면 목요일 새벽 1시에도 열려 있어요 (어제 줄을 봐요)."""
    night = lot(hours={"weekday": ["18:00", "02:00"]})
    assert closes_at(night, at(THU, "01:00")) == at(THU, "02:00")
    assert closes_at(night, at(THU, "03:00")) is None


def test_closes_at_chains_24_hour_days():
    """날마다 0시~24시인 주차장은 자정에 닫지 않고 이어서 열려 있어요."""
    close = closes_at(lot(hours=ALL_DAY), at(WED, "23:50"))
    assert close - at(WED, "23:50") > timedelta(days=1)


def test_closes_at_weekday_only_24_hours_closes_friday_midnight():
    """평일만 24시간이면 금요일 밤 자정에 닫아요 (토요일 줄이 "00:00~00:00")."""
    lot_ = lot(hours={"weekday": ["00:00", "23:59"], "saturday": ["00:00", "00:00"], "holiday": ["00:00", "00:00"]})
    assert closes_at(lot_, at(FRI, "23:00")) == at(SAT, "00:00")


def test_closes_at_uses_holiday_hours_on_public_holiday():
    lot_ = lot(hours={"weekday": ["09:00", "22:00"], "holiday": ["10:00", "18:00"]})
    assert closes_at(lot_, at(XMAS, "12:00")) == at(XMAS, "18:00")  # 금요일이지만 공휴일 줄
    assert closes_at(lot_, at(XMAS, "19:00")) is None


def test_closes_at_converts_other_time_zones_to_korea():
    utc_3am = datetime(2026, 12, 9, 3, 0, tzinfo=timezone.utc)  # 한국 12:00
    assert closes_at(lot(), utc_3am) == at(WED, "22:00")


# ── 운영 시간 글 ──────────────────────────────────────────────────

@pytest.mark.parametrize("hours, hhmm, expected", [
    (ALL_DAY, "12:00", "24시간"),
    ({k: ["00:01", "23:59"] for k in DAYS}, "23:50", "24시간"),
    ({"weekday": ["09:00", "22:00"]}, "12:00", "오늘 09:00~22:00"),
    ({"weekday": ["09:00", "23:59"]}, "12:00", "오늘 09:00~24:00"),
    ({"weekday": ["18:00", "02:00"]}, "19:00", "오늘 18:00~다음 날 02:00"),
    ({"weekday": ["09:00", "18:00"]}, "20:00", "오늘 09:00~18:00"),  # 닫은 뒤에도 오늘 시간은 보여 줘요
    ({"saturday": ["09:00", "18:00"]}, "12:00", "오늘 쉬어요"),
])
def test_hours_text(hours, hhmm, expected):
    assert hours_text(lot(hours=hours), at(WED, hhmm)) == expected


# ── 요금 ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("kw, expected", [
    (dict(fee_type="무료"), 0),
    (dict(fee_type="유료", base_minutes=30, base_fee=1000), 1000),
    (dict(fee_type="유료", base_minutes=10, base_fee=500, extra_minutes=10, extra_fee=300), 1100),
    # 5분 400원 + 남은 25분은 10분 단위로 올려서 3번
    (dict(fee_type="유료", base_minutes=5, base_fee=400, extra_minutes=10, extra_fee=300), 1300),
    (dict(fee_type="유료", base_minutes=60, base_fee=0), 0),
    (dict(fee_type="유료"), None),                                     # 요금 칸이 비어 있어요
    (dict(fee_type="유료", base_minutes=10, base_fee=500), None),     # 기본 시간 뒤 요금을 몰라요
])
def test_fee_for_30_minutes(kw, expected):
    assert fee_for(lot(**kw)) == expected


@pytest.mark.parametrize("kw, expected", [
    (dict(fee_type="무료"), "무료"),
    (dict(fee_type="유료", base_minutes=60, base_fee=0), f"{WAIT_MIN}분 무료"),
    (dict(fee_type="유료", base_minutes=10, base_fee=500, extra_minutes=10, extra_fee=300), "30분에 약 1,100원"),
    (dict(fee_type="유료", base_minutes=10, base_fee=500), "기본 10분 500원 (그 뒤 요금은 정보 없음)"),
    (dict(fee_type="유료"), "요금 정보 없음"),
])
def test_fee_text(kw, expected):
    assert fee_text(lot(**kw)) == expected


# ── 점수 ──────────────────────────────────────────────────────────

def test_score_parts_extremes():
    assert score_parts(lot(dist_m=0, fee_type="무료")) == {"walk": 1.0, "fee": 1.0}
    far_and_pricey = lot(dist_m=SEARCH_M, base_minutes=30, base_fee=FEE_CAP_WON * 2)
    assert score_parts(far_and_pricey) == {"walk": 0.0, "fee": 0.0}
    assert score_parts(lot())["fee"] == UNKNOWN_FEE_SCORE


def test_closer_and_cheaper_scores_higher():
    near_free = lot(dist_m=50, fee_type="무료")
    near_paid = lot(dist_m=50, base_minutes=30, base_fee=2000)
    far_free = lot(dist_m=400, fee_type="무료")
    assert score(near_free) > score(near_paid)
    assert score(near_free) > score(far_free)


# ── 경고 ──────────────────────────────────────────────────────────

def test_warns_when_closing_within_an_hour():
    assert any("22:00에 닫아요" in w for w in warnings(lot(fee_type="무료"), at(WED, "21:10")))
    assert warnings(lot(fee_type="무료"), at(WED, "20:50")) == []


def test_warns_when_fee_is_unknown():
    assert any("요금 정보가 부족해요" in w for w in warnings(lot(), at(WED, "12:00")))


# ── 추천 전체 ─────────────────────────────────────────────────────

def test_recommend_no_lots():
    res = recommend_parking([], at(WED, "19:30"))
    assert res["spots"] == []
    assert res["message"] == NO_LOT_MESSAGE
    assert res["suggest_mode"] == "person_first"
    assert res["guide"] is None


def test_recommend_all_closed_counts_reasons():
    lots = [
        lot(id=1, hours={"weekday": ["09:00", "18:00"]}),   # 19:30엔 닫혀 있어요
        lot(id=2, hours={"weekday": ["09:00", "19:50"]}),   # 20분 뒤 닫아요
    ]
    res = recommend_parking(lots, at(WED, "19:30"))
    assert res["spots"] == []
    assert res["message"] == ALL_CLOSED_MESSAGE
    assert res["suggest_mode"] == "person_first"
    by = {x["kind"]: x["count"] for x in res["stats"]["excluded_by"]}
    assert by == {"closed": 1, "closing_soon": 1}
    assert res["stats"] == {**res["stats"], "candidates": 2, "excluded": 2}


def test_recommend_keeps_lot_closing_exactly_after_wait():
    """30분은 남아 있어야 해요. 딱 30분 남으면 추천해요."""
    res = recommend_parking([lot(hours={"weekday": ["09:00", "20:00"]})], at(WED, "19:30"))
    assert len(res["spots"]) == 1


def test_recommend_ranks_by_score_and_keeps_three():
    """걷는 거리를 요금보다 크게 봐요(0.6 : 0.4).
    그래서 50m 앞 유료(2,500원)가 400m 떨어진 무료보다 앞서요: 0.61점 > 0.52점."""
    lots = [
        lot(id=1, name="가", dist_m=400, fee_type="무료"),                     # 0.12 + 0.40 = 0.52
        lot(id=2, name="나", dist_m=50, fee_type="무료"),                      # 0.54 + 0.40 = 0.94
        lot(id=3, name="다", dist_m=50, base_minutes=30, base_fee=2500),       # 0.54 + 0.07 = 0.61
        lot(id=4, name="라", dist_m=200, fee_type="무료"),                     # 0.36 + 0.40 = 0.76
    ]
    res = recommend_parking(lots, at(WED, "12:00"))
    assert [s["lot_id"] for s in res["spots"]] == [2, 4, 3]
    assert [s["rank"] for s in res["spots"]] == [1, 2, 3]
    assert res["message"] is None and res["suggest_mode"] is None
    assert res["guide"] == GUIDE


def test_recommend_drops_same_lot_registered_twice():
    """이름이 같고 20m 안이면 같은 주차장이 두 번 올라온 거예요. 멀리 떨어진 같은 이름은 남겨요."""
    lots = [
        lot(id=1, name="시장공영", lat=37.5, dist_m=100, fee_type="무료"),
        lot(id=2, name="시장공영", lat=37.5 + 10 / 111_195, dist_m=105, fee_type="무료"),   # 10m 옆
        lot(id=3, name="시장공영", lat=37.5 + 300 / 111_195, dist_m=110, fee_type="무료"),  # 300m 옆
    ]
    res = recommend_parking(lots, at(WED, "12:00"))
    assert [s["lot_id"] for s in res["spots"]] == [1, 3]


def test_recommend_spot_fields():
    lot_ = lot(owner_type="공영", lot_type="노외", spaces=120, address="어딘가 1",
               fee_type="유료", base_minutes=30, base_fee=1000)
    res = recommend_parking([lot_], at(XMAS, "12:00"))
    assert res["day_type"] == "공휴일"
    assert res["at"] == "2026-12-25T12:00+09:00"
    s = res["spots"][0]
    assert s["kind"] == "parking"
    assert s["fee_30min"] == 1000
    assert s["closes_at"] == "2026-12-25T22:00:00+09:00"
    assert s["hours_text"] == "오늘 09:00~22:00"
    assert s["reason"].startswith("공영 노외주차장이에요(주차면 120면).")
    assert s["warnings"] == []
