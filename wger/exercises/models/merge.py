#  This file is part of wger Workout Manager <https://github.com/wger-project>.
#  Copyright (C) 2013 - 2026 wger Team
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
#  along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
import uuid

# Django
from django.db import models


class ExerciseMerge(models.Model):
    """
    Persistent record of a merge between two exercise bases.

    The record keeps both sides of the merge while it is being reviewed and
    after the source base is removed, so a failed file move can be resumed
    without publishing a reference to a file that cannot be read.
    """

    STATUS_PENDING = 'pending'
    STATUS_IN_PROGRESS = 'in_progress'
    STATUS_MERGED = 'merged'
    STATUS_MEDIA_PENDING = 'media_pending'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'

    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_IN_PROGRESS, 'In progress'),
        (STATUS_MERGED, 'Merged'),
        (STATUS_MEDIA_PENDING, 'Media pending'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_FAILED, 'Failed'),
    ]

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        verbose_name='UUID',
    )
    """Globally unique ID of this merge operation"""

    source_uuid = models.UUIDField(
        unique=True,
        db_index=True,
        verbose_name='Source exercise UUID',
    )
    """UUID of the exercise base that is removed"""

    replacement_uuid = models.UUIDField(
        null=True,
        blank=True,
        db_index=True,
        verbose_name='Replacement exercise UUID',
    )
    """UUID of the exercise base that receives references and content"""

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
    )
    """Current state of the merge"""

    transfer_media = models.BooleanField(default=False)
    """Whether images and videos are moved to the replacement"""

    transfer_translations = models.BooleanField(default=False)
    """Whether translations are moved or merged into the replacement"""

    plan = models.JSONField(default=dict, blank=True)
    """Snapshot of both sides and the conflicts that were reviewed"""

    error = models.TextField(blank=True, default='')
    """Last error while moving media files"""

    created = models.DateTimeField(auto_now_add=True)
    """Creation date"""

    updated = models.DateTimeField(auto_now=True)
    """Last update date"""

    class Meta:
        ordering = ['-created', '-id']

    def __str__(self):
        return f'merge {self.source_uuid} -> {self.replacement_uuid} ({self.status})'

    @property
    def is_complete(self) -> bool:
        return self.status == self.STATUS_COMPLETED

    @property
    def source(self):
        """The exercise base that is being removed."""
        # wger
        from wger.exercises.models import Exercise

        return Exercise.objects.filter(uuid=self.source_uuid).first()

    @property
    def replacement(self):
        """The exercise base that receives the content."""
        # wger
        from wger.exercises.models import Exercise

        return Exercise.objects.filter(uuid=self.replacement_uuid).first()

    @property
    def target_uuid(self):
        """Alias for ``replacement_uuid``."""
        return self.replacement_uuid

    @property
    def conflicts(self) -> list:
        """Conflicts recorded in the plan."""
        return self.plan.get('conflicts', [])

    @property
    def media_moves(self) -> list:
        """File moves recorded in the plan."""
        return self.plan.get('media', {}).get('moves', [])

    @property
    def references(self) -> dict:
        """Workout references recorded in the plan."""
        return self.plan.get('references', {})

    def resume(self):
        """Continue a merge that was interrupted or is still pending."""
        # wger
        from wger.exercises.merge import resume_merge

        return resume_merge(self)


# The merge record is also a pending job while media files are being moved.
ExerciseMergeJob = ExerciseMerge
PendingExerciseMerge = ExerciseMerge
