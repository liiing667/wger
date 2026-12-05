from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone
import uuid


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0029_userprofile_timezone'),
    ]

    operations = [
        migrations.CreateModel(
            name='CredentialRelease',
            fields=[
                (
                    'id',
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ('service', models.CharField(default='api', editable=False, max_length=32)),
                ('candidate_version', models.CharField(editable=False, max_length=64)),
                ('candidate_token', models.CharField(editable=False, max_length=64)),
                (
                    'previous_token',
                    models.CharField(blank=True, editable=False, max_length=64),
                ),
                (
                    'read_only_until',
                    models.DateTimeField(blank=True, editable=False, null=True),
                ),
                (
                    'state',
                    models.CharField(
                        choices=[
                            ('candidate', 'Candidate'),
                            ('published', 'Published'),
                            ('active', 'Active'),
                            ('failed', 'Failed'),
                        ],
                        default='candidate',
                        editable=False,
                        max_length=16,
                    ),
                ),
                ('error', models.TextField(blank=True, editable=False)),
                (
                    'created',
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                ('updated', models.DateTimeField(auto_now=True, editable=False)),
                (
                    'user',
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='credential_releases',
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                'ordering': ['-created'],
            },
        ),
        migrations.CreateModel(
            name='CredentialReleaseTask',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                ('step', models.CharField(editable=False, max_length=32)),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('started', 'Started'),
                            ('succeeded', 'Succeeded'),
                            ('failed', 'Failed'),
                        ],
                        editable=False,
                        max_length=16,
                    ),
                ),
                ('message', models.TextField(blank=True, editable=False)),
                (
                    'created',
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                ('finished', models.DateTimeField(blank=True, editable=False, null=True)),
                (
                    'release',
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='tasks',
                        to='core.credentialrelease',
                    ),
                ),
            ],
            options={
                'ordering': ['created', 'id'],
            },
        ),
        migrations.CreateModel(
            name='RetiredApiToken',
            fields=[
                (
                    'id',
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name='ID',
                    ),
                ),
                ('key', models.CharField(editable=False, max_length=64, unique=True)),
                ('read_only_until', models.DateTimeField(editable=False)),
                (
                    'created',
                    models.DateTimeField(default=django.utils.timezone.now, editable=False),
                ),
                (
                    'release',
                    models.ForeignKey(
                        blank=True,
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='retired_tokens',
                        to='core.credentialrelease',
                    ),
                ),
                (
                    'user',
                    models.ForeignKey(
                        editable=False,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='retired_api_tokens',
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                'ordering': ['-created'],
            },
        ),
        migrations.AddConstraint(
            model_name='credentialrelease',
            constraint=models.UniqueConstraint(
                condition=models.Q(state__in=['candidate', 'published', 'failed']),
                fields=('user', 'service'),
                name='one_pending_credential_release_per_service',
            ),
        ),
    ]
