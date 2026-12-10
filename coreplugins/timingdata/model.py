"""
HikeAndMap Timing Data: the expected seconds of every step of a run, from the records of measured runs (record.py).

Every step grows with what it works on: the photos' pixels (feature extraction, depth maps, texturing), the number of
photos (matching, reconstruction) or the ground area (point cloud filter, mesh, DEM, orthophoto). A measured run of the
same step is scaled to the new run's size, and to its quality setting when that differs; the runs most like the new one
(size, quality, the same machine) count most. How a step grows with the size is measured once runs of clearly different
sizes with the same quality exist; until then a prior is used.

Plain Python (no Django). predict() returns {step key: seconds} for the steps it can say something about, and how many
runs it rests on.
"""
import math

# quality levels of ODX options: each level down halves the picture size, a quarter of the pixels
LEVELS = {'ultra': 0, 'high': 1, 'medium': 2, 'low': 3, 'lowest': 4}

# step -> (what it grows with, the quality option that matters, time factor per quality level, prior growth exponent)
# 'pixels' = photos x megapixels, 'photos', 'area' = ground area (ha). Vehicles, wires and texturing go by photos: the
# detectors scale every photo to their own size, and texturing's work follows the views (measured: 7 and 8 s per photo
# for vehicles at 12.6 and 50 MP)
STEPS = {
    'dataset':         ('photos', None, 1.0, 1.0),
    'features':        ('pixels', 'feature_quality', 4.0, 1.0),
    'matching':        ('photos', 'feature_quality', 1.5, 1.1),
    'tracks':          ('photos', 'feature_quality', 1.5, 1.0),
    'reconstruct':     ('photos', 'feature_quality', 1.5, 1.3),
    'undistort':       ('pixels', None, 1.0, 1.0),
    'depthmaps':       ('pixels', 'pc_quality', 4.0, 1.0),
    'densefilter':     ('pixels', 'pc_quality', 4.0, 1.0),
    'filterpoints':    ('area', 'pc_quality', 4.0, 1.0),
    'meshing':         ('area', 'pc_quality', 4.0, 1.0),
    'texturing_start': ('photos', None, 1.0, 1.0),
    'vehicles':        ('photos', None, 1.0, 1.0),
    'wires':           ('photos', None, 1.0, 1.0),
    'texturing':       ('photos', 'pc_quality', 2.0, 1.0),
    'georeferencing':  ('area', 'pc_quality', 4.0, 1.0),
    'entwine':         ('area', 'pc_quality', 4.0, 1.0),
    'dem':             ('area', 'pc_quality', 1.5, 1.0),
    'orthophoto':      ('area', 'pc_quality', 1.5, 1.0),
    'report':          ('area', None, 1.0, 1.0),
    'postprocess':     ('area', None, 1.0, 1.0),
}
# switches that change a step's work a lot: runs with the other setting are not used for that step
SWITCHES = {
    'orthophoto': ('orthophoto_fill_wires',),
    'vehicles': ('orthophoto_keep_vehicles',),
    'wires': ('orthophoto_keep_wires',),
    'depthmaps': ('pc_tile',),
    'densefilter': ('pc_tile',),
    'entwine': ('pc_ept',),
}
# resolution options: the work grows with the number of cells, 1 / resolution^2
RESOLUTION = {'orthophoto': 'orthophoto_resolution', 'dem': 'dem_resolution'}

SIZE_WEIGHT = 2.0       # a run of half or double the size counts exp(-2 ln 2) = a quarter
SAME_SIZE = 1.25        # runs within this size ratio count as the same size (to measure a quality factor)
QF_RANGE = (1.0, 8.0)
MIN_RATIO = 2.0         # sizes this far apart (same quality) are needed to measure a growth exponent
EXP_RANGE = (0.6, 1.8)
SAME_QUALITY = 10.0     # weight of a run with the same quality setting
SAME_MACHINE = 2.0      # weight of a run on the same kind of machine (CPUs, memory within 10 %)
SHARED_PENALTY = 0.5    # weight of a run that shared the machine with another run for more than a fifth of its time
RESTARTED_WEIGHT = 1.0 / 3   # weight of a restarted run: a step may have skipped work it found done
PATCH_FADE = 0.85      # per patch number a run is behind the newest run: older patches may do a step differently


def _level(v):
    return LEVELS.get(str(v).lower()) if v is not None else None


def _size(kind, photos, mp, ha):
    if kind == 'photos':
        return photos
    if kind == 'pixels':
        return photos * mp if photos and mp else None
    return ha


def features_of_record(r):
    d = r.get('dataset') or {}
    return {'photos': d.get('photos'), 'megapixels': d.get('megapixels'), 'area_ha': d.get('area_ha'),
            'options': r.get('options') or {}, 'hardware': r.get('hardware') or {}}


def _same_machine(h1, h2):
    try:
        return h1.get('cpus') == h2.get('cpus') and abs(h1['memory_mb'] - h2['memory_mb']) <= 0.1 * h2['memory_mb']
    except Exception:
        return False


def max_patch(r):
    """The highest [PATCHn] a run's console showed (0: none seen, an older node)."""
    p = (r.get('software') or {}).get('patches') or []
    return max(p) if p else 0


def _shared(r):
    t = r.get('times') or {}
    tot, sh = t.get('total_seconds'), t.get('shared_machine_seconds')
    return bool(tot and sh and sh > 0.2 * tot)


def _fill(task, records):
    """The new run's size where it is not known yet: megapixels and area from the runs (median per photo)."""
    f = dict(task)
    if not f.get('megapixels'):
        mps = sorted(r['dataset']['megapixels'] for r in records if (r.get('dataset') or {}).get('megapixels'))
        f['megapixels'] = mps[len(mps) // 2] if mps else None
    if not f.get('area_ha') and f.get('photo_hull_ha'):
        # the area the run will cover, from the hull round its photo positions (the cover reaches beyond the positions)
        per = sorted(r['dataset']['area_ha'] / r['dataset']['photo_hull_ha'] for r in records
                     if (r.get('dataset') or {}).get('area_ha') and (r.get('dataset') or {}).get('photo_hull_ha'))
        if per:
            f['area_ha'] = f['photo_hull_ha'] * per[len(per) // 2]
    if not f.get('area_ha') and f.get('photos'):
        per = sorted(r['dataset']['area_ha'] / r['dataset']['photos'] for r in records
                     if (r.get('dataset') or {}).get('area_ha') and (r.get('dataset') or {}).get('photos'))
        f['area_ha'] = f['photos'] * per[len(per) // 2] if per else None
    return f


def exponents(records):
    """Growth exponent per step: measured from runs of the same quality and clearly different size, else the prior."""
    out = {}
    for step, (kind, qopt, qf, prior) in STEPS.items():
        groups = {}
        for r in records:
            s = (r.get('steps') or {}).get(step)
            f = features_of_record(r)
            size = _size(kind, f['photos'], f['megapixels'], f['area_ha'])
            if not s or not size:
                continue
            key = (str(f['options'].get(qopt)) if qopt else '',) + tuple(str(f['options'].get(o)) for o in SWITCHES.get(step, ()))
            groups.setdefault(key, []).append((math.log(size), math.log(s)))
        xs, ys = [], []
        for pts in groups.values():
            lx = [p[0] for p in pts]
            if len(pts) < 2 or max(lx) - min(lx) < math.log(MIN_RATIO):
                continue
            mx = sum(lx) / len(lx); my = sum(p[1] for p in pts) / len(pts)
            xs += [p[0] - mx for p in pts]; ys += [p[1] - my for p in pts]
        if xs and sum(x * x for x in xs) > 0:
            b = sum(x * y for x, y in zip(xs, ys)) / sum(x * x for x in xs)
            out[step] = (min(EXP_RANGE[1], max(EXP_RANGE[0], b)), 'measured')
        else:
            out[step] = (prior, 'prior')
    return out


def quality_factors(records):
    """Time factor per quality level of every step that has a quality option: measured from runs of about the same size
    (within SAME_SIZE) at different levels, else the prior in STEPS."""
    out = {}
    for step, (kind, qopt, qf, prior) in STEPS.items():
        if not qopt:
            continue
        pts = []
        for r in records:
            s = (r.get('steps') or {}).get(step)
            f = features_of_record(r)
            size = _size(kind, f['photos'], f['megapixels'], f['area_ha'])
            lv = _level(f['options'].get(qopt))
            if s and size and lv is not None:
                pts.append((size, lv, s, tuple(bool(f['options'].get(o)) for o in SWITCHES.get(step, ()))))
        logs = []
        for i in range(len(pts)):
            for j in range(len(pts)):
                a, b = pts[i], pts[j]
                if a[1] > b[1] and a[3] == b[3] and abs(math.log(a[0] / b[0])) <= math.log(SAME_SIZE):
                    # b is the finer level: its time over a's, per level, at the same size
                    logs.append((math.log(b[2] / a[2]) - math.log(b[0] / a[0])) / (a[1] - b[1]))
        if logs:
            out[step] = (min(QF_RANGE[1], max(QF_RANGE[0], math.exp(sum(logs) / len(logs)))), 'measured')
        else:
            out[step] = (qf, 'prior')
    return out


def predict(task, records, exps=None):
    """task: {'photos', 'megapixels' (or None), 'area_ha' (or None), 'photo_hull_ha' (or None), 'options': {odx option (dashes or underscores):
    value}, 'hardware': {'cpus', 'memory_mb'} (or {})}. Returns {step: {'seconds', 'runs'}}."""
    records = [r for r in records if r.get('steps')]
    if not records or not task.get('photos'):
        return {}
    opts = {str(k).replace('-', '_'): v for k, v in (task.get('options') or {}).items()}
    t = _fill(dict(task, options=opts), records)
    exps = exps or exponents(records)
    qfs = quality_factors(records)
    newest = max(max_patch(r) for r in records)
    out = {}
    for step, (kind, qopt, qf, prior) in STEPS.items():
        size = _size(kind, t['photos'], t.get('megapixels'), t.get('area_ha'))
        if not size:
            continue
        b = exps[step][0]
        if step in qfs:
            qf = qfs[step][0]
        lt = _level(opts.get(qopt)) if qopt else None
        num = den = 0.0
        n = 0
        for r in records:
            s = (r.get('steps') or {}).get(step)
            f = features_of_record(r)
            ri = _size(kind, f['photos'], f['megapixels'], f['area_ha'])
            if not s or not ri:
                continue
            if any(bool(opts.get(o)) != bool(f['options'].get(o)) for o in SWITCHES.get(step, ())):
                continue
            est = s * (size / ri) ** b
            w = math.exp(-SIZE_WEIGHT * abs(math.log(size / ri)))
            if qopt:
                lr = _level(f['options'].get(qopt))
                if lt is not None and lr is not None:
                    est *= qf ** (lr - lt)
                    if lr == lt:
                        w *= SAME_QUALITY
            if step in RESOLUTION:
                o = RESOLUTION[step]
                try:
                    est *= (float(f['options'][o]) / float(opts[o])) ** 2
                except Exception:
                    pass
            if _same_machine(task.get('hardware') or {}, f['hardware']):
                w *= SAME_MACHINE
            if _shared(r):
                w *= SHARED_PENALTY
            if (r.get('times') or {}).get('restarted'):
                w *= RESTARTED_WEIGHT
            w *= PATCH_FADE ** (newest - max_patch(r))
            num += w * math.log(est)
            den += w
            n += 1
        if den > 0:
            out[step] = {'seconds': math.exp(num / den), 'runs': n}
    return out


def coverage(rec, records, current_steps):
    """Share (%) of a full current run's time - of the same size, quality and options - that the steps in a record cover:
    a run with all current steps covers 100 %, a restart from the orthophoto a few %, an old run without a step that came
    later loses that step's share. current_steps: the step keys a run with these options has now. None if unknown."""
    p = predict(features_of_record(rec), records)
    have = [k for k in current_steps if k in p]
    den = sum(p[k]['seconds'] for k in have)
    if not den:
        return None
    num = sum(p[k]['seconds'] for k in have if k in (rec.get('steps') or {}))
    return 100.0 * num / den
