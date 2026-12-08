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
# You should have received a copy of the GNU Affero General Public License
# along with Workout Manager.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
from unittest.mock import patch

# Django
from django.core.files import File
from django.db import OperationalError
from django.db.models.query import QuerySet

# Third Party
from rest_framework import status

# wger
from wger.core.tests.api_base_test import ApiBaseTestCase
from wger.core.tests.base_testcase import BaseTestCase, WgerTestCase
from wger.exercises.models import (
    Exercise,
    ExerciseImage,
    ExerciseMerge,
    ExerciseVideo,
    Translation,
)
from wger.manager.models import WorkoutLog
from wger.manager.models.slot_entry import SlotEntry


class ExerciseMergeTestCase(WgerTestCase):
    """Exercise merges describe conflicts first and preserve both sides."""

    source_pk = 1
    replacement_pk = 2

    def _set_up_conflicting_merge(self):
        source = Exercise.objects.get(pk=self.source_pk)
        replacement = Exercise.objects.get(pk=self.replacement_pk)

        source.license_author = 'Source Author'
        source.save(update_fields=['license_author'])
        replacement.license_author = 'Target Author'
        replacement.save(update_fields=['license_author'])

        Translation.objects.filter(pk=1).update(
            description_source='Same language source description',
            license_author='Source Description Author',
        )
        Translation.objects.filter(pk=2).update(
            description_source='Same language target description',
            license_author='Target Description Author',
        )
        ExerciseImage.objects.filter(pk=3).update(is_main=True)
        return source, replacement

    def _write_media_files(self, exercise):
        for image in exercise.exerciseimage_set.all():
            if not image.image.name:
                continue
            with open('wger/exercises/tests/protestschwein.jpg', 'rb') as raw:
                image.image.storage.save(image.image.name, File(raw))
        for video in exercise.exercisevideo_set.all():
            if not video.video.name:
                continue
            with open('wger/exercises/tests/protestschwein.jpg', 'rb') as raw:
                video.video.storage.save(video.video.name, File(raw))

    def test_preview_keeps_both_sides_and_explains_conflicts(self):
        """A preview reports the conflicts without changing either exercise."""
        source, replacement = self._set_up_conflicting_merge()
        before = {
            'source_translations': source.translations.count(),
            'replacement_translations': replacement.translations.count(),
            'source_images': source.exerciseimage_set.count(),
            'replacement_images': replacement.exerciseimage_set.count(),
            'source_logs': WorkoutLog.objects.filter(exercise=source).count(),
            'replacement_logs': WorkoutLog.objects.filter(exercise=replacement).count(),
        }

        plan = source.merge_preview(
            replace_by=str(replacement.uuid),
            transfer_media=True,
            transfer_translations=True,
        )

        self.assertTrue(Exercise.objects.filter(pk=self.source_pk).exists())
        self.assertEqual(
            source.translations.get(language_id=2).description_source,
            'Same language source description',
        )
        self.assertEqual(
            WorkoutLog.objects.filter(exercise=source).count(),
            before['source_logs'],
        )
        self.assertEqual(
            source.exerciseimage_set.count(),
            before['source_images'],
        )
        self.assertFalse(ExerciseMerge.objects.exists())

        conflict_types = {conflict['type'] for conflict in plan['conflicts']}
        self.assertIn('description', conflict_types)
        self.assertIn('attribution', conflict_types)
        self.assertIn('main_image', conflict_types)
        self.assertIn('training_references', conflict_types)
        self.assertTrue(plan['main_image']['conflict'])
        self.assertEqual(
            plan['references']['source']['workout_logs'],
            before['source_logs'],
        )

    def test_merge_preserves_same_language_content_authors_and_one_main_image(self):
        """Applying the merge keeps both descriptions, authors and one main image."""
        source, replacement = self._set_up_conflicting_merge()
        self._write_media_files(source)
        self._write_media_files(replacement)

        replacement_main_uuid = str(replacement.exerciseimage_set.get(pk=3).uuid)
        target_translation = Translation.objects.get(pk=2)
        target_translation.refresh_from_db()
        source_description = Translation.objects.get(pk=1).description_source
        target_description = target_translation.description_source

        source.delete(
            replace_by=str(replacement.uuid),
            transfer_media=True,
            transfer_translations=True,
        )

        self.assertFalse(Exercise.objects.filter(pk=self.source_pk).exists())
        self.assertTrue(Exercise.objects.filter(pk=self.replacement_pk).exists())

        merged_translation = Translation.objects.get(pk=2)
        self.assertIn(target_description, merged_translation.description_source)
        self.assertIn(source_description, merged_translation.description_source)
        self.assertIn('Target Description Author', merged_translation.license_author)
        self.assertIn('Source Description Author', merged_translation.license_author)

        replacement.refresh_from_db()
        self.assertIn('Target Author', replacement.license_author)
        self.assertIn('Source Author', replacement.license_author)

        images = list(replacement.exerciseimage_set.all())
        self.assertEqual(len(images), 3)
        main_images = [image for image in images if image.is_main]
        self.assertEqual(len(main_images), 1)
        self.assertEqual(str(main_images[0].uuid), replacement_main_uuid)
        self.assertTrue(
            replacement.exerciseimage_set.filter(
                image__startswith=f'exercise-images/{replacement.id}/'
            ).exists()
        )

        self.assertEqual(WorkoutLog.objects.filter(exercise=replacement).count(), 5)
        self.assertEqual(SlotEntry.objects.filter(exercise=replacement).count(), 2)

        job = ExerciseMerge.objects.get(source_uuid=source.uuid)
        self.assertEqual(job.status, ExerciseMerge.STATUS_COMPLETED)

    def test_failed_media_path_update_keeps_old_reference_readable_and_resumes(self):
        """A rejected path update leaves the old file readable and can be resumed."""
        source = Exercise.objects.get(pk=self.source_pk)
        replacement = Exercise.objects.get(pk=self.replacement_pk)

        ExerciseImage.objects.filter(exercise=source).delete()
        ExerciseImage.objects.filter(exercise=replacement).delete()
        ExerciseVideo.objects.filter(exercise=source).delete()
        ExerciseVideo.objects.filter(exercise=replacement).delete()

        source_image = ExerciseImage(exercise=source)
        with open('wger/exercises/tests/protestschwein.jpg', 'rb') as raw:
            source_image.image.save('protestschwein.jpg', File(raw))
        source_image.save()

        replacement_image = ExerciseImage(exercise=replacement)
        with open('wger/exercises/tests/protestschwein.jpg', 'rb') as raw:
            replacement_image.image.save('wildschwein.jpg', File(raw))
        replacement_image.save()

        old_name = source_image.image.name
        storage = source_image.image.storage
        self.assertTrue(storage.exists(old_name))
        source_uuid = source.uuid
        replacement_uuid = replacement.uuid

        original_update = QuerySet.update

        def reject_media_path(queryset, **kwargs):
            if 'image' in kwargs and kwargs['image'] != old_name:
                raise OperationalError('path update rejected')
            return original_update(queryset, **kwargs)

        with patch.object(QuerySet, 'update', reject_media_path):
            source.delete(
                replace_by=str(replacement.uuid),
                transfer_media=True,
                transfer_translations=True,
            )

        self.assertFalse(Exercise.objects.filter(uuid=source_uuid).exists())
        self.assertTrue(Exercise.objects.filter(uuid=replacement_uuid).exists())
        self.assertEqual(WorkoutLog.objects.filter(exercise=replacement).count(), 5)
        self.assertEqual(SlotEntry.objects.filter(exercise=replacement).count(), 2)

        source_image.refresh_from_db()
        self.assertEqual(source_image.image.name, old_name)
        self.assertTrue(storage.exists(old_name))
        self.assertTrue(storage.open(old_name).read() is not None)

        job = ExerciseMerge.objects.get(source_uuid=source_uuid)
        self.assertEqual(job.status, ExerciseMerge.STATUS_MEDIA_PENDING)
        pending_move = job.plan['media']['moves'][0]
        self.assertEqual(pending_move['status'], 'failed')
        self.assertIn('path update rejected', pending_move['error'])

        job.resume()
        job.refresh_from_db()

        source_image.refresh_from_db()
        new_name = source_image.image.name
        self.assertIn(f'exercise-images/{replacement.id}/', new_name)
        self.assertTrue(storage.exists(new_name))
        self.assertFalse(storage.exists(old_name))
        self.assertEqual(job.status, ExerciseMerge.STATUS_COMPLETED)

        logs_before = WorkoutLog.objects.filter(exercise=replacement).count()
        job.resume()
        self.assertEqual(
            WorkoutLog.objects.filter(exercise=replacement).count(),
            logs_before,
        )

    def test_repeating_the_delete_does_not_lose_content(self):
        """Calling the merge again after completion resumes without deleting data."""
        source, replacement = self._set_up_conflicting_merge()
        self._write_media_files(source)
        self._write_media_files(replacement)

        source.delete(
            replace_by=str(replacement.uuid),
            transfer_media=True,
            transfer_translations=True,
        )
        merged_translation = Translation.objects.get(pk=2)
        description = merged_translation.description_source
        logs = WorkoutLog.objects.filter(exercise=replacement).count()

        source.delete(
            replace_by=str(replacement.uuid),
            transfer_media=True,
            transfer_translations=True,
        )

        merged_translation.refresh_from_db()
        self.assertEqual(merged_translation.description_source, description)
        self.assertEqual(
            WorkoutLog.objects.filter(exercise=replacement).count(),
            logs,
        )


class ExerciseMergeApiTestCase(BaseTestCase, ApiBaseTestCase):
    """The exercise API exposes a preview and a resumable merge record."""

    source_pk = 1
    replacement_uuid = 'ae3328ba-9a35-4731-bc23-5da50720c5aa'

    def test_delete_preview_does_not_change_data(self):
        self.authenticate('admin')
        ExerciseImage.objects.filter(pk=3).update(is_main=True)
        response = self.client.delete(
            f'/api/v2/exercise/{self.source_pk}/'
            f'?replaced_by={self.replacement_uuid}'
            '&transfer_media&transfer_translations&preview'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['main_image']['conflict'], True)
        self.assertTrue(Exercise.objects.filter(pk=self.source_pk).exists())

    def test_merge_preview_action(self):
        self.authenticate('admin')
        response = self.client.get(
            f'/api/v2/exercise/{self.source_pk}/merge-preview/'
            f'?replaced_by={self.replacement_uuid}'
            '&transfer_media&transfer_translations'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('conflicts', response.data)
        self.assertTrue(Exercise.objects.filter(pk=self.source_pk).exists())

    def test_merge_action_returns_resumable_job(self):
        self.authenticate('admin')
        response = self.client.post(
            f'/api/v2/exercise/{self.source_pk}/merge/',
            data={
                'replaced_by': self.replacement_uuid,
                'transfer_media': True,
                'transfer_translations': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Exercise.objects.filter(pk=self.source_pk).exists())
        self.assertTrue(
            ExerciseMerge.objects.filter(source_uuid=response.data['source_uuid']).exists()
        )
