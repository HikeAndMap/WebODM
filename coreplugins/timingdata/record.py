"""
HikeAndMap Timing Data: the record of one completed run - only numbers: the settings, the size of the dataset, the hardware
and the seconds of every step, as WebODM's own step list (app/classes/step_times.py) counts them. No names, places,
coordinates or file names: a record goes to a public repository.

Read from the task's assets: log.json (options, photos, CPUs, memory, stage starts) and odm_report/stats.json
(timing_statistics of our ODX, [PATCH9]: stage and program times; a pause before a step ([PATCH20]) is in it as a step of
its own). A freeze ([PATCH20], the processes stopped by NodeODX) is only in the console; its time is taken out of the step
it fell in. Plain Python (no Django), so that it can be tried on task folders outside WebODM.
"""
import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone

SCHEMA = 1
MIN_SECONDS = 1.0      # a step or stage shorter than this did not run (a restart skips the stages before it)

# step key -> the ODX stage it belongs to (as in app/classes/step_times.py)
STAGE_OF = {
    'dataset': 'dataset', 'features': 'opensfm', 'matching': 'opensfm', 'tracks': 'opensfm', 'reconstruct': 'opensfm',
    'undistort': 'opensfm', 'depthmaps': 'openmvs', 'densefilter': 'openmvs', 'filterpoints': 'odm_filterpoints',
    'meshing': 'odm_meshing', 'texturing_start': 'mvs_texturing', 'vehicles': 'mvs_texturing', 'wires': 'mvs_texturing',
    'texturing': 'mvs_texturing', 'georeferencing': 'odm_georeferencing', 'entwine': 'odm_georeferencing',
    'dem': 'odm_dem', 'orthophoto': 'odm_orthophoto', 'report': 'odm_report', 'postprocess': 'odm_postprocess',
}
# a step that begins with its stage
STAGE_STEP = {'dataset': 'dataset', 'openmvs': 'depthmaps', 'odm_filterpoints': 'filterpoints', 'odm_meshing': 'meshing',
              'mvs_texturing': 'texturing_start', 'odm_georeferencing': 'georeferencing', 'odm_dem': 'dem',
              'odm_orthophoto': 'orthophoto', 'odm_report': 'report', 'odm_postprocess': 'postprocess'}
# a step that begins with a program or a patch step inside its stage: (stage, test on the step name)
PROGRAM_STEP = [
    ('features', 'opensfm', lambda n: n == 'opensfm detect_features'),
    ('matching', 'opensfm', lambda n: n == 'opensfm match_features'),
    ('tracks', 'opensfm', lambda n: n == 'opensfm create_tracks'),
    ('reconstruct', 'opensfm', lambda n: n == 'opensfm reconstruct'),
    ('undistort', 'opensfm', lambda n: n == 'opensfm compute_statistics'),
    ('vehicles', 'mvs_texturing', lambda n: n.startswith('[PATCH7]')),
    ('wires', 'mvs_texturing', lambda n: n.startswith('[PATCH8] overhead wires')),
    ('texturing', 'mvs_texturing', lambda n: n == 'texrecon'),
    ('entwine', 'odm_georeferencing', lambda n: n == 'entwine'),
]
# options that go into a record: numbers, true/false and short words only - never paths, names, boundaries or coordinates
OPTION_SKIP = {'name', 'project_path', 'gcp', 'geo', 'boundary', 'align', 'cameras', 'copy_to', 'sm_cluster', 'video_limit',
               'rerun_from', 'rerun', 'rerun_all', 'end_with', 'version', 'debug'}
_WORD = re.compile(r'^[A-Za-z0-9_.+-]{0,24}$')

_FROZEN = re.compile(r'\[PATCH20\] Frozen by NodeODX at (\d{4}-\d\d-\d\dT[\d:.]+Z?)')
_THAWED = re.compile(r'\[PATCH20\] Continued by NodeODX after (\d+) s frozen')
_PATCH = re.compile(r'\[PATCH(\d+)\]')
_CAMERA = re.compile(r'\s(\d{3,5})\s(\d{3,5})\s')


def _t(s):
    """A time of log.json / stats.json (no zone: the node's clock, UTC in its container) or of a console line (Z)."""
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    except ValueError:
        return None
    return d.replace(tzinfo=None) if d.tzinfo is None else d.astimezone(timezone.utc).replace(tzinfo=None)


def _overlap(a0, a1, spans):
    s = 0.0
    for b0, b1 in spans:
        lo, hi = max(a0, b0), min(a1, b1)
        if hi > lo:
            s += (hi - lo).total_seconds()
    return s


def frozen_spans(console_lines):
    """The times the task's processes were frozen ([PATCH20] Freeze now ... Continue), from the console."""
    spans, since = [], None
    for line in console_lines or []:
        m = _FROZEN.search(line)
        if m:
            since = _t(m.group(1))
            continue
        m = _THAWED.search(line)
        if m and since is not None:
            spans.append((since, since + timedelta(seconds=int(m.group(1)))))
            since = None
    return spans


def options_of(log):
    out = {}
    for k, v in sorted((log.get('options') or {}).items()):
        if k in OPTION_SKIP or v is None:
            continue
        if isinstance(v, bool) or isinstance(v, (int, float)):
            out[k] = v
        elif isinstance(v, str) and _WORD.match(v):
            out[k] = v
    return out


def megapixels(stats):
    """The camera size of the photos, from the camera names in stats.json (e.g. 'v2 dji fc9313 8192 6144 brown 0.67')."""
    best = None
    for name in (stats.get('camera_errors') or {}):
        m = _CAMERA.search(' ' + str(name) + ' ')
        if m:
            mp = int(m.group(1)) * int(m.group(2)) / 1e6
            best = mp if best is None else max(best, mp)
    return round(best, 1) if best else None


def hull_ha(points):
    """Area in ha of the convex hull round photo positions [(latitude, longitude)] (flat earth: fine for a survey)."""
    import math
    pts = [(float(a), float(b)) for a, b in points if a is not None and b is not None]
    if len(pts) < 3:
        return None
    lat0 = sum(p[0] for p in pts) / len(pts)
    k = math.cos(math.radians(lat0))
    xy = sorted({(round(p[1] * 111320.0 * k, 2), round(p[0] * 110540.0, 2)) for p in pts})
    if len(xy) < 3:
        return None

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for q in xy:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(xy):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    h = lower[:-1] + upper[:-1]
    area = 0.5 * abs(sum(h[i][0] * h[(i + 1) % len(h)][1] - h[(i + 1) % len(h)][0] * h[i][1] for i in range(len(h))))
    return round(area / 10000.0, 2)


def _events(log, stats):
    """(step key, start, stage) of every step that ran, in time order, and the end of every stage."""
    ts = stats.get('timing_statistics') or {}
    stages = ts.get('stages') or []
    ev, stage_end, have = [], {}, set()
    for st in stages:
        name = st.get('name')
        t0, t1 = _t(st.get('start')), _t(st.get('end'))
        if t0 is None:
            continue
        have.add(name)
        if t1 is not None:
            stage_end[name] = t1
        if name in STAGE_STEP:
            ev.append((STAGE_STEP[name], t0, name))
        steps = st.get('steps') or []
        for key, sname, test in PROGRAM_STEP:
            if sname != name:
                continue
            hit = [s for s in steps if s.get('kind') != 'pause' and test(str(s.get('name', '')))]
            if hit:
                ev.append((key, _t(hit[0].get('start')), name))
        if name == 'openmvs':
            dens = [s for s in steps if s.get('name') == 'DensifyPointCloud']
            if len(dens) == 2:
                # in one piece: the depth maps, then the fusing and filtering (--filter-point-cloud); made in pieces the
                # two cannot be told apart here, so the whole stage counts as the depth maps
                ev.append(('densefilter', _t(dens[1].get('start')), name))
    # stages our ODX's timing does not cover (an older node without [PATCH9], or the last stages: odm_report writes
    # stats.json before it ends, odm_postprocess comes after): from log.json, a stage ends where the next one begins
    lstages = [(s.get('name'), _t(s.get('startTime'))) for s in (log.get('stages') or []) if s.get('startTime')]
    end_all = _t(log.get('endTime'))
    for i, (name, t0) in enumerate(lstages):
        t1 = lstages[i + 1][1] if i + 1 < len(lstages) else end_all
        if name not in have and name in STAGE_STEP and t0 is not None:
            ev.append((STAGE_STEP[name], t0, name))
        if t1 is not None and (name not in stage_end or name not in have):
            stage_end[name] = t1
    ev = [e for e in ev if e[1] is not None]
    ev.sort(key=lambda e: e[1])
    return ev, stage_end


def step_seconds(log, stats, console_lines=None):
    """{step key: seconds}, pauses and freezes left out; and the seconds of pauses and freezes."""
    ev, stage_end = _events(log, stats)
    pauses = []
    for st in (stats.get('timing_statistics') or {}).get('stages') or []:
        for s in st.get('steps') or []:
            if s.get('kind') == 'pause' and s.get('start'):
                t0 = _t(s['start'])
                if t0:
                    pauses.append((t0, t0 + timedelta(seconds=float(s.get('seconds') or 0))))
    frozen = frozen_spans(console_lines)
    found = {}
    for i, (key, t0, stage) in enumerate(ev):
        nxt = ev[i + 1] if i + 1 < len(ev) else None
        if nxt is not None and nxt[2] == stage:
            t1 = nxt[1]
        else:
            t1 = stage_end.get(stage)
        if t1 is None or t1 < t0:
            continue
        sec = (t1 - t0).total_seconds() - _overlap(t0, t1, pauses) - _overlap(t0, t1, frozen)
        found[key] = (max(0.0, sec), stage)
    # a stage a restart skipped takes under MIN_SECONDS in all its steps: those steps did not run. A short step in a stage
    # that did run (texturing: preparing, a fraction of a second) did run and is kept.
    ran = {st for sec, st in found.values() if sec >= MIN_SECONDS}
    out = {k: round(sec, 1) for k, (sec, st) in found.items() if st in ran}
    paused = sum((b - a).total_seconds() for a, b in pauses)
    froze = sum((b - a).total_seconds() for a, b in frozen)
    return out, round(paused, 1), round(froze, 1)


def stage_seconds(log, stats, console_lines=None):
    """{stage: seconds} of the stages that ran (pauses and freezes left out): a stage a restart skipped takes less
    than MIN_SECONDS and is left out. For runs without per-step times (an older node) this is all there is."""
    ev, stage_end = _events(log, stats)
    starts = {}
    for st in (stats.get('timing_statistics') or {}).get('stages') or []:
        if st.get('start'):
            starts[st['name']] = _t(st['start'])
    for s in log.get('stages') or []:
        if s.get('name') not in starts and s.get('startTime'):
            starts[s['name']] = _t(s['startTime'])
    pauses = []
    for st in (stats.get('timing_statistics') or {}).get('stages') or []:
        for s in st.get('steps') or []:
            if s.get('kind') == 'pause' and s.get('start'):
                p0 = _t(s['start'])
                if p0:
                    pauses.append((p0, p0 + timedelta(seconds=float(s.get('seconds') or 0))))
    frozen = frozen_spans(console_lines)
    out = {}
    for name, t0 in starts.items():
        t1 = stage_end.get(name)
        if t0 is None or t1 is None or t1 <= t0:
            continue
        sec = (t1 - t0).total_seconds() - _overlap(t0, t1, pauses) - _overlap(t0, t1, frozen)
        if sec >= MIN_SECONDS:
            out[name] = round(sec, 1)
    return out


def restarted(stats, steps=None):
    """A run that was restarted: our ODX merged its timing with an earlier run's, or the dataset step did not run (a
    restart from a later stage). Only the steps that ran again are in its record; their times can be off when the earlier
    run had other settings, another node or other patches, or when a step found its earlier output and skipped work."""
    ts = stats.get('timing_statistics') or {}
    if ts.get('merged_with_earlier_run'):
        return True
    return steps is not None and 'dataset' not in steps


def run_id(task_id):
    """A short id of the run that cannot be traced back to the task."""
    return hashlib.sha256(('hikeandmap-timing:' + str(task_id)).encode()).hexdigest()[:12]


def build(task_id, log, stats, console_lines=None, node=None, webodm_version=None, other_runs=None, images=None):
    """The record of a completed run. other_runs: [(start, end)] of the other runs on this WebODM (their log.json),
    to note how long this one shared the machine."""
    steps, paused, frozen = step_seconds(log, stats, console_lines)
    ts = stats.get('timing_statistics') or {}
    t0, t1 = _t(log.get('startTime')), _t(log.get('endTime'))
    overlap = _overlap(t0, t1, other_runs or []) if t0 and t1 else None
    area = (stats.get('processing_statistics') or {}).get('area')
    patches = sorted({int(m) for line in (console_lines or []) for m in _PATCH.findall(line)})
    mem = log.get('memory') or {}
    return {
        'schema': SCHEMA,
        'run': run_id(task_id),
        'finished': t1.strftime('%Y-%m-%d') if t1 else None,
        'software': {
            'engine': log.get('engine') or 'ODM', 'version': log.get('version') or log.get('odmVersion'),
            'patches': patches, 'node': node, 'webodm': webodm_version,
        },
        'hardware': {'cpus': log.get('cpus'), 'memory_mb': mem.get('total')},
        'dataset': {
            'photos': log.get('images'), 'megapixels': megapixels(stats),
            'area_ha': round(area / 10000.0, 2) if isinstance(area, (int, float)) else None,
            'photo_hull_ha': hull_ha([(i.get('latitude'), i.get('longitude')) for i in images or [] if isinstance(i, dict)]),
        },
        'options': options_of(log),
        'times': {
            'total_seconds': round(float(log.get('totalTime')), 1) if log.get('totalTime') is not None else None,
            'restarted': restarted(stats, steps),
            'paused_seconds': paused, 'frozen_seconds': frozen,
            'shared_machine_seconds': round(overlap, 1) if overlap is not None else None,
            'per_step_detail': bool(ts),
        },
        'stages': stage_seconds(log, stats, console_lines),
        'steps': steps,
    }


def run_span(log):
    """(start, end) of a run, from its log.json."""
    return _t(log.get('startTime')), _t(log.get('endTime'))


def read_task_folder(assets):
    """log.json, stats.json, the console lines and the photo list (images.json) of a task's assets folder (None when it
    has no log.json)."""
    try:
        with open(os.path.join(assets, 'log.json')) as f:
            log = json.load(f)
    except Exception:
        return None
    try:
        with open(os.path.join(assets, 'odm_report', 'stats.json')) as f:
            stats = json.load(f)
    except Exception:
        stats = {}
    try:
        with open(os.path.join(assets, 'task_output.txt'), errors='replace') as f:
            lines = f.read().splitlines()
    except Exception:
        lines = []
    try:
        with open(os.path.join(assets, 'images.json')) as f:
            images = json.load(f)
    except Exception:
        images = []
    return log, stats, lines, images
