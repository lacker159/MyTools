const perf = D.performance;
function fmtMetric(v, unit = "") {
  return Number.isFinite(v) ? v.toLocaleString("zh-CN", { maximumFractionDigits: 2 }) + unit : "—";
}
const chartDefs = [
  ["cpu", "整机 CPU", "%", "#078979"],
  ["available", "系统可用内存", " MiB", "#4770da"],
  ["appCpu", "目标应用 CPU", "%", "#9862c8"],
  ["appRss", "目标应用 RSS", " MiB", "#ce702d"],
  ["rx", "网络接收", " KiB/s", "#078979"],
  ["tx", "网络发送", " KiB/s", "#4770da"],
  ["wait", "I/O 等待", "%", "#9862c8"],
  ["swap", "已用交换空间", " MiB", "#ce702d"],
];
function timeX(t) {
  return 48 + (388 * t) / perf.duration;
}
function timeAxis() {
  const end = Math.round(perf.duration);
  const step = Math.max(1, Math.ceil(end / 6));
  const ticks = [0];
  for (let t = step; t < end - step / 2; t += step) ticks.push(t);
  ticks.push(end);
  return ticks
    .map(
      (t) =>
        '<text class="tick" text-anchor="middle" x="' +
        timeX(t === end ? perf.duration : t) +
        '" y="147">' +
        t +
        "s</text>",
    )
    .join("");
}
function chart(def) {
  const [key, label, unit, color] = def,
    pts = perf.points,
    vs = pts.map((p) => p[key]).filter(Number.isFinite);
  if (!vs.length) return "";
  const low = Math.min(...vs),
    high = Math.max(...vs);
  const scale = unit === " MiB" ? Math.max(1, (high - low) * 0.18) : Math.max(0.1, high * 0.12);
  const min = unit === " MiB" ? Math.max(0, Math.floor(low - scale)) : 0,
    max = Math.ceil(high + scale);
  const y = (v) => 124 - (105 * (v - min)) / (max - min);
  let graph = "",
    prev;
  for (const [i, p] of pts.entries()) {
    if (p[key] == null) {
      prev = null;
      continue;
    }
    const px = timeX(p.t),
      py = y(p[key]);
    if (prev)
      graph +=
        '<path d="M' +
        prev.x +
        " 124V" +
        prev.y +
        " L" +
        px +
        " " +
        py +
        ' V124Z" fill="url(#fade' +
        key +
        ')"/><path d="M' +
        prev.x +
        " " +
        prev.y +
        " L" +
        px +
        " " +
        py +
        '" fill="none" stroke="' +
        color +
        '" stroke-width="2.6"/>';
    graph +=
      '<circle data-point="' +
      i +
      '" cx="' +
      px +
      '" cy="' +
      py +
      '" r="3.2" fill="' +
      color +
      '"><title>' +
      e(p.t + " s · " + fmtMetric(p[key], unit)) +
      "</title></circle>";
    prev = { x: px, y: py };
  }
  const axis = [0, 0.5, 1]
    .map(
      (r) =>
        '<line x1="48" x2="436" y1="' +
        (124 - 105 * r) +
        '" y2="' +
        (124 - 105 * r) +
        '" stroke="var(--edge)" stroke-dasharray="4 4"/><text x="41" y="' +
        (128 - 105 * r) +
        '" text-anchor="end">' +
        fmtMetric(min + (max - min) * r) +
        "</text>",
    )
    .join("");
  return (
    '<article class="plot" style="--series:' +
    color +
    '"><div class="line"><b>' +
    label +
    '</b><strong id="point-' +
    key +
    '"></strong></div><svg viewBox="0 0 458 154" data-chart="' +
    key +
    '" role="img" aria-label="' +
    e(label + " 最低 " + low + unit + " 最高 " + high + unit) +
    '"><defs><linearGradient id="fade' +
    key +
    '" x1="0" y1="0" x2="0" y2="1"><stop stop-color="' +
    color +
    '" stop-opacity=".18"/><stop offset="100%" stop-color="' +
    color +
    '" stop-opacity=".015"/></linearGradient></defs>' +
    axis +
    '<line class="guide" y1="19" y2="124" stroke="var(--dim)" stroke-opacity=".5" stroke-dasharray="3 3"/>' +
    graph +
    timeAxis() +
    "</svg><small>最低 " +
    fmtMetric(low, unit) +
    "　最高 " +
    fmtMetric(high, unit) +
    "</small></article>"
  );
}
function ranking(key, title, unit) {
  const rows = perf.processes
    .filter((p) => p[key] != null)
    .sort((a, b) => b[key] - a[key])
    .slice(0, 5);
  return (
    '<div class="rank"><h3>' +
    title +
    " <small>TOP 5</small></h3>" +
    rows
      .map(
        (p) =>
          '<button data-pid="' +
          p.pid +
          '" title="' +
          e(p.name) +
          '"><span>' +
          e(p.name) +
          "</span><b>" +
          fmtMetric(p[key], unit) +
          '</b><i style="width:' +
          (100 * p[key]) / (rows[0][key] || 1) +
          '%"></i></button>',
      )
      .join("") +
    "</div>"
  );
}
const processCols = {
  name: "进程名",
  pid: "PID",
  user: "用户",
  state: "状态",
  cpu: "CPU %",
  rss: "RSS MiB",
  pss: "PSS MiB",
  change: "Δ RSS MiB",
  span: "观测秒数",
};
function sessionPanel() {
  const m = perf.monkey,
    frames = perf.frames;
  const unique = new Set(frames.map((f, i) => f.original ?? i)).size;
  const head = m
    ? '<div class="line session-head"><div>' +
      pill(m.status, m.status === "已完成" ? "" : "warn") +
      " <code>" +
      e(m.package) +
      "</code></div><small>随机种子 " +
      e(m.seed) +
      "　·　" +
      unique +
      " 种画面 / " +
      frames.length +
      " 帧</small></div>"
    : "";
  if (!frames.length) return head + "<p>未保存有效截图，请查看性能维测记录。</p>";
  const stage =
    '<div class="review"><div><button class="stage" id="stage" aria-label="查看原始截图"><img id="stageImg" alt="当前选中帧"><span id="overlay" hidden></span><span id="frameTag"></span></button><div class="line frameControls"><button id="rewind" aria-label="上一帧">‹</button><button id="playFrames">播放</button><button id="forward" aria-label="下一帧">›</button><input id="scrub" aria-label="截图时间轴" type="range" min="0" max="' +
    (frames.length - 1) +
    '" value="0"><output id="frameNo"></output></div></div>';
  const counts = m
    ? '<div class="runCounts"><div><small>已注入事件</small><strong>' +
      e(m.events ?? "—") +
      " <small>/ " +
      e(m.requested) +
      "</small></strong></div><div><small>触摸起点</small><strong>" +
      (m.paths?.length ?? "—") +
      "</strong></div><div><small>丢弃指针事件</small><strong>" +
      e(m.dropped ?? "—") +
      "</strong></div></div>"
    : "";
  return (
    head +
    stage +
    '<div class="context">' +
    counts +
    '<div class="line"><h3 id="stillLabel"></h3><small id="sampleAt"></small></div><div id="stillMetrics"></div>' +
    (m?.paths?.length
      ? '<button id="showTrace" aria-pressed="false">显示全程触摸轨迹</button><small>全程汇总，线段表示移动。绿色为已抬起，橙色为未记录抬起。</small>'
      : "") +
    "</div></div>" +
    (m ? raw("Monkey 执行命令", m.command) : "")
  );
}
if (perf) {
  const pts = perf.points,
    end = pts.at(-1),
    average = pts.reduce((sum, p, i) => sum + p.cpu * (p.t - (pts[i - 1]?.t || 0)), 0) / perf.duration;
  const badges = [
    ["平均 CPU", average.toFixed(1) + "%"],
    ["CPU 峰值", fmtMetric(Math.max(...pts.map((p) => p.cpu)), "%")],
    ["末次进程", end.count],
    ["采样后应用 PSS", fmtMetric(perf.pss, " MiB")],
  ];
  if (perf.frames.length || perf.monkey)
    out += section(
      "gallery",
      perf.monkey ? "Monkey 测试" : "操作截图 · " + perf.frames.length,
      sessionPanel() +
        '<div class="film" style="--frames:' +
        perf.frames.length +
        '">' +
        perf.frames
          .map(
            (f, i) =>
              '<button data-frame="' +
              i +
              '">' +
              (f.image
                ? '<img alt="' + e(f.label) + '" src="data:image/png;base64,' + f.image + '">'
                : "截图缺失") +
              "<span><b>" +
              e(f.original != null && f.original !== i ? "同第 " + (f.original + 1) + " 帧" : f.label) +
              "</b><small>+" +
              f.t +
              "s</small></span></button>",
          )
          .join("") +
        "</div><small>点击缩略图查看原图和邻近采样数据。时间为截屏请求相对采样开始的偏移。脱敏版不含截图。</small>",
    );
  out += section(
    "trends",
    "资源趋势",
    '<div class="line"><small>' +
      e(perf.start.slice(0, 19).replace("T", " ")) +
      " 起　·　实测 " +
      perf.duration +
      " 秒　·　" +
      pts.length +
      " 个区间　·　" +
      e(perf.interface || "网络接口未知") +
      "</small>" +
      pill(perf.app || "系统采样") +
      '</div><div class="ribbon">' +
      badges.map(([k, v]) => "<div><small>" + k + "</small><b>" + e(v) + "</b></div>").join("") +
      '</div><div class="line"><div class="segments"><button aria-pressed="true" id="mainSeries">CPU 与内存</button><button aria-pressed="false" id="ioSeries">网络与 I/O</button></div><button id="seriesCsv">导出采样 CSV</button></div><div id="plots" class="plots"></div><label class="cursor"><output id="timeRead"></output><input type="range" aria-label="同步查看采样点" id="timeSlider" min="0" max="' +
      (pts.length - 1) +
      '" value="' +
      (pts.length - 1) +
      '"><span id="taskRead"></span></label><small>整机 CPU 以全部核心为 100%，不含 I/O 等待。应用及进程按单核 100% 计算，多线程可超过 100%。截图、ADB 和采样本身也会消耗资源。</small>',
  );
  out += section(
    "processes",
    "进程资源占用",
    '<div class="plots">' +
      ranking("cpu", "CPU 占用", "%") +
      ranking("rss", "常驻内存", " MiB") +
      '</div><div class="tools"><input id="procQuery" type="search" aria-label="查找进程" placeholder="进程名、PID 或用户"><select id="procKind" aria-label="筛选进程"><option value="all">全部进程</option><option value="busy">CPU 有活动</option><option value="app">目标应用</option><option value="memory">RSS ≥ 100 MiB</option><option value="kernel">内核线程</option></select><button id="procReset">重置</button><button id="procCsv">导出进程 CSV</button></div><p class="dim" role="status" id="procCount"></p><div class="scroll"><table class="proc"><thead><tr>' +
      Object.entries(processCols)
        .map(([k, label]) => '<th scope="col"><button data-proc="' + k + '">' + label + "</button></th>")
        .join("") +
      '</tr></thead><tbody id="procRows"></tbody></table></div><p class="dim">按末次 ps 快照列出进程，CPU 由 TIME+ 差值除以连续观测时长计算。RSS 含共享页，不能直接相加。Δ RSS 为观测期间的变化量。仅出现一次的进程不计算 CPU。PSS 来自稍后的全局 meminfo 快照，按 PID 和进程名匹配，缺失值显示 —。R 运行或就绪，S 睡眠，D 不可中断等待，I 空闲，Z 僵尸。</p>',
  );
  const gfx = perf.checks.find(([cmd]) => cmd.includes("gfxinfo"))?.[1] || "",
    field = (re) => gfx.match(re)?.[1],
    therm = perf.checks
      .find(([cmd]) => cmd.includes("thermalservice"))?.[1]
      ?.match(/Thermal Status:\s*(\d+)/)?.[1];
  out += section(
    "commands",
    "性能维测",
    '<div class="ribbon">' +
      [
        ["温控状态码", therm],
        ["累计渲染帧", field(/Total frames rendered:\s*(\d+)/)],
        ["累计卡顿帧", field(/Janky frames:\s*([^\n]+)/)],
        ["帧耗时 P95", field(/95th percentile:\s*(\S+)/)],
      ]
        .map(([k, v]) => "<div><small>" + k + "</small><b>" + e(v || "—") + "</b></div>")
        .join("") +
      '</div><p class="dim">以下命令在采样后依次执行。gfxinfo 为应用已有统计周期的累计值，统计周期可能与上方资源趋势不同。PSS 按比例分摊共享内存。</p>' +
      perf.errors.map((x) => '<p class="dim">' + pill("未获取", "warn") + " " + e(x) + "</p>").join("") +
      perf.checks.map(([cmd, text]) => raw(cmd, text)).join("") +
      raw(
        "采样方法",
        "每秒读取 /proc/uptime、/proc/stat、/proc/meminfo、/proc/net/dev 及 ps -A -o PID,USER,RSS,TIME+,S,NAME。以设备运行时间计算实际间隔。应用汇总主进程及同包冒号子进程。原始输出保存在 06_performance 目录。",
      ),
  );
}
function bindPerformance() {
  const pts = perf.points;
  function csvFile(file, rows) {
    const keys = Object.keys(rows[0] || processCols);
    save(
      file,
      "\ufeff" +
        [keys, ...rows.map((row) => keys.map((k) => row[k]))]
          .map((row) =>
            row
              .map(
                (v) =>
                  '"' +
                  (typeof v === "string" ? v.replace(/^\s*[=+@-]/, "'$&") : String(v ?? "")).replaceAll(
                    '"',
                    '""',
                  ) +
                  '"',
              )
              .join(","),
          )
          .join("\r\n"),
    );
  }
  $("seriesCsv").onclick = () => csvFile("timeline.csv", pts);
  function highlight(idx) {
    const p = pts[idx];
    $("timeSlider").value = idx;
    $("plots")
      .querySelectorAll(".guide")
      .forEach((line) => {
        const pos = timeX(p.t);
        for (const x of ["x1", "x2"]) line.setAttribute(x, pos);
      });
    $("timeRead").textContent = "+" + p.t.toFixed(2) + " s";
    $("taskRead").textContent = p.count + " 个进程";
    for (const [k, , unit] of chartDefs)
      if ($("point-" + k)) $("point-" + k).textContent = fmtMetric(p[k], unit);
    $("plots")
      .querySelectorAll("circle")
      .forEach((c) => c.setAttribute("r", +c.dataset.point === idx ? 5 : pts.length > 24 ? 0 : 3));
  }
  function plots(io) {
    $("mainSeries").setAttribute("aria-pressed", String(!io));
    $("ioSeries").setAttribute("aria-pressed", String(io));
    $("plots").innerHTML =
      chartDefs
        .slice(io ? 4 : 0, io ? 8 : 4)
        .map(chart)
        .join("") || "当前设备未返回这些指标";
    highlight(+$("timeSlider").value);
    for (const svg of $("plots").querySelectorAll("svg"))
      svg.onpointermove = (ev) => {
        const box = svg.getBoundingClientRect();
        const fraction = (((ev.clientX - box.left) / box.width) * 458 - 48) / 388;
        const time = perf.duration * fraction;
        highlight(
          pts.reduce(
            (best, p, i) => (Math.abs(p.t - time) < Math.abs(pts[best].t - time) ? i : best),
            0,
          ),
        );
      };
  }
  $("mainSeries").onclick = () => plots(false);
  $("ioSeries").onclick = () => plots(true);
  $("timeSlider").oninput = (ev) => highlight(+ev.target.value);
  plots(false);
  let selectedFrame = 0,
    timer = null;
  function stop() {
    clearInterval(timer);
    timer = null;
    if ($("playFrames")) $("playFrames").textContent = "播放";
  }
  function showFrame(index) {
    const frames = perf.frames;
    selectedFrame = (index + frames.length) % frames.length;
    const frame = frames[selectedFrame],
      idx = pts.reduce((a, b, j) => (Math.abs(b.t - frame.t) < Math.abs(pts[a].t - frame.t) ? j : a), 0),
      point = pts[idx];
    highlight(idx);
    $("stageImg").src = frame.image ? "data:image/png;base64," + frame.image : "";
    $("frameTag").textContent = "+" + frame.t.toFixed(2) + " s";
    $("frameNo").textContent = selectedFrame + 1 + " / " + frames.length;
    $("scrub").value = selectedFrame;
    $("stillLabel").textContent = frame.label;
    $("sampleAt").textContent = "邻近采样 +" + point.t + " s";
    $("stillMetrics").innerHTML = [
      ["整机 CPU", "cpu", "%"],
      ["应用 CPU", "appCpu", "%"],
      ["应用 RSS", "appRss", " MiB"],
      ["系统可用", "available", " MiB"],
    ]
      .map(
        ([t, key, u]) =>
          '<div class="line"><small>' + t + "</small><b>" + fmtMetric(point[key], u) + "</b></div>",
      )
      .join("");
    document
      .querySelectorAll("[data-frame]")
      .forEach((btn, j) => btn.setAttribute("aria-pressed", String(j === selectedFrame)));
    if ($("showTrace")) {
      const w = Number(frame.width),
        h = Number(frame.height);
      $("overlay").innerHTML =
        '<svg viewBox="0 0 ' +
        w +
        " " +
        h +
        '" preserveAspectRatio="xMidYMid meet">' +
        perf.monkey.paths
          .map(({ points, ended }) => {
            const [x, y] = points[0];
            return (
              '<circle cx="' +
              Number(x) +
              '" cy="' +
              Number(y) +
              '" r="' +
              Math.max(w, h) * 0.011 +
              '" fill="' +
              (ended ? "#06ccaa" : "#ffbe4d") +
              '" fill-opacity=".75" stroke="white" stroke-width="4"/><polyline stroke="#122f47" stroke-width="7" fill="none" points="' +
              points.map((t) => t.map(Number).join(",")).join(" ") +
              '"/>'
            );
          })
          .join("") +
        "</svg>";
    }
  }
  if ($("stage")) {
    $("stage").onclick = () => view(selectedFrame);
    $("rewind").onclick = () => {
      stop();
      showFrame(selectedFrame - 1);
    };
    $("forward").onclick = () => {
      stop();
      showFrame(selectedFrame + 1);
    };
    $("scrub").oninput = (ev) => {
      stop();
      showFrame(+ev.target.value);
    };
    $("playFrames").onclick = () => {
      if (timer) {
        stop();
        return;
      }
      if (selectedFrame === perf.frames.length - 1) showFrame(0);
      $("playFrames").textContent = "暂停";
      timer = setInterval(() => {
        showFrame(selectedFrame + 1);
        if (selectedFrame === perf.frames.length - 1) stop();
      }, 1200);
    };
    if ($("showTrace"))
      $("showTrace").onclick = () => {
        const o = $("overlay");
        o.hidden = !o.hidden;
        $("showTrace").setAttribute("aria-pressed", String(!o.hidden));
        $("showTrace").textContent = o.hidden ? "显示全程触摸轨迹" : "隐藏全程触摸轨迹";
      };
    showFrame(0);
  }
  function view(i) {
    stop();
    showFrame(i);
    const f = perf.frames[i],
      idx = pts.reduce((a, b, j) => (Math.abs(b.t - f.t) < Math.abs(pts[a].t - f.t) ? j : a), 0);
    highlight(idx);
    modal(
      i + 1 + " / " + perf.frames.length + "　" + f.label + "　+" + f.t + " s",
      '<img class="zoom" alt="' +
        e(f.label) +
        '" src="data:image/png;base64,' +
        f.image +
        '"><div class="line"><button id="prevFrame">← 上一张</button><small>邻近采样 +' +
        pts[idx].t +
        " s　CPU " +
        fmtMetric(pts[idx].cpu, "%") +
        "　应用 RSS " +
        fmtMetric(pts[idx].appRss, " MiB") +
        '</small><button id="nextFrame">下一张 →</button></div>',
    );
    $("prevFrame").onclick = () => view((i + perf.frames.length - 1) % perf.frames.length);
    $("nextFrame").onclick = () => view((i + 1) % perf.frames.length);
  }
  document
    .querySelectorAll("[data-frame]")
    .forEach((btn) => (btn.onclick = () => view(+btn.dataset.frame)));
  $("dialog").addEventListener("keydown", (ev) => {
    if ($("nextFrame") && ev.key === "ArrowRight") $("nextFrame").click();
    if ($("prevFrame") && ev.key === "ArrowLeft") $("prevFrame").click();
  });
  let key = "cpu",
    dir = -1,
    rows = [],
    exact = null;
  const maxRSS = Math.max(...perf.processes.map((p) => p.rss), 1);
  function procCell(p, k) {
    const v = p[k];
    if (v == null) return '<td class="emptyCell">—</td>';
    if (k === "cpu" || k === "rss") {
      const pct = Math.min(100, Math.max(0, (100 * v) / (k === "cpu" ? 100 : maxRSS)));
      return '<td class="meterCell ' + k + '" style="--value:' + pct + '%">' + e(v) + "</td>";
    }
    if (k === "state")
      return '<td><span class="state ' + (v === "R" ? "running" : "") + '">' + e(v) + "</span></td>";
    if (k === "change" && v !== 0)
      return '<td class="' + (v > 0 ? "inc" : "dec") + '">' + (v > 0 ? "+" : "") + e(v) + "</td>";
    return "<td>" + e(v) + "</td>";
  }
  function draw() {
    const q = $("procQuery").value.trim().toLowerCase(),
      kind = $("procKind").value;
    rows = perf.processes.filter(
      (p) =>
        (exact == null
          ? !q || [p.name, p.user, p.pid].some((v) => String(v).toLowerCase().includes(q))
          : p.pid === exact) &&
        {
          all: true,
          busy: p.cpu > 0,
          app: p.name === perf.app || p.name.startsWith(perf.app + ":"),
          memory: p.rss >= 100,
          kernel: p.name.startsWith("["),
        }[kind],
    );
    rows.sort((a, b) =>
      a[key] == null
        ? Number(b[key] != null)
        : b[key] == null
          ? -1
          : dir * (typeof a[key] === "number" ? a[key] - b[key] : a[key].localeCompare(b[key])),
    );
    $("procCount").textContent =
      "显示 " +
      rows.length +
      " / " +
      perf.processes.length +
      "　·　CPU 可计算 " +
      rows.filter((p) => p.cpu != null).length +
      "　·　PSS 已匹配 " +
      rows.filter((p) => p.pss != null).length +
      "　·　点击列名排序";
    for (const el of document.querySelectorAll("[data-proc]")) {
      const k = el.dataset.proc;
      el.textContent = processCols[k] + (k === key ? (dir < 0 ? " ↓" : " ↑") : "");
      el.parentElement.setAttribute(
        "aria-sort",
        k === key ? (dir < 0 ? "descending" : "ascending") : "none",
      );
    }
    $("procRows").innerHTML =
      rows
        .map(
          (p) =>
            '<tr class="' +
            (p.name === perf.app ? "focus" : "") +
            '">' +
            Object.keys(processCols)
              .map((k) => procCell(p, k))
              .join("") +
            "</tr>",
        )
        .join("") || '<tr><td colspan="9">没有匹配的进程</td></tr>';
    $("procRows").closest(".scroll").scrollTop = 0;
  }
  $("procQuery").oninput = () => {
    exact = null;
    draw();
  };
  $("procKind").onchange = draw;
  $("procReset").onclick = () => {
    exact = null;
    $("procQuery").value = "";
    $("procKind").value = "all";
    key = "cpu";
    dir = -1;
    draw();
  };
  $("procCsv").onclick = () => csvFile("processes.csv", rows);
  document.querySelectorAll("[data-proc]").forEach(
    (el) =>
      (el.onclick = () => {
        dir = el.dataset.proc === key ? -dir : -1;
        key = el.dataset.proc;
        draw();
      }),
  );
  document.querySelectorAll("[data-pid]").forEach(
    (el) =>
      (el.onclick = () => {
        exact = +el.dataset.pid;
        $("procKind").value = "all";
        $("procQuery").value = exact;
        draw();
        $("procQuery").scrollIntoView({ block: "center" });
      }),
  );
  draw();
}
