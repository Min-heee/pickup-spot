"use strict";
// 픽업스팟 휴대폰 화면.
// 흐름: 지도에서 만날 곳 누르기 → /api/recommend → 추천 1~3곳 → 공유 링크 (/api/shares)
// 지도는 지금 오픈스트리트맵(Leaflet)이에요. 카카오 키를 받으면 지도 부분만 카카오맵으로 바꿔요.

const $ = sel => document.querySelector(sel);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SIDES = ["북", "북동", "동", "남동", "남", "남서", "서", "북서"];
const compass = deg => SIDES[Math.round((((deg % 360) + 360) % 360) / 45) % 8];
const RADIUS = { person_first: 200, car_first: 500 };  // 찾는 범위 (서버와 같아요)

const sheet = $("#sheet");
const modeInputs = document.querySelectorAll('input[name="mode"]');
const mode = () => document.querySelector('input[name="mode"]:checked').value;

// ── 지도 ──
const q = new URLSearchParams(location.search);
const startLat = parseFloat(q.get("lat")), startLng = parseFloat(q.get("lng"));
const hasStart = Number.isFinite(startLat) && Number.isFinite(startLng);
if (q.get("mode") === "car_first") document.querySelector('input[value="car_first"]').checked = true;

const map = L.map("map", { zoomControl: false, attributionControl: true })
  .setView(hasStart ? [startLat, startLng] : [37.4979, 127.0276], 16);  // 기본: 강남역
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
}).addTo(map);
const hazardLayer = L.layerGroup().addTo(map);
const resultLayer = L.layerGroup().addTo(map);
const markers = {};

let meet = null;     // 만날 곳 {lat, lng}. 서버에 저장하지 않아요
let current = null;  // 마지막 추천 결과
let seq = 0;         // 늦게 온 응답은 버려요

map.on("click", e => setMeet(e.latlng.lat, e.latlng.lng));
modeInputs.forEach(r => r.addEventListener("change", () => { syncUrl(); if (meet) run(); }));

function setMeet(lat, lng) {
  meet = { lat, lng };
  syncUrl();
  run();
}

// 다시 열어도 같은 화면이 나오게 주소에 남겨요 (내 브라우저 주소창에만 남아요)
function syncUrl() {
  const u = new URL(location.href);
  if (meet) { u.searchParams.set("lat", meet.lat.toFixed(6)); u.searchParams.set("lng", meet.lng.toFixed(6)); }
  u.searchParams.set("mode", mode());
  history.replaceState(null, "", u);
}

// 시트에 가리지 않게 지도 여백을 잡아요
function mapPadding() {
  const r = sheet.getBoundingClientRect();
  const wide = window.innerWidth >= 720;
  return wide
    ? { paddingTopLeft: [r.right + 24, 90], paddingBottomRight: [24, 24] }
    : { paddingTopLeft: [24, 96], paddingBottomRight: [24, window.innerHeight - r.top + 24] };
}

// ── 추천 ──
async function run() {
  const my = ++seq;
  const m = mode();
  hazardLayer.clearLayers();
  resultLayer.clearLayers();
  L.circle([meet.lat, meet.lng], {
    radius: RADIUS[m], color: "#353a40", weight: 1.5, dashArray: "3 7", fill: false, interactive: false,
  }).addTo(resultLayer);
  L.marker([meet.lat, meet.lng], {
    icon: L.divIcon({ className: "", html: '<div class="pin-meet" style="width:20px;height:20px"></div>', iconSize: [20, 20] }),
    keyboard: false, zIndexOffset: 500,
  }).bindTooltip("만날 곳").addTo(resultLayer);
  sheet.innerHTML = '<div class="prompt"><p>찾는 중이에요…</p></div>';

  try {
    const url = `/api/recommend?lat=${meet.lat.toFixed(6)}&lng=${meet.lng.toFixed(6)}&mode=${m}`;
    const r = await fetch(url);
    const d = await r.json();
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "우리나라 안에서 만날 곳을 눌러 주세요.");
    if (my !== seq) return;
    current = d;
    render(d);
    if (m === "person_first") loadHazards(my);
  } catch (err) {
    if (my === seq) sheet.innerHTML = `<div class="empty"><p>${esc(err.message)}</p></div>`;
  }
}

function areaHtml(d) {
  const a = d.area;
  if (!a) return "";
  if (d.mode === "car_first") {
    return `<div class="area"><b>${esc(a.sido)} ${esc(a.sigungu)}</b>
      <span class="level">주차장 자료 ${a.parking_lots ?? 0}곳</span>
      <p>공영주차장 위주의 자료라 민영주차장은 빠져 있을 수 있어요.</p></div>`;
  }
  const missing = a.missing.length ? ` 빠진 자료: ${a.missing.map(x => esc(x.label)).join(", ")}.` : "";
  return `<div class="area"><b>${esc(a.sido)} ${esc(a.sigungu)}</b>
    <span class="level ${a.reliability === "낮음" ? "low" : ""}">자료 신뢰도 ${esc(a.reliability)}</span>
    <p>${esc(a.message)}${missing}</p></div>`;
}

// 차가 가는 방향과 기다릴 쪽을 그린 작은 길 그림 (북쪽이 위)
function roadSvg(s) {
  if (s.heading == null) return "";
  const id = `clip-${s.rank}`;
  const label = `차가 ${compass(s.heading)}쪽으로 가요. 도로의 ${s.side}쪽 길가에서 기다려요.`;
  return `<svg class="road" viewBox="-30 -30 60 60" role="img" aria-label="${esc(label)}">
    <defs><clipPath id="${id}"><circle r="28"/></clipPath></defs>
    <circle r="28" fill="var(--fog)"/>
    <g clip-path="url(#${id})"><g transform="rotate(${s.heading})">
      <rect x="-11" y="-40" width="22" height="80" fill="var(--asphalt)"/>
      <line x1="0" y1="-40" x2="0" y2="40" stroke="var(--yellow)" stroke-width="1.8"/>
      <line x1="11.5" y1="-40" x2="11.5" y2="40" stroke="var(--go)" stroke-width="3"/>
      <path d="M5.5 9V-6M1.8-2.2 5.5-7.5 9.2-2.2" stroke="#fff" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
      <circle cx="18" cy="0" r="4" fill="var(--go)" stroke="#fff" stroke-width="1.4"/>
    </g></g>
    <text x="0" y="-19.5" text-anchor="middle" font-size="8" font-weight="800" fill="var(--asphalt)"
          stroke="#fff" stroke-width="2.4" paint-order="stroke">북</text>
  </svg>`;
}

function spotHtml(s) {
  const warns = s.warnings.map(w => `<p class="warn">${esc(w)}</p>`).join("");
  let facts, extra = "";
  if (s.kind === "parking") {
    const kind = [s.owner_type, s.lot_type ? `${s.lot_type}주차장` : "주차장"].filter(Boolean).join(" ");
    facts = [kind, s.fee_text, s.hours_text, `걸어서 약 ${s.walk_min}분`];
    if (s.address) extra = `<p class="address">${esc(s.address)}</p>`;
  } else {
    facts = [`편도 ${s.lanes}차로`, `걸어서 약 ${s.walk_min}분`];
    if (s.nearest_hazard) facts.push(`${s.nearest_hazard.label}까지 ${s.nearest_hazard.distance_m}m`);
  }
  return `<li class="spot" id="spot-${s.rank}">
    <div class="spot-head">
      <span class="pin-spot ${s.kind}" aria-hidden="true">${s.rank}</span>
      <div><h2>${esc(s.name)}</h2>
        <ul class="facts">${facts.map(f => `<li>${esc(f)}</li>`).join("")}</ul>${extra}</div>
      ${s.kind === "roadside" ? roadSvg(s) : ""}
    </div>
    ${warns}
    <div class="spot-actions">
      <button class="btn" type="button" data-focus="${s.rank}">지도에서 보기</button>
      <button class="btn btn-primary" type="button" data-share="${s.rank}">공유하기</button>
    </div>
  </li>`;
}

function legendHtml(m) {
  return m === "car_first"
    ? '<div class="legend"><span><i class="meet"></i>만날 곳</span><span><i class="go" style="background:var(--sign)"></i>추천 주차장</span></div>'
    : '<div class="legend"><span><i class="meet"></i>만날 곳</span><span><i class="go"></i>추천 길가</span><span><i></i>세우면 안 되는 곳</span></div>';
}

function render(d) {
  const html = [areaHtml(d)];
  if (d.guide) html.push(`<p class="guide">${esc(d.guide)}</p>`);
  if (d.spots.length) {
    html.push(`<ol class="spots">${d.spots.map(spotHtml).join("")}</ol>`);
  } else {
    const other = d.suggest_mode === "car_first" ? "'차가 먼저'로 주차장 찾기" : "'사람이 먼저'로 길가 찾기";
    html.push(`<div class="empty"><p>${esc(d.message)}</p>
      ${d.suggest_mode ? `<button class="btn btn-block" type="button" data-switch="${d.suggest_mode}">${other}</button>` : ""}</div>`);
  }
  html.push(legendHtml(d.mode), `<p class="notice">${esc(d.notice)}</p>`);
  sheet.innerHTML = html.join("");
  sheet.scrollTop = 0;

  for (const k of Object.keys(markers)) delete markers[k];
  for (const s of d.spots) {
    markers[s.rank] = L.marker([s.lat, s.lng], {
      icon: L.divIcon({ className: "", html: `<div class="pin-spot ${s.kind}" style="width:30px;height:30px">${s.rank}</div>`, iconSize: [30, 30] }),
      zIndexOffset: 1000, title: `${s.rank}번 ${s.name}`,
    }).bindTooltip(`${s.rank}번 ${esc(s.name)}`, { direction: "top", offset: [0, -14] })
      .on("click", () => document.getElementById(`spot-${s.rank}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" }))
      .addTo(resultLayer);
  }
  const pts = [[meet.lat, meet.lng], ...d.spots.map(s => [s.lat, s.lng])];
  if (pts.length > 1) map.fitBounds(pts, { ...mapPadding(), maxZoom: 18 });
  else map.setView([meet.lat, meet.lng], Math.max(map.getZoom(), 16));
}

// 세우면 안 되는 곳(교차로·횡단보도·정류장·소화전·단속 카메라)을 빨간 원으로
async function loadHazards(my) {
  const dLat = 260 / 111195, dLng = 260 / (111195 * Math.cos(meet.lat * Math.PI / 180));
  const bbox = [meet.lng - dLng, meet.lat - dLat, meet.lng + dLng, meet.lat + dLat].map(v => v.toFixed(6)).join(",");
  try {
    const r = await fetch(`/api/hazards?bbox=${bbox}`);
    if (!r.ok || my !== seq) return;
    const fc = await r.json();
    if (my !== seq) return;
    for (const f of fc.features) {
      const p = f.properties;
      if (p.kind === "child_zone") continue;  // 보호구역은 원이 너무 커서 카드의 경고로 알려요
      const [lng, lat] = f.geometry.coordinates;
      L.circle([lat, lng], {
        radius: p.radius_m, color: "#d63c2f", weight: 1, opacity: .7, fillColor: "#d63c2f", fillOpacity: .13,
      }).bindTooltip(`${esc(p.label)}${p.name ? " " + esc(p.name) : ""}`).addTo(hazardLayer);
    }
  } catch { /* 피할 곳 그림은 없어도 추천은 볼 수 있어요 */ }
}

sheet.addEventListener("click", e => {
  const b = e.target.closest("button");
  if (!b || !current) return;
  if (b.dataset.switch) {
    document.querySelector(`input[value="${b.dataset.switch}"]`).checked = true;
    syncUrl();
    run();
  } else if (b.dataset.focus) {
    const s = current.spots[b.dataset.focus - 1];
    Object.values(markers).forEach(mk => mk.getElement()?.firstElementChild?.classList.remove("selected"));
    markers[s.rank].getElement()?.firstElementChild?.classList.add("selected");
    map.setView([s.lat, s.lng], 18);
    markers[s.rank].openTooltip();
  } else if (b.dataset.share) {
    openShare(current.spots[b.dataset.share - 1]);
  }
});

// ── 공유 ──
const dialog = $("#share");
let shareSpot = null, shareUrl = "";
const setStatus = (text, ok = false) => { $("#share-status").textContent = text; $("#share-status").className = ok ? "status ok" : "status"; };

function openShare(s) {
  shareSpot = s;
  $("#share-spot").textContent = `${s.rank}번 ${s.name}`;
  $("#made").hidden = true;
  $("#make").disabled = false;
  setStatus("");
  dialog.showModal();
}

$("#make").addEventListener("click", async () => {
  const s = shareSpot;
  $("#make").disabled = true;
  setStatus("");
  try {
    const r = await fetch("/api/shares", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        mode: current.mode, ref: String(s.kind === "parking" ? s.lot_id : s.link_id),
        lat: s.lat, lng: s.lng, place_name: $("#place").value.trim() || null,
      }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : "링크를 만들지 못했어요. 만날 곳 이름을 40자 안으로 적어 주세요.");
    shareUrl = location.origin + d.path;
    $("#link").value = shareUrl;
    $("#made").hidden = false;
    $("#send").hidden = !navigator.share;
  } catch (err) {
    setStatus(err.message);
  } finally {
    $("#make").disabled = false;
  }
});

$("#copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(shareUrl);
  } catch {  // http 주소에서는 클립보드 API가 막혀서 옛 방식으로 복사해요
    $("#link").select();
    document.execCommand("copy");
  }
  setStatus("링크를 복사했어요. 카톡에 붙여 넣으세요.", true);
});

$("#send").addEventListener("click", () => {
  const place = $("#place").value.trim();
  const text = current.mode === "car_first"
    ? `여기로 와 주세요: ${shareSpot.name}`
    : `${place ? place + " 근처, " : ""}여기서 기다려 주세요: ${shareSpot.name}`;
  navigator.share({ title: "픽업스팟", text, url: shareUrl }).catch(() => {});
});

// ── 내 위치로 지도 옮기기 (https나 localhost에서만 돼요. 위치는 서버로 보내지 않아요) ──
if (window.isSecureContext && "geolocation" in navigator) {
  const btn = $("#locate");
  btn.hidden = false;
  btn.addEventListener("click", () => {
    navigator.geolocation.getCurrentPosition(
      p => map.setView([p.coords.latitude, p.coords.longitude], 17),
      () => { btn.textContent = "위치 못 찾음"; setTimeout(() => (btn.textContent = "내 위치"), 2500); },
      { enableHighAccuracy: true, timeout: 8000 },
    );
  });
}

if (hasStart) setMeet(startLat, startLng);
