(function () {
  var root = document.getElementById("stgRoot");
  if (!root) return;

  var jobId = root.getAttribute("data-job");
  var state = {
    cvm: "",
    samples: [],
    index: 0,
    payload: null,
    sort: { key: "ms", dir: -1 },
    selectedId: null,
    selectedEvents: null,
    flameZoom: null,
    hoverName: "",
  };

  var jq = window.jQuery;
  if (!jq) return;

  function qs(id) {
    return document.getElementById(id);
  }

  function fmtMs(ms) {
    if (ms == null || isNaN(ms)) return "—";
    if (ms >= 1000) return (ms / 1000).toFixed(2) + " s";
    if (ms >= 10) return ms.toFixed(1) + " ms";
    if (ms >= 1) return ms.toFixed(2) + " ms";
    if (ms === 0) return "0 ms";
    return ms.toFixed(3) + " ms";
  }

  function setStatus(msg) {
    qs("stgStatus").textContent = msg || "";
  }

  function currentFile() {
    if (!state.samples.length) return null;
    return state.samples[state.index];
  }

  function loadMeta() {
    return jq.post("/api/stargate_traces/meta", { job: jobId }).then(function (data) {
      var menu = qs("stgCvmMenu");
      if (data.cvms && data.cvms.length && menu && !menu.children.length) {
        data.cvms.forEach(function (cvm) {
          var a = document.createElement("a");
          a.className = "dropdown-item stg-cvm-item";
          a.href = "#";
          a.textContent = cvm;
          menu.appendChild(a);
        });
      }
      state.meta = data;
    });
  }

  function selectCvm(cvm) {
    state.cvm = cvm;
    qs("stgCvmBtn").textContent = cvm;
    state.samples = ((state.meta && state.meta.samples) || {})[cvm] || [];
    var slider = qs("stgSlider");
    slider.disabled = state.samples.length === 0;
    slider.max = Math.max(0, state.samples.length - 1);
    slider.value = 0;
    state.index = 0;
    qs("stgReload").disabled = state.samples.length === 0;
    updateSliderLabels();
    if (state.samples.length) loadSample();
    else setStatus("No 2009-h-traces samples for this CVM.");
  }

  function updateSliderLabels() {
    var sample = currentFile();
    if (!sample) {
      qs("stgTime").textContent = "";
      qs("stgIter").textContent = "";
      return;
    }
    var t = (sample.time || "").replace("T", " ");
    qs("stgTime").textContent = "Time: " + t;
    qs("stgIter").textContent = "Sample: " + state.index + " / " + (state.samples.length - 1);
  }

  function loadSample() {
    var sample = currentFile();
    if (!sample) return;
    updateSliderLabels();
    setStatus("Fetching and parsing traces… this can take a few seconds.");
    qs("stgReload").disabled = true;
    jq.post("/api/stargate_traces/parse", { job: jobId, file: sample.filename })
      .done(function (payload) {
        state.payload = payload;
        state.selectedId = null;
        state.selectedEvents = null;
        state.flameZoom = null;
        renderAll();
        setStatus(
          payload.total_activities +
            " activities parsed. Overview is component → activity type. Click a row for that instance."
        );
      })
      .fail(function (xhr) {
        setStatus("Failed to parse traces: " + (xhr.responseText || xhr.status));
      })
      .always(function () {
        qs("stgReload").disabled = false;
      });
  }

  function renderAll() {
    var p = state.payload;
    if (!p) return;
    qs("stgStats").hidden = false;
    qs("stgHist").hidden = false;
    qs("stgFilters").hidden = false;
    qs("stgFlameCard").hidden = false;
    qs("stgSplit").hidden = false;
    renderStats(p);
    renderHist(p.histogram || []);
    fillComponentFilter(p.components || []);
    fillTypeFilter();
    renderFlame();
    renderTable();
    qs("stgWater").innerHTML = "";
    qs("stgWaterEmpty").hidden = false;
    qs("stgWaterTitle").textContent = "Waterfall";
  }

  function renderStats(p) {
    var io = p.io_stats || {};
    var all = p.stats || {};
    var items = [
      ["I/O activities", io.count || 0],
      ["I/O p50", fmtMs(io.p50_ms)],
      ["I/O p95", fmtMs(io.p95_ms)],
      ["I/O p99", fmtMs(io.p99_ms)],
      ["I/O max", fmtMs(io.max_ms)],
      ["All activities", all.count || 0],
    ];
    qs("stgStats").innerHTML = items
      .map(function (it) {
        return (
          '<div class="stg-stat"><span class="stg-stat__label">' +
          it[0] +
          '</span><span class="stg-stat__value">' +
          it[1] +
          "</span></div>"
        );
      })
      .join("");
  }

  function renderHist(bins) {
    var max = 1;
    bins.forEach(function (b) {
      if (b.count > max) max = b.count;
    });
    qs("stgHist").innerHTML = bins
      .map(function (b) {
        var h = Math.max(2, Math.round((b.count / max) * 48));
        return (
          '<div class="stg-hist__col">' +
          '<div class="stg-hist__n">' +
          b.count +
          "</div>" +
          '<div class="stg-hist__bar" style="height:' +
          h +
          'px"></div>' +
          '<div class="stg-hist__label">' +
          b.label +
          "</div></div>"
        );
      })
      .join("");
  }

  function fillComponentFilter(comps) {
    var sel = qs("stgCompFilter");
    var current = sel.value;
    sel.innerHTML = '<option value="">All components</option>';
    comps.forEach(function (c) {
      var opt = document.createElement("option");
      opt.value = c.name;
      opt.textContent = c.name + " (" + c.count + ")";
      sel.appendChild(opt);
    });
    if (current) sel.value = current;
  }

  function fillTypeFilter() {
    var sel = qs("stgTypeFilter");
    var current = sel.value;
    var hideBg = qs("stgHideBg").checked;
    var types = (state.payload.activity_types || []).filter(function (t) {
      return !hideBg || !t.background;
    });
    sel.innerHTML = '<option value="">All activity types</option>';
    types.forEach(function (t) {
      var opt = document.createElement("option");
      opt.value = t.name;
      opt.textContent = t.name + " (" + t.count + ")";
      sel.appendChild(opt);
    });
    if (current) sel.value = current;
  }

  function filteredRows() {
    var p = state.payload;
    if (!p) return [];
    var comp = qs("stgCompFilter").value;
    var type = qs("stgTypeFilter").value;
    var q = (qs("stgSearch").value || "").toLowerCase();
    var minMs = parseFloat(qs("stgMinMs").value || "0") || 0;
    var hideBg = qs("stgHideBg").checked;
    return p.activities.filter(function (a) {
      if (comp && a.component !== comp) return false;
      if (type && a.name !== type) return false;
      if (hideBg && a.background) return false;
      if (a.ms < minMs) return false;
      if (q && (a.attrs || "").toLowerCase().indexOf(q) === -1) return false;
      return true;
    });
  }

  function renderTable() {
    var rows = filteredRows();
    var key = state.sort.key;
    var dir = state.sort.dir;
    rows.sort(function (a, b) {
      var va = a[key];
      var vb = b[key];
      if (typeof va === "string") return dir * va.localeCompare(vb);
      return dir * ((va || 0) - (vb || 0));
    });
    qs("stgTableCount").textContent = "(" + rows.length + ")";
    var body = qs("stgTableBody");
    var html = [];
    var limit = Math.min(rows.length, 1500);
    for (var i = 0; i < limit; i++) {
      var a = rows[i];
      var active = a.id === state.selectedId ? " is-active" : "";
      html.push(
        '<tr class="' +
          active +
          '" data-id="' +
          a.id +
          '">' +
          '<td class="num">' +
          fmtMs(a.ms) +
          "</td>" +
          "<td>" +
          escapeHtml(a.component) +
          "</td>" +
          "<td>" +
          escapeHtml(a.name) +
          "</td>" +
          "<td>" +
          escapeHtml(a.begin) +
          "</td>" +
          '<td class="num">' +
          a.n_events +
          "</td>" +
          '<td class="attrs" title="' +
          escapeAttr(a.attrs || "") +
          '">' +
          escapeHtml(a.attrs || "") +
          "</td></tr>"
      );
    }
    if (rows.length > limit) {
      html.push(
        '<tr><td colspan="6">Showing the first ' +
          limit +
          " of " +
          rows.length +
          " matching activities. Narrow the filters to see the rest.</td></tr>"
      );
    }
    body.innerHTML = html.join("");
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  }

  function escapeAttr(s) {
    return escapeHtml(s).replace(/"/g, "&quot;");
  }

  function hashColor(name, depth) {
    var h = 0;
    for (var i = 0; i < name.length; i++) h = (h * 33 + name.charCodeAt(i)) >>> 0;
    var hue = h % 360;
    var light = depth === 0 ? 38 : 46;
    return "hsl(" + hue + ", 48%, " + light + "%)";
  }

  function cloneNode(node) {
    return {
      name: node.name,
      value: node.value,
      ms: node.ms,
      kind: node.kind,
      children: (node.children || []).map(cloneNode),
    };
  }

  function findNamed(node, name) {
    if (!node) return null;
    if (node.name === name) return node;
    var kids = node.children || [];
    for (var i = 0; i < kids.length; i++) {
      var hit = findNamed(kids[i], name);
      if (hit) return hit;
    }
    return null;
  }

  function overviewTree() {
    var src = state.payload && state.payload.flame;
    if (!src) return null;
    var compFilter = qs("stgCompFilter").value;
    var children = (src.children || [])
      .filter(function (c) {
        return !compFilter || c.name === compFilter;
      })
      .map(function (comp) {
        return {
          name: comp.name,
          value: comp.value,
          ms: comp.ms,
          kind: "component",
          children: (comp.children || []).map(function (act) {
            return {
              name: act.name,
              value: act.value,
              ms: act.ms,
              kind: "type",
              component: comp.name,
            };
          }),
        };
      });
    var total = children.reduce(function (s, c) {
      return s + (c.value || 0);
    }, 0);
    return {
      name: compFilter || "all",
      value: total || src.value,
      ms: total ? +(total / 1000).toFixed(3) : src.ms,
      kind: "root",
      children: children,
    };
  }

  function typeTree(typeName) {
    var src = state.payload && state.payload.flame;
    if (!src || !typeName) return null;
    var found = [];
    (src.children || []).forEach(function (comp) {
      if (qs("stgCompFilter").value && comp.name !== qs("stgCompFilter").value) return;
      (comp.children || []).forEach(function (act) {
        if (act.name === typeName) found.push(act);
      });
    });
    if (!found.length) return null;
    var kids = [];
    var total = 0;
    found.forEach(function (act) {
      (act.children || []).forEach(function (ev) {
        kids.push({
          name: ev.name,
          value: ev.value,
          ms: ev.ms,
          kind: "event",
        });
        total += ev.value || 0;
      });
    });
    kids.sort(function (a, b) {
      return b.value - a.value;
    });
    return {
      name: typeName,
      value: total,
      ms: +(total / 1000).toFixed(3),
      kind: "type",
      children: kids,
    };
  }

  function activityTree(act, events) {
    var kids = (events || [])
      .filter(function (ev) {
        return ev.ms > 0;
      })
      .map(function (ev) {
        return {
          name: ev.name,
          value: Math.max(1, Math.round(ev.ms * 1000)),
          ms: ev.ms,
          kind: "event",
        };
      });
    var total = kids.reduce(function (s, c) {
      return s + c.value;
    }, 0);
    return {
      name: act.name,
      value: total || Math.max(1, Math.round(act.ms * 1000)),
      ms: act.ms,
      kind: "activity",
      children: kids,
    };
  }

  function currentFlameTree() {
    var act = selectedActivity();
    if (act && state.selectedEvents) return activityTree(act, state.selectedEvents);
    var typeName = qs("stgTypeFilter").value;
    if (typeName) {
      var typed = typeTree(typeName);
      if (typed) return typed;
    }
    return overviewTree();
  }

  function selectedActivity() {
    if (state.selectedId == null || !state.payload) return null;
    return (state.payload.activities || []).find(function (a) {
      return a.id === state.selectedId;
    }) || null;
  }

  function maxDepth(node) {
    if (!node || !node.children || !node.children.length) return 1;
    var d = 0;
    node.children.forEach(function (c) {
      d = Math.max(d, maxDepth(c));
    });
    return d + 1;
  }

  function applyZoom(node) {
    if (!node || !state.flameZoom) return node;
    var hit = findNamed(node, state.flameZoom);
    return hit || node;
  }

  function renderFlame() {
    var svg = qs("stgFlame");
    var tree = currentFlameTree();
    if (!tree || !svg) return;
    var shown = applyZoom(cloneNode(tree));
    var act = selectedActivity();
    var typeName = qs("stgTypeFilter").value;
    var back = qs("stgFlameBack");
    var title = qs("stgFlameTitle");
    var crumb = qs("stgCrumb");

    if (act && state.selectedEvents) {
      title.textContent = act.name + "  ·  " + fmtMs(act.ms);
      crumb.textContent = act.component + "  ·  " + (act.begin || "") + (act.attrs ? "  ·  " + act.attrs : "");
      back.hidden = false;
    } else if (typeName) {
      title.textContent = typeName + "  ·  all matching instances";
      crumb.textContent = "Aggregated event time across the current filters. Click a table row for one instance.";
      back.hidden = false;
    } else {
      title.textContent = "Overview";
      crumb.textContent = "Component → activity type. Click a type to filter, or click a table row for one activity.";
      back.hidden = !state.flameZoom;
    }

    var width = Math.max(svg.clientWidth || svg.parentNode.clientWidth || 800, 320);
    var rowH = 28;
    var depth = maxDepth(shown);
    var height = Math.max(rowH + 8, depth * rowH + 8);
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.style.height = height + "px";
    svg.innerHTML = "";

    var total = shown.value || 1;
    var hover = state.hoverName;

    function paint(node, x, y, w, depthIdx) {
      if (w < 0.8) return;
      var g = document.createElementNS("http://www.w3.org/2000/svg", "g");
      var rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      rect.setAttribute("x", x);
      rect.setAttribute("y", y);
      rect.setAttribute("width", Math.max(w, 0.8));
      rect.setAttribute("height", rowH - 2);
      rect.setAttribute("fill", hashColor(node.name, depthIdx));
      rect.setAttribute("rx", "3");
      if (hover && node.name === hover) rect.classList.add("is-hot");
      else if (hover) rect.classList.add("is-dim");
      g.setAttribute("data-name", node.name);
      g.appendChild(rect);
      if (w > 56) {
        var text = document.createElementNS("http://www.w3.org/2000/svg", "text");
        text.setAttribute("x", x + 6);
        text.setAttribute("y", y + 18);
        text.setAttribute("fill", "#f7f7f7");
        text.setAttribute("font-size", "12");
        text.setAttribute("font-family", "Inter, system-ui, sans-serif");
        var label = node.name + "  " + fmtMs(node.ms);
        var maxChars = Math.max(4, Math.floor(w / 7.2));
        if (label.length > maxChars) label = label.slice(0, Math.max(1, maxChars - 1)) + "…";
        text.textContent = label;
        g.appendChild(text);
      }
      g.style.cursor = "pointer";
      g.addEventListener("mouseenter", function () {
        state.hoverName = node.name;
        var pct = ((node.value / total) * 100).toFixed(1);
        qs("stgFlameTip").textContent =
          node.name + " — " + fmtMs(node.ms) + "  (" + pct + "% of this view)";
        highlightFlame(node.name);
        highlightWaterfall(node.name);
      });
      g.addEventListener("mouseleave", function () {
        state.hoverName = "";
        qs("stgFlameTip").textContent = tipForMode();
        highlightFlame("");
        highlightWaterfall("");
      });
      g.addEventListener("click", function (ev) {
        ev.stopPropagation();
        onFlameClick(node);
      });
      svg.appendChild(g);
      var kids = node.children || [];
      var cx = x;
      kids.forEach(function (child) {
        var cw = w * ((child.value || 0) / (node.value || 1));
        paint(child, cx, y + rowH, cw, depthIdx + 1);
        cx += cw;
      });
    }
    paint(shown, 0, 2, width, 0);
  }

  function tipForMode() {
    if (selectedActivity() && state.selectedEvents) {
      return "This instance only. Hover an event; click an event to highlight it in the waterfall.";
    }
    if (qs("stgTypeFilter").value) {
      return "Aggregated events for this activity type. Click a table row to inspect one instance.";
    }
    return "Hover a frame for details. Click a component or activity type to filter.";
  }

  function highlightFlame(name) {
    var svg = qs("stgFlame");
    if (!svg) return;
    Array.prototype.forEach.call(svg.querySelectorAll("rect"), function (rect) {
      rect.classList.remove("is-hot", "is-dim");
    });
    if (!name) return;
    Array.prototype.forEach.call(svg.querySelectorAll("g"), function (g) {
      var rect = g.querySelector("rect");
      if (!rect) return;
      if (g.getAttribute("data-name") === name) rect.classList.add("is-hot");
      else rect.classList.add("is-dim");
    });
  }

  function highlightWaterfall(name) {
    Array.prototype.forEach.call(document.querySelectorAll(".stg-water-row"), function (row) {
      row.classList.toggle("is-hot", !!(name && row.getAttribute("data-name") === name));
    });
  }

  function onFlameClick(node) {
    if (!node) return;
    if (node.kind === "component") {
      qs("stgCompFilter").value = node.name;
      clearSelection(false);
      fillTypeFilter();
      renderTable();
      renderFlame();
      return;
    }
    if (node.kind === "type") {
      qs("stgTypeFilter").value = node.name;
      if (node.component) qs("stgCompFilter").value = node.component;
      clearSelection(false);
      renderTable();
      renderFlame();
      return;
    }
    if (node.kind === "event") {
      if (selectedActivity() && state.selectedEvents) {
        highlightWaterfall(node.name);
        var row = document.querySelector('.stg-water-row[data-name="' + cssEscape(node.name) + '"]');
        if (row) row.scrollIntoView({ block: "nearest" });
      } else {
        state.flameZoom = node.name;
        renderFlame();
      }
      return;
    }
    if (node.kind === "activity" || node.kind === "root") {
      state.flameZoom = null;
      renderFlame();
    }
  }

  function cssEscape(s) {
    return String(s).replace(/\\/g, "\\\\").replace(/"/g, '\\"');
  }

  function clearSelection(resetFilters) {
    state.selectedId = null;
    state.selectedEvents = null;
    state.flameZoom = null;
    if (resetFilters) {
      qs("stgTypeFilter").value = "";
      qs("stgCompFilter").value = "";
    }
    qs("stgWater").innerHTML = "";
    qs("stgWaterEmpty").hidden = false;
    qs("stgWaterTitle").textContent = "Waterfall";
  }

  function showWaterfall(act, events) {
    state.selectedId = act.id;
    state.selectedEvents = events;
    if (qs("stgTypeFilter").value !== act.name) qs("stgTypeFilter").value = act.name;
    qs("stgWaterEmpty").hidden = true;
    qs("stgWaterTitle").textContent = act.name + " — " + fmtMs(act.ms);
    var total = act.ms || 1;
    var html = events
      .map(function (ev) {
        var left = Math.max(0, (ev.offset_ms / total) * 100);
        var width = Math.max(0.4, (ev.ms / total) * 100);
        if (left + width > 100) width = Math.max(0.4, 100 - left);
        return (
          '<div class="stg-water-row" data-name="' +
          escapeAttr(ev.name) +
          '" title="' +
          escapeAttr(ev.name) +
          '">' +
          '<div class="stg-water-name">' +
          escapeHtml(ev.name) +
          "</div>" +
          '<div class="stg-water-track"><div class="stg-water-bar" style="left:' +
          left +
          "%;width:" +
          width +
          '%"></div></div>' +
          '<div class="stg-water-ms">' +
          fmtMs(ev.ms) +
          "</div></div>"
        );
      })
      .join("");
    qs("stgWater").innerHTML = html;
    renderTable();
    renderFlame();
  }

  function openActivity(id) {
    var act = (state.payload.activities || []).find(function (a) {
      return a.id === id;
    });
    if (!act) return;
    var cached = (state.payload.waterfalls || {})[String(id)];
    if (cached) {
      showWaterfall(act, cached);
      return;
    }
    var sample = currentFile();
    qs("stgWaterEmpty").hidden = true;
    qs("stgWater").textContent = "Loading events…";
    jq.post("/api/stargate_traces/activity", {
      job: jobId,
      file: sample.filename,
      id: id,
    })
      .done(function (data) {
        state.payload.waterfalls[String(id)] = data.events;
        showWaterfall(act, data.events);
      })
      .fail(function () {
        qs("stgWater").textContent = "Could not load events for this activity.";
      });
  }

  function onFilterChange() {
    var act = selectedActivity();
    if (act) {
      var type = qs("stgTypeFilter").value;
      var comp = qs("stgCompFilter").value;
      if ((type && act.name !== type) || (comp && act.component !== comp)) {
        state.selectedId = null;
        state.selectedEvents = null;
        qs("stgWater").innerHTML = "";
        qs("stgWaterEmpty").hidden = false;
        qs("stgWaterTitle").textContent = "Waterfall";
      }
    }
    fillTypeFilter();
    renderTable();
    renderFlame();
  }

  jq(root).on("click", ".stg-cvm-item", function (e) {
    e.preventDefault();
    selectCvm(jq(this).text());
  });

  qs("stgSlider").addEventListener("change", function () {
    state.index = parseInt(this.value, 10) || 0;
    loadSample();
  });
  qs("stgPrev").addEventListener("click", function (e) {
    e.preventDefault();
    if (state.index > 0) {
      state.index -= 1;
      qs("stgSlider").value = state.index;
      loadSample();
    }
  });
  qs("stgNext").addEventListener("click", function (e) {
    e.preventDefault();
    if (state.index < state.samples.length - 1) {
      state.index += 1;
      qs("stgSlider").value = state.index;
      loadSample();
    }
  });
  qs("stgReload").addEventListener("click", loadSample);
  qs("stgFlameBack").addEventListener("click", function () {
    clearSelection(true);
    fillTypeFilter();
    renderTable();
    renderFlame();
  });

  ["stgCompFilter", "stgTypeFilter", "stgSearch", "stgMinMs", "stgHideBg"].forEach(function (id) {
    qs(id).addEventListener("input", onFilterChange);
    qs(id).addEventListener("change", onFilterChange);
  });

  qs("stgTableBody").addEventListener("click", function (e) {
    var tr = e.target.closest("tr");
    if (!tr || !tr.getAttribute("data-id")) return;
    openActivity(parseInt(tr.getAttribute("data-id"), 10));
  });

  document.querySelectorAll(".stg-table th[data-sort]").forEach(function (th) {
    th.addEventListener("click", function () {
      var key = th.getAttribute("data-sort");
      if (state.sort.key === key) state.sort.dir *= -1;
      else state.sort = { key: key, dir: key === "ms" || key === "n_events" ? -1 : 1 };
      renderTable();
    });
  });

  window.addEventListener("resize", function () {
    if (state.payload) renderFlame();
  });

  loadMeta();
})();
