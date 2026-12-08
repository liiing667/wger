#  This file is part of wger Workout Manager.
#
#  wger Workout Manager is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  wger Workout Manager is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with wger Workout Manager.  If not, see <http://www.gnu.org/licenses/>.

"""
Atomic correction boundary for workout logs, sessions and set chains.

A training event is explained by three linked facts: the owner's session, the
routine the session belongs to, and the ordered ``next_log`` chain for a drop
set group. Every correction updates those facts in one transaction and stores
a snapshot of the performed values and links.
"""

# Standard Library
import datetime
from dataclasses import dataclass
from uuid import UUID

# Django
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# wger
from wger.manager.models import (
    Routine,
    WorkoutCorrection,
    WorkoutLog,
    WorkoutSession,
)
from wger.utils.uuid import uuid7


class TrainingCorrectionError(ValidationError):
    """A correction request cannot leave the training relations consistent."""


@dataclass
class ChainMoveResult:
    correction: WorkoutCorrection
    chain: list[WorkoutLog]


def as_aware_datetime(value: datetime.date | datetime.datetime | None) -> datetime.datetime:
    """Normalize a log date or session timestamp to an aware datetime."""
    if value is None:
        return timezone.now()
    if isinstance(value, datetime.datetime):
        return value if timezone.is_aware(value) else timezone.make_aware(value)
    return timezone.make_aware(datetime.datetime.combine(value, datetime.time()))


def log_snapshot(log: WorkoutLog) -> dict:
    """Return a JSON-serializable copy of the facts needed to audit a set."""
    return {
        'id': str(log.id),
        'user_id': log.user_id,
        'routine_id': log.routine_id,
        'session_id': str(log.session_id) if log.session_id else None,
        'next_log_id': str(log.next_log_id) if log.next_log_id else None,
        'slot_entry_id': log.slot_entry_id,
        'exercise_id': log.exercise_id,
        'iteration': log.iteration,
        'date': log.date.isoformat() if log.date else None,
        'repetitions': str(log.repetitions) if log.repetitions is not None else None,
        'weight': str(log.weight) if log.weight is not None else None,
        'rir': str(log.rir) if log.rir is not None else None,
        'rest': log.rest,
        'notes': log.notes,
    }


def get_log_chain(log: WorkoutLog) -> list[WorkoutLog]:
    """
    Return the linear drop-set chain containing ``log``, head first.

    The ``next_log`` field points from a set to the following (usually lighter)
    set. Backtrack through incoming links to the head, then follow the chain.
    """
    user_id = log.user_id

    head = log
    seen_heads: set[UUID] = set()
    while True:
        predecessor = (
            WorkoutLog.objects.filter(user_id=user_id, next_log_id=head.pk).order_by('id').first()
        )
        if predecessor is None:
            break
        if predecessor.pk in seen_heads or predecessor.pk == head.pk:
            raise TrainingCorrectionError(_('The set chain contains a cycle.'))
        seen_heads.add(predecessor.pk)
        head = predecessor

    chain: list[WorkoutLog] = []
    current = head
    seen: set[UUID] = set()
    while current is not None:
        if current.pk in seen:
            raise TrainingCorrectionError(_('The set chain contains a cycle.'))
        seen.add(current.pk)
        chain.append(current)
        if current.next_log is not None and current.next_log.user_id != user_id:
            raise TrainingCorrectionError(
                _('The set chain references a log owned by another user.')
            )
        current = current.next_log

    return chain


def _lock_user(user_id: int) -> User | None:
    return User.objects.select_for_update().filter(pk=user_id).first()


def _validate_targets(
    user_id: int,
    routine: Routine | None,
    session: WorkoutSession | None,
) -> None:
    if routine is not None and routine.user_id != user_id:
        raise TrainingCorrectionError({'routine': _('The routine does not belong to this user.')})
    if session is not None and session.user_id != user_id:
        raise TrainingCorrectionError({'session': _('The session does not belong to this user.')})
    if (
        routine is not None
        and session is not None
        and session.routine_id is not None
        and routine.pk != session.routine_id
    ):
        raise TrainingCorrectionError(
            {
                'routine': _('The routine must match the routine of the selected session.'),
                'session': _('The session must belong to the selected routine.'),
            }
        )


def _resolve_target_session(
    user: User,
    routine: Routine | None,
    session: WorkoutSession | None,
    when: datetime.datetime,
) -> WorkoutSession | None:
    if session is not None:
        return session
    if routine is None:
        return None

    covering = WorkoutSession.objects.filter(
        user=user,
        routine=routine,
        datetime_start__lte=when,
        datetime_end__gte=when,
    ).first()
    if covering is not None:
        return covering

    open_session = (
        WorkoutSession.objects.filter(
            user=user,
            routine=routine,
            datetime_end__isnull=True,
            datetime_start__gte=when - WorkoutSession.max_duration(),
            datetime_start__lte=when,
        )
        .order_by('-datetime_start')
        .first()
    )
    if open_session is not None:
        return open_session

    return WorkoutSession.objects.create(
        user=user,
        routine=routine,
        datetime_start=when,
    )


@transaction.atomic
def move_log_chain(
    log: WorkoutLog,
    *,
    target_routine: Routine | None = None,
    target_session: WorkoutSession | None = None,
    reason: str = '',
) -> ChainMoveResult:
    """
    Move the whole chain containing ``log`` to one consistent routine/session.

    The correction record and every chain row are committed together. A failure
    at any point rolls the complete move back.
    """
    user = _lock_user(log.user_id)
    if user is None:
        raise TrainingCorrectionError('The log owner no longer exists.')

    chain = get_log_chain(log)
    chain_pks = [item.pk for item in chain]
    locked_chain = {
        item.pk: item for item in WorkoutLog.objects.select_for_update().filter(pk__in=chain_pks)
    }
    chain = [locked_chain[pk] for pk in chain_pks]
    primary = locked_chain[log.pk]

    if target_routine is None and target_session is not None:
        target_routine = target_session.routine
    if target_session is None and target_routine is not None:
        when = min((as_aware_datetime(item.date) for item in chain), default=timezone.now())
        target_session = _resolve_target_session(user, target_routine, None, when)

    if target_routine is None and target_session is None:
        raise TrainingCorrectionError(_('A target routine or session is required.'))

    _validate_targets(user.pk, target_routine, target_session)

    if (
        target_session is not None
        and target_routine is not None
        and target_session.routine_id is None
    ):
        target_session.routine = target_routine
        target_session.save(update_fields=['routine'])

    before = [log_snapshot(item) for item in chain]
    correction = WorkoutCorrection.objects.create(
        user=user,
        kind=WorkoutCorrection.Kind.MOVE_CHAIN,
        correction_group=uuid7(),
        subject_id=primary.pk,
        source_routine_id=primary.routine_id,
        source_session_id=primary.session_id,
        target_routine_id=target_routine.pk if target_routine is not None else None,
        target_session_id=target_session.pk if target_session is not None else None,
        summary={'chain_before': before, 'reason': reason},
        reason=reason[:200],
    )

    target_routine_id = target_routine.pk if target_routine is not None else None
    for item in chain:
        item.routine = target_routine
        if target_session is not None:
            item.session = target_session

        # A structural slot reference belongs to the old routine's day tree.
        if item.slot_entry_id is not None and (
            item.slot_entry.slot.day.routine_id != target_routine_id
        ):
            item.slot_entry = None

        item.save()

    after = [log_snapshot(WorkoutLog.objects.get(pk=pk)) for pk in chain_pks]
    correction.summary['chain_after'] = after
    correction.save(update_fields=['summary'])

    return ChainMoveResult(correction=correction, chain=chain)


def apply_log_update(instance: WorkoutLog, validated_data: dict) -> WorkoutLog:
    """
    Apply a serializer update while keeping placement and chain relations intact.

    Ordinary field edits use the normal save path. A routine/session correction
    moves the connected chain atomically through :func:`move_log_chain`.
    """
    relation_data = {
        key: value for key, value in validated_data.items() if key in {'routine', 'session'}
    }
    other_data = {
        key: value for key, value in validated_data.items() if key not in {'routine', 'session'}
    }

    if not relation_data:
        for key, value in other_data.items():
            setattr(instance, key, value)
        instance.save()
        return instance

    routine_changed = 'routine' in relation_data
    session_changed = 'session' in relation_data
    new_routine = relation_data['routine'] if routine_changed else instance.routine
    new_session = relation_data['session'] if session_changed else instance.session

    if session_changed and not routine_changed and new_session is not None:
        if new_session.routine is not None:
            new_routine = new_session.routine

    if routine_changed and session_changed:
        _validate_targets(instance.user_id, new_routine, new_session)
    elif session_changed:
        _validate_targets(instance.user_id, new_routine, new_session)
    elif new_routine is not None:
        _validate_targets(instance.user_id, new_routine, None)

    current_routine_id = instance.routine_id
    current_session_id = instance.session_id
    target_routine_id = new_routine.pk if new_routine is not None else None
    target_session_id = new_session.pk if new_session is not None else None
    placement_changed = (
        target_routine_id != current_routine_id or target_session_id != current_session_id
    )

    clearing_routine_only = routine_changed and not session_changed and new_routine is None

    if placement_changed and not clearing_routine_only:
        # A routine-only move may need a session in the destination plan. A
        # session-only move uses the supplied session and derives its routine.
        move_routine = new_routine
        move_session = new_session if session_changed else None
        if routine_changed and not session_changed and new_routine is not None:
            if (
                instance.session_id
                and instance.session.routine_id == new_routine.pk
                and current_routine_id != new_routine.pk
            ):
                # Repair a log whose denormalized routine lagged its session.
                move_session = instance.session
            elif instance.session_id and instance.session.routine_id not in (None, new_routine.pk):
                move_session = None

        result = move_log_chain(
            instance,
            target_routine=move_routine,
            target_session=move_session,
            reason=str(_('Corrected workout placement')),
        )
        primary = next(item for item in result.chain if item.pk == instance.pk)
        for key, value in other_data.items():
            setattr(primary, key, value)
        if other_data:
            primary.save()
        return primary

    for key, value in validated_data.items():
        setattr(instance, key, value)
    instance.save()
    return instance


@transaction.atomic
def delete_workout_log(log: WorkoutLog, *, reason: str = '') -> WorkoutCorrection:
    """
    Delete one set while preserving the rest of its drop-set chain.

    The ``next_log`` FK is SET_NULL, so deleting a terminal set detaches its
    predecessor instead of cascading through the confirmed earlier sets.
    """
    _lock_user(log.user_id)
    chain = get_log_chain(log)
    correction = WorkoutCorrection.objects.create(
        user_id=log.user_id,
        kind=WorkoutCorrection.Kind.DELETE_SET,
        correction_group=uuid7(),
        subject_id=log.pk,
        source_routine_id=log.routine_id,
        source_session_id=log.session_id,
        summary={
            'deleted': log_snapshot(log),
            'chain_before': [log_snapshot(item) for item in chain],
            'reason': reason,
        },
        reason=reason[:200],
    )
    log.delete()
    return correction


__all__ = [
    'ChainMoveResult',
    'apply_log_update',
    'delete_workout_log',
    'get_log_chain',
    'log_snapshot',
    'move_log_chain',
]
