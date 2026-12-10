"""
HikeAndMap Timing Data: the settings, the records kept on this server, and the shared records on GitHub.

- Local records: every completed task of this WebODM gets a record (record.py) in local_runs.json, uploaded or not, so
  the estimates use this server's own runs even without a token.
- Shared records: once a day the whole data repository is fetched as one zip (no token needed: it is public) and its
  runs/*.json kept in shared_runs.json. If GitHub cannot be reached, the last copy is used.
- Upload: one file per run, runs/<date>_<run>.json, written through GitHub's contents API with the token from the
  settings (a fine-grained token that can only write to the data repository). A run that is already there is left as it is.
"""
import base64
import io
import json
import logging
import os
import time
import zipfile

logger = logging.getLogger('app.logger')

PLUGIN = 'timingdata'
DEFAULT_REPOSITORY = 'HikeAndMap/webodm-timing-data'
FETCH_EVERY = 24 * 3600          # seconds between fetches of the shared records
FETCH_RETRY = 15 * 60            # a fetch that was started is not started again within this time
MAX_FILE = 256 * 1024            # a run file larger than this is not a record of ours


def _plugin():
    from app.plugins.functions import get_plugin_by_name
    return get_plugin_by_name(PLUGIN, only_active=False)


def _ds():
    return _plugin().get_global_data_store()


def _path(name):
    p = _plugin().get_persistent_path(name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def _read(name, default):
    try:
        with open(_path(name)) as f:
            return json.load(f)
    except Exception:
        return default


def _write(name, data):
    p = _path(name)
    tmp = p + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(data, f)
    os.replace(tmp, p)


# ---------------------------------------------------------------------------------------------------- settings
def settings():
    ds = _ds()
    return {
        'repository': ds.get_string('repository', default=DEFAULT_REPOSITORY) or DEFAULT_REPOSITORY,
        'token': ds.get_string('token', default=''),
        'auto_upload': ds.get_bool('auto_upload', default=True),
        'use_shared': ds.get_bool('use_shared', default=True),
    }


def save_settings(repository, token, auto_upload, use_shared):
    """An empty token field keeps the saved token (the page never shows it)."""
    ds = _ds()
    ds.set_string('repository', (repository or DEFAULT_REPOSITORY).strip())
    if token:
        ds.set_string('token', token.strip())
    ds.set_bool('auto_upload', bool(auto_upload))
    ds.set_bool('use_shared', bool(use_shared))


def forget_token():
    _ds().set_string('token', '')


# ---------------------------------------------------------------------------------------------------- records
def local_records():
    return _read('local_runs.json', {})


def keep_local(task_id, rec):
    d = local_records()
    d[str(task_id)] = rec
    _write('local_runs.json', d)


def shared_records():
    return _read('shared_runs.json', {}).get('runs', [])


def all_records():
    """This server's records and, when switched on, the shared ones - each run once."""
    seen, out = set(), []
    for rec in list(local_records().values()) + (shared_records() if settings()['use_shared'] else []):
        if isinstance(rec, dict) and rec.get('run') not in seen:
            seen.add(rec.get('run'))
            out.append(rec)
    return out


def fetch_state():
    return _ds().get_json('fetch_state', default={})


def uploaded():
    return _ds().get_json('uploaded', default={})


def _valid(rec):
    return (isinstance(rec, dict) and rec.get('schema') == 1 and isinstance(rec.get('steps'), dict)
            and all(isinstance(v, (int, float)) for v in rec['steps'].values()))


def fetch():
    """Downloads the data repository as one zip and keeps its runs. Returns (number of runs, error or None)."""
    import requests
    s = settings()
    state = fetch_state()
    state['started'] = time.time()
    _ds().set_json('fetch_state', state)
    try:
        headers = {'Accept': 'application/vnd.github+json'}
        if s['token']:
            headers['Authorization'] = 'Bearer ' + s['token']
        r = requests.get('https://api.github.com/repos/%s/zipball' % s['repository'], headers=headers, timeout=120)
        if r.status_code != 200:
            raise Exception('GitHub answered %d: %s' % (r.status_code, r.text[:200]))
        runs = []
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            for info in z.infolist():
                parts = info.filename.split('/')
                if len(parts) >= 3 and parts[-2] == 'runs' and parts[-1].endswith('.json') and info.file_size <= MAX_FILE:
                    try:
                        rec = json.loads(z.read(info).decode('utf-8'))
                    except Exception:
                        continue
                    if _valid(rec):
                        runs.append(rec)
        _write('shared_runs.json', {'repository': s['repository'], 'fetched': time.time(), 'runs': runs})
        state.update({'time': time.time(), 'ok': True, 'error': None, 'runs': len(runs), 'repository': s['repository']})
        _ds().set_json('fetch_state', state)
        return len(runs), None
    except Exception as e:
        state.update({'time': time.time(), 'ok': False, 'error': str(e)[:300]})
        _ds().set_json('fetch_state', state)
        logger.warning('Timing Data: cannot fetch the shared runs: %s' % e)
        return None, str(e)


def timingdata_fetch_job(package):
    """The WebODM job (run_function_async runs this function's source on its own, so it only imports)."""
    import importlib
    importlib.import_module(package + '.store').fetch()


def maybe_refresh():
    """Starts a fetch in the background when the shared records are older than a day."""
    try:
        if not settings()['use_shared']:
            return
        st = fetch_state()
        now = time.time()
        if now - (st.get('time') or 0) < FETCH_EVERY or now - (st.get('started') or 0) < FETCH_RETRY:
            return
        st['started'] = now
        _ds().set_json('fetch_state', st)
        from app.plugins.worker import run_function_async
        run_function_async(timingdata_fetch_job, __package__)
    except Exception as e:
        logger.warning('Timing Data: cannot start a fetch: %s' % e)


def file_name(rec):
    return 'runs/%s_%s.json' % (rec.get('finished') or 'unknown', rec['run'])


def upload(task_id, rec):
    """Writes one run to the data repository. Returns (True, file) or (False, reason)."""
    import requests
    s = settings()
    if not s['token']:
        return False, 'no token in the settings'
    name = file_name(rec)
    d = rec.get('dataset') or {}
    o = rec.get('options') or {}
    tot = (rec.get('times') or {}).get('total_seconds')
    msg = 'Run %s: %s photos, pc-quality %s, feature-quality %s%s' % (
        rec['run'], d.get('photos'), o.get('pc_quality'), o.get('feature_quality'),
        ', %.1f h' % (tot / 3600.0) if tot else '')
    body = {'message': msg,
            'content': base64.b64encode((json.dumps(rec, indent=1, sort_keys=False) + '\n').encode('utf-8')).decode('ascii')}
    r = requests.put('https://api.github.com/repos/%s/contents/%s' % (s['repository'], name),
                     headers={'Authorization': 'Bearer ' + s['token'], 'Accept': 'application/vnd.github+json'},
                     json=body, timeout=60)
    if r.status_code in (200, 201):
        ok, why = True, name
    elif r.status_code == 422 and 'sha' in r.text:
        ok, why = True, name + ' (was already there)'
    else:
        return False, 'GitHub answered %d: %s' % (r.status_code, r.text[:200])
    up = uploaded()
    up[str(task_id)] = {'run': rec['run'], 'file': name, 'time': time.time()}
    _ds().set_json('uploaded', up)
    return ok, why
