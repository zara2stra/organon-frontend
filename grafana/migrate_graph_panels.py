#!/usr/bin/env python3
"""
Migrate Grafana legacy "graph" panels to the modern "timeseries" panel.

Usage:
    migrate_graph_panels.py inspect            # dry-run inventory
    migrate_graph_panels.py migrate <uid>...   # migrate one or more dashboards

For each migrated dashboard:
  * a backup of the current JSON is written to
    /home/nutanix/organon/grafana/migration_backups/<uid>_<timestamp>.json
  * the dashboard is saved via the API with overwrite=True, preserving
    folderUid so the dashboard does NOT move folders
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

GRAFANA = "http://localhost/grafana/api"
TOKEN = "glsa_WA4su3pSCTqKBYJNGvLijHpwAh8xXq6K_c734dc25"
BACKUP_DIR = "/home/nutanix/organon/grafana/migration_backups"


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def http(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        GRAFANA + path, data=data, method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
        },
    )
    return json.loads(urllib.request.urlopen(req).read())


# ---------------------------------------------------------------------------
# Conversion: legacy graph panel -> timeseries panel
# ---------------------------------------------------------------------------

# Map legacy yaxis format codes to TimeSeries unit values (they are usually
# the same in Grafana >= 7, so we just pass them through).
def _unit(format_code):
    if not format_code or format_code == "short":
        return "short"
    return format_code


def _override_property(matcher_name, properties):
    """Build a fieldConfig.overrides entry matching by series display name."""
    return {
        "matcher": {"id": "byName", "options": matcher_name},
        "properties": properties,
    }


def _convert_legend(legend):
    """Map legacy legend dict -> timeseries options.legend dict."""
    if not isinstance(legend, dict):
        return {"displayMode": "list", "placement": "bottom", "calcs": []}

    show = legend.get("show", True)
    align_as_table = legend.get("alignAsTable", False)
    right_side = legend.get("rightSide", False)

    if not show:
        display_mode = "hidden"
    elif align_as_table:
        display_mode = "table"
    else:
        display_mode = "list"

    placement = "right" if right_side else "bottom"

    calcs = []
    if legend.get("avg"):
        calcs.append("mean")
    if legend.get("min"):
        calcs.append("min")
    if legend.get("max"):
        calcs.append("max")
    if legend.get("current"):
        calcs.append("lastNotNull")
    if legend.get("total"):
        calcs.append("sum")

    return {"displayMode": display_mode, "placement": placement, "calcs": calcs}


def _convert_tooltip(tooltip):
    if not isinstance(tooltip, dict):
        return {"mode": "single", "sort": "none"}
    mode = "multi" if tooltip.get("shared") else "single"
    sort_map = {0: "none", 1: "asc", 2: "desc"}
    sort_val = sort_map.get(tooltip.get("sort", 0), "none")
    return {"mode": mode, "sort": sort_val}


def _draw_style(panel):
    if panel.get("bars"):
        return "bars"
    if panel.get("points") and not panel.get("lines", True):
        return "points"
    return "line"


def _line_interpolation(panel):
    if panel.get("steppedLine"):
        return "stepBefore"
    return "linear"


def _scale_distribution(yaxis):
    log_base = (yaxis or {}).get("logBase", 1)
    if log_base and log_base > 1:
        return {"type": "log", "log": int(log_base)}
    return {"type": "linear"}


def _series_overrides_to_field_overrides(series_overrides, primary_unit, secondary_unit):
    """Convert legacy seriesOverrides[] -> fieldConfig.overrides[].

    Common keys we handle:
      - alias (matcher)
      - color
      - yaxis (1 = primary, 2 = secondary -> set unit override)
      - dashes / dashLength
      - linewidth / fill / fillBelowTo
      - legend (show/hide series)
      - bars / lines / points
    """
    out = []
    for o in series_overrides or []:
        alias = o.get("alias")
        if not alias:
            continue
        props = []

        if "color" in o:
            props.append({
                "id": "color",
                "value": {"mode": "fixed", "fixedColor": o["color"]},
            })
        if o.get("yaxis") == 2 and secondary_unit:
            props.append({"id": "unit", "value": secondary_unit})
            props.append({
                "id": "custom.axisPlacement",
                "value": "right",
            })
        if "linewidth" in o:
            props.append({"id": "custom.lineWidth", "value": o["linewidth"]})
        if "fill" in o:
            props.append({"id": "custom.fillOpacity", "value": int(o["fill"]) * 10})
        if "dashes" in o and o["dashes"]:
            props.append({
                "id": "custom.lineStyle",
                "value": {"fill": "dash", "dash": [10, 10]},
            })
        if "bars" in o or "lines" in o or "points" in o:
            if o.get("bars"):
                props.append({"id": "custom.drawStyle", "value": "bars"})
            elif o.get("lines") is False and o.get("points"):
                props.append({"id": "custom.drawStyle", "value": "points"})
        if o.get("legend") is False:
            props.append({"id": "custom.hideFrom", "value": {"legend": True, "tooltip": False, "viz": False}})

        if props:
            out.append(_override_property(alias, props))

    return out


def _alias_colors_to_overrides(alias_colors):
    out = []
    for alias, color in (alias_colors or {}).items():
        out.append(_override_property(alias, [
            {"id": "color", "value": {"mode": "fixed", "fixedColor": color}},
        ]))
    return out


def convert_panel(p):
    """Return the panel dict in-place converted to type=timeseries.

    Idempotent: if the panel is not type=graph, returns unchanged.
    """
    if p.get("type") != "graph":
        # Recurse into row sub-panels.
        if p.get("type") == "row":
            for sp in p.get("panels", []) or []:
                convert_panel(sp)
        return p

    yaxes = p.get("yaxes") or [{}, {}]
    primary = yaxes[0] if len(yaxes) > 0 else {}
    secondary = yaxes[1] if len(yaxes) > 1 else {}

    # ----- field config -----
    existing_field = p.get("fieldConfig") or {}
    existing_defaults = existing_field.get("defaults") or {}
    existing_custom = existing_defaults.get("custom") or {}

    custom = {
        "drawStyle": _draw_style(p),
        "lineInterpolation": _line_interpolation(p),
        "lineWidth": p.get("linewidth", 1),
        "fillOpacity": int(p.get("fill", 0)) * 10,
        "gradientMode": "opacity" if p.get("fillGradient") else "none",
        "spanNulls": p.get("nullPointMode") == "connected",
        "showPoints": "always" if p.get("points") else "auto",
        "pointSize": int(p.get("pointradius", 2)) * 2,
        "stacking": {"mode": "normal" if p.get("stack") else "none", "group": "A"},
        "axisPlacement": "auto",
        "axisLabel": primary.get("label") or "",
        "axisColorMode": "text",
        "scaleDistribution": _scale_distribution(primary),
        "axisCenteredZero": False,
        "barAlignment": 0,
        "axisBorderShow": False,
        "axisGridShow": True,
        "thresholdsStyle": {"mode": "off"},
        "hideFrom": {"legend": False, "tooltip": False, "viz": False},
    }

    defaults = {
        "custom": custom,
        "unit": _unit(primary.get("format")),
        "color": existing_defaults.get("color", {"mode": "palette-classic"}),
        "mappings": existing_defaults.get("mappings", []),
        "thresholds": existing_defaults.get("thresholds", {
            "mode": "absolute",
            "steps": [
                {"color": "green", "value": None},
                {"color": "red", "value": 80},
            ],
        }),
        "links": existing_defaults.get("links", []),
    }
    if primary.get("min") is not None:
        defaults["min"] = primary["min"]
    if primary.get("max") is not None:
        defaults["max"] = primary["max"]
    if primary.get("decimals") is not None:
        defaults["decimals"] = primary["decimals"]

    if p.get("nullPointMode") == "null as zero":
        defaults["noValue"] = "0"

    # ----- field overrides (per-series) -----
    overrides = list(existing_field.get("overrides") or [])
    overrides += _alias_colors_to_overrides(p.get("aliasColors"))
    overrides += _series_overrides_to_field_overrides(
        p.get("seriesOverrides"),
        primary_unit=_unit(primary.get("format")),
        secondary_unit=_unit(secondary.get("format")) if secondary.get("show") else None,
    )

    # ----- options -----
    options = {
        "legend": _convert_legend(p.get("legend")),
        "tooltip": _convert_tooltip(p.get("tooltip")),
    }

    # ----- mutate panel in place -----
    p["type"] = "timeseries"
    p["fieldConfig"] = {"defaults": defaults, "overrides": overrides}
    p["options"] = options
    p["pluginVersion"] = "10.4.15"

    # Remove legacy keys so Grafana doesn't show stale options on the panel.
    for k in (
        "aliasColors", "bars", "dashLength", "dashes", "fill", "fillGradient",
        "hiddenSeries", "legend", "lines", "linewidth", "nullPointMode",
        "percentage", "pointradius", "points", "renderer", "seriesOverrides",
        "spaceLength", "stack", "steppedLine", "thresholds", "timeRegions",
        "tooltip", "xaxis", "yaxes", "yaxis",
    ):
        p.pop(k, None)

    return p


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def inventory(uid):
    res = http("GET", f"/dashboards/uid/{uid}")
    d = res["dashboard"]
    counts = {}
    for p in d.get("panels", []):
        counts[p.get("type")] = counts.get(p.get("type"), 0) + 1
        for sp in p.get("panels", []) or []:
            counts[sp.get("type")] = counts.get(sp.get("type"), 0) + 1
    print(f"  {uid}  {d.get('title')!r}  panels={counts}  folder={res['meta'].get('folderTitle')}")


def migrate(uid):
    src = http("GET", f"/dashboards/uid/{uid}")
    d = src["dashboard"]
    folder_uid = src["meta"].get("folderUid")

    # Backup pre-migration JSON.
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    backup_path = os.path.join(BACKUP_DIR, f"{uid}_{ts}.json")
    with open(backup_path, "w") as f:
        json.dump(src, f, indent=2)
    print(f"  backup -> {backup_path}")

    n = 0
    for p in d.get("panels", []):
        before = p.get("type")
        convert_panel(p)
        if before == "graph" and p.get("type") == "timeseries":
            n += 1
        # row-children
        for sp in p.get("panels", []) or []:
            sp_before = sp.get("type")
            convert_panel(sp)
            if sp_before == "graph" and sp.get("type") == "timeseries":
                n += 1

    payload = {
        "dashboard": d,
        "folderUid": folder_uid,
        "overwrite": True,
        "message": f"Migrate {n} legacy graph panel(s) to timeseries",
    }
    res = http("POST", "/dashboards/db", payload)
    print(f"  saved {uid} -> version {res.get('version')}, migrated {n} panels")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1]
    uids = sys.argv[2:] or ["gDHVdOyMz", "yLFy1OsMk", "KjxXrDsGk", "pIaPrvyMk"]

    if cmd == "inspect":
        print("Inventory:")
        for u in uids:
            inventory(u)
    elif cmd == "migrate":
        for u in uids:
            print(f"Migrating {u}...")
            migrate(u)
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
