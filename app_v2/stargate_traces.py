"""Parse Stargate / Activity Tracer HTML (2009-h-traces) into structured data.

The raw page prints elapsed time in seconds and per-event deltas as
right-aligned microsecond values after a dot (e.g. `` .  1122`` = 1.122 ms).
This module converts everything to milliseconds and builds an aggregated
flamegraph tree so the UI does not have to ship every raw event.
"""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from html import unescape
from typing import Any

COMPONENT_RE = re.compile(
    r'Activity&nbsp;Tracer&nbsp;Component:\s*([^<]+)',
    re.IGNORECASE,
)
ROW_RE = re.compile(
    r'<tr[^>]*valign="top"[^>]*>\s*'
    r'<td><pre>(.*?)</pre></td>\s*'
    r'<td align="right"><pre>(.*?)</pre></td>\s*'
    r'<td align="left"><pre>(.*?)</pre></td>\s*'
    r'</tr>',
    re.IGNORECASE | re.DOTALL,
)
TAG_RE = re.compile(r'<[^>]+>')
DELTA_RE = re.compile(r'^\s*\.\s*(\d+)\s*$')
SECONDS_RE = re.compile(r'^\s*(\d+\.\d+)\s*$')
NUMBER_RE = re.compile(r'\b\d+\b')
HEX_RE = re.compile(r'0x[0-9a-fA-F]+')
WS_RE = re.compile(r'\s+')

# Long-lived control-plane waits that drown out I/O in a flamegraph.
BACKGROUND_ACTIVITIES = frozenset({
    'Watch', 'Listen', 'Notify', 'StopWatch',
})


def _strip_html(text: str) -> str:
    return unescape(TAG_RE.sub('', text).replace('&nbsp;', ' '))


def _nonempty_lines(text: str) -> list[str]:
    return [line.rstrip('\r') for line in _strip_html(text).splitlines() if line.strip()]


def _parse_elapsed_sec(lines: list[str]) -> float:
    if not lines:
        return 0.0
    try:
        return float(lines[0].strip())
    except ValueError:
        return 0.0


def _parse_deltas_us(lines: list[str]) -> list[int]:
    """Parse per-event durations.

    Short steps are printed as right-aligned microseconds after a dot
    (`` .  1122`` = 1122 us). Steps >= 1s are printed as decimal seconds
    without a dot (``6.000802``).
    """
    deltas = []
    for line in lines[1:]:
        match = DELTA_RE.match(line)
        if match:
            deltas.append(int(match.group(1)))
            continue
        match = SECONDS_RE.match(line)
        if match:
            deltas.append(int(round(float(match.group(1)) * 1_000_000)))
    return deltas


def _parse_name_block(lines: list[str]) -> tuple[str, str, list[str]]:
    """Return (activity_name, attrs, event_names)."""
    if not lines:
        return 'unknown', '', []

    name = lines[0].strip()
    attr_parts: list[str] = []
    events: list[str] = []
    for line in lines[1:]:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(' '))
        if indent >= 2:
            events.append(stripped)
        elif stripped.startswith('(') and stripped.endswith(')'):
            # Markers such as "(rolled)" — not a timed event.
            continue
        elif not events:
            attr_parts.append(stripped)
        else:
            events.append(stripped)
    return name, ' '.join(attr_parts).strip(), events


def normalize_event(name: str) -> str:
    """Collapse volatile IDs so similar events stack together in the flamegraph."""
    text = HEX_RE.sub('*', name)
    text = NUMBER_RE.sub('*', text)
    text = WS_RE.sub(' ', text).strip()
    if len(text) > 90:
        text = text[:87] + '...'
    return text or name


def _percentile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    idx = int(round((len(sorted_vals) - 1) * q))
    return sorted_vals[idx]


def _round_ms(us: int | float) -> float:
    return round(float(us) / 1000.0, 3)


def parse_activity_tracer(html: str) -> dict[str, Any]:
    """Parse a full 2009-h-traces HTML document."""
    headers = list(COMPONENT_RE.finditer(html))
    components: list[dict[str, Any]] = []
    activities: list[dict[str, Any]] = []

    for i, header in enumerate(headers):
        comp_name = unescape(header.group(1)).replace('\xa0', ' ').strip()
        start = header.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(html)
        chunk = html[start:end]
        comp_index = len(components)
        n_before = len(activities)

        for row in ROW_RE.finditer(chunk):
            time_lines = _nonempty_lines(row.group(1))
            elapsed_lines = _nonempty_lines(row.group(2))
            name_lines = _nonempty_lines(row.group(3))

            elapsed_sec = _parse_elapsed_sec(elapsed_lines)
            elapsed_us = int(round(elapsed_sec * 1_000_000))
            deltas = _parse_deltas_us(elapsed_lines)
            name, attrs, event_names = _parse_name_block(name_lines)
            begin = time_lines[0].strip() if time_lines else ''

            n = min(len(deltas), len(event_names))
            events = []
            offset = 0
            for idx in range(n):
                dur = deltas[idx]
                events.append({
                    'name': event_names[idx],
                    'norm': normalize_event(event_names[idx]),
                    'us': dur,
                    'ms': _round_ms(dur),
                    'offset_us': offset,
                    'offset_ms': _round_ms(offset),
                })
                offset += dur

            # If the printed deltas do not add up to elapsed, keep the remainder.
            accounted = sum(deltas[:n])
            if elapsed_us > accounted + 1:
                leftover = elapsed_us - accounted
                events.append({
                    'name': '(untraced)',
                    'norm': '(untraced)',
                    'us': leftover,
                    'ms': _round_ms(leftover),
                    'offset_us': offset,
                    'offset_ms': _round_ms(offset),
                })

            activities.append({
                'id': len(activities),
                'component': comp_name,
                'c': comp_index,
                'name': name,
                'attrs': attrs,
                'begin': begin,
                'us': elapsed_us,
                'ms': _round_ms(elapsed_us),
                'events': events,
            })

        components.append({
            'name': comp_name,
            'count': len(activities) - n_before,
        })

    return {
        'components': components,
        'activities': activities,
    }


def _stats_from_us(values_us: list[int]) -> dict[str, float | int]:
    if not values_us:
        return {
            'count': 0,
            'sum_ms': 0.0,
            'p50_ms': 0.0,
            'p95_ms': 0.0,
            'p99_ms': 0.0,
            'max_ms': 0.0,
        }
    ordered = sorted(values_us)
    return {
        'count': len(ordered),
        'sum_ms': _round_ms(sum(ordered)),
        'p50_ms': _round_ms(_percentile(ordered, 0.50)),
        'p95_ms': _round_ms(_percentile(ordered, 0.95)),
        'p99_ms': _round_ms(_percentile(ordered, 0.99)),
        'max_ms': _round_ms(ordered[-1]),
    }


def build_flame_tree(
    activities: list[dict[str, Any]],
    exclude_background: bool = False,
) -> dict[str, Any]:
    """Inclusive flamegraph: all > component > activity > normalized event."""
    # nested dict: name -> {value, children}
    root: dict[str, Any] = {'name': 'all', 'value': 0, 'children': {}}

    def add_path(path: list[str], us: int) -> None:
        node = root
        node['value'] += us
        for part in path:
            kids = node['children']
            child = kids.get(part)
            if child is None:
                child = {'name': part, 'value': 0, 'children': {}}
                kids[part] = child
            child['value'] += us
            node = child

    for act in activities:
        if exclude_background and act['name'] in BACKGROUND_ACTIVITIES:
            continue
        if not act['events']:
            add_path([act['component'], act['name'], '(no events)'], act['us'])
            continue
        for ev in act['events']:
            add_path([act['component'], act['name'], ev['norm']], ev['us'])

    def freeze(node: dict[str, Any]) -> dict[str, Any]:
        children = [freeze(child) for child in node['children'].values()]
        children.sort(key=lambda c: c['value'], reverse=True)
        out = {
            'name': node['name'],
            'value': node['value'],
            'ms': _round_ms(node['value']),
        }
        if children:
            out['children'] = children
        return out

    return freeze(root)


def _histogram(values_us: list[int]) -> list[dict[str, Any]]:
    """Latency histogram using the same buckets as page 2009."""
    edges = [
        (0, 1_000, '0–1 ms'),
        (1_000, 4_000, '1–4 ms'),
        (4_000, 16_000, '4–16 ms'),
        (16_000, 64_000, '16–64 ms'),
        (64_000, 256_000, '64–256 ms'),
        (256_000, 1_000_000, '256 ms–1 s'),
        (1_000_000, 4_000_000, '1–4 s'),
        (4_000_000, None, '≥ 4 s'),
    ]
    counts = [0] * len(edges)
    for us in values_us:
        for i, (lo, hi, _) in enumerate(edges):
            if us >= lo and (hi is None or us < hi):
                counts[i] += 1
                break
    return [
        {'label': edges[i][2], 'count': counts[i]}
        for i in range(len(edges))
    ]


def summarize(parsed: dict[str, Any], max_activities: int = 8000) -> dict[str, Any]:
    """Build the JSON payload for the UI.

    Event lists are omitted from the activity table (they can be huge);
    the flamegraph is pre-aggregated. Waterfalls for the slowest I/O
    activities are inlined so the first clicks do not need a second fetch.
    """
    activities = parsed['activities']
    by_comp: dict[str, list[int]] = defaultdict(list)
    by_name: dict[str, list[int]] = defaultdict(list)
    io_us = []

    for act in activities:
        by_comp[act['component']].append(act['us'])
        by_name[act['name']].append(act['us'])
        if act['name'] not in BACKGROUND_ACTIVITIES:
            io_us.append(act['us'])

    component_stats = []
    for comp in parsed['components']:
        vals = by_comp.get(comp['name'], [])
        stat = _stats_from_us(vals)
        stat['name'] = comp['name']
        component_stats.append(stat)
    component_stats.sort(key=lambda s: s['sum_ms'], reverse=True)

    name_stats = []
    for name, vals in by_name.items():
        stat = _stats_from_us(vals)
        stat['name'] = name
        stat['background'] = name in BACKGROUND_ACTIVITIES
        name_stats.append(stat)
    name_stats.sort(key=lambda s: s['sum_ms'], reverse=True)

    ranked = sorted(activities, key=lambda a: a['us'], reverse=True)
    kept = ranked[:max_activities]

    table = []
    waterfalls = {}
    io_ranked = [a for a in ranked if a['name'] not in BACKGROUND_ACTIVITIES]
    inline_ids = {a['id'] for a in io_ranked[:80]}

    for act in kept:
        table.append({
            'id': act['id'],
            'component': act['component'],
            'name': act['name'],
            'begin': act['begin'],
            'ms': act['ms'],
            'attrs': act['attrs'][:240],
            'n_events': len(act['events']),
            'background': act['name'] in BACKGROUND_ACTIVITIES,
        })
        if act['id'] in inline_ids:
            waterfalls[str(act['id'])] = [
                {
                    'name': ev['name'],
                    'ms': ev['ms'],
                    'offset_ms': ev['offset_ms'],
                }
                for ev in act['events']
            ]

    table.sort(key=lambda a: a['ms'], reverse=True)

    return {
        'stats': _stats_from_us([a['us'] for a in activities]),
        'io_stats': _stats_from_us(io_us),
        'histogram': _histogram(io_us),
        'components': component_stats,
        'activity_types': name_stats[:80],
        'flame': build_flame_tree(activities, exclude_background=True),
        'flame_all': build_flame_tree(activities, exclude_background=False),
        'activities': table,
        'waterfalls': waterfalls,
        'truncated': len(activities) > len(table),
        'total_activities': len(activities),
        'background_names': sorted(BACKGROUND_ACTIVITIES),
    }


def parse_and_summarize(html: str) -> dict[str, Any]:
    parsed = parse_activity_tracer(html)
    if not parsed['activities']:
        logging.warning('2009-h-traces HTML parsed but contained no activities')
    return summarize(parsed)


_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_MAX = 4


def fetch_html(s3_client, bucket: str, key: str) -> str:
    obj = s3_client.get_object(Bucket=bucket, Key=key)
    data = obj.get('Body').read()
    if key.endswith('.gz'):
        import gzip
        data = gzip.decompress(data)
    if isinstance(data, bytes):
        data = data.decode('utf-8', errors='replace')
    return data


def parse_file_cached(s3_client, bucket: str, key: str) -> dict[str, Any]:
    entry = _CACHE.get(key)
    if entry:
        _CACHE.pop(key)
        _CACHE[key] = entry
        return entry

    html = fetch_html(s3_client, bucket, key)
    parsed = parse_activity_tracer(html)
    summary = summarize(parsed)
    entry = {'parsed': parsed, 'summary': summary}
    while len(_CACHE) >= _CACHE_MAX:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = entry
    return entry


def waterfall_for(entry: dict[str, Any], activity_id: int) -> list[dict[str, Any]] | None:
    for act in entry['parsed']['activities']:
        if act['id'] == activity_id:
            return [
                {
                    'name': ev['name'],
                    'ms': ev['ms'],
                    'offset_ms': ev['offset_ms'],
                }
                for ev in act['events']
            ]
    return None
