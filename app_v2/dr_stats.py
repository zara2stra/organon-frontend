"""Parse Cerebro page 2020 / entity-centric dumps for the DR stats view.

Read-only: fetches existing Organon objects. Does not change collectors.
"""

from __future__ import annotations

import gzip
import logging
import re
from collections import defaultdict
from html.parser import HTMLParser
from typing import Any

TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
SNAPSHOT_PATH_RE = re.compile(r"(/(?:[^ \t<>]{4,})\.snapshot/\d+/[^ \t<>]{8,160})")
VMDISK_RE = re.compile(r"vmdisk/([0-9a-fA-F-]{36})")
LEFTOVER_PD_RE = re.compile(r"^pd_\d+_\d+$")
BW_PAIR_RE = re.compile(r"([A-Za-z][A-Za-z0-9_.-]{2,80})\s+([\d.]+)")
TX_BYTES_RE = re.compile(r"tx_bytes=(\d+)")
REPL_BYTES_RE = re.compile(r"replicated_bytes=(\d+)")
UNCOMP_RE = re.compile(r"uncompressed_tx_bytes=(\d+)")
REMOTE_ATTR_RE = re.compile(r"remote=([A-Za-z0-9_.-]+)")
CRON_TYPE_RE = re.compile(r"type:\s*(kDaily|kHourly|kWeekly|kMonthly|kMinutely)")
CRON_MULT_RE = re.compile(r"multiple:\s*(\d+)")
CRON_RET_RE = re.compile(r"cron_schedule_retention_quantity:\s*(\d+)")
REMOTE_NAME_RE = re.compile(r'remote_name:\s*"([^"]+)"')
APP_CONS_RE = re.compile(r"create_application_consistent_snapshot:\s*(true|false)")
START_USECS_RE = re.compile(r"cron_schedule\s*\{[^}]*start_time_usecs:\s*(\d+)", re.S)


class TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._table: list[list[str]] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._in_cell = False

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag == "table":
            self._table = []
        elif tag == "tr" and self._table is not None:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
            self._in_cell = True

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("td", "th") and self._in_cell and self._row is not None:
            self._row.append(WS_RE.sub(" ", "".join(self._cell or [])).strip())
            self._in_cell = False
            self._cell = None
        elif tag == "tr" and self._row is not None and self._table is not None:
            if any(self._row):
                self._table.append(self._row)
            self._row = None
        elif tag == "table" and self._table is not None:
            if self._table:
                self.tables.append(self._table)
            self._table = None

    def handle_data(self, data: str) -> None:
        if self._in_cell and self._cell is not None:
            self._cell.append(data)


def fetch_html(s3_client, bucket: str, key: str) -> str:
    raw = s3_client.get_object(Bucket=bucket, Key=key)["Body"].read()
    if key.endswith(".gz"):
        raw = gzip.decompress(raw)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    return raw


def parse_tables(html: str) -> list[list[list[str]]]:
    parser = TableParser()
    try:
        parser.feed(html)
    except Exception as exc:
        logging.warning("DR HTML table parse failed: %s", exc)
    return parser.tables


def strip_text(html: str) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.I | re.S)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = TAG_RE.sub(" ", text)
    text = text.replace("&nbsp;", " ").replace("&gt;", ">").replace("&lt;", "<")
    return WS_RE.sub(" ", text)


def _head(table: list[list[str]]) -> str:
    return " | ".join(table[0]).lower() if table else ""


def _to_int(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in ("-", "—"):
        return None
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text))
        except ValueError:
            return None


def _to_float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def page_role(html: str) -> str:
    """Distinguish Cerebro master vs worker dumps.

    Worker pages can be larger than master pages (ReplicateFileOp histograms),
    so size alone is not a reliable master detector.
    """
    if re.search(r"Legacy Protection Domains\s*\(", html):
        return "master"
    if re.search(r"RemoteSite Additional Info", html, re.I):
        return "master"
    if re.search(r"Work Assigned", html, re.I) and re.search(r"ReplicateFileOp", html, re.I):
        return "worker"
    if re.search(r">Worker<", html) and not re.search(r">Master<", html):
        return "worker"
    return "unknown"


def _col(headers: list[str], *needles: str) -> int | None:
    lower = [h.lower() for h in headers]
    for needle in needles:
        for i, header in enumerate(lower):
            if needle in header:
                return i
    return None


def _parse_pd_row(headers: list[str], row: list[str]) -> dict[str, Any] | None:
    name = (row[0] if row else "").strip()
    if not name or name.lower().startswith("function") or name == "Search":
        return None
    hdr = headers
    typ_i = _col(hdr, "pd type")
    act_i = _col(hdr, "is active", "active")
    stretch_i = _col(hdr, "stretch")
    cg_i = _col(hdr, "consistency")
    ent_i = _col(hdr, "total entities", "entities")
    snap_i = _col(hdr, "total snapshots", "snapshots")
    rem_i = _col(hdr, "total remotes", "remotes")
    ops_i = _col(hdr, "executing")
    mode_i = _col(hdr, "tracking mode")
    note_i = _col(hdr, "annotation")
    ents = _to_int(row[ent_i] if ent_i is not None and ent_i < len(row) else None)
    leftover = bool(LEFTOVER_PD_RE.match(name) and not ents)
    return {
        "name": name,
        "type": row[typ_i] if typ_i is not None and typ_i < len(row) else "",
        "active": (row[act_i] if act_i is not None and act_i < len(row) else "").lower(),
        "stretch": row[stretch_i] if stretch_i is not None and stretch_i < len(row) else "",
        "cgs": _to_int(row[cg_i] if cg_i is not None and cg_i < len(row) else None),
        "entities": ents,
        "snapshots": _to_int(row[snap_i] if snap_i is not None and snap_i < len(row) else None),
        "remotes": _to_int(row[rem_i] if rem_i is not None and rem_i < len(row) else None),
        "ops": _to_int(row[ops_i] if ops_i is not None and ops_i < len(row) else None) or 0,
        "mode": row[mode_i] if mode_i is not None and mode_i < len(row) else "",
        "note": row[note_i] if note_i is not None and note_i < len(row) else "",
        "leftover": leftover,
    }


def _parse_bandwidth(html: str, tables: list[list[list[str]]] | None = None) -> list[dict[str, Any]]:
    """Cerebro table is Remote | KB/s Tx | Rx. Rx is often an empty cell."""
    for table in tables or parse_tables(html):
        cells = [c.lower() for row in table[:3] for c in row]
        if "tx" not in cells or "rx" not in cells:
            continue
        if not any("kb" in c or c == "remote" for c in cells):
            continue
        out = []
        for row in table:
            if len(row) < 2:
                continue
            name = row[0].strip()
            if not name or name.lower() in {"remote", "remote bandwidth"}:
                continue
            tx = _to_float(row[1])
            if tx is None:
                continue
            rx = _to_float(row[2]) if len(row) > 2 else None
            out.append({"remote": name, "tx_kbs": tx, "rx_kbs": rx})
        if out:
            return out
    text = strip_text(html)
    idx = text.lower().find("remote bandwidth")
    if idx < 0:
        return []
    chunk = text[idx : idx + 600]
    end = re.search(r"Stretch Ping|Witness |Legacy Protection|Entity Centric", chunk)
    if end:
        chunk = chunk[: end.start()]
    chunk = re.sub(r"Remote Bandwidth|Remote|KB/s|Tx|Rx", " ", chunk, flags=re.I)
    out = []
    for match in BW_PAIR_RE.finditer(chunk):
        name, tx = match.group(1), match.group(2)
        if name.lower() in {"remote", "stretch", "stat", "name"}:
            continue
        out.append({"remote": name, "tx_kbs": float(tx), "rx_kbs": None})
    return out


def _parse_work(html: str) -> list[dict[str, Any]]:
    text = strip_text(html)
    seen = set()
    work = []
    for match in SNAPSHOT_PATH_RE.finditer(text):
        path = match.group(1)[:240]
        if path in seen:
            continue
        seen.add(path)
        vmdisk = VMDISK_RE.search(path)
        work.append({
            "path": path,
            "vmdisk": vmdisk.group(1) if vmdisk else "",
            "container": path.split("/")[1] if path.startswith("/") else "",
        })
    return work[:12]


def _parse_remotes(tables: list[list[list[str]]]) -> list[dict[str, Any]]:
    for table in tables:
        head = _head(table)
        if "remotesite name" in head and "peer remotesite" in head:
            headers = table[0]
            ip_i = _col(headers, "ips and ports", "peer remotesite ips")
            peer_i = _col(headers, "peer remotesite name")
            enc_i = _col(headers, "encryption")
            rows = []
            for row in table[1:]:
                name = row[0].strip()
                if not name:
                    continue
                rows.append({
                    "name": name,
                    "peer": row[peer_i] if peer_i is not None and peer_i < len(row) else "",
                    "ips": row[ip_i] if ip_i is not None and ip_i < len(row) else "",
                    "encryption": row[enc_i] if enc_i is not None and enc_i < len(row) else "",
                })
            return rows
    return []


def parse_cerebro_2020(html: str) -> dict[str, Any]:
    tables = parse_tables(html)
    text = strip_text(html)
    role = page_role(html)
    pds: list[dict[str, Any]] = []
    for table in tables:
        head = _head(table)
        if "pd type" in head and ("is active" in head or "total entities" in head):
            for row in table[1:]:
                parsed = _parse_pd_row(table[0], row)
                if parsed:
                    pds.append(parsed)
            break

    legacy_hdr = re.search(r"Legacy Protection Domains \((\d+)\)", text)
    witness = "[no witness configuration]" not in text and bool(
        re.search(r"Witness Name", text)
    )
    stretch_set = {p["stretch"] for p in pds if p.get("stretch")}
    leftover = [p for p in pds if p.get("leftover")]
    live = [p for p in pds if not p.get("leftover") and p.get("type") != "System"]
    in_flight = [p for p in pds if (p.get("ops") or 0) > 0]
    entities = sum(p.get("entities") or 0 for p in live)
    return {
        "role": role,
        "html_bytes": len(html),
        "legacy_n_hdr": int(legacy_hdr.group(1)) if legacy_hdr else len(pds),
        "pds": pds,
        "pds_live": live,
        "pds_leftover_n": len(leftover),
        "pds_system_n": sum(1 for p in pds if p.get("type") == "System"),
        "pds_active_n": sum(1 for p in live if p.get("active") == "yes"),
        "entities": entities,
        "in_flight": in_flight,
        "remotes": _parse_remotes(tables),
        "bandwidth": _parse_bandwidth(html, tables),
        "work": _parse_work(html),
        "witness_configured": witness and "[no witness configuration]" not in text,
        "stretch_states": sorted(stretch_set),
        "modes": _mode_counts(pds),
    }


def _mode_counts(pds: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for pd in pds:
        if pd.get("leftover") or pd.get("type") == "System":
            continue
        mode = (pd.get("mode") or "unset").strip() or "unset"
        counts[mode] = counts.get(mode, 0) + 1
    return counts


def parse_entity_centric(html: str) -> dict[str, Any]:
    tables = parse_tables(html)
    text = strip_text(html)
    active_pds: list[dict[str, Any]] = []
    entities: list[dict[str, Any]] = []
    for table in tables:
        head = _head(table)
        if "tracking mode" in head and "total entities" in head and "name" in head:
            if not active_pds:
                for row in table[1:]:
                    parsed = _parse_pd_row(table[0], row)
                    if parsed:
                        parsed["leftover"] = False
                        active_pds.append(parsed)
        if "entity name" in head and "entity uuid" in head and not entities:
            name_i = _col(table[0], "entity name")
            type_i = _col(table[0], "entity type")
            uuid_i = _col(table[0], "entity uuid")
            pd_i = _col(table[0], "current protection")
            act_i = _col(table[0], "is active")
            snap_i = _col(table[0], "total snapshots")
            pds_i = _col(table[0], "total protection")
            for row in table[1:]:
                name = row[name_i] if name_i is not None and name_i < len(row) else ""
                if not name:
                    continue
                entities.append({
                    "name": name,
                    "type": row[type_i] if type_i is not None and type_i < len(row) else "",
                    "uuid": row[uuid_i] if uuid_i is not None and uuid_i < len(row) else "",
                    "pd": row[pd_i] if pd_i is not None and pd_i < len(row) else "",
                    "active": row[act_i] if act_i is not None and act_i < len(row) else "",
                    "snapshots": _to_int(row[snap_i] if snap_i is not None and snap_i < len(row) else None),
                    "pd_count": _to_int(row[pds_i] if pds_i is not None and pds_i < len(row) else None),
                })

    def _count(pattern: str) -> int:
        match = re.search(pattern, text)
        return int(match.group(1)) if match else 0

    current = [e for e in entities if e.get("pd") and e["pd"] not in ("-", "—", "")]
    return {
        "html_bytes": len(html),
        "active_pds": active_pds,
        "active_pd_n_hdr": _count(r"Active Protection Domains \((\d+)\)"),
        "without_entities_n": _count(r"Active Protection Domains without Entities \((\d+)\)"),
        "inactive_stretch_n": _count(r"Inactive Stretch/NearSync Protection Domains \((\d+)\)"),
        "inactive_async_n": _count(r"Inactive async Protection Domains \((\d+)\)"),
        "protected_n_hdr": _count(r"Protected Entities \((\d+)\)"),
        "entities": entities,
        "entities_current_n": len(current),
        "ec_remotes": _parse_ec_remotes(tables),
    }


def _parse_ec_remotes(tables: list[list[list[str]]]) -> list[dict[str, Any]]:
    for table in tables:
        if "remote site name" in _head(table) and "cluster uuid" in _head(table):
            return [{"name": row[0], "cluster_uuid": row[1] if len(row) > 1 else ""} for row in table[1:] if row]
    return []


def _fmt_usecs(usecs: str | None) -> str:
    if not usecs:
        return ""
    try:
        sec = int(usecs) / 1_000_000
        import datetime

        return datetime.datetime.utcfromtimestamp(sec).strftime("%H:%M UTC")
    except Exception:
        return ""


def parse_ec_entity(html: str) -> dict[str, Any]:
    tables = parse_tables(html)
    text = strip_text(html)
    title = re.search(r"Entity '([^']+)',\s*'([^']+)'", text)
    uuid = title.group(1) if title else ""
    name = title.group(2) if title else ""
    schedule_blob = ""
    for table in tables:
        if "periodic schedule" in _head(table) and len(table) > 1:
            schedule_blob = table[1][0] if table[1] else ""
            break
    def _g(regex, blob, default=""):
        match = regex.search(blob)
        return match.group(1) if match else default

    cron_type = _g(CRON_TYPE_RE, schedule_blob)
    cron_mult = _g(CRON_MULT_RE, schedule_blob)
    retain = _g(CRON_RET_RE, schedule_blob)
    remote = _g(REMOTE_NAME_RE, schedule_blob)
    app_cons = _g(APP_CONS_RE, schedule_blob)
    start = _g(START_USECS_RE, schedule_blob)

    snapshots = []
    for table in tables:
        if "snapshot type" in _head(table) and "start date" in _head(table):
            for row in table[1:]:
                snapshots.append({
                    "uuid": row[1] if len(row) > 1 else "",
                    "type": row[2] if len(row) > 2 else "",
                    "compact": row[3] if len(row) > 3 else "",
                    "start": row[5] if len(row) > 5 else "",
                    "finish": row[6] if len(row) > 6 else "",
                    "expiry": row[7] if len(row) > 7 else "",
                    "user_gb": row[11] if len(row) > 11 else "",
                })
            break

    ops = []
    for table in tables:
        if "opcode" in _head(table) and "duration" in _head(table):
            for row in table[1:]:
                attrs = row[4] if len(row) > 4 else ""
                ops.append({
                    "id": row[0] if row else "",
                    "opcode": row[1] if len(row) > 1 else "",
                    "when": row[2] if len(row) > 2 else "",
                    "duration_s": _to_float(row[3] if len(row) > 3 else None),
                    "aborted": (row[5] if len(row) > 5 else "").lower() == "yes",
                    "abort_detail": row[6] if len(row) > 6 else "",
                    "error": row[7] if len(row) > 7 else "",
                    "tx_bytes": _to_int(_g(TX_BYTES_RE, attrs, None)),
                    "replicated_bytes": _to_int(_g(REPL_BYTES_RE, attrs, None)),
                    "uncompressed_tx_bytes": _to_int(_g(UNCOMP_RE, attrs, None)),
                    "remote": _g(REMOTE_ATTR_RE, attrs),
                })
            break

    return {
        "name": name,
        "uuid": uuid,
        "schedule": {
            "type": cron_type,
            "multiple": _to_int(cron_mult),
            "retain": _to_int(retain),
            "remote": remote,
            "app_consistent": app_cons == "true" if app_cons else None,
            "start_hint": _fmt_usecs(start),
            "raw": schedule_blob[:400],
        },
        "snapshots": snapshots,
        "ops": ops,
    }


_HTML_CACHE: dict[str, str] = {}
_HTML_CACHE_MAX = 48
_OVERVIEW_CACHE: dict[str, dict[str, Any]] = {}
_OVERVIEW_CACHE_MAX = 6


def _cached_html(s3_client, bucket: str, key: str) -> str:
    hit = _HTML_CACHE.get(key)
    if hit is not None:
        return hit
    html = fetch_html(s3_client, bucket, key)
    while len(_HTML_CACHE) >= _HTML_CACHE_MAX:
        _HTML_CACHE.pop(next(iter(_HTML_CACHE)))
    _HTML_CACHE[key] = html
    return html


def collect_meta(objects: list[dict[str, Any]]) -> dict[str, Any]:
    samples: dict[str, list[dict[str, str]]] = defaultdict(list)
    ec_overview: list[dict[str, str]] = []
    ec_vms: dict[str, dict[str, str]] = {}
    ec_pds = 0
    for item in objects:
        ftype = item.get("file_type") or ""
        rec = {"time": item.get("file_time") or "", "filename": item.get("filename") or "", "cvm": item.get("cvm_ip") or ""}
        if ftype == "2020":
            samples[item.get("cvm_ip") or "?"].append(rec)
        elif ftype == "2020-entity-centric":
            ec_overview.append(rec)
        elif ftype.startswith("2020-ec-pd"):
            ec_pds += 1
        elif ftype.startswith("2020-ec-"):
            name = ftype[len("2020-ec-"):]
            prev = ec_vms.get(name)
            if prev is None or rec["time"] >= prev["time"]:
                rec["name"] = name
                rec["file_type"] = ftype
                ec_vms[name] = rec
    for items in samples.values():
        items.sort(key=lambda x: x["time"])
    ec_overview.sort(key=lambda x: x["time"])
    return {
        "cvms": sorted(samples),
        "samples": samples,
        "has_2020": bool(samples),
        "has_ec": bool(ec_overview or ec_vms),
        "ec_overview": ec_overview,
        "ec_vms": sorted(ec_vms.values(), key=lambda x: x["name"].lower()),
        "ec_vm_n": len(ec_vms),
        "ec_pd_pages": ec_pds,
        "n_2020": sum(len(v) for v in samples.values()),
    }


def _pick_master(s3_client, bucket: str, samples: dict[str, list[dict[str, str]]]) -> tuple[str | None, dict[str, Any] | None, str]:
    best_ip = None
    best_parsed = None
    best_html = ""
    for cvm, items in samples.items():
        if not items:
            continue
        html = _cached_html(s3_client, bucket, items[-1]["filename"])
        parsed = parse_cerebro_2020(html)
        if parsed["role"] != "master":
            continue
        if best_parsed is None or parsed["html_bytes"] > best_parsed["html_bytes"]:
            best_ip, best_parsed, best_html = cvm, parsed, html
    if best_parsed is not None:
        return best_ip, best_parsed, best_html
    # Fallback: largest last sample that is not a pure worker.
    for cvm, items in samples.items():
        html = _cached_html(s3_client, bucket, items[-1]["filename"])
        parsed = parse_cerebro_2020(html)
        if parsed["role"] == "worker":
            continue
        if best_parsed is None or parsed["html_bytes"] > (best_parsed["html_bytes"] if best_parsed else 0):
            best_ip, best_parsed, best_html = cvm, parsed, html
    return best_ip, best_parsed, best_html


def _downsample(items: list, max_n: int) -> list:
    if len(items) <= max_n:
        return items
    step = max(1, len(items) // max_n)
    out = items[::step]
    if items[-1] not in out:
        out.append(items[-1])
    return out[: max_n + 1]


def build_overview(s3_client, bucket: str, objects: list[dict[str, Any]], cluster_name: str = "") -> dict[str, Any]:
    meta = collect_meta(objects)
    cache_key = "{}|{}|{}".format(
        cluster_name,
        meta["n_2020"],
        (meta["ec_overview"][-1]["time"] if meta["ec_overview"] else ""),
    )
    # Include last 2020 time so a new sample busts the cache.
    last_times = []
    for items in meta["samples"].values():
        if items:
            last_times.append(items[-1]["time"])
    cache_key = cache_key + "|" + max(last_times or [""])
    hit = _OVERVIEW_CACHE.get(cache_key)
    if hit:
        return hit

    master_ip, latest, _html = _pick_master(s3_client, bucket, meta["samples"])
    series = []
    work = list((latest or {}).get("work") or [])
    if master_ip:
        for item in _downsample(meta["samples"][master_ip], 40):
            html = _cached_html(s3_client, bucket, item["filename"])
            parsed = parse_cerebro_2020(html)
            bw = parsed.get("bandwidth") or []
            tx = sum(x["tx_kbs"] for x in bw) if bw else 0.0
            rx = sum((x["rx_kbs"] or 0) for x in bw) if bw else 0.0
            series.append({
                "time": item["time"],
                "tx_kbs": tx,
                "rx_kbs": rx,
                "remotes": bw,
                "ops": sum(p.get("ops") or 0 for p in parsed.get("pds") or []),
            })
            if parsed.get("work"):
                work = parsed["work"]
    # Pull Work Assigned from worker last-samples if master has none.
    if not work:
        for cvm, items in meta["samples"].items():
            if cvm == master_ip or not items:
                continue
            html = _cached_html(s3_client, bucket, items[-1]["filename"])
            extra = _parse_work(html)
            if extra:
                work = extra
                break

    ec = None
    if meta["ec_overview"]:
        html = _cached_html(s3_client, bucket, meta["ec_overview"][-1]["filename"])
        ec = parse_entity_centric(html)
        ec["time"] = meta["ec_overview"][-1]["time"]

    latest = latest or {}
    payload = {
        "cluster": cluster_name,
        "master_cvm": master_ip,
        "sample_time": (meta["samples"].get(master_ip) or [{}])[-1].get("time") if master_ip else "",
        "legacy": {
            "legacy_n_hdr": latest.get("legacy_n_hdr", 0),
        "pds": [p for p in (latest.get("pds") or []) if p.get("type") != "System"],
        "pds_leftover_n": latest.get("pds_leftover_n", 0),
            "pds_system_n": latest.get("pds_system_n", 0),
            "pds_active_n": latest.get("pds_active_n", 0),
            "entities": latest.get("entities", 0),
            "in_flight": latest.get("in_flight") or [],
            "modes": latest.get("modes") or {},
            "stretch_states": latest.get("stretch_states") or [],
            "witness_configured": latest.get("witness_configured", False),
        },
        "remotes": latest.get("remotes") or [],
        "bandwidth_now": latest.get("bandwidth") or [],
        "work": work,
        "series": series,
        "ec": ec,
        "ec_vms": meta["ec_vms"],
        "has_ec": meta["has_ec"],
        "n_2020": meta["n_2020"],
        "cvms": meta["cvms"],
    }
    while len(_OVERVIEW_CACHE) >= _OVERVIEW_CACHE_MAX:
        _OVERVIEW_CACHE.pop(next(iter(_OVERVIEW_CACHE)))
    _OVERVIEW_CACHE[cache_key] = payload
    return payload
