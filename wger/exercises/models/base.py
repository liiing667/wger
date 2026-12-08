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
import datetime
import uuid
from typing import (
    List,
    Optional,
)

# Django
from django.core.checks import Warning
from django.db import (
    OperationalError,
    ProgrammingError,
    models,
    transaction,
)
from django.urls import reverse
from django.utils.translation import get_language

# Third Party
from simple_history.models import HistoricalRecords

# wger
from wger.core.models import Language
from wger.exercises.managers import (
    ExerciseManagerAll,
    ExerciseManagerNoTranslations,
    ExerciseManagerTranslations,
)
from wger.utils.cache import reset_exercise_api_cache
from wger.utils.constants import ENGLISH_SHORT_NAME
from wger.utils.models import (
    AbstractHistoryMixin,
    AbstractLicenseModel,
    collect_models_author_history,
)

# Local
from .category import ExerciseCategory
from .equipment import Equipment
from .muscle import Muscle


def _relocate_media_files(job) -> None:
    """Move and verify the files recorded in an exercise merge."""
    # wger
    from wger.exercises.merge import relocate_media_moves

    relocate_media_moves(job)


class Exercise(AbstractLicenseModel, AbstractHistoryMixin, models.Model):
    """
    Model for an exercise base
    """

    objects = ExerciseManagerAll()
    no_translations = ExerciseManagerNoTranslations()
    with_translations = ExerciseManagerTranslations()
    """
    Custom Query Manager
    """

    uuid = models.UUIDField(
        default=uuid.uuid4,
        editable=False,
        unique=True,
        verbose_name='UUID',
    )
    """Globally unique ID, to identify the base across installations"""

    category = models.ForeignKey(
        ExerciseCategory,
        verbose_name='Category',
        on_delete=models.CASCADE,
    )

    muscles = models.ManyToManyField(
        Muscle,
        blank=True,
        verbose_name='Primary muscles',
    )
    """Main muscles trained by the exercise"""

    muscles_secondary = models.ManyToManyField(
        Muscle,
        verbose_name='Secondary muscles',
        related_name='secondary_muscles_base',
        blank=True,
    )
    """Secondary muscles trained by the exercise"""

    equipment = models.ManyToManyField(
        Equipment,
        verbose_name='Equipment',
        blank=True,
    )
    """Equipment needed by this exercise"""

    variation_group = models.UUIDField(
        verbose_name='Variation group',
        null=True,
        blank=True,
        db_index=True,
    )
    """Exercises with the same variation_group UUID belong together"""

    created = models.DateTimeField(
        'Creation date',
        auto_now_add=True,
    )
    """The submission datetime"""

    last_update = models.DateTimeField(
        'last update',
        auto_now=True,
    )
    """Datetime of last modification"""

    history = HistoricalRecords()
    """Edit history"""

    def __str__(self):
        """
        Return a more human-readable representation
        """
        return f'exercise {self.uuid} ({self.get_translation()})'

    def get_absolute_url(self):
        """
        Returns the canonical URL to view an exercise
        """
        return reverse('exercise:exercise:view', kwargs={'pk': self.id})

    @classmethod
    def check(cls, **kwargs):
        errors = super().check(**kwargs)

        try:
            no_translations = cls.no_translations.all().count()
            if no_translations:
                errors.append(
                    Warning(
                        'exercises without translations',
                        hint=f'There are {no_translations} exercises without translations, this '
                        'will cause problems! You can output or delete them with "python manage.py '
                        'exercises-health-check --help"',
                        id='wger.W002',
                    )
                )
        except (OperationalError, ProgrammingError):
            # This check runs before the migrations that rename the table "exercise"
            # to "translations" so if there are any errors, just ignore them
            pass

        return errors

    #
    # Own methods
    #

    @property
    def total_authors_history(self):
        """
        All authors history related to the BaseExercise.
        """
        collect_for_models = [
            *self.translations.all(),
            *self.exercisevideo_set.all(),
            *self.exerciseimage_set.all(),
        ]
        return self.author_history.union(collect_models_author_history(collect_for_models))

    @property
    def last_update_global(self):
        """
        The latest update datetime of all exercises, videos and images.
        """
        return max(
            self.last_update,
            *[image.last_update for image in self.exerciseimage_set.all()],
            *[video.last_update for video in self.exercisevideo_set.all()],
            *[translation.last_update for translation in self.translations.all()],
            datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc),
        )

    @property
    def main_image(self):
        """
        Return the main image for the exercise or None if nothing is found
        """
        return self.exerciseimage_set.all().filter(is_main=True).first()

    @property
    def languages(self) -> List[Language]:
        """
        Returns the languages from the exercises that use this base
        """
        return [exercise.language for exercise in self.translations.all()]

    @property
    def base_variations(self):
        """
        Returns the variations of this exercise base, excluding itself
        """
        if not self.variation_group:
            return []
        return Exercise.objects.filter(variation_group=self.variation_group).exclude(id=self.id)

    def get_translation(self, language: Optional[str] = None):
        """
        Returns the exercise for the given language. If the language is not
        available, return the English translation.

        Note that as a fallback, if no English translation is found, the
        first available one is returned. While this is kind of wrong, it won't
        happen in our dataset, but it is possible that some local installations
        have deleted the English translation or similar
        """
        # wger
        from wger.exercises.models import Translation

        language = language or get_language()

        try:
            translation = self.translations.get(language__short_name=language)
        except Translation.DoesNotExist:
            try:
                translation = self.translations.get(language__short_name=ENGLISH_SHORT_NAME)
            except Translation.DoesNotExist:
                translation = self.translations.first()
        except Translation.MultipleObjectsReturned:
            translation = self.translations.filter(language__short_name=language).first()

        return translation

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)

        reset_exercise_api_cache(self.uuid)

    def _resolve_replacement(self, replace_by):
        """Return the exercise base that should receive this exercise's content."""
        if hasattr(replace_by, 'uuid'):
            replace_by = str(replace_by.uuid)
        if not replace_by or str(replace_by) == str(self.uuid):
            return None
        try:
            return Exercise.objects.get(uuid=replace_by)
        except Exercise.DoesNotExist:
            return None

    def merge_preview(
        self,
        replace_by: str = None,
        transfer_media: bool = False,
        transfer_translations: bool = False,
        replacement=None,
    ) -> dict:
        """Describe the merge and its conflicts without changing either side."""
        # wger
        from wger.exercises.merge import build_merge_plan

        if replace_by is None:
            replace_by = replacement
        replacement = self._resolve_replacement(replace_by)
        if replacement is None:
            return {
                'source': {
                    'pk': self.pk,
                    'uuid': str(self.uuid),
                    'name': self.get_translation().name if self.get_translation() else '',
                },
                'replacement': None,
                'conflicts': [],
                'transfer_media': transfer_media,
                'transfer_translations': transfer_translations,
            }
        return build_merge_plan(
            self,
            replacement,
            transfer_media=transfer_media,
            transfer_translations=transfer_translations,
        )

    def preview_merge(self, replace_by=None, **kwargs) -> dict:
        """Alias for :meth:`merge_preview`."""
        return self.merge_preview(replace_by=replace_by, **kwargs)

    def merge(
        self,
        replace_by=None,
        transfer_media: bool = False,
        transfer_translations: bool = False,
        preview: bool = False,
        replacement=None,
    ):
        """Merge this exercise into another one, optionally returning the plan."""
        if replace_by is None:
            replace_by = replacement
        if preview:
            return self.merge_preview(
                replace_by=replace_by,
                transfer_media=transfer_media,
                transfer_translations=transfer_translations,
            )
        return self.delete(
            replace_by=replace_by,
            transfer_media=transfer_media,
            transfer_translations=transfer_translations,
        )

    def delete(
        self,
        using=None,
        keep_parents=False,
        replace_by: str = None,
        transfer_media: bool = False,
        transfer_translations: bool = False,
        preview: bool = False,
        dry_run: bool = False,
        confirm: bool = True,
    ):
        """
        Save entry to deletion log and optionally replace references in
        workout logs and routines before deleting.

        With ``preview`` set, return the merge plan and keep both sides
        unchanged.

        A merge records a persistent job before it changes any row. The job is
        resumed if the source still exists, and only the media files are moved
        after the database commit. A failed path update leaves the old,
        readable file in place.
        """
        if preview or dry_run or not confirm:
            return self.merge_preview(
                replace_by=replace_by,
                transfer_media=transfer_media,
                transfer_translations=transfer_translations,
            )

        # wger
        from wger.exercises.merge import (
            build_merge_plan,
            merge_exercise_attribution,
            merge_translations,
            transfer_media as transfer_media_content,
        )
        from wger.exercises.models import DeletionLog, ExerciseMerge
        from wger.manager.helpers import reset_routine_cache
        from wger.manager.models import (
            Routine,
            WorkoutLog,
        )
        from wger.manager.models.slot_entry import SlotEntry

        replacement = self._resolve_replacement(replace_by)
        replace_by = str(replacement.uuid) if replacement is not None else None

        existing_job = ExerciseMerge.objects.filter(source_uuid=self.uuid).first()
        if existing_job is not None and not Exercise.objects.filter(pk=self.pk).exists():
            existing_job.resume()
            return (0, {})

        if replacement is None:
            existing_job = None

        plan = None
        job = None
        if replacement is not None:
            plan = build_merge_plan(
                self,
                replacement,
                transfer_media=transfer_media,
                transfer_translations=transfer_translations,
            )
            job, _ = ExerciseMerge.objects.update_or_create(
                source_uuid=self.uuid,
                defaults={
                    'replacement_uuid': replacement.uuid,
                    'status': ExerciseMerge.STATUS_IN_PROGRESS,
                    'transfer_media': transfer_media,
                    'transfer_translations': transfer_translations,
                    'plan': plan,
                    'error': '',
                },
            )
            job.plan = plan

        try:
            # Wrap everything in a single transaction so the deletion-log entry,
            # the reference repointing and the delete itself are all-or-nothing.
            # Otherwise a failing delete would leave the exercise behind with its
            # references already moved to the replacement.
            with transaction.atomic():
                DeletionLog.objects.update_or_create(
                    uuid=self.uuid,
                    defaults={
                        'model_type': DeletionLog.MODEL_EXERCISE,
                        'comment': (f'Exercise base of {self.get_translation(ENGLISH_SHORT_NAME)}'),
                        'replaced_by': replace_by,
                    },
                )

                # Replace references in workout logs and routines before deleting,
                # so that user data is not lost on this instance
                if replacement:
                    # Repointing the references with a bulk .update() bypasses the
                    # signals that keep the routine caches fresh. Collect the
                    # affected ones first, then reset their caches explicitly,
                    # otherwise the cached routine structure keeps pointing at this
                    # now-deleted exercise.
                    routine_ids = set(
                        SlotEntry.objects.filter(exercise=self).values_list(
                            'slot__day__routine_id', flat=True
                        )
                    )
                    routine_ids.update(
                        WorkoutLog.objects.filter(exercise=self).values_list(
                            'routine_id', flat=True
                        )
                    )
                    routine_ids.discard(None)

                    SlotEntry.objects.filter(exercise=self).update(exercise=replacement)
                    WorkoutLog.objects.filter(exercise=self).update(exercise=replacement)

                    for routine in Routine.objects.filter(id__in=routine_ids):
                        reset_routine_cache(routine)

                    merge_exercise_attribution(self, replacement, plan)
                    merge_translations(self, replacement, plan)
                    transfer_media_content(self, replacement, plan)
                    if job is not None:
                        job.plan = plan
                        job.save(update_fields=['plan', 'updated'])

                reset_exercise_api_cache(str(self.uuid))
                if replacement:
                    reset_exercise_api_cache(str(replacement.uuid))

                result = super().delete(using, keep_parents)

            if job is not None:
                plan = job.plan
                job.status = ExerciseMerge.STATUS_MERGED
                job.error = ''
                job.save(update_fields=['plan', 'status', 'error', 'updated'])

                moves = plan.get('media', {}).get('moves', [])
                if moves:
                    try:
                        _relocate_media_files(job)
                    except Exception as error:
                        job.status = ExerciseMerge.STATUS_MEDIA_PENDING
                        job.error = str(error)
                        job.save(update_fields=['plan', 'status', 'error', 'updated'])
                    else:
                        # wger
                        from wger.exercises.merge import media_move_finished

                        pending = [move for move in moves if not media_move_finished(move)]
                        if pending:
                            job.status = ExerciseMerge.STATUS_MEDIA_PENDING
                            job.error = '; '.join(
                                move.get('error', 'pending')
                                for move in pending
                                if move.get('error')
                            )
                        else:
                            job.status = ExerciseMerge.STATUS_COMPLETED
                            job.error = ''
                        job.save(update_fields=['plan', 'status', 'error', 'updated'])
                else:
                    job.status = ExerciseMerge.STATUS_COMPLETED
                    job.save(update_fields=['plan', 'status', 'error', 'updated'])

            return result
        except Exception as error:
            if job is not None:
                job.status = ExerciseMerge.STATUS_FAILED
                job.error = str(error)
                job.save(update_fields=['plan', 'status', 'error', 'updated'])
            raise
