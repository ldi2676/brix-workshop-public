const $ = (id) => document.getElementById(id);
const action = { "X-Workshop-Action": "1" };
const names = {
  sort: "분류",
  mp3: "MP3",
  video: "MP4",
  jpg: "JPG",
  none: "공유·백업",
};
const resultNames = { done: "완료", waiting: "대기", failed: "실패" };
let allFiles = [];
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text != null) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function size(n) {
  return n >= 1048576
    ? (n / 1048576).toFixed(1) + " MB"
    : n >= 1024
      ? (n / 1024).toFixed(1) + " KB"
      : n + " B";
}
function empty(container, text) {
  container.replaceChildren(node("p", text, "empty"));
}
function row(title, detail, extra) {
  const el = node("div", null, "row");
  const left = node("div", null, "row-main");
  left.append(node("strong", title), node("div", detail, "meta"));
  el.append(left);
  if (extra) el.append(extra);
  return el;
}
async function json(path, options = {}) {
  const res = await fetch("/workshop/api/" + path, options);
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "요청 실패");
  return data;
}
function drawFiles() {
  const search = $("file-search").value.toLowerCase(),
    prefix = $("file-filter").value;
  const found = allFiles.filter(
    (f) => f.path.startsWith(prefix) && f.path.toLowerCase().includes(search),
  );
  const list = $("file-list");
  if (!found.length) return empty(list, "파일이 없습니다.");
  list.replaceChildren(
    ...found.map((f) => {
      const a = node("a", "다운로드", "file-link");
      a.href = "/workshop/api/download?path=" + encodeURIComponent(f.path);
      return row(f.path, size(f.size), a);
    }),
  );
}
async function refresh() {
  try {
    const [data, files] = await Promise.all([json("status"), json("files")]);
    allFiles = files;
    drawFiles();
    $("job-count").textContent = data.jobs.length;
    $("duplicate-count").textContent = data.duplicates.length;
    const jobs = $("job-list");
    if (!data.jobs.length)
      empty(jobs, "파일을 넣으면 여기에 작업이 나타납니다.");
    else
      jobs.replaceChildren(
        ...data.jobs.map((j) =>
          row(
            j.rel,
            [
              names[j.mode],
              size(j.bytes),
              j.backed ? "NAS 완료" : "NAS 대기",
              j.error || j.archive_error,
            ]
              .filter(Boolean)
              .join(" · "),
            node("span", resultNames[j.result] || j.result, "pill " + j.result),
          ),
        ),
      );
    const duplicates = $("duplicate-list");
    if (!data.duplicates.length)
      empty(duplicates, "현재 확인된 중복 파일이 없습니다.");
    else
      duplicates.replaceChildren(
        ...data.duplicates.map((g) =>
          row(
            `${g.paths.length}개 파일`,
            g.paths.join(" · "),
            node("span", "동일 내용", "pill"),
          ),
        ),
      );
    $("nas-summary").textContent =
      (data.nas.configured ? "백업 설정 완료" : "백업 설정 필요") +
      " · 대기 " +
      data.nas.pending +
      "개 (" +
      size(data.nas.pending_bytes) +
      ")";
    if (!$("nas-server").value) $("nas-server").value = data.nas.server;
    if (!$("nas-user").value) $("nas-user").value = data.nas.username;
    if (!$("nas-share").dataset.initialized) {
      $("nas-share").value = data.nas.share;
      $("nas-share").dataset.initialized = "1";
    }
  } catch (e) {
    $("upload-message").textContent = "연결 오류: " + e.message;
  }
}
function upload(file, folder, progress) {
  return new Promise((resolve, reject) => {
    const req = new XMLHttpRequest();
    req.open(
      "PUT",
      "/workshop/api/upload?folder=" +
        encodeURIComponent(folder) +
        "&name=" +
        encodeURIComponent(file.name),
    );
    req.setRequestHeader("X-Workshop-Action", "1");
    req.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(e.loaded / e.total);
    };
    req.onload = () => {
      if (req.status === 201) resolve(JSON.parse(req.responseText));
      else reject(new Error("업로드 실패 (" + req.status + ")"));
    };
    req.onerror = () => reject(new Error("연결 오류"));
    req.send(file);
  });
}
$("upload-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const files = Array.from($("files").files);
  if (!files.length) return;
  $("submit").disabled = true;
  $("progress").hidden = false;
  let done = 0;
  try {
    for (const f of files) {
      $("upload-message").textContent = f.name + " 전송 중";
      await upload(f, $("folder").value, (progress) => {
        $("progress").value = (done + progress) / files.length;
      });
      done++;
    }
    $("upload-message").textContent =
      done + "개 파일 접수 완료. 약 1분 후 작업 결과를 확인하세요.";
    $("files").value = "";
    await refresh();
  } catch (err) {
    $("upload-message").textContent = done + "개 접수 · " + err.message;
  } finally {
    $("submit").disabled = false;
    $("progress").hidden = true;
  }
});
$("drop").addEventListener("dragover", (e) => {
  e.preventDefault();
  $("drop").classList.add("drag");
});
$("drop").addEventListener("dragleave", () =>
  $("drop").classList.remove("drag"),
);
$("drop").addEventListener("drop", (e) => {
  e.preventDefault();
  $("drop").classList.remove("drag");
  $("files").files = e.dataTransfer.files;
});
document.querySelectorAll(".tab").forEach((t) =>
  t.addEventListener("click", () => {
    document
      .querySelectorAll(".tab")
      .forEach((x) => x.classList.toggle("active", x === t));
    document
      .querySelectorAll(".view")
      .forEach((v) => (v.hidden = v.id !== t.dataset.tab));
    refresh();
  }),
);
$("file-search").addEventListener("input", drawFiles);
$("file-filter").addEventListener("change", drawFiles);
$("refresh").addEventListener("click", refresh);
$("nas-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await json("nas", {
      method: "POST",
      headers: { ...action, "Content-Type": "application/json" },
      body: JSON.stringify({
        server: $("nas-server").value,
        share: $("nas-share").value,
        username: $("nas-user").value,
        password: $("nas-password").value,
      }),
    });
    $("nas-password").value = "";
    $("nas-message").textContent =
      "저장했습니다. NAS 연결 시 대기 파일을 자동 백업합니다.";
    await refresh();
  } catch (err) {
    $("nas-password").value = "";
    $("nas-message").textContent = err.message;
  }
});
$("wake").addEventListener("click", async () => {
  try {
    const res = await fetch("/api/nas/wake", { method: "POST" });
    if (!res.ok) {
      const body = await res.json();
      throw new Error(body.detail || "WOL 전송 실패");
    }
    $("nas-message").textContent = "NAS 켜기 패킷을 전송했습니다.";
  } catch (err) {
    $("nas-message").textContent = err.message;
  }
});
async function syncInfo() {
  try {
    const data = await json("sync");
    $("sync-id").value = data.id;
    $("sync-address").value = data.address;
    const list = $("peer-list");
    if (!data.peers.length) empty(list, "등록된 PC가 없습니다.");
    else
      list.replaceChildren(
        ...data.peers.map((p) =>
          row(
            p.name || p.id,
            p.id,
            node(
              "span",
              p.connected ? "연결됨" : "연결 대기",
              "pill " + (p.connected ? "done" : ""),
            ),
          ),
        ),
      );
  } catch (e) {
    $("sync-message").textContent = e.message;
  }
}
$("sync-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await json("sync", {
      method: "POST",
      headers: { ...action, "Content-Type": "application/json" },
      body: JSON.stringify({
        id: $("peer-id").value,
        name: $("peer-name").value,
      }),
    });
    $("peer-id").value = "";
    $("sync-message").textContent =
      "등록했습니다. PC의 Syncthing에서 BRIX를 추가하고 공유 폴더를 수락하세요.";
    await syncInfo();
  } catch (err) {
    $("sync-message").textContent = err.message;
  }
});
document.querySelector('[data-tab="sync"]').addEventListener("click", syncInfo);
refresh();
setInterval(() => {
  refresh();
  if (!$("sync").hidden) syncInfo();
}, 15000);
