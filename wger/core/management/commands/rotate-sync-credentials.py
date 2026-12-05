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

# Django
from django.contrib.auth.models import User
from django.core.management.base import (
    BaseCommand,
    CommandError,
)

# wger
from wger.core.credential_release import (
    CredentialReleaseError,
    retry_credential_release,
    start_or_resume_release,
)


class Command(BaseCommand):
    """
    Rotate sync credentials through recoverable candidate releases.

    A failed downstream publish leaves the current credential active. Running
    the command again resumes the same candidate version for every user.
    """

    help = (
        'Rotate the API credentials of one or more users. The candidate is kept '
        'when a step fails, so a retry uses the same version and the old key '
        'stays valid for read requests during the grace period.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--user',
            action='append',
            dest='users',
            default=[],
            help='Username to rotate. Repeat for a batch.',
        )
        parser.add_argument(
            '--all',
            action='store_true',
            dest='all_users',
            default=False,
            help='Rotate every active user instead of naming them explicitly.',
        )
        parser.add_argument(
            '--service',
            default='api',
            help='Downstream service of the release (default: api).',
        )
        parser.add_argument(
            '--version',
            default=None,
            help='Candidate version. Only used when a new release is created.',
        )

    def handle(self, *args, **options):
        usernames = options['users']
        if usernames:
            users = list(User.objects.filter(username__in=usernames))
            missing = sorted(set(usernames) - {user.username for user in users})
            if missing:
                raise CommandError(f'Unknown user(s): {", ".join(missing)}')
        elif options['all_users']:
            users = list(User.objects.filter(is_active=True))
        else:
            raise CommandError('Pass --user or --all to choose the accounts to rotate')

        failures = []
        for user in users:
            release = start_or_resume_release(
                user,
                service=options['service'],
                version=options['version'],
            )
            try:
                retry_credential_release(release)
            except CredentialReleaseError as error:
                failures.append((user.username, release.candidate_version, str(error)))
                self.stderr.write(
                    self.style.WARNING(
                        f'{user.username}: candidate {release.candidate_version} '
                        f'still pending ({error})'
                    )
                )
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        f'{user.username}: activated candidate {release.candidate_version}'
                    )
                )

        if failures:
            raise CommandError(f'{len(failures)} credential release(s) still pending')
