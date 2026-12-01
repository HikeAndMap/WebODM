"""
HikeAndMap: how a mail is sent (2026-12-01). Each mail is written to the mail log and handed to a WebODM job of its own,
which tries it up to ATTEMPTS times, RETRY_SECONDS apart, and writes the outcome to the log.

Before, a mail was sent in a thread of the worker process that happened to poll the task. That process may end while the
mail is on its way (the worker shrinks its pool when idle and replaces a process after 1,000 jobs), an error went to
/dev/null (the worker's output), and nothing tried again: Teodora Alonzo's "step 5 done" mail never reached smtp2go and
left no trace. A job is not stopped while it runs, and its outcome is in the log on the Task Notification page.
"""
import logging
import time

from . import maillog

logger = logging.getLogger('app.logger')

ATTEMPTS = 3
RETRY_SECONDS = 60


def _short(e):
    text = str(e) or e.__class__.__name__
    return "%s: %s" % (e.__class__.__name__, text) if e.__class__.__name__ not in text else text


def queue(task_name, kind, subject, body):
    """Logs the mail and hands it to a WebODM job. If the job cannot be started (the queue is down), the mail is sent
    here and now instead."""
    entry_id = None
    try:
        entry_id = maillog.add(task_name, kind, subject)
    except Exception as e:
        logger.warning("TaskNotification: cannot write the mail log: {}".format(_short(e)))
    try:
        from app.plugins.worker import run_function_async
        run_function_async(tasknotification_deliver, __package__, entry_id, subject, body)
    except Exception as e:
        logger.warning("TaskNotification: cannot start the job for a mail, sending it now: {}".format(_short(e)))
        deliver(entry_id, subject, body)


def tasknotification_deliver(package, entry_id, subject, body):
    """The WebODM job (run_function_async runs this function's source on its own, so it only imports)."""
    import importlib
    importlib.import_module(package + '.sending').deliver(entry_id, subject, body)


def _log(entry_id, **fields):
    try:
        maillog.update(entry_id, **fields)
    except Exception as e:
        logger.warning("TaskNotification: cannot write the mail log: {}".format(_short(e)))


def deliver(entry_id, subject, body):
    """Sends one mail, trying again after a failure; the outcome goes to the mail log. True when it was sent."""
    from . import config
    from . import email
    errors = []
    for attempt in range(1, ATTEMPTS + 1):
        try:
            email.send(subject, body, config.load())
            _log(entry_id, status='sent', attempts=attempt, sent=maillog.now(), error='; '.join(errors) or None)
            return True
        except Exception as e:
            errors.append("attempt %d: %s" % (attempt, _short(e)))
            if attempt < ATTEMPTS:
                _log(entry_id, status='retrying', attempts=attempt, error='; '.join(errors))
                time.sleep(RETRY_SECONDS)
    _log(entry_id, status='failed', attempts=ATTEMPTS, error='; '.join(errors))
    logger.warning("TaskNotification: mail not sent after {} attempts: {} ({})".format(ATTEMPTS, subject, '; '.join(errors)))
    return False
