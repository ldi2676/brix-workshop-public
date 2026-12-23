const $ = (id) => document.getElementById(id);
let toastTimer;

function setMeter(id, value) {
  $(id).style.width = `${Math.min(100, Math.max(0, Number(value) || 0))}%`;
}

function uptimeText(value) {
  if (!value) return "--";
  const parts = [];
  if (value.days) parts.push(`${value.days}일`);
  if (value.hours || value.days) parts.push(`${value.hours}시간`);
  parts.push(`${value.minutes}분`);
  return parts.join(" ");
}

function showToast(message) {
  const toast = $("toast");
  toast.textContent = message;
  toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("show"), 2600);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
  });
  if (!response.ok) {
    let detail = "요청을 처리하지 못했습니다.";
    try {
      const body = await response.json();
      detail = body.detail || detail;
      if (Array.isArray(detail)) detail = detail[0]?.msg || "입력값을 확인하세요.";
    } catch (_) {}
    throw new Error(detail);
  }
  return response.json();
}

function render(data) {
  const brix = data.brix;
  $("brixName").textContent = brix.name;
  $("serverStatus").textContent = "정상 작동 중";
  $("lastUpdated").textContent = `${new Date(data.updated_at * 1000).toLocaleTimeString("ko-KR")} 기준`;
  $("cpuValue").textContent = `${brix.cpu_percent}%`;
  $("memoryValue").textContent = `${brix.memory.percent}%`;
  $("memoryDetail").textContent = `${brix.memory.used_gb} / ${brix.memory.total_gb} GB`;
  $("diskValue").textContent = `${brix.disk.percent}%`;
  $("diskDetail").textContent = `${brix.disk.used_gb} / ${brix.disk.total_gb} GB`;
  $("temperatureValue").textContent = brix.temperature_c == null ? "N/A" : `${brix.temperature_c}°C`;
  $("uptimeDetail").textContent = `가동 시간 ${uptimeText(brix.uptime)}`;
  setMeter("cpuMeter", brix.cpu_percent);
  setMeter("memoryMeter", brix.memory.percent);
  setMeter("diskMeter", brix.disk.percent);
  setMeter("temperatureMeter", brix.temperature_c == null ? 0 : brix.temperature_c);

  const nas = data.nas;
  $("nasName").textContent = nas.name;
  $("nasAddress").textContent = nas.host || "설정 필요";
  $("nasLatency").textContent = nas.latency_ms == null ? "--" : `${nas.latency_ms} ms`;
  $("wakeButton").disabled = !nas.wake_ready;
  const badge = $("nasBadge");
  badge.className = "badge";
  if (!nas.configured) {
    badge.classList.add("pending");
    badge.textContent = "미설정";
    $("nasHint").textContent = "오른쪽 위 설정에서 NAS 정보를 입력하세요.";
  } else if (nas.online) {
    badge.classList.add("online");
    badge.textContent = "온라인";
    $("nasHint").textContent = `TCP ${nas.check_port} 포트에 응답하고 있습니다.`;
  } else {
    badge.classList.add("offline");
    badge.textContent = "오프라인";
    $("nasHint").textContent = `TCP ${nas.check_port} 포트에 응답이 없습니다.`;
  }

  const dsm = $("dsmButton");
  if (nas.dsm_url) {
    dsm.href = nas.dsm_url;
    dsm.classList.remove("disabled");
  } else {
    dsm.href = "#";
    dsm.classList.add("disabled");
  }
}

async function refresh(silent = false) {
  try {
    render(await api("/api/overview"));
    $("refreshState").classList.remove("error");
    if (!silent) showToast("상태를 갱신했습니다.");
  } catch (error) {
    $("refreshState").classList.add("error");
    $("serverStatus").textContent = "연결 확인 필요";
    if (!silent) showToast(error.message);
  }
}

async function openSettings() {
  try {
    const settings = await api("/api/settings");
    $("nameInput").value = settings.name;
    $("hostInput").value = settings.host;
    $("portInput").value = settings.check_port;
    $("macInput").value = settings.mac;
    $("urlInput").value = settings.dsm_url;
    $("broadcastInput").value = settings.wol_broadcast;
    $("formError").textContent = "";
    $("settingsDialog").showModal();
  } catch (error) {
    showToast(error.message);
  }
}

$("settingsForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("formError").textContent = "";
  const payload = {
    name: $("nameInput").value,
    host: $("hostInput").value,
    check_port: Number($("portInput").value),
    mac: $("macInput").value,
    dsm_url: $("urlInput").value,
    wol_broadcast: $("broadcastInput").value,
  };
  try {
    await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
    $("settingsDialog").close();
    showToast("NAS 설정을 저장했습니다.");
    await refresh(true);
  } catch (error) {
    $("formError").textContent = error.message;
  }
});

$("wakeButton").addEventListener("click", async () => {
  try {
    await api("/api/nas/wake", { method: "POST", body: "{}" });
    showToast("NAS 깨우기 신호를 보냈습니다.");
  } catch (error) {
    showToast(error.message);
  }
});

$("refreshButton").addEventListener("click", () => refresh());
$("settingsButton").addEventListener("click", openSettings);
$("closeSettings").addEventListener("click", () => $("settingsDialog").close());
$("settingsDialog").addEventListener("click", (event) => {
  if (event.target === $("settingsDialog")) $("settingsDialog").close();
});

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/service-worker.js").catch(() => {});
refresh(true);
setInterval(() => refresh(true), 10000);
