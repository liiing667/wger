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
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with wger Workout Manager.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
import datetime
from decimal import Decimal
from unittest.mock import patch

# Django
from django.contrib.auth.models import User
from django.core.cache import cache
from django.urls import reverse

# Third Party
from rest_framework import status

# wger
from wger.core.tests.base_testcase import WgerTestCase
from wger.core.tests.powersync_base_test import PowerSyncBaseTestCase
from wger.manager.models import (
    Routine,
    WorkoutCorrection,
    WorkoutLog,
    WorkoutSession,
)
from wger.manager.training_corrections import move_log_chain
from wger.utils.cache import CacheKeyMapper


class TrainingCorrectionScenarioTestCase(WgerTestCase):
    def setUp(self):
        super().setUp()
        self.user_login('admin')
        self.user = User.objects.get(username='admin')
        self.day = datetime.date(2026, 3, 1)
        self.start = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.timezone.utc)
        self.end = datetime.datetime(2026, 3, 1, 11, 0, tzinfo=datetime.timezone.utc)

        self.plan_a = Routine.objects.create(
            user=self.user,
            name='Correction plan A',
            start=self.day,
            end=datetime.date(2026, 12, 31),
        )
        self.plan_b = Routine.objects.create(
            user=self.user,
            name='Correction plan B',
            start=self.day,
            end=datetime.date(2026, 12, 31),
        )
        self.session_a = WorkoutSession.objects.create(
            user=self.user,
            routine=self.plan_a,
            datetime_start=self.start,
            datetime_end=self.end,
        )
        self.session_b = WorkoutSession.objects.create(
            user=self.user,
            routine=self.plan_b,
            datetime_start=self.start,
            datetime_end=self.end,
        )

    def create_chain(self, session=None, routine=None):
        session = session or self.session_a
        routine = routine or self.plan_a
        tail = WorkoutLog.objects.create(
            user=self.user,
            routine=routine,
            session=session,
            exercise_id=1,
            date=self.start,
            weight=Decimal('80.00'),
            repetitions=5,
            repetitions_unit_id=1,
            weight_unit_id=1,
        )
        middle = WorkoutLog.objects.create(
            user=self.user,
            routine=routine,
            session=session,
            exercise_id=1,
            date=self.start,
            weight=Decimal('90.00'),
            repetitions=5,
            repetitions_unit_id=1,
            weight_unit_id=1,
            next_log=tail,
        )
        head = WorkoutLog.objects.create(
            user=self.user,
            routine=routine,
            session=session,
            exercise_id=1,
            date=self.start,
            weight=Decimal('100.00'),
            repetitions=5,
            repetitions_unit_id=1,
            weight_unit_id=1,
            next_log=middle,
        )
        return head, middle, tail

    def stats(self, routine):
        response = self.client.get(reverse('routine-stats', kwargs={'pk': routine.pk}))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()

    def set_count(self, routine):
        return Decimal(self.stats(routine)['sets']['mesocycle']['total'])

    def volume(self, routine):
        return Decimal(self.stats(routine)['volume']['mesocycle']['total'])

    def routine_log_ids(self, routine):
        response = self.client.get(reverse('routine-logs', kwargs={'pk': routine.pk}))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return {item['id'] for group in response.json() for item in group['logs']}

    def test_conflicting_new_log_is_rejected(self):
        response = self.client.post(
            reverse('workoutlog-list'),
            data={
                'exercise': 1,
                'routine': self.plan_a.pk,
                'session': str(self.session_b.pk),
                'date': self.start.isoformat(),
                'weight': '70.00',
                'repetitions': 6,
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.content)
        self.assertFalse(
            WorkoutLog.objects.filter(routine=self.plan_a, session=self.session_b).exists()
        )

    def test_patch_repair_clears_old_and_new_summary_caches(self):
        # Stored by an older client or a raw offline write before enforcement.
        conflict = WorkoutLog(
            user=self.user,
            exercise_id=1,
            routine=self.plan_a,
            session=self.session_b,
            date=self.start,
            weight=Decimal('70.00'),
            repetitions=6,
            repetitions_unit_id=1,
            weight_unit_id=1,
        )
        WorkoutLog.objects.bulk_create([conflict])

        self.stats(self.plan_a)
        self.stats(self.plan_b)
        stats_a_key = CacheKeyMapper.routine_api_stats(self.plan_a.pk, self.user.pk)
        stats_b_key = CacheKeyMapper.routine_api_stats(self.plan_b.pk, self.user.pk)
        self.assertIsNotNone(cache.get(stats_a_key))
        self.assertIsNotNone(cache.get(stats_b_key))

        response = self.client.patch(
            reverse('workoutlog-detail', kwargs={'pk': conflict.pk}),
            data={'routine': self.plan_b.pk},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(response.json()['routine'], self.plan_b.pk)
        self.assertEqual(response.json()['session'], str(self.session_b.pk))

        self.assertIsNone(cache.get(stats_a_key))
        self.assertIsNone(cache.get(stats_b_key))
        conflict.refresh_from_db()
        self.assertEqual(conflict.routine_id, self.plan_b.pk)
        self.assertEqual(conflict.session_id, self.session_b.pk)

        self.assertEqual(self.set_count(self.plan_a), Decimal('0'))
        self.assertEqual(self.set_count(self.plan_b), Decimal('1'))
        self.assertEqual(self.volume(self.plan_b), Decimal('420.00'))
        self.assertEqual(self.routine_log_ids(self.plan_a), set())
        self.assertEqual(self.routine_log_ids(self.plan_b), {str(conflict.pk)})

        correction = WorkoutCorrection.objects.get(subject_id=conflict.pk)
        self.assertEqual(correction.kind, WorkoutCorrection.Kind.MOVE_CHAIN)
        self.assertEqual(correction.summary['chain_before'][0]['weight'], '70.00')
        self.assertEqual(correction.summary['chain_after'][0]['routine_id'], self.plan_b.pk)

        response = self.client.get(reverse('workout-correction-list'))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertTrue(
            any(item['id'] == str(correction.pk) for item in response.json()['results'])
        )

    def test_move_chain_delete_last_and_reload_keep_both_summaries_consistent(self):
        head, middle, tail = self.create_chain()
        unrelated = WorkoutLog.objects.create(
            user=self.user,
            routine=self.plan_a,
            session=self.session_a,
            exercise_id=2,
            date=self.start,
            weight=Decimal('40.00'),
            repetitions=8,
            repetitions_unit_id=1,
            weight_unit_id=1,
        )

        self.stats(self.plan_a)
        self.stats(self.plan_b)

        move_response = self.client.post(
            reverse('workoutlog-move-group', kwargs={'pk': head.pk}),
            data={
                'routine': self.plan_b.pk,
                'session': str(self.session_b.pk),
                'reason': 'Moved drop group to the corrected plan',
            },
            content_type='application/json',
        )
        self.assertEqual(move_response.status_code, status.HTTP_200_OK, move_response.content)
        moved_ids = [item['id'] for item in move_response.json()['chain']]
        self.assertEqual(moved_ids, [str(head.pk), str(middle.pk), str(tail.pk)])
        self.assertEqual(
            move_response.json()['correction']['reason'],
            'Moved drop group to the corrected plan',
        )

        for log in (head, middle, tail):
            log.refresh_from_db()
            self.assertEqual(log.routine_id, self.plan_b.pk)
            self.assertEqual(log.session_id, self.session_b.pk)
        self.assertEqual(head.next_log_id, middle.pk)
        self.assertEqual(middle.next_log_id, tail.pk)

        chain_response = self.client.get(reverse('workoutlog-chain', kwargs={'pk': middle.pk}))
        self.assertEqual(chain_response.status_code, status.HTTP_200_OK, chain_response.content)
        self.assertEqual(
            [item['id'] for item in chain_response.json()],
            [str(head.pk), str(middle.pk), str(tail.pk)],
        )

        self.assertEqual(self.set_count(self.plan_a), Decimal('1'))
        self.assertEqual(self.volume(self.plan_a), Decimal('320.00'))
        self.assertEqual(self.routine_log_ids(self.plan_a), {str(unrelated.pk)})
        self.assertEqual(self.set_count(self.plan_b), Decimal('3'))
        self.assertEqual(self.volume(self.plan_b), Decimal('1350.00'))
        self.assertEqual(
            self.routine_log_ids(self.plan_b),
            {str(head.pk), str(middle.pk), str(tail.pk)},
        )

        correction_response = self.client.get(
            reverse('workout-correction-list'),
            data={'correction_group': move_response.json()['correction']['correction_group']},
        )
        self.assertEqual(correction_response.status_code, status.HTTP_200_OK)
        self.assertEqual(correction_response.json()['count'], 1)

        delete_response = self.client.delete(reverse('workoutlog-detail', kwargs={'pk': tail.pk}))
        self.assertEqual(
            delete_response.status_code, status.HTTP_204_NO_CONTENT, delete_response.content
        )

        self.assertFalse(WorkoutLog.objects.filter(pk=tail.pk).exists())
        head.refresh_from_db()
        middle.refresh_from_db()
        self.assertTrue(WorkoutLog.objects.filter(pk=head.pk).exists())
        self.assertTrue(WorkoutLog.objects.filter(pk=middle.pk).exists())
        self.assertEqual(head.weight, Decimal('100.00'))
        self.assertEqual(middle.weight, Decimal('90.00'))
        self.assertEqual(head.next_log_id, middle.pk)
        self.assertIsNone(middle.next_log_id)

        chain_after_delete = self.client.get(reverse('workoutlog-chain', kwargs={'pk': head.pk}))
        self.assertEqual(chain_after_delete.status_code, status.HTTP_200_OK)
        chain_data = chain_after_delete.json()
        self.assertEqual([item['id'] for item in chain_data], [str(head.pk), str(middle.pk)])
        self.assertIsNone(chain_data[1]['next_log'])

        delete_correction = WorkoutCorrection.objects.get(kind=WorkoutCorrection.Kind.DELETE_SET)
        self.assertEqual(delete_correction.subject_id, tail.pk)
        self.assertEqual(delete_correction.summary['deleted']['weight'], '80.00')
        self.assertEqual(
            {item['id'] for item in delete_correction.summary['chain_before']},
            {str(head.pk), str(middle.pk), str(tail.pk)},
        )

        self.assertEqual(self.set_count(self.plan_a), Decimal('1'))
        self.assertEqual(self.volume(self.plan_a), Decimal('320.00'))
        self.assertEqual(self.routine_log_ids(self.plan_a), {str(unrelated.pk)})
        self.assertEqual(self.set_count(self.plan_b), Decimal('2'))
        self.assertEqual(self.volume(self.plan_b), Decimal('950.00'))
        self.assertEqual(
            self.routine_log_ids(self.plan_b),
            {str(head.pk), str(middle.pk)},
        )

        for pk, weight in ((head.pk, '100.00'), (middle.pk, '90.00')):
            detail = self.client.get(reverse('workoutlog-detail', kwargs={'pk': pk}))
            self.assertEqual(detail.status_code, status.HTTP_200_OK)
            self.assertEqual(detail.json()['weight'], weight)

    def test_failed_chain_move_rolls_back_every_row(self):
        head, middle, tail = self.create_chain()

        with patch.object(WorkoutLog, 'save', side_effect=RuntimeError('injected failure')):
            with self.assertRaises(RuntimeError):
                move_log_chain(head, target_routine=self.plan_b, target_session=self.session_b)

        for log in (head, middle, tail):
            log.refresh_from_db()
            self.assertEqual(log.routine_id, self.plan_a.pk)
            self.assertEqual(log.session_id, self.session_a.pk)
        self.assertEqual(WorkoutLog.objects.filter(pk__in=(head.pk, middle.pk, tail.pk)).count(), 3)
        self.assertEqual(WorkoutCorrection.objects.count(), 0)

    def test_routine_free_workout_remains_usable(self):
        response = self.client.post(
            reverse('workoutlog-list'),
            data={
                'exercise': 1,
                'date': '2026-03-02T09:00:00Z',
                'weight': '20.00',
                'repetitions': 10,
            },
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        log = WorkoutLog.objects.get(pk=response.json()['id'])
        self.assertIsNone(log.routine_id)
        self.assertIsNotNone(log.session_id)
        self.assertIsNone(log.session.routine_id)

        detail = self.client.get(reverse('workoutlog-detail', kwargs={'pk': log.pk}))
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        self.assertIsNone(detail.json()['routine'])

        patch_response = self.client.patch(
            reverse('workoutlog-detail', kwargs={'pk': log.pk}),
            data={'weight': '22.50'},
            content_type='application/json',
        )
        self.assertEqual(patch_response.status_code, status.HTTP_200_OK, patch_response.content)
        log.refresh_from_db()
        self.assertEqual(log.weight, Decimal('22.50'))
        self.assertIsNone(log.routine_id)

    def test_clearing_routine_keeps_existing_session(self):
        log = WorkoutLog.objects.create(
            user=self.user,
            routine=self.plan_a,
            session=self.session_a,
            exercise_id=1,
            date=self.start,
            weight=Decimal('25.00'),
            repetitions=10,
            repetitions_unit_id=1,
            weight_unit_id=1,
        )

        response = self.client.patch(
            reverse('workoutlog-detail', kwargs={'pk': log.pk}),
            data={'routine': None},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        log.refresh_from_db()
        self.assertIsNone(log.routine_id)
        self.assertEqual(log.session_id, self.session_a.pk)


class TrainingCorrectionPowerSyncTestCase(PowerSyncBaseTestCase):
    table = 'manager_workoutlog'
    user_access = 'admin'

    def setUp(self):
        super().setUp()
        self.user = User.objects.get(username='admin')
        self.start = datetime.datetime(2026, 3, 1, 10, 0, tzinfo=datetime.timezone.utc)
        self.plan_a = Routine.objects.create(
            user=self.user,
            name='PowerSync plan A',
            start=datetime.date(2026, 3, 1),
            end=datetime.date(2026, 12, 31),
        )
        self.plan_b = Routine.objects.create(
            user=self.user,
            name='PowerSync plan B',
            start=datetime.date(2026, 3, 1),
            end=datetime.date(2026, 12, 31),
        )
        self.session_a = WorkoutSession.objects.create(
            user=self.user,
            routine=self.plan_a,
            datetime_start=self.start,
        )
        self.session_b = WorkoutSession.objects.create(
            user=self.user,
            routine=self.plan_b,
            datetime_start=self.start,
        )
        self.tail = WorkoutLog.objects.create(
            user=self.user,
            routine=self.plan_a,
            session=self.session_a,
            exercise_id=1,
            date=self.start,
            weight=Decimal('80.00'),
            repetitions=5,
            repetitions_unit_id=1,
            weight_unit_id=1,
        )
        self.middle = WorkoutLog.objects.create(
            user=self.user,
            routine=self.plan_a,
            session=self.session_a,
            exercise_id=1,
            date=self.start,
            weight=Decimal('90.00'),
            repetitions=5,
            repetitions_unit_id=1,
            weight_unit_id=1,
            next_log=self.tail,
        )
        self.head = WorkoutLog.objects.create(
            user=self.user,
            routine=self.plan_a,
            session=self.session_a,
            exercise_id=1,
            date=self.start,
            weight=Decimal('100.00'),
            repetitions=5,
            repetitions_unit_id=1,
            weight_unit_id=1,
            next_log=self.middle,
        )
        self.authenticate('admin')

    def test_powersync_move_and_delete_follow_same_rules(self):
        move_response = self.push(
            'PATCH',
            {
                'id': str(self.head.pk),
                'routine': self.plan_b.pk,
                'session': str(self.session_b.pk),
            },
        )
        self.assertEqual(move_response.status_code, status.HTTP_200_OK, move_response.content)
        self.assertEqual(move_response.json(), {'status': 'ok!'})

        for log in (self.head, self.middle, self.tail):
            log.refresh_from_db()
            self.assertEqual(log.routine_id, self.plan_b.pk)
            self.assertEqual(log.session_id, self.session_b.pk)
        self.assertEqual(WorkoutCorrection.objects.filter(kind='move_chain').count(), 1)

        delete_response = self.push('DELETE', {'id': str(self.tail.pk)})
        self.assertEqual(delete_response.status_code, status.HTTP_200_OK, delete_response.content)
        self.assertEqual(delete_response.json(), {'status': 'ok!'})

        self.assertFalse(WorkoutLog.objects.filter(pk=self.tail.pk).exists())
        self.middle.refresh_from_db()
        self.head.refresh_from_db()
        self.assertTrue(WorkoutLog.objects.filter(pk=self.middle.pk).exists())
        self.assertTrue(WorkoutLog.objects.filter(pk=self.head.pk).exists())
        self.assertEqual(self.head.next_log_id, self.middle.pk)
        self.assertIsNone(self.middle.next_log_id)
        self.assertEqual(WorkoutCorrection.objects.filter(kind='delete_set').count(), 1)

    def test_powersync_conflicting_create_is_permanently_rejected(self):
        response = self.push(
            'PUT',
            {
                'id': 'aaaaaaaa-aaaa-aaaa-aaaa-000000000098',
                'date': '2026-03-01T10:00:00Z',
                'routine': self.plan_a.pk,
                'session': str(self.session_b.pk),
                'exercise': 1,
                'weight': '70.00',
                'repetitions': 6,
            },
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['error'], 'Validation failed')
        self.assertFalse(
            WorkoutLog.objects.filter(pk='aaaaaaaa-aaaa-aaaa-aaaa-000000000098').exists()
        )
