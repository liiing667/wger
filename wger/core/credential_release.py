# This file is part of wger Workout Manager.
#
# wger Workout Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# wger Workout Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License

# Standard Library
import logging
from datetime import timedelta

# Django
from django.conf import settings
from django.db import (
    IntegrityError,
    transaction,
)
from django.utils import timezone
from django.utils.module_loading import import_string

# Third Party
from rest_framework.authtoken.models import Token

# wger
from wger.core.models import (
    CredentialRelease,
    CredentialReleaseTask,
    RetiredApiToken,
)
from wger.version import get_version


logger = logging.getLogger(__name__)


class CredentialReleaseError(Exception):
    """
    A release step failed. The old credential is still active.
    """


def _read_only_grace() -> timedelta:
    """
    How long the replaced token may still be used for read requests
    """
    seconds = getattr(settings, 'CREDENTIAL_RELEASE_READ_ONLY_GRACE', None)
    if seconds is None:
        seconds = getattr(settings, 'API_TOKEN_READ_ONLY_GRACE', 3600)
    return timedelta(seconds=seconds)


def _record_task(
    release: CredentialRelease,
    step: str,
    status: str,
    message: str = '',
) -> CredentialReleaseTask:
    """
    Store one release step in the task record
    """
    return CredentialReleaseTask.objects.create(
        release=release,
        step=step,
        status=status,
        message=message,
        finished=timezone.now(),
    )


def open_credential_release(
    user,
    service: str = 'api',
) -> CredentialRelease | None:
    """
    The still unfinished release of a user and service, if there is one
    """
    return (
        CredentialRelease.objects.filter(
            user=user,
            service=service,
            state__in=CredentialRelease.PENDING_STATES,
        )
        .order_by('-created')
        .first()
    )


def latest_credential_release(
    user,
    service: str = 'api',
) -> CredentialRelease | None:
    """
    The most recent release of a user and service, active or pending
    """
    return (
        CredentialRelease.objects.filter(user=user, service=service)
        .order_by('-created')
        .first()
    )


def start_or_resume_release(
    user,
    service: str = 'api',
    version: str | None = None,
) -> CredentialRelease:
    """
    Return the open release of a user or create a candidate for a new one.

    Creating the candidate does not touch the token that is currently in use.
    A retry after a failed step gets the same candidate token and version back.
    """
    release = open_credential_release(user, service)
    if release is not None:
        return release

    current = Token.objects.filter(user=user).first()
    try:
        with transaction.atomic():
            release = CredentialRelease.objects.create(
                user=user,
                service=service,
                candidate_version=version or get_version(),
                candidate_token=Token.generate_key(),
                previous_token=current.key if current else '',
            )
            _record_task(
                release,
                'candidate',
                CredentialReleaseTask.STATUS_SUCCEEDED,
                f'Created candidate {release.candidate_version}',
            )
    except IntegrityError:
        # A concurrent request created the candidate first. Keep that one,
        # otherwise the retry would silently switch to a different version.
        release = open_credential_release(user, service)
        if release is None:
            raise

    return release


def publish_credential(release: CredentialRelease) -> None:
    """
    Hook for the downstream subscription of the candidate credential.

    Self-hosters can point CREDENTIAL_RELEASE_PUBLISH_HOOK at a callable that
    updates their sync service. Without one the step only checks that the
    published key material can be read, which is all a local installation
    needs before activation.
    """
    hook = getattr(settings, 'CREDENTIAL_RELEASE_PUBLISH_HOOK', '')
    if hook:
        import_string(hook)(release)
        return

    if release.service == 'powersync':
        # The downstream sync service verifies tokens against this endpoint.
        # Reading it here catches a broken key configuration before activation.
        from wger.core.api import powersync

        powersync.public_jwk()


def publish_credential_release(release: CredentialRelease) -> CredentialRelease:
    """
    Publish a candidate to the downstream service.

    A failure leaves the release open and the old credential untouched.
    """
    if release.state == CredentialRelease.STATE_ACTIVE:
        return release

    try:
        publish_credential(release)
    except Exception as error:
        release.state = CredentialRelease.STATE_FAILED
        release.error = str(error)
        release.save(update_fields=['state', 'error', 'updated'])
        _record_task(
            release,
            'publish',
            CredentialReleaseTask.STATUS_FAILED,
            str(error),
        )
        logger.warning('Could not publish credential release %s: %s', release.pk, error)
        raise CredentialReleaseError(str(error)) from error

    release.state = CredentialRelease.STATE_PUBLISHED
    release.error = ''
    release.save(update_fields=['state', 'error', 'updated'])
    _record_task(
        release,
        'publish',
        CredentialReleaseTask.STATUS_SUCCEEDED,
        f'Published candidate {release.candidate_version}',
    )
    return release


def activate_credential_release(release: CredentialRelease) -> CredentialRelease:
    """
    Replace the old token with the candidate, keeping the old one read-only.

    The token update and the retirement row are one transaction. If anything
    fails, the old token stays active and the same candidate can be retried.
    """
    if release.state == CredentialRelease.STATE_ACTIVE:
        return release
    if release.state != CredentialRelease.STATE_PUBLISHED:
        publish_credential_release(release)

    try:
        with transaction.atomic():
            current = Token.objects.filter(user=release.user).first()
            previous_key = current.key if current else release.previous_token
            read_only_until = timezone.now() + _read_only_grace()

            if previous_key:
                RetiredApiToken.objects.update_or_create(
                    key=previous_key,
                    defaults={
                        'user': release.user,
                        'release': release,
                        'read_only_until': read_only_until,
                    },
                )

            if current is None:
                Token.objects.create(user=release.user, key=release.candidate_token)
            else:
                current.key = release.candidate_token
                current.save(update_fields=['key'])

            release.previous_token = previous_key
            release.read_only_until = read_only_until if previous_key else None
            release.state = CredentialRelease.STATE_ACTIVE
            release.error = ''
            release.save(
                update_fields=[
                    'previous_token',
                    'read_only_until',
                    'state',
                    'error',
                    'updated',
                ]
            )
            _record_task(
                release,
                'activate',
                CredentialReleaseTask.STATUS_SUCCEEDED,
                f'Activated candidate {release.candidate_version}',
            )
    except Exception as error:
        release.state = CredentialRelease.STATE_FAILED
        release.error = str(error)
        release.save(update_fields=['state', 'error', 'updated'])
        _record_task(
            release,
            'activate',
            CredentialReleaseTask.STATUS_FAILED,
            str(error),
        )
        logger.warning('Could not activate credential release %s: %s', release.pk, error)
        raise CredentialReleaseError(str(error)) from error

    return release


def retry_credential_release(release: CredentialRelease) -> CredentialRelease:
    """
    Retry a release from where it stopped, with the same candidate version
    """
    if release.state == CredentialRelease.STATE_ACTIVE:
        return release
    publish_credential_release(release)
    return activate_credential_release(release)


def rotate_credential(
    user,
    service: str = 'api',
    version: str | None = None,
) -> Token:
    """
    Rotate a user's API token through a recoverable release and return the new token
    """
    release = start_or_resume_release(user, service=service, version=version)
    retry_credential_release(release)
    return Token.objects.get(user=user)


def retire_expired_api_tokens() -> int:
    """
    Remove old credentials whose read-only grace period has ended
    """
    deleted, _ = RetiredApiToken.objects.filter(read_only_until__lte=timezone.now()).delete()
    return deleted
