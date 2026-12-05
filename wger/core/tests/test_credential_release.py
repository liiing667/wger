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
from datetime import timedelta
from io import StringIO
from unittest import mock

# Django
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

# Third Party
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

# wger
from wger.core.credential_release import (
    CredentialReleaseError,
    activate_credential_release,
    latest_credential_release,
    open_credential_release,
    publish_credential_release,
    retry_credential_release,
    rotate_credential,
    start_or_resume_release,
)
from wger.core.models import (
    CredentialRelease,
    CredentialReleaseTask,
    RetiredApiToken,
)
from wger.core.tests.base_testcase import WgerTestCase
from wger.utils.api_token import create_token


class CredentialReleaseTestCase(WgerTestCase):
    """
    Recoverable API key rotation with a candidate release and read-only grace
    """

    def setUp(self):
        super().setUp()
        self.user = User.objects.get(username='test')
        self.old_token = Token.objects.get(user=self.user)

    def test_failed_publish_keeps_the_old_key_and_reuses_the_candidate(self):
        """
        A downstream timeout leaves the old key active and the same candidate
        is used again on the next attempt
        """
        with mock.patch(
            'wger.core.credential_release.publish_credential',
            side_effect=RuntimeError('downstream timeout'),
        ):
            with self.assertRaises(CredentialReleaseError):
                create_token(self.user, force_new=True)

        self.old_token.refresh_from_db()
        self.assertEqual(Token.objects.get(user=self.user).key, self.old_token.key)

        release = CredentialRelease.objects.get(user=self.user)
        candidate = release.candidate_token
        version = release.candidate_version
        self.assertEqual(release.state, CredentialRelease.STATE_FAILED)

        with mock.patch(
            'wger.core.credential_release.publish_credential',
            side_effect=RuntimeError('downstream timeout'),
        ):
            with self.assertRaises(CredentialReleaseError):
                retry_credential_release(release)

        release.refresh_from_db()
        self.assertEqual(release.candidate_token, candidate)
        self.assertEqual(release.candidate_version, version)
        self.assertEqual(CredentialRelease.objects.filter(user=self.user).count(), 1)

        retry_credential_release(release)
        release.refresh_from_db()

        self.assertEqual(release.state, CredentialRelease.STATE_ACTIVE)
        self.assertEqual(release.active_version, version)
        self.assertNotEqual(Token.objects.get(user=self.user).key, self.old_token.key)

    def test_failed_generation_does_not_touch_the_old_key(self):
        """
        If no candidate can be generated, the current token is still the only one
        """
        with mock.patch(
            'wger.core.credential_release.Token.generate_key',
            side_effect=RuntimeError('generation timed out'),
        ):
            with self.assertRaises(RuntimeError):
                create_token(self.user, force_new=True)

        self.old_token.refresh_from_db()
        self.assertEqual(Token.objects.get(user=self.user).key, self.old_token.key)
        self.assertFalse(CredentialRelease.objects.filter(user=self.user).exists())

    def test_failed_activation_rolls_back_the_token_update(self):
        """
        An error while writing the new key leaves the old key and no retirement row
        """
        release = start_or_resume_release(self.user)
        publish_credential_release(release)

        with mock.patch.object(Token, 'save', side_effect=RuntimeError('write failed')):
            with self.assertRaises(CredentialReleaseError):
                activate_credential_release(release)

        self.old_token.refresh_from_db()
        self.assertEqual(Token.objects.get(user=self.user).key, self.old_token.key)
        self.assertFalse(RetiredApiToken.objects.filter(user=self.user).exists())
        release.refresh_from_db()
        self.assertEqual(release.state, CredentialRelease.STATE_FAILED)

    def test_old_key_is_read_only_during_the_grace_period(self):
        """
        The replaced token can read until the grace period ends, but cannot write
        """
        rotate_credential(self.user)
        release = latest_credential_release(self.user)
        old_key = release.previous_token
        new_key = Token.objects.get(user=self.user).key
        self.assertNotEqual(old_key, new_key)

        client = APIClient()
        read = client.get(
            reverse('userprofile'),
            HTTP_AUTHORIZATION=f'Token {old_key}',
        )
        self.assertEqual(read.status_code, 200, read.content)

        write = client.patch(
            reverse('userprofile'),
            {'weight_unit': 'lb'},
            format='json',
            HTTP_AUTHORIZATION=f'Token {old_key}',
        )
        self.assertEqual(write.status_code, 403, write.content)

        write_new = client.patch(
            reverse('userprofile'),
            {'weight_unit': 'lb'},
            format='json',
            HTTP_AUTHORIZATION=f'Token {new_key}',
        )
        self.assertEqual(write_new.status_code, 200, write_new.content)

    def test_expired_old_key_is_rejected(self):
        """
        The retired token stops authenticating once its grace period has passed
        """
        rotate_credential(self.user)
        release = latest_credential_release(self.user)
        RetiredApiToken.objects.filter(release=release).update(
            read_only_until=timezone.now() - timedelta(seconds=1)
        )

        client = APIClient()
        response = client.get(
            reverse('userprofile'),
            HTTP_AUTHORIZATION=f'Token {release.previous_token}',
        )
        self.assertIn(response.status_code, (401, 403), response.content)

    @override_settings(CREDENTIAL_RELEASE_READ_ONLY_GRACE=60)
    def test_grace_period_comes_from_the_setting(self):
        rotate_credential(self.user)
        release = latest_credential_release(self.user)
        self.assertLessEqual(
            release.read_only_until,
            timezone.now() + timedelta(seconds=61),
        )

    def test_pending_release_keeps_the_same_candidate_version(self):
        """
        Starting the release twice while it is pending is a retry, not a new version
        """
        first = start_or_resume_release(self.user)
        second = start_or_resume_release(self.user)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.candidate_token, second.candidate_token)
        self.assertEqual(first.candidate_version, second.candidate_version)

    def test_task_record_lists_the_release_steps(self):
        rotate_credential(self.user)
        release = latest_credential_release(self.user)

        tasks = list(release.tasks.values_list('step', 'status'))
        self.assertEqual(
            tasks,
            [
                ('candidate', CredentialReleaseTask.STATUS_SUCCEEDED),
                ('publish', CredentialReleaseTask.STATUS_SUCCEEDED),
                ('activate', CredentialReleaseTask.STATUS_SUCCEEDED),
            ],
        )

    def test_token_page_shows_the_active_version_and_task_record(self):
        rotate_credential(self.user)
        release = latest_credential_release(self.user)
        self.user_login(self.user.username)

        response = self.client.get(reverse('core:user:api-key'))

        self.assertContains(response, release.active_version)
        self.assertContains(response, 'Activated candidate')
        self.assertContains(response, 'Sync credential release')

    def test_retire_expired_api_tokens_removes_only_expired_rows(self):
        rotate_credential(self.user)
        release = latest_credential_release(self.user)
        expired = RetiredApiToken.objects.get(release=release)
        RetiredApiToken.objects.filter(pk=expired.pk).update(
            read_only_until=timezone.now() - timedelta(seconds=1)
        )

        from wger.core.credential_release import retire_expired_api_tokens

        retire_expired_api_tokens()
        self.assertFalse(RetiredApiToken.objects.filter(pk=expired.pk).exists())

    def test_rotate_command_resumes_the_same_candidate(self):
        out = StringIO()
        err = StringIO()

        with mock.patch(
            'wger.core.credential_release.publish_credential',
            side_effect=RuntimeError('downstream timeout'),
        ):
            with self.assertRaises(Exception):
                call_command(
                    'rotate-sync-credentials',
                    '--user',
                    self.user.username,
                    stdout=out,
                    stderr=err,
                )

        release = open_credential_release(self.user)
        candidate = release.candidate_token

        call_command(
            'rotate-sync-credentials',
            '--user',
            self.user.username,
            stdout=out,
            stderr=err,
        )
        release.refresh_from_db()

        self.assertEqual(release.candidate_token, candidate)
        self.assertEqual(release.state, CredentialRelease.STATE_ACTIVE)
        self.assertIn('activated candidate', out.getvalue())
