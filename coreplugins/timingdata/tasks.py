"""
HikeAndMap Timing Data: records and expectations of WebODM tasks (the Django side of record.py and model.py).
"""
import logging
import os
import time

from . import record
from . import model
from . import store

logger = logging.getLogger('app.logger')

_MP_CACHE = {}          # task id -> megapixels of its photos (read once from one photo's header)
_PRED_CACHE = {}        # task id -> (key, time, prediction)
PRED_SECONDS = 300      # an expectation is worked out again after this many seconds


def _webodm_version():
    try:
        from webodm import settings
        return settings.VERSION
    except Exception:
        return None


def _other_runs(task):
    """(start, end) of the other completed runs on this WebODM, from their log.json, to see how long this run shared the
    machine with another (only the completed ones keep a log.json)."""
    from app.models import Task
    from nodeodm import status_codes
    spans = []
    for t in Task.objects.filter(status=status_codes.COMPLETED).exclude(id=task.id).only('id', 'project'):
        r = record.read_task_folder(t.assets_path())
        if r:
            a, b = record.run_span(r[0])
            if a and b:
                spans.append((a, b))
    return spans


_LIGHT = {}            # task id -> (log.json time, record): the records the page lists, without the shared-machine check


def light_record(task):
    """The record of a completed task for the list on the page (not kept, not sent): None when it has no log.json."""
    try:
        mtime = os.path.getmtime(task.assets_path('log.json'))
    except Exception:
        return None
    c = _LIGHT.get(task.id)
    if c and c[0] == mtime:
        return c[1]
    r = record.read_task_folder(task.assets_path())
    rec = None
    if r is not None:
        log, stats, lines, images = r
        rec = record.build(task.id, log, stats, lines, images=images)
    _LIGHT[task.id] = (mtime, rec)
    return rec


def build_for_task(task):
    """The record of a completed task, or (None, reason)."""
    from nodeodm import status_codes
    if task.status != status_codes.COMPLETED:
        return None, 'not completed'
    r = record.read_task_folder(task.assets_path())
    if r is None:
        return None, 'no log.json in its assets (made by an older node, or the assets were not downloaded)'
    log, stats, lines, images = r
    if not lines:
        try:
            lines = task.console.output().splitlines()
        except Exception:
            lines = []
    node = str(task.processing_node) if task.processing_node else None
    rec = record.build(task.id, log, stats, lines, node=node, webodm_version=_webodm_version(), other_runs=_other_runs(task), images=images)
    if not rec['steps']:
        return None, 'no step times in its log.json'
    return rec, None


def is_restarted(task, local=None):
    """True when a completed task's run was restarted (from its record here, else from its stats.json)."""
    rec = (local or {}).get(str(task.id))
    if rec:
        return bool((rec.get('times') or {}).get('restarted'))
    try:
        import json
        with open(task.assets_path('odm_report', 'stats.json')) as f:
            stats = json.load(f)
        if (stats.get('timing_statistics') or {}).get('merged_with_earlier_run'):
            return True
        with open(task.assets_path('log.json')) as f:
            log = json.load(f)
        names = [s.get('name') for s in (stats.get('timing_statistics') or {}).get('stages') or [] if (s.get('seconds') or 0) >= 1.0]
        return bool(names) and 'dataset' not in names and bool(log)
    except Exception:
        return False


def _megapixels(task):
    if task.id in _MP_CACHE:
        return _MP_CACHE[task.id]
    mp = None
    try:
        from PIL import Image
        for name in task.scan_images()[:3]:
            with Image.open(task.task_path(name)) as im:
                mp = round(im.size[0] * im.size[1] / 1e6, 1)
                break
    except Exception:
        mp = None
    _MP_CACHE[task.id] = mp
    return mp


_HULL_CACHE = {}


def _photo_hull(task):
    """Area (ha) of the hull round the task's photo positions, from the photos' GPS tags (read once per task)."""
    if task.id in _HULL_CACHE:
        return _HULL_CACHE[task.id]
    hull = None
    try:
        from PIL import Image
        pts = []
        for name in task.scan_images():
            try:
                with Image.open(task.task_path(name)) as im:
                    gps = im.getexif().get_ifd(0x8825)
                if gps and 2 in gps and 4 in gps:
                    lat = float(gps[2][0]) + float(gps[2][1]) / 60 + float(gps[2][2]) / 3600
                    lon = float(gps[4][0]) + float(gps[4][1]) / 60 + float(gps[4][2]) / 3600
                    pts.append((-lat if gps.get(1) == 'S' else lat, -lon if gps.get(3) == 'W' else lon))
            except Exception:
                continue
        hull = record.hull_ha(pts)
    except Exception:
        hull = None
    _HULL_CACHE[task.id] = hull
    return hull


def _options(task):
    out = {}
    for o in task.options or []:
        if isinstance(o, dict) and o.get('name'):
            out[o['name'].replace('-', '_')] = o.get('value')
    # ODX's defaults where the task does not set them (the ones the expectations depend on)
    out.setdefault('pc_quality', 'medium')
    out.setdefault('feature_quality', 'high')
    out.setdefault('orthophoto_resolution', 5.0)
    out.setdefault('dem_resolution', 5.0)
    return out


def _hardware(records):
    """The machine of this server: that of its latest own record."""
    loc = sorted(store.local_records().values(), key=lambda r: r.get('finished') or '')
    return (loc[-1].get('hardware') or {}) if loc else {}


def predict_task(task):
    """{step: {'seconds', 'runs'}} for a task, from this server's and the shared records; None without records."""
    try:
        store.maybe_refresh()
        recs = store.all_records()
        if not recs:
            return None
        opts = _options(task)
        key = (len(recs), task.images_count, tuple(sorted((k, str(v)) for k, v in opts.items())))
        c = _PRED_CACHE.get(task.id)
        if c and c[0] == key and time.time() - c[1] < PRED_SECONDS:
            return c[2]
        t = {'photos': task.images_count, 'megapixels': _megapixels(task), 'area_ha': None,
             'photo_hull_ha': _photo_hull(task), 'options': opts,
             'hardware': _hardware(recs)}
        p = model.predict(t, recs) or None
        _PRED_CACHE[task.id] = (key, time.time(), p)
        return p
    except Exception as e:
        logger.warning('Timing Data: no expectation for task %s: %s' % (task.id, e))
        return None


def timingdata_upload_job(package, task_id):
    """The WebODM job that sends one completed task (run_function_async runs this source on its own: only imports)."""
    import importlib
    importlib.import_module(package + '.tasks').upload_task(task_id)


def upload_task(task_id):
    """Builds the record of a completed task, keeps it here and sends it. Returns (ok, message)."""
    from app.models import Task
    try:
        task = Task.objects.get(id=task_id)
    except Exception:
        return False, 'task not found'
    rec, why = build_for_task(task)
    if rec is None:
        return False, why
    store.keep_local(task.id, rec)
    try:
        return store.upload(task.id, rec)
    except Exception as e:
        return False, str(e)[:300]
