"""
HikeAndMap Timing Data: one row of the page's list of runs (plain Python, so that it can be tried outside WebODM).
"""
from . import model


def _dur(sec):
    if not sec:
        return '-'
    sec = int(round(sec))
    h, m = sec // 3600, (sec % 3600) // 60
    return '%d h %02d min' % (h, m) if h else '%d min' % m


def current_steps(opts):
    """The steps a run with these options has now (app/classes/step_times.py)."""
    from app.classes import step_times
    skip = set()
    if opts.get('orthophoto_keep_vehicles'):
        skip.add('vehicles')
    if opts.get('orthophoto_keep_wires'):
        skip.add('wires')
    return [k for k, *_ in step_times.STEPS if k not in skip]


def row(rec, base):
    """Photos, quality, steps (of today's), the share of a full run's time today that they cover, newest patch, time."""
    o = rec.get('options') or {}
    cur = current_steps(o)
    n = len([k for k in cur if k in (rec.get('steps') or {})])
    try:
        cov = model.coverage(rec, base, cur)
    except Exception:
        cov = None
    mp = model.max_patch(rec)
    tot = (rec.get('times') or {}).get('total_seconds')
    return {'photos': (rec.get('dataset') or {}).get('photos'),
            'quality': '%s / %s' % (o.get('pc_quality', '-'), o.get('feature_quality', '-')),
            'steps': '%d of %d' % (n, len(cur)), 'coverage': ('%.0f %%' % cov) if cov is not None else '-',
            'low': cov is not None and cov < 95, 'patches': ('up to %d' % mp) if mp else '-',
            'time': _dur(tot), 'restarted': bool((rec.get('times') or {}).get('restarted')),
            'finished': rec.get('finished') or '-'}
