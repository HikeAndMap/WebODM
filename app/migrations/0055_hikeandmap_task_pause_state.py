"""
HikeAndMap [PATCH20]: the pause of a running task (Pause after this step / Freeze now / Continue), as its processing node
reports it: {state: requested | paused | frozen, since, before}, or null. Filled by the worker from the node's task info.
"""
from django.db import migrations, models
import django.contrib.postgres.fields.jsonb


class Migration(migrations.Migration):

    dependencies = [
        ('app', '0054_hikeandmap_builtin_tasknotification'),
    ]

    operations = [
        migrations.AddField(
            model_name='task',
            name='pause_state',
            field=django.contrib.postgres.fields.jsonb.JSONField(blank=True, default=None, null=True, help_text='Pause of the running task (requested, paused or frozen), as its processing node reports it', verbose_name='Pause'),
        ),
        migrations.AlterField(
            model_name='task',
            name='pending_action',
            field=models.IntegerField(blank=True, choices=[(1, 'CANCEL'), (2, 'REMOVE'), (3, 'RESTART'), (4, 'RESIZE'), (5, 'IMPORT'), (6, 'COMPACT'), (7, 'PAUSE'), (8, 'FREEZE'), (9, 'RESUME')], db_index=True, help_text='A requested action to be performed on the task. The selected action will be performed by the worker at the next iteration.', null=True, verbose_name='Pending Action'),
        ),
    ]
