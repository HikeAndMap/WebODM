"""
HikeAndMap: the log of the mails, shown on the Task Notification page - every mail with its time, task, subject and
whether it was sent, is being tried again, or failed (and why). Added 2026-12-01: the mail about Teodora Alonzo's step 5
never reached the mail service and left no trace (the worker's output goes to /dev/null, and Django's signals swallow
errors), so a missing mail could not be explained.

Kept in the plugin's data store (one JSON value, the newest MAX_ENTRIES), changed under a row lock: the mails are sent by
separate WebODM jobs that may finish at the same moment.
"""
import datetime
import uuid

KEY = 'tasknotification::mail_log'
MAX_ENTRIES = 100
MAX_ERROR = 500


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')


def _change(fn):
    from django.db import transaction
    from app.models import PluginDatum
    with transaction.atomic():
        datum = PluginDatum.objects.select_for_update().filter(key=KEY, user=None).order_by('id').first()
        if datum is None:
            PluginDatum.objects.create(key=KEY, user=None, json_value=[])
            datum = PluginDatum.objects.select_for_update().filter(key=KEY, user=None).order_by('id').first()
        entries = list(datum.json_value or [])
        result = fn(entries)
        datum.json_value = entries[-MAX_ENTRIES:]
        datum.save(update_fields=['json_value'])
        return result


def add(task, kind, subject, status='queued', error=None):
    """A new mail in the log; returns its id."""
    entry_id = uuid.uuid4().hex
    entry = {'id': entry_id, 'time': now(), 'task': task or '', 'kind': kind, 'subject': subject or '',
             'status': status, 'attempts': 0, 'error': (error or '')[:MAX_ERROR] or None, 'sent': None}

    def append(entries):
        entries.append(entry)
    _change(append)
    return entry_id


def update(entry_id, **fields):
    """Changes the fields of a mail in the log (nothing when it is no longer there)."""
    if not entry_id:
        return
    if fields.get('error'):
        fields['error'] = fields['error'][:MAX_ERROR]

    def change(entries):
        for e in entries:
            if e.get('id') == entry_id:
                e.update(fields)
                return
    _change(change)


def entries():
    """The mails in the log, newest first."""
    from app.models import PluginDatum
    datum = PluginDatum.objects.filter(key=KEY, user=None).order_by('id').first()
    return list(reversed(list(datum.json_value or []))) if datum else []
