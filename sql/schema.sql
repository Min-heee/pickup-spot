-- 픽업스팟 1단계 테이블
-- 여러 번 실행해도 괜찮게 `if not exists`로 만들어요.

create extension if not exists postgis;

-- 피할 곳 (점 하나 + 반경)
-- 횡단보도·소화전·어린이보호구역·주정차 CCTV. 2단계에서 버스정류장·교차로가 더해져요.
create table if not exists hazard_points (
  id          bigint generated always as identity primary key,
  kind        text not null check (kind in
                ('parking_cctv', 'crosswalk', 'hydrant', 'child_zone', 'bus_stop', 'intersection')),
  geom        geography(Point, 4326) not null,      -- 위도·경도 (지구 위 실제 거리로 계산)
  radius_m    real not null check (radius_m > 0),    -- 이 반경 안은 추천하지 않아요
  sido        text not null,
  sigungu     text not null,
  source      text not null,                         -- 어느 데이터에서 왔는지 (cameras, hydrants ...)
  source_ref  text,                                  -- 원본의 관리번호
  attrs       jsonb not null default '{}',           -- 종류마다 다른 부가 정보
  data_date   date                                   -- 원본의 데이터기준일자
);
-- 공간 인덱스: "이 점에서 200m 안" 같은 검색을 전국 데이터에서도 빠르게 해 줘요
create index if not exists hazard_points_geom_idx on hazard_points using gist (geom);
-- 시군구별 건수(신뢰도 표)를 만들 때 써요
create index if not exists hazard_points_area_idx on hazard_points (sido, sigungu, kind);
-- 데이터를 다시 넣을 때 source 단위로 지워요
create index if not exists hazard_points_source_idx on hazard_points (source);

-- 주차장 ("차가 먼저" 모드에서 써요)
create table if not exists parking_lots (
  id             bigint generated always as identity primary key,
  source_ref     text,
  name           text not null,
  owner_type     text,                 -- 공영 / 민영
  lot_type       text,                 -- 노외 / 노상 / 부설
  geom           geography(Point, 4326) not null,
  sido           text not null,
  sigungu        text not null,
  address        text,
  spaces         integer,              -- 주차구획수
  fee_type       text,                 -- 무료 / 유료 / 혼합
  base_minutes   integer,
  base_fee       integer,
  extra_minutes  integer,
  extra_fee      integer,
  hours          jsonb not null default '{}',  -- {"weekday": ["09:00", "18:00"], ...}
  attrs          jsonb not null default '{}',
  data_date      date
);
create index if not exists parking_lots_geom_idx on parking_lots using gist (geom);
create index if not exists parking_lots_area_idx on parking_lots (sido, sigungu);

-- 지정 주정차 금지구역 (원문 그대로)
-- 위치가 "A 앞 ~ B 앞" 같은 글이라 아직 지도에 못 올려요. 6단계에서 AI로 선(구간)으로 바꿔요.
create table if not exists no_parking_zones_raw (
  id               bigint generated always as identity primary key,
  sido             text not null,
  sigungu          text not null,
  sigungu_code     text,
  road_name        text,
  location_text    text not null,
  direction_code   text,
  length_raw       text,               -- 단위가 섞여 있어서(km·m) 원문 그대로 둬요
  zone_type_code   text,
  times            jsonb not null,     -- 요일별 금지·허용 시간 (정리한 값)
  holiday_allowed  boolean,
  start_date       date,
  end_date         date,
  agency           text,
  data_date        date
);
create index if not exists no_parking_zones_raw_area_idx on no_parking_zones_raw (sido, sigungu);

-- 시군구별 데이터 현황 (신뢰도 계산의 재료). 적재가 끝날 때마다 새로 만들어요.
create table if not exists coverage (
  sido         text not null,
  sigungu      text not null,
  kind         text not null,
  row_count    integer not null,
  latest_date  date,
  primary key (sido, sigungu, kind)
);

-- 데이터 적재 기록 (언제, 몇 건 받아서, 몇 건 넣고, 왜 버렸는지)
create table if not exists pipeline_runs (
  id              bigint generated always as identity primary key,
  dataset         text not null,
  started_at      timestamptz not null,
  finished_at     timestamptz not null,
  rows_in         integer not null,
  rows_loaded     integer not null,
  rows_rejected   integer not null,
  reject_reasons  jsonb not null default '{}',  -- {"좌표 범위 밖": 1, ...}
  fixes           jsonb not null default '{}'   -- {"인천 옛 구 이름 → 새 구": 812, ...}
);

-- 도로 (표준노드링크의 링크). 2단계에서 넣어요.
-- 링크는 방향이 있어요: 양방향 도로는 보통 방향마다 링크가 하나씩 있어요.
create table if not exists road_links (
  link_id     text primary key,
  f_node      text not null,             -- 시작 노드
  t_node      text not null,             -- 끝 노드
  road_rank   text,                      -- 도로 등급 (101 고속국도, 102 도시고속도로 ... 아래 표 참고)
  road_type   text,                      -- 도로 유형 (다리·터널 등)
  road_name   text,
  lanes       smallint,                  -- 이 방향 차로 수
  max_spd     smallint,
  geom        geography(LineString, 4326) not null,
  length_m    real
);
create index if not exists road_links_geom_idx on road_links using gist (geom);

-- 공유 링크 (4단계). 고른 만남 지점만 담고, 내 위치나 상대 위치는 담지 않아요 (설계서 2장 원칙 4).
-- 24시간 뒤 만료되고, 만료된 링크는 새 링크를 만들 때 지워요.
create table if not exists shares (
  id          text primary key,                    -- 링크 주소에 들어가는 무작위 글자 8개
  mode        text not null check (mode in ('person_first', 'car_first')),
  place_name  text check (char_length(place_name) <= 40),  -- 사용자가 적은 만날 곳 이름 (없어도 돼요)
  spot_name   text not null,                       -- 서버가 DB에서 찾은 이름 (길 이름 / 주차장 이름)
  spot_detail text,
  geom        geography(Point, 4326) not null,     -- 만남 지점
  created_at  timestamptz not null default now(),
  expires_at  timestamptz not null
);
create index if not exists shares_expires_idx on shares (expires_at);
