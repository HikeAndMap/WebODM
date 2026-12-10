"""
HikeAndMap: the steps of an ODX run, recognised in the task's console output while it runs, and a rough estimate of the
time left.

While a task runs, WebODM fetches its new console lines every few seconds (Task.process). record() looks for the line
that starts each step and stores, in the task's data folder (step_times.json), the processing time at which it first
appeared. estimate() turns that into: which step runs now, how far the run is, and how long it will still take.

The shares are those of two measured runs on our server (New Lucban, 5,463 photos, 49 h 42 min with the full bundle
adjustment; Alfonso Tabora, 6,277 photos, 59 h 25 min; see the run-timing page of the Mapanan Utilities documentation).
The vehicle and wire detection of [PATCH7] and [PATCH8] are counted per photo instead. A rough estimate: it improves as
steps finish, because the time the finished steps really took scales the rest.

With the Timing Data plugin on (coreplugins/timingdata), the expected seconds of every step come from measured runs
instead of the shares, from the start of the run; the shares stay for the steps it has no runs for.
"""
import json
import math
import os
import re

VERSION = 1

# key, label, marker (regex on a console line), share of the run in % (None: seconds per photo instead)
STEPS = [
    ('dataset', 'Reading the photos', r'Running dataset stage', 0.2, None),
    ('features', 'Feature extraction', r'opensfm"?\s+detect_features', 3.0, None),
    ('matching', 'Feature matching', r'opensfm"?\s+match_features', 2.0, None),
    ('tracks', 'Merging the tracks', r'opensfm"?\s+create_tracks', 0.5, None),
    ('reconstruct', 'Reconstruction (bundle adjustment)', r'opensfm"?\s+reconstruct\b', 37.0, None),
    ('undistort', 'Statistics, undistorting the photos', r'opensfm"?\s+compute_statistics', 8.5, None),
    ('depthmaps', 'Depth maps', r'Running openmvs stage', 19.0, None),
    # one piece: DensifyPointCloud --filter-point-cloud ... -i scene_dense.mvs. In pieces ([PATCH16], or after running out of memory) the pieces are fused and
    # filtered one by one from "Computing sub-scenes" on, each filtered as DensifyPointCloud "<piece>_dense.mvs" --filter-point-cloud (2026-12-02: Teodora
    # Alonzo's step 8 was not seen, so it had no mail and no time)
    ('densefilter', 'Fusing and filtering the dense cloud', r'DensifyPointCloud"?\s+(?:"[^"]*"\s+)?--filter-point-cloud|Computing sub-scenes', 3.0, None),
    ('filterpoints', 'Outlier filter', r'Running odm_filterpoints stage', 0.7, None),
    ('meshing', '2.5D mesh', r'Running odm_meshing stage', 0.8, None),
    ('texturing_start', 'Texturing: preparing', r'Running mvs_texturing stage', 0.1, None),
    ('vehicles', 'Finding vehicles and people (PATCH7)', r'\[PATCH7\] Looking for vehicles and people', None, 7.2),
    ('wires', 'Finding overhead wires (PATCH8)', r'\[PATCH8\] Looking for overhead wires', None, 0.4),
    ('texturing', 'Texturing', r'texrecon"?\s', 5.4, None),
    ('georeferencing', 'Georeferenced cloud, ground filter', r'Running odm_georeferencing stage', 1.5, None),
    ('entwine', 'Entwine tiles (3D viewer)', r'entwine build', 12.5, None),
    ('dem', 'DSM and DTM', r'Running odm_dem stage', 2.0, None),
    ('orthophoto', 'Orthophoto', r'Running odm_orthophoto stage', 3.5, None),
    ('report', 'Report', r'Running odm_report stage', 0.4, None),
    ('postprocess', 'Finishing', r'Running odm_postprocess stage', 0.5, None),
]
_MARKERS = [(k, re.compile(m)) for k, _, m, _, _ in STEPS]
_INDEX = {k: i for i, (k, _, _, _, _) in enumerate(STEPS)}

FILE_NAME = 'step_times.json'
MIN_MEASURED_SHARE = 3.0      # % of the run that must be finished (and measured) before an estimate is shown


def _path(task):
    return task.data_path(FILE_NAME)


def load(task):
    try:
        with open(_path(task), 'r') as f:
            d = json.load(f)
        if d.get('version') == VERSION and isinstance(d.get('starts'), dict):
            return d
    except Exception:
        pass
    return {'version': VERSION, 'starts': {}}


def reset(task):
    try:
        os.remove(_path(task))
    except Exception:
        pass


def detect(lines):
    """Step keys whose start marker appears in these console lines, in order of appearance."""
    found = []
    for line in lines:
        for key, rx in _MARKERS:
            if key not in found and rx.search(line):
                found.append(key)
    return found


def record(task, lines, processing_time_ms):
    """Called with each batch of new console lines: stores the start of every step seen for the first time. Returns
    [(step, previous step)] for the steps that began in these lines, in order; the previous step is the last one that had
    begun before it (None for the first step of a run) - it has now finished. The Task Notification plugin mails about it."""
    began = []
    if not lines or processing_time_ms is None or processing_time_ms < 0:
        return began
    keys = detect(lines)
    first_time = not os.path.isfile(_path(task))
    if not keys and not first_time:
        return began
    d = load(task)
    changed = first_time
    if first_time:
        # a task that was already running when this began to be recorded: the steps already in its console have
        # started, at a time that is not known (None); the new lines were just appended to the console
        try:
            everything = str(task.console).splitlines()
            for k in detect(everything[:max(0, len(everything) - len(lines))]):
                d['starts'][k] = None
        except Exception:
            pass
    for k in keys:
        if k not in d['starts']:
            before = [s for s in d['starts'] if _INDEX[s] < _INDEX[k]]
            previous = max(before, key=lambda s: _INDEX[s]) if before else None
            d['starts'][k] = round(processing_time_ms / 1000.0, 1)
            began.append((k, previous))
            changed = True
    if changed:
        try:
            os.makedirs(os.path.dirname(_path(task)), exist_ok=True)
            tmp = _path(task) + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(d, f)
            os.replace(tmp, _path(task))
        except Exception:
            pass
    return began


def _option(options, name):
    for o in options or []:
        if isinstance(o, dict) and o.get('name') == name:
            return o.get('value')
    return None


# the first and the last step of every ODX stage (rerun-from / end-with name stages)
STAGE_FIRST = {'dataset': 'dataset', 'split': 'features', 'merge': 'features', 'opensfm': 'features', 'openmvs': 'depthmaps',
               'odm_filterpoints': 'filterpoints', 'odm_meshing': 'meshing', 'mvs_texturing': 'texturing_start',
               'odm_georeferencing': 'georeferencing', 'odm_dem': 'dem', 'odm_orthophoto': 'orthophoto',
               'odm_report': 'report', 'odm_postprocess': 'postprocess'}
STAGE_LAST = {'dataset': 'dataset', 'split': 'dataset', 'merge': 'dataset', 'opensfm': 'undistort', 'openmvs': 'densefilter',
              'odm_filterpoints': 'filterpoints', 'odm_meshing': 'meshing', 'mvs_texturing': 'texturing',
              'odm_georeferencing': 'entwine', 'odm_dem': 'dem', 'odm_orthophoto': 'orthophoto', 'odm_report': 'report',
              'odm_postprocess': 'postprocess'}


def run_steps(starts, options=None):
    """The steps of this run, in order: from the first one seen (the steps before it did not run: a restart from a later
    stage), without the ones the task options switch off. A restart (rerun-from) still prints "Running ... stage" for the
    stages it skips, so the steps before its stage are left out by the option, and those after end-with too. The
    Diagnostic page and the step mails number them the same way."""
    seen = [k for k, *_ in STEPS if k in starts]
    if not seen:
        return []
    skip = set()
    if _option(options, 'orthophoto-keep-vehicles') in (True, 'true', 'True'):
        skip.add('vehicles')
    if _option(options, 'orthophoto-keep-wires') in (True, 'true', 'True'):
        skip.add('wires')
    first = _INDEX[seen[0]]
    last = len(STEPS) - 1
    rf = _option(options, 'rerun-from')
    if isinstance(rf, list):
        rf = rf[0] if rf else None
    if rf in STAGE_FIRST:
        first = max(first, _INDEX[STAGE_FIRST[rf]])
    ew = _option(options, 'end-with')
    if ew in STAGE_LAST:
        last = _INDEX[STAGE_LAST[ew]]
    return [s for i, s in enumerate(STEPS) if first <= i <= last and s[0] not in skip]


def step_number(starts, step, options=None):
    """(number, count) of a step among the steps of this run, as on the Diagnostic page; (None, count) when it is not one."""
    steps = run_steps(starts, options)
    keys = [s[0] for s in steps]
    return (keys.index(step) + 1 if step in keys else None), len(steps)


def estimate(starts, elapsed, photos, options=None, predicted=None):
    """
    starts: {step key: seconds since the start of the run at which it began}; elapsed: seconds now; photos: number of
    photos. predicted: {step key: {'seconds', 'runs'}} from measured runs (the Timing Data plugin), or None. Returns a
    dict with the current step, its number, the number of steps, percent, elapsed and remaining seconds (None when it
    cannot be estimated yet), or None when no step has been seen.
    """
    seen = [k for k, *_ in STEPS if k in starts]
    if not seen or elapsed is None:
        return None
    steps = run_steps(starts, options)
    if not steps:
        return None
    keys = [s[0] for s in steps]
    in_run = [k for k in seen if k in keys]
    if in_run:
        current = max(in_run, key=lambda k: _INDEX[k])
    else:
        # a restart going through the stages it skips: its first step has not begun yet
        current = keys[0]
        starts = dict(starts)
        starts[current] = None
    ci = keys.index(current)
    photos = max(0, int(photos or 0))

    def duration(i):
        """The real duration of a finished step (to the start of the next one that was seen)."""
        k = steps[i][0]
        if starts.get(k) is None:
            return None
        later = [s[0] for s in steps[i + 1:] if s[0] in starts]
        if not later:
            return elapsed - starts[k]
        nxt = starts[later[0]]
        return None if nxt is None else nxt - starts[k]

    # the scale: real time of the finished share steps against their share
    done_share, done_time = 0.0, 0.0
    for i in range(ci):
        k, _, _, share, _ = steps[i]
        d = duration(i)
        if share and d is not None:
            done_share += share
            done_time += d
    in_current = max(0.0, elapsed - starts[current]) if starts[current] is not None else 0.0
    cur_share, cur_per_photo = steps[ci][3], steps[ci][4]
    total_share = sum(s[3] for s in steps if s[3])

    # no estimate until finished steps make up MIN_MEASURED_SHARE % of the run (in practice: after feature extraction);
    # before that the figures jump about (tried on Alfonso Tabora: 9 h to 146 h in the first hour)
    per_share = None
    if done_share >= MIN_MEASURED_SHARE and done_time > 0:
        per_share = done_time / done_share

    remaining = None
    if per_share is not None:
        if cur_share:
            expected = cur_share * per_share
        else:
            expected = (cur_per_photo or 0) * photos
        cur_left = max(expected - in_current, in_current * 0.1)
        future = 0.0
        for k, _, _, share, per_photo in steps[ci + 1:]:
            future += share * per_share if share else (per_photo or 0) * photos
        remaining = cur_left + future

    source, runs = 'shares', None
    if predicted:
        r = _from_predicted(steps, ci, duration, in_current, photos, predicted)
        if r is not None:
            remaining, runs = r
            source = 'runs'

    percent = None
    if remaining is not None and elapsed + remaining > 0:
        percent = 100.0 * elapsed / (elapsed + remaining)
    labels = {k: l for k, l, *_ in STEPS}
    return {
        'step': current,
        'label': labels[current],
        'number': ci + 1,
        'count': len(steps),
        'elapsed': elapsed,
        'remaining': remaining,
        'percent': percent,
        'measured_share': round(100.0 * done_share / total_share, 1) if total_share else 0.0,
        'source': source,
        'runs': runs,
    }


PREDICTED_TRUST = 0.25   # share of the expected run that must be finished before its measured speed counts fully
SPEED_RANGE = (0.33, 3.0)


def _from_predicted(steps, ci, duration, in_current, photos, predicted):
    """The time left from the expected seconds of every step (measured runs), scaled by how fast this run has been so far
    against those expectations: a run going 20 % slower than expected is expected to stay so. A step without an
    expectation gets the fixed shares, at the same scale. Returns (seconds, runs behind the expectations) or None."""
    exp = {k: (predicted.get(k) or {}).get('seconds') for k, *_ in steps}
    have = [k for k, v in exp.items() if v]
    if not have:
        return None
    total_exp = sum(exp[k] for k in have)
    share_have = sum(s[3] for s in steps if s[0] in have and s[3])
    per_share = total_exp / share_have if share_have else None
    for k, _, _, share, per_photo in steps:          # steps without an expectation: shares (or seconds per photo)
        if not exp.get(k):
            exp[k] = share * per_share if (share and per_share) else ((per_photo or 0) * photos or None)
    # how fast this run is: the mean of log(real / expected) over the finished steps, each counted by the square root of
    # its expected time - one step far off (a hard reconstruction) does not set the speed of all the others
    lsum = wsum = done_exp = 0.0
    for i in range(ci):
        d = duration(i)
        e = exp.get(steps[i][0])
        if d is not None and d > 0 and e:
            w = math.sqrt(e)
            lsum += w * math.log(min(SPEED_RANGE[1], max(SPEED_RANGE[0], d / e)))
            wsum += w
            done_exp += e
    speed = 1.0
    if wsum > 0:
        trust = min(1.0, done_exp / (PREDICTED_TRUST * sum(v for v in exp.values() if v)))
        speed = math.exp(trust * lsum / wsum)
    cur = (exp.get(steps[ci][0]) or 0) * speed
    left = max(cur - in_current, in_current * 0.1)
    left += sum((exp.get(k) or 0) * speed for k, *_ in steps[ci + 1:])
    runs = max((predicted.get(k) or {}).get('runs') or 0 for k in have)
    return left, runs


def predicted_for_task(task):
    """The expected seconds of every step of this task from measured runs, when the Timing Data plugin is on (else None)."""
    try:
        from app.plugins.functions import get_plugin_by_name
        plugin = get_plugin_by_name('timingdata', only_active=True)
        return plugin.predict_task(task) if plugin is not None else None
    except Exception:
        return None


def for_task(task):
    """The estimate of a running task, read from its step file."""
    d = load(task)
    elapsed = task.processing_time / 1000.0 if task.processing_time and task.processing_time > 0 else None
    return estimate(d['starts'], elapsed, task.images_count, task.options, predicted=predicted_for_task(task))
