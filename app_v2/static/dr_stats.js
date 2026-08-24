(function () {
  var root = document.getElementById("drRoot");
  if (!root) return;
  var jq = window.jQuery;
  if (!jq) return;

  var jobId = root.getAttribute("data-job");
  var state = {
    overview: null,
    vmFilter: "",
    pdFilter: "",
    hideLeftover: true,
    onlyFlight: false,
    selectedVm: "",
  };

  function qs(id) {
    return document.getElementById(id);
  }

  function esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function setStatus(msg) {
    qs("drStatus").textContent = msg || "";
  }

  function fmtRate(kbs) {
    if (kbs == null || isNaN(kbs)) return "—";
    if (kbs >= 1024) return (kbs / 1024).toFixed(1) + " MB/s";
    if (kbs >= 1) return kbs.toFixed(1) + " KB/s";
    return "0";
  }

  function fmtBytes(n) {
    if (n == null || isNaN(n)) return "—";
    if (n >= 1e12) return (n / 1e12).toFixed(2) + " TB";
    if (n >= 1e9) return (n / 1e9).toFixed(2) + " GB";
    if (n >= 1e6) return (n / 1e6).toFixed(1) + " MB";
    if (n >= 1e3) return (n / 1e3).toFixed(0) + " KB";
    return String(n) + " B";
  }

  function fmtDur(sec) {
    if (sec == null || isNaN(sec)) return "—";
    if (sec >= 86400) return (sec / 86400).toFixed(1) + " d";
    if (sec >= 3600) return (sec / 3600).toFixed(1) + " h";
    if (sec >= 60) return (sec / 60).toFixed(1) + " min";
    return sec.toFixed(0) + " s";
  }

  function shortTime(iso) {
    if (!iso) return "";
    var m = String(iso).match(/T(\d{2}:\d{2})/);
    return m ? m[1] : iso.replace("T", " ").slice(0, 16);
  }

  function dash(v) {
    if (v == null || v === "" || v === "-") return "—";
    return v;
  }

  function load() {
    setStatus("Fetching Cerebro 2020 samples and detecting the master CVM…");
    jq.post("/api/dr_stats/overview", { job: jobId })
      .done(function (data) {
        state.overview = data;
        renderAll();
        var n = (data.series || []).length;
        setStatus(
          (data.master_cvm ? "Master CVM " + data.master_cvm + ". " : "No Cerebro master page found. ") +
            n +
            " 2020 samples on the master. " +
            (data.has_ec ? "Entity-centric pages present." : "No entity-centric pages.")
        );
      })
      .fail(function (xhr) {
        setStatus("Failed to parse DR objects: " + (xhr.responseText || xhr.status));
      });
  }

  function renderAll() {
    var o = state.overview;
    if (!o) return;
    qs("drStats").hidden = false;
    qs("drMain").hidden = false;
    qs("drPdCard").hidden = false;
    qs("drMetaLine").textContent = [
      o.cluster || "",
      o.sample_time ? o.sample_time.replace("T", " ") : "",
      o.n_2020 ? o.n_2020 + "× 2020" : "",
    ]
      .filter(Boolean)
      .join(" · ");
    renderStats(o);
    renderChart(o.series || []);
    renderRemotes(o.remotes || [], o.bandwidth_now || []);
    renderWork(o);
    renderPds();
    renderEc();
  }

  function renderStats(o) {
    var legacy = o.legacy || {};
    var series = o.series || [];
    var peakTx = 0;
    var peakRx = 0;
    series.forEach(function (p) {
      if (p.tx_kbs > peakTx) peakTx = p.tx_kbs;
      if ((p.rx_kbs || 0) > peakRx) peakRx = p.rx_kbs;
    });
    var ec = o.ec;
    var flight = (legacy.in_flight || []).length;
    var items = [
      [legacy.pds_active_n || (legacy.pds || []).length, "Active PDs"],
      [legacy.entities || 0, "Legacy entities"],
      [flight, "PDs in flight", flight ? "is-warn" : ""],
      [fmtRate(peakTx), "Tx peak"],
      [(o.remotes || []).length, "Remote sites"],
    ];
    if (peakRx > 0) {
      items.splice(4, 0, [fmtRate(peakRx), "Rx peak"]);
    }
    if (ec) {
      items.push([ec.entities_current_n || 0, "LEAP VMs in a PD"]);
      items.push([ec.protected_n_hdr || (ec.entities || []).length, "LEAP entities"]);
    }
    if (legacy.pds_leftover_n) {
      items.push([legacy.pds_leftover_n, "Leftover pd_*"]);
    }
    qs("drStats").innerHTML = items
      .map(function (it) {
        return (
          '<div class="dr-stat ' +
          (it[2] || "") +
          '"><span class="dr-stat__label">' +
          esc(it[1]) +
          '</span><span class="dr-stat__value">' +
          esc(it[0]) +
          "</span></div>"
        );
      })
      .join("");
  }

  function renderChart(series) {
    var card = qs("drChartCard");
    var svg = qs("drChart");
    if (!series.length) {
      card.hidden = true;
      return;
    }
    var any = series.some(function (p) {
      return p.tx_kbs > 0 || p.rx_kbs > 0;
    });
    card.hidden = false;
    var useMb = series.some(function (p) {
      return p.tx_kbs >= 1024 || p.rx_kbs >= 1024;
    });
    var unit = useMb ? "MB/s" : "KB/s";
    var scale = useMb ? 1024 : 1;
    var hasRx = series.some(function (p) {
      return (p.rx_kbs || 0) > 0;
    });
    qs("drChartTitle").textContent = hasRx
      ? "Replication Tx / Rx (" + unit + ")"
      : "Replication Tx (" + unit + ")";
    var w = svg.clientWidth || 800;
    var h = 220;
    var pad = { l: 48, r: 12, t: 12, b: 28 };
    var innerW = Math.max(40, w - pad.l - pad.r);
    var innerH = h - pad.t - pad.b;
    var maxY = 0;
    series.forEach(function (p) {
      maxY = Math.max(maxY, p.tx_kbs / scale, (p.rx_kbs || 0) / scale);
    });
    if (maxY <= 0) maxY = 1;
    function x(i) {
      return pad.l + (series.length === 1 ? innerW / 2 : (i * innerW) / (series.length - 1));
    }
    function y(v) {
      return pad.t + innerH - (v / maxY) * innerH;
    }
    function pathFor(key) {
      return series
        .map(function (p, i) {
          return (i ? "L" : "M") + x(i).toFixed(1) + " " + y((p[key] || 0) / scale).toFixed(1);
        })
        .join(" ");
    }
    var ticks = [];
    for (var t = 0; t <= 4; t++) {
      var val = (maxY * t) / 4;
      var yy = y(val);
      ticks.push(
        '<line x1="' +
          pad.l +
          '" y1="' +
          yy +
          '" x2="' +
          (w - pad.r) +
          '" y2="' +
          yy +
          '" stroke="currentColor" opacity="0.12"/>' +
          '<text x="' +
          (pad.l - 6) +
          '" y="' +
          (yy + 3) +
          '" text-anchor="end" font-size="10" fill="currentColor" opacity="0.55">' +
          val.toFixed(val >= 10 ? 0 : 1) +
          "</text>"
      );
    }
    var labels = [];
    var step = Math.max(1, Math.ceil(series.length / 8));
    series.forEach(function (p, i) {
      if (i % step && i !== series.length - 1) return;
      labels.push(
        '<text x="' +
          x(i) +
          '" y="' +
          (h - 8) +
          '" text-anchor="middle" font-size="10" fill="currentColor" opacity="0.55">' +
          esc(shortTime(p.time)) +
          "</text>"
      );
    });
    var dots = series
      .map(function (p, i) {
        return (
          '<circle class="dr-dot" data-i="' +
          i +
          '" cx="' +
          x(i) +
          '" cy="' +
          y(p.tx_kbs / scale) +
          '" r="3.5" fill="currentColor" opacity="0.85"/>'
        );
      })
      .join("");
    svg.setAttribute("viewBox", "0 0 " + w + " " + h);
    svg.innerHTML =
      ticks.join("") +
      '<path d="' +
      pathFor("tx_kbs") +
      '" fill="none" stroke="currentColor" stroke-width="1.8" opacity="0.9"/>' +
      (hasRx
        ? '<path d="' +
          pathFor("rx_kbs") +
          '" fill="none" stroke="currentColor" stroke-width="1.4" stroke-dasharray="4 3" opacity="0.55"/>'
        : "") +
      dots +
      labels.join("");
    svg.onmousemove = function (ev) {
      var target = ev.target;
      if (!target.getAttribute || !target.getAttribute("data-i")) return;
      var p = series[Number(target.getAttribute("data-i"))];
      if (!p) return;
      var rem = (p.remotes || [])
        .map(function (r) {
          return r.remote + " " + fmtRate(r.tx_kbs);
        })
        .join(", ");
      qs("drChartTip").textContent =
        (p.time || "").replace("T", " ") +
        "  Tx " +
        fmtRate(p.tx_kbs) +
        (hasRx ? "  Rx " + fmtRate(p.rx_kbs) : "") +
        (rem ? "  (" + rem + ")" : "") +
        (p.ops ? "  · " + p.ops + " ops in flight" : "");
    };
    if (!any) {
      qs("drChartTip").textContent =
        "No Remote Bandwidth numbers in this window (idle, or the schedule did not fire).";
    } else {
      qs("drChartTip").textContent =
        (hasRx ? "Solid = Tx, dashed = Rx. " : "Tx from Cerebro Remote Bandwidth. Rx was empty in these dumps. ") +
        series.length +
        " master 2020 samples. Hover a point for the exact value.";
    }
  }

  function renderRemotes(remotes, bw) {
    var body = qs("drRemoteBody");
    if (!remotes.length) {
      body.innerHTML = '<tr><td colspan="4">No remote sites on the master page.</td></tr>';
      return;
    }
    var rates = {};
    (bw || []).forEach(function (r) {
      rates[r.remote] = r;
    });
    body.innerHTML = remotes
      .map(function (r) {
        var extra = rates[r.name] ? " · last sample " + fmtRate(rates[r.name].tx_kbs) : "";
        return (
          "<tr><td>" +
          esc(r.name) +
          extra +
          "</td><td>" +
          esc(r.peer) +
          "</td><td>" +
          esc(r.ips) +
          "</td><td>" +
          esc(r.encryption || "—") +
          "</td></tr>"
        );
      })
      .join("");
  }

  function renderWork(o) {
    var box = qs("drWork");
    var flight = (o.legacy && o.legacy.in_flight) || [];
    var work = o.work || [];
    if (!flight.length && !work.length) {
      box.innerHTML = '<p class="dr-help">No executing meta-ops and no Work Assigned snapshot paths in the latest samples.</p>';
      return;
    }
    var html = "";
    if (flight.length) {
      html +=
        "<p>PDs with executing meta-ops:</p><ul>" +
        flight
          .map(function (p) {
            return "<li>" + esc(p.name) + " · " + esc(p.mode || "") + " · ops " + (p.ops || 1) + "</li>";
          })
          .join("") +
        "</ul>";
    }
    if (work.length) {
      html += work
        .map(function (w) {
          return (
            "<div><div>" +
            esc(w.container || "snapshot") +
            (w.vmdisk ? " · vmdisk " + esc(w.vmdisk) : "") +
            '</div><div class="dr-path">' +
            esc(w.path) +
            "</div></div>"
          );
        })
        .join("");
    }
    box.innerHTML = html;
  }

  function renderPds() {
    var o = state.overview;
    var leftoverN = (o.legacy && o.legacy.pds_leftover_n) || 0;
    var rows = (o.legacy && o.legacy.pds) || [];
    var q = state.pdFilter.toLowerCase();
    var shown = rows.filter(function (p) {
      if (state.onlyFlight && !(p.ops > 0)) return false;
      if (state.hideLeftover && p.leftover) return false;
      if (!q) return true;
      return (
        String(p.name).toLowerCase().indexOf(q) >= 0 ||
        String(p.mode || "").toLowerCase().indexOf(q) >= 0
      );
    });
    qs("drPdCount").textContent = "(" + shown.length + ")";
    qs("drPdBody").innerHTML = shown
      .map(function (p) {
        return (
          '<tr class="' +
          (p.ops > 0 ? "is-flight" : "") +
          '"><td>' +
          esc(p.name) +
          "</td><td>" +
          esc(p.active || "—") +
          '</td><td class="num">' +
          dash(p.cgs) +
          '</td><td class="num">' +
          dash(p.entities) +
          '</td><td class="num">' +
          dash(p.snapshots) +
          '</td><td class="num">' +
          dash(p.remotes) +
          "</td><td>" +
          esc(p.mode || "—") +
          '</td><td class="num">' +
          (p.ops || 0) +
          "</td></tr>"
        );
      })
      .join("");
    var hdr = (o.legacy && o.legacy.legacy_n_hdr) || rows.length;
    var bits = [];
    if (hdr > rows.length + leftoverN) {
      bits.push("Heading reports " + hdr + " legacy PDs; the HTML table lists " + (rows.length + leftoverN) + ".");
    }
    if (leftoverN) {
      bits.push(leftoverN + " leftover pd_* rows with 0 entities are hidden by default (empty shells after LEAP/PD delete).");
    }
    var modes = (o.legacy && o.legacy.modes) || {};
    var modeBits = Object.keys(modes).map(function (k) {
      return modes[k] + "× " + k;
    });
    if (modeBits.length) bits.push("Modes: " + modeBits.join(", "));
    qs("drPdFoot").textContent = bits.join(" ");
  }

  function renderEc() {
    var o = state.overview;
    var card = qs("drEcCard");
    if (!o.ec) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    var ents = o.ec.entities || [];
    var files = {};
    (o.ec_vms || []).forEach(function (v) {
      files[v.name] = v;
    });
    var q = state.vmFilter.toLowerCase();
    var shown = ents.filter(function (e) {
      return !q || String(e.name).toLowerCase().indexOf(q) >= 0;
    });
    qs("drEcCount").textContent = "(" + shown.length + ")";
    qs("drEcHelp").textContent =
      (o.ec.entities_current_n || 0) +
      " of " +
      (o.ec.protected_n_hdr || ents.length) +
      " entities currently sit in a PD. " +
      (o.ec_vms || []).length +
      " VMs have a collected per-VM page (click those rows). Stretch/NearSync inactive: " +
      (o.ec.inactive_stretch_n || 0) +
      ".";
    qs("drEcBody").innerHTML = shown
      .map(function (e) {
        var has = !!files[e.name];
        return (
          '<tr class="' +
          (has ? "is-click" : "") +
          (state.selectedVm === e.name ? " is-active" : "") +
          '" data-vm="' +
          esc(e.name) +
          '"><td>' +
          esc(e.name) +
          (has ? " ·" : "") +
          "</td><td>" +
          esc(dash(e.pd)) +
          "</td><td>" +
          esc(dash(e.active)) +
          '</td><td class="num">' +
          dash(e.snapshots) +
          "</td></tr>"
        );
      })
      .join("");
  }

  function loadVm(name) {
    var files = (state.overview.ec_vms || []).filter(function (v) {
      return v.name === name;
    });
    var box = qs("drVmDetail");
    if (!files.length) {
      box.innerHTML = '<p class="dr-help">No <code>2020-ec-' + esc(name) + "</code> page in this bundle.</p>";
      return;
    }
    state.selectedVm = name;
    renderEc();
    box.innerHTML = "<p class='dr-help'>Loading " + esc(name) + "…</p>";
    jq.post("/api/dr_stats/vm", { job: jobId, file: files[0].filename })
      .done(function (vm) {
        renderVm(vm);
      })
      .fail(function (xhr) {
        box.innerHTML = "<p class='dr-help'>Failed: " + esc(xhr.responseText || xhr.status) + "</p>";
      });
  }

  function renderVm(vm) {
    var s = vm.schedule || {};
    var pills = [
      s.type || "",
      s.multiple && s.multiple !== 1 ? "every " + s.multiple : "",
      s.retain != null ? "retain " + s.retain : "",
      s.app_consistent ? "app-consistent" : s.app_consistent === false ? "crash-consistent" : "",
      s.start_hint || "",
      s.remote || "",
    ].filter(Boolean);
    var ops = (vm.ops || []).filter(function (op) {
      return op.opcode === "Replicate";
    });
    var maxTx = 1;
    ops.forEach(function (op) {
      if ((op.tx_bytes || 0) > maxTx) maxTx = op.tx_bytes;
    });
    var bars = ops
      .map(function (op) {
        var pct = Math.max(2, Math.round(((op.tx_bytes || 0) / maxTx) * 100));
        return (
          '<div class="dr-bar-row"><span>' +
          esc((op.when || "").slice(4, 17)) +
          '</span><div class="dr-bar-track"><div class="dr-bar-fill' +
          (op.aborted ? " is-bad" : "") +
          '" style="width:' +
          pct +
          '%"></div></div><span>' +
          fmtBytes(op.tx_bytes) +
          " · " +
          fmtDur(op.duration_s) +
          (op.aborted ? " · abort" : "") +
          "</span></div>"
        );
      })
      .join("");
    var rows = ops
      .map(function (op) {
        return (
          "<tr><td>" +
          esc(op.when) +
          "</td><td>" +
          (op.aborted ? "aborted" : esc(op.error || "ok")) +
          "</td><td class='num'>" +
          fmtDur(op.duration_s) +
          "</td><td class='num'>" +
          fmtBytes(op.tx_bytes) +
          "</td><td class='num'>" +
          fmtBytes(op.replicated_bytes) +
          "</td></tr>"
        );
      })
      .join("");
    qs("drVmDetail").innerHTML =
      "<h3>" +
      esc(vm.name || state.selectedVm) +
      "</h3>" +
      '<div class="dr-pills">' +
      pills
        .map(function (p) {
          return '<span class="dr-pill">' + esc(p) + "</span>";
        })
        .join("") +
      "</div>" +
      (bars ? '<div class="dr-bars">' + bars + "</div>" : "") +
      (rows
        ? '<div class="dr-table-wrap"><table class="dr-table"><thead><tr><th>When</th><th>Result</th><th class="num">Duration</th><th class="num">tx_bytes</th><th class="num">Logical</th></tr></thead><tbody>' +
          rows +
          "</tbody></table></div>"
        : "<p class='dr-help'>No Replicate meta-ops on this page.</p>");
  }

  qs("drPdSearch").addEventListener("input", function (ev) {
    state.pdFilter = ev.target.value;
    renderPds();
  });
  qs("drHideLeftover").addEventListener("change", function (ev) {
    state.hideLeftover = ev.target.checked;
    renderPds();
  });
  qs("drOnlyFlight").addEventListener("change", function (ev) {
    state.onlyFlight = ev.target.checked;
    renderPds();
  });
  qs("drEcSearch").addEventListener("input", function (ev) {
    state.vmFilter = ev.target.value;
    renderEc();
  });
  qs("drEcBody").addEventListener("click", function (ev) {
    var tr = ev.target.closest("tr");
    if (!tr || !tr.getAttribute("data-vm")) return;
    loadVm(tr.getAttribute("data-vm"));
  });

  load();
})();
