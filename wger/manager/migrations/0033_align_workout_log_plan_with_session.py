from django.core.cache import cache
from django.db import migrations, transaction

from wger.utils.cache import CacheKeyMapper
from wger.utils.uuid import uuid7


def clear_routine_caches(routine_user_pairs):
    keys = []
    for routine_id, user_id in routine_user_pairs:
        keys.extend(
            [
                CacheKeyMapper.routine_date_sequence_key(routine_id),
                CacheKeyMapper.routine_api_date_sequence_display_key(routine_id, user_id),
                CacheKeyMapper.routine_api_date_sequence_gym_key(routine_id, user_id),
                CacheKeyMapper.routine_api_logs(routine_id, user_id),
                CacheKeyMapper.routine_api_stats(routine_id, user_id),
            ]
        )
    cache.delete_many(keys)


def align_log_routine_with_session(apps, schema_editor):
    """
    Repair rows written before routine/session placement was enforced.

    The session is the training occasion used by routine summaries, so the
    denormalized log routine follows the session routine. Log values and ids
    are untouched.
    """
    WorkoutLog = apps.get_model('manager', 'WorkoutLog')
    WorkoutCorrection = apps.get_model('manager', 'WorkoutCorrection')
    touched = set()
    corrections = []
    batch_size = 1000

    logs = WorkoutLog.objects.select_related('session').only(
        'pk',
        'user_id',
        'routine_id',
        'session_id',
        'session__routine_id',
    )
    for log in logs.iterator():
        session_routine_id = log.session.routine_id if log.session_id else None
        if session_routine_id and log.routine_id != session_routine_id:
            old_routine_id = log.routine_id
            WorkoutLog.objects.filter(pk=log.pk).update(routine_id=session_routine_id)
            touched.add((session_routine_id, log.user_id))
            corrections.append(
                WorkoutCorrection(
                    id=uuid7(),
                    user_id=log.user_id,
                    kind='relation',
                    correction_group=uuid7(),
                    subject_id=log.pk,
                    source_routine_id=old_routine_id,
                    target_routine_id=session_routine_id,
                    source_session_id=log.session_id,
                    target_session_id=log.session_id,
                    summary={
                        'migration': '0033_align_workout_log_plan_with_session',
                        'before': {'routine_id': old_routine_id},
                        'after': {'routine_id': session_routine_id},
                    },
                    reason='Align log routine with the routine of its session',
                )
            )
            if len(corrections) >= batch_size:
                WorkoutCorrection.objects.bulk_create(corrections)
                corrections = []

    if corrections:
        WorkoutCorrection.objects.bulk_create(corrections)

    if touched:
        transaction.on_commit(lambda: clear_routine_caches(touched))


class Migration(migrations.Migration):
    dependencies = [
        ('manager', '0032_alter_workoutlog_next_log_workoutcorrection'),
    ]

    operations = [
        migrations.RunPython(align_log_routine_with_session, migrations.RunPython.noop),
    ]
