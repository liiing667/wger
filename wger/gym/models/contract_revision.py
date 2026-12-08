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

# Django
from django.contrib.auth.models import User
from django.db import models as m
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

# Local
from .contract import Contract


class ContractRevision(m.Model):
    """
    An agreed contract revision or a conflicting submission awaiting review.
    """

    class Kind(m.TextChoices):
        INITIAL = 'initial', _('Initial agreement')
        EDIT = 'edit', _('Confirmed edit')
        CONFLICT = 'conflict', _('Conflict review')

    class Status(m.TextChoices):
        PENDING = 'pending', _('Pending confirmation')
        EFFECTIVE = 'effective', _('Effective')
        DISCARDED = 'discarded', _('Discarded')

    class Meta:
        ordering = ['-submitted_at', '-pk']
        constraints = [
            m.UniqueConstraint(
                fields=['contract', 'sequence'],
                condition=m.Q(sequence__isnull=False),
                name='unique_contract_revision_sequence',
            ),
        ]

    contract = m.ForeignKey(
        Contract,
        related_name='revisions',
        on_delete=m.CASCADE,
    )
    """The contract this revision belongs to"""

    sequence = m.PositiveIntegerField(blank=True, null=True)
    """Effective revision number within the contract"""

    kind = m.CharField(
        max_length=20,
        choices=Kind.choices,
        default=Kind.EDIT,
    )
    """Whether this is the initial agreement, a normal edit or a conflict"""

    status = m.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.EFFECTIVE,
    )
    """Whether the submission is still pending, applied or discarded"""

    submitted_by = m.ForeignKey(
        User,
        blank=True,
        null=True,
        related_name='contract_revisions_submitted',
        on_delete=m.SET_NULL,
    )
    """Manager who submitted the change"""

    confirmed_by = m.ForeignKey(
        User,
        blank=True,
        null=True,
        related_name='contract_revisions_confirmed',
        on_delete=m.SET_NULL,
    )
    """Manager who confirmed a pending conflict"""

    submitted_at = m.DateTimeField(auto_now_add=True)
    """When the submission was received"""

    confirmed_at = m.DateTimeField(blank=True, null=True)
    """When a pending conflict was confirmed or discarded"""

    base_version = m.PositiveIntegerField(default=1)
    """Contract version shown by the form that produced this submission"""

    payload = m.JSONField(default=dict, blank=True)
    """Serializable submitted field values"""

    base_snapshot = m.JSONField(default=dict, blank=True)
    """Terms currently effective when the stale form was loaded or submitted"""

    proposed_snapshot = m.JSONField(default=dict, blank=True)
    """Terms preserved from the manager's submitted form"""

    before_snapshot = m.JSONField(default=dict, blank=True)
    """Terms immediately before an effective revision was applied"""

    after_snapshot = m.JSONField(default=dict, blank=True)
    """Terms after an effective revision was applied"""

    proposed_changes = m.JSONField(default=list, blank=True)
    """Differences between the base terms and the submitted manager input"""

    changes = m.JSONField(default=list, blank=True)
    """Differences actually applied by an effective revision"""

    explanation = m.TextField(blank=True, default='')
    """Manager explanation for the change or conflict resolution"""

    def __str__(self):
        """
        Return a human-readable revision label.
        """
        label = self.sequence if self.sequence is not None else self.pk
        return f'Contract {self.contract_id} revision {label}'

    @property
    def is_pending(self) -> bool:
        """Whether the submission has not yet been resolved."""
        return self.status == self.Status.PENDING

    def get_absolute_url(self):
        """
        Return the revision detail URL.
        """
        return reverse('gym:contract:revision-detail', kwargs={'pk': self.pk})

    def get_review_url(self):
        """
        Return the conflict review URL.
        """
        return reverse('gym:contract:revision-review', kwargs={'pk': self.pk})
