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

# Django
from django.contrib.auth.models import User
from django.db import models
from django.utils.translation import gettext_lazy as _

# wger
from wger.utils.uuid import uuid7


class WorkoutCorrection(models.Model):
    """
    An audited correction of workout placement or a set-chain deletion.

    The snapshots keep the performed values and chain links that existed before
    the correction. Subject and relation ids are stored as values where the
    referenced row can be deleted independently of the correction record.
    """

    class Kind(models.TextChoices):
        RELATION = 'relation', _('Relation correction')
        MOVE_CHAIN = 'move_chain', _('Move set chain')
        DELETE_SET = 'delete_set', _('Delete set')

    id = models.UUIDField(
        default=uuid7,
        primary_key=True,
    )

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='workout_corrections',
    )

    kind = models.CharField(
        max_length=32,
        choices=Kind.choices,
    )

    correction_group = models.UUIDField(
        default=uuid7,
        db_index=True,
    )

    subject_id = models.UUIDField(
        null=True,
        blank=True,
    )

    source_routine = models.ForeignKey(
        'Routine',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='corrections_from',
    )

    target_routine = models.ForeignKey(
        'Routine',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='corrections_to',
    )

    source_session = models.ForeignKey(
        'WorkoutSession',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='corrections_from',
    )

    target_session = models.ForeignKey(
        'WorkoutSession',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='corrections_to',
    )

    summary = models.JSONField(
        default=dict,
        blank=True,
    )

    reason = models.CharField(
        max_length=200,
        blank=True,
    )

    created = models.DateTimeField(
        auto_now_add=True,
    )

    class Meta:
        ordering = ['-created', '-id']
        indexes = [
            models.Index(fields=['user', '-created']),
            models.Index(fields=['correction_group']),
        ]

    def __str__(self):
        return f'{self.kind} correction {self.id} for user {self.user_id}'

    def get_owner_object(self):
        return self
