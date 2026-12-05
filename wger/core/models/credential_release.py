#  This file is part of wger Workout Manager <https://github.com/wger-project>.
#  Copyright (C) 2013 - 2021 wger Team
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
from django.conf import settings
from django.db import models
from django.utils import timezone


class CredentialRelease(models.Model):
    """
    One candidate credential for a user and a downstream sync service.

    A release is created before the old credential is touched, so a failed
    generation or subscription leaves the user with the credential they
    already have. Retrying resumes the same row, which keeps the candidate
    version stable until the release is activated.
    """

    STATE_CANDIDATE = 'candidate'
    STATE_PUBLISHED = 'published'
    STATE_ACTIVE = 'active'
    STATE_FAILED = 'failed'
    STATE_CHOICES = (
        (STATE_CANDIDATE, 'Candidate'),
        (STATE_PUBLISHED, 'Published'),
        (STATE_ACTIVE, 'Active'),
        (STATE_FAILED, 'Failed'),
    )
    PENDING_STATES = (STATE_CANDIDATE, STATE_PUBLISHED, STATE_FAILED)

    id = models.UUIDField(
        default=uuid.uuid4,
        primary_key=True,
        editable=False,
    )

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        editable=False,
        on_delete=models.CASCADE,
        related_name='credential_releases',
    )

    service = models.CharField(
        max_length=32,
        default='api',
        editable=False,
    )
    """
    The downstream service that consumes the credential, e.g. the API or PowerSync
    """

    candidate_version = models.CharField(
        max_length=64,
        editable=False,
    )
    """
    Version of this release. It is reused when a failed release is retried.
    """

    candidate_token = models.CharField(
        max_length=64,
        editable=False,
    )
    """
    The credential that replaces the old token when the release is activated.
    """

    previous_token = models.CharField(
        max_length=64,
        blank=True,
        editable=False,
    )
    """
    The key that was active before this release, kept for the task record.
    """

    read_only_until = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
    )
    """
    Until then the previous token may still be used for read requests.
    """

    state = models.CharField(
        max_length=16,
        choices=STATE_CHOICES,
        default=STATE_CANDIDATE,
        editable=False,
    )

    error = models.TextField(
        blank=True,
        editable=False,
    )

    created = models.DateTimeField(default=timezone.now, editable=False)
    updated = models.DateTimeField(auto_now=True, editable=False)

    class Meta:
        ordering = ['-created']
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'service'],
                condition=models.Q(state__in=(STATE_CANDIDATE, STATE_PUBLISHED, STATE_FAILED)),
                name='one_pending_credential_release_per_service',
            ),
        ]

    def __str__(self):
        return f'Credential release {self.candidate_version} for {self.user}'

    @property
    def active_version(self) -> str | None:
        """
        The version that is live for this release, if the release is active
        """
        return self.candidate_version if self.state == self.STATE_ACTIVE else None


class CredentialReleaseTask(models.Model):
    """
    A single step of a credential release, shown as the task record of the release
    """

    STATUS_STARTED = 'started'
    STATUS_SUCCEEDED = 'succeeded'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_STARTED, 'Started'),
        (STATUS_SUCCEEDED, 'Succeeded'),
        (STATUS_FAILED, 'Failed'),
    )

    release = models.ForeignKey(
        CredentialRelease,
        editable=False,
        on_delete=models.CASCADE,
        related_name='tasks',
    )

    step = models.CharField(max_length=32, editable=False)
    """
    Generation, publish or activation
    """

    status = models.CharField(max_length=16, choices=STATUS_CHOICES, editable=False)
    message = models.TextField(blank=True, editable=False)

    created = models.DateTimeField(default=timezone.now, editable=False)
    finished = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ['created', 'id']

    def __str__(self):
        return f'{self.step} ({self.status})'


class RetiredApiToken(models.Model):
    """
    A token that was replaced by a credential release.

    It stays here for a short grace period so clients that still hold it can
    finish their read requests before the new credential is rolled out.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        editable=False,
        on_delete=models.CASCADE,
        related_name='retired_api_tokens',
    )

    key = models.CharField(
        max_length=64,
        unique=True,
        editable=False,
    )

    release = models.ForeignKey(
        CredentialRelease,
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
        related_name='retired_tokens',
    )

    read_only_until = models.DateTimeField(editable=False)

    created = models.DateTimeField(default=timezone.now, editable=False)

    class Meta:
        ordering = ['-created']

    def __str__(self):
        return f'Retired API token for {self.user}'

    @property
    def is_read_only_grace_active(self) -> bool:
        return self.read_only_until > timezone.now()
