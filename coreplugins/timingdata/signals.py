import logging

from django.dispatch import receiver
from app.plugins.signals import task_completed
from app.plugins.functions import get_plugin_by_name

logger = logging.getLogger('app.logger')


@receiver(task_completed)
def handle_task_completed(sender, task_id, **kwargs):
    """HikeAndMap Timing Data: a completed task gets its record here; with a token and automatic upload on, it is sent by a
    WebODM job of its own (never holds the worker up). Cancelled and failed tasks never get one; a restarted task is only
    sent by hand."""
    if get_plugin_by_name('timingdata', only_active=True) is None:
        return
    try:
        from . import store, tasks
        from app.models import Task
        task = Task.objects.get(id=task_id)
        rec, why = tasks.build_for_task(task)
        if rec is None:
            logger.info('Timing Data: no record for task %s: %s' % (task_id, why))
            return
        store.keep_local(task.id, rec)
        s = store.settings()
        if rec['times'].get('restarted'):
            # a restarted run is kept here (it counts a third for the estimates) but only sent by hand, after a look
            logger.info('Timing Data: task %s was restarted - kept, not sent on its own' % task_id)
            return
        if s['auto_upload'] and s['token']:
            from app.plugins.worker import run_function_async
            run_function_async(tasks.timingdata_upload_job, __package__, str(task_id))
    except Exception as e:
        logger.warning('Timing Data: cannot record task %s: %s' % (task_id, e))
