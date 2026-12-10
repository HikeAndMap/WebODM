"""
HikeAndMap Timing Data: how long every step of a run takes, measured on completed runs, shared through a public GitHub
repository, and used for the estimated time left (app/classes/step_times.py) - on the Diagnostic page and in the step
mails. Only numbers are shared (record.py): settings, dataset size, hardware and the seconds of every step.
"""
import json
import time

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import render, redirect
from django.utils.translation import gettext as _

from app.plugins import PluginBase, Menu, MountPoint


def _dur(sec):
    if not sec:
        return '-'
    sec = int(round(sec))
    h, m = sec // 3600, (sec % 3600) // 60
    return '%d h %02d min' % (h, m) if h else '%d min' % m


def _when(t):
    """The server's own clock is UTC (in its container): shown as UTC, and the page turns it into the browser's time."""
    return time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(t)) if t else '-'


class Plugin(PluginBase):
    def main_menu(self):
        return [Menu(_("Timing Data"), self.public_url(""), "fa fa-stopwatch fa-fw")]

    def predict_task(self, task):
        """Used by app/classes/step_times.py: the expected seconds of every step of a task."""
        from . import tasks
        return tasks.predict_task(task)

    def app_mount_points(self):
        from . import store, tasks, model
        from app.models import Task
        from nodeodm import status_codes

        def _completed():
            up = store.uploaded()
            loc = store.local_records()
            out = []
            for t in Task.objects.filter(status=status_codes.COMPLETED).select_related('project').order_by('-created_at'):
                out.append({'id': str(t.id), 'name': t.name or str(t.id), 'project': t.project.name, 'photos': t.images_count,
                            'created': t.created_at.strftime('%Y-%m-%d'), 'created_ts': int(t.created_at.timestamp()),
                            'time': _dur(t.processing_time / 1000.0) if t.processing_time and t.processing_time > 0 else '-',
                            'uploaded': up.get(str(t.id)), 'recorded': str(t.id) in loc,
                            'restarted': tasks.is_restarted(t, loc)})
            return out

        def _expected():
            out = []
            for t in Task.objects.filter(status__in=[status_codes.QUEUED, status_codes.RUNNING]).select_related('project').order_by('created_at'):
                p = tasks.predict_task(t) or {}
                tot = sum(v['seconds'] for v in p.values())
                out.append({'name': t.name or str(t.id), 'project': t.project.name, 'photos': t.images_count,
                            'status': 'running' if t.status == status_codes.RUNNING else 'queued',
                            'total': _dur(tot) if p else '-', 'runs': max((v['runs'] for v in p.values()), default=0)})
            return out

        @login_required
        def index(request):
            if not request.user.is_superuser:
                return render(request, self.template_path('index.html'), {'title': 'Timing Data', 'not_admin': True})
            preview = None
            if request.method == 'POST':
                action = request.POST.get('action')
                ids = request.POST.getlist('task')
                if action == 'save':
                    store.save_settings(request.POST.get('repository'), request.POST.get('token'),
                                        request.POST.get('auto_upload') == 'on', request.POST.get('use_shared') == 'on')
                    messages.success(request, 'Settings saved.')
                elif action == 'forget_token':
                    store.forget_token()
                    messages.success(request, 'The token is removed from this server.')
                elif action == 'fetch':
                    n, err = store.fetch()
                    if err:
                        messages.error(request, 'Could not fetch the shared runs: %s' % err)
                    else:
                        messages.success(request, '%d shared runs fetched.' % n)
                elif action == 'preview':
                    preview = []
                    for i in ids:
                        try:
                            t = Task.objects.get(id=i)
                            rec, why = tasks.build_for_task(t)
                            preview.append({'name': t.name or i, 'text': json.dumps(rec, indent=1) if rec else 'No record: ' + why,
                                            'restarted': bool(rec and rec['times'].get('restarted'))})
                        except Exception as e:
                            preview.append({'name': i, 'text': 'No record: %s' % e})
                elif action == 'upload':
                    if not store.settings()['token']:
                        messages.error(request, 'Paste a token in the settings first.')
                    for i in ids if store.settings()['token'] else []:
                        ok, msg = tasks.upload_task(i)
                        name = Task.objects.filter(id=i).values_list('name', flat=True).first() or i
                        (messages.success if ok else messages.error)(request, '%s: %s' % (name, msg))
                if action != 'preview':
                    return redirect(self.public_url(''))
            s = store.settings()
            st = store.fetch_state()
            recs = store.all_records()
            exps = model.exponents(recs) if recs else {}
            return render(request, self.template_path('index.html'), {
                'title': 'Timing Data',
                'settings': s, 'has_token': bool(s['token']),
                'fetch': {'time': _when(st.get('time')), 'ts': int(st['time']) if st.get('time') else None, 'ok': st.get('ok'), 'error': st.get('error'), 'runs': st.get('runs')},
                'local_count': len(store.local_records()), 'all_count': len(recs),
                'exponents': [{'step': k, 'value': '%.2f' % v[0], 'how': v[1]} for k, v in exps.items()],
                'completed': _completed(), 'expected': _expected(), 'preview': preview, 'back_url': self.public_url(''),
            })

        return [MountPoint('$', index)]
