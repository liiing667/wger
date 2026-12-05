# This file is part of wger Workout Manager <https://github.com/wger-project>.
# Copyright (C) 2013 - 2026 wger Team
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
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
from unittest.mock import patch

# Django
from django.contrib.auth.models import User
from django.urls import reverse

# Third Party
from rest_framework import status

# wger
from wger.core.tests.api_base_test import ApiBaseTestCase
from wger.core.tests.base_testcase import BaseTestCase
from wger.nutrition import export_snapshots
from wger.nutrition.api.serializers import NutritionalValuesSerializer
from wger.nutrition.models import (
    Ingredient,
    Meal,
    MealExportSnapshotItem,
    MealItem,
    NutritionPlan,
)


class MealExportSnapshotApiTestCase(BaseTestCase, ApiBaseTestCase):
    """
    Versioned meal export snapshots isolate item failures and stay consistent with the API.
    """

    @property
    def list_url(self):
        return reverse('meal-export-snapshot-list')

    def setUp(self):
        super().setUp()
        self.authenticate('admin')
        self.admin_user = User.objects.get(username='admin')
        # Use a dedicated plan so the assertions do not depend on fixture meal counts.
        self.plan = NutritionPlan.objects.create(
            user=self.admin_user,
            description='Snapshot test plan',
        )
        self.meal = Meal.objects.create(plan=self.plan, order=1, name='Breakfast')
        self.ingredient_a = Ingredient.objects.get(name='Test ingredient 1')
        self.ingredient_b = Ingredient.objects.get(name='Ingredient, test, 2, organic, raw')
        self.item_a = MealItem.objects.create(
            meal=self.meal,
            ingredient=self.ingredient_a,
            amount=100,
            order=1,
        )
        self.item_b = MealItem.objects.create(
            meal=self.meal,
            ingredient=self.ingredient_b,
            amount=50,
            order=2,
        )

    def create_snapshot(self, **payload):
        data = {'plan': str(self.plan.id), **payload}
        return self.client.post(self.list_url, data, format='json')

    def detail_url(self, snapshot_id):
        return reverse('meal-export-snapshot-detail', args=[snapshot_id])

    def retry_url(self, snapshot_id):
        return reverse('meal-export-snapshot-retry', args=[snapshot_id])

    def recalculate_url(self, snapshot_id):
        return reverse('meal-export-snapshot-recalculate', args=[snapshot_id])

    def export_url(self, snapshot_id):
        return reverse('meal-export-snapshot-export', args=[snapshot_id])

    def assertValuesMatch(self, actual, expected):
        for field, value in expected.items():
            if value is None:
                self.assertIsNone(actual[field])
            else:
                self.assertAlmostEqual(actual[field], value, places=6, msg=field)

    def test_create_snapshot_matches_plan_summary_and_items(self):
        response = self.create_snapshot()
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        snapshot = response.json()

        self.assertEqual(snapshot['version'], 1)
        self.assertEqual(snapshot['status'], 'completed')
        self.assertEqual(snapshot['meal_count'], 1)
        self.assertEqual(snapshot['item_count'], 2)
        self.assertEqual(snapshot['success_count'], 2)
        self.assertEqual(snapshot['failure_count'], 0)
        self.assertEqual(snapshot['failures'], [])
        self.assertEqual(len(snapshot['items']), 2)
        self.assertTrue(snapshot['recipe_fingerprint'])

        plan_total = NutritionalValuesSerializer(self.plan.get_nutritional_values()['total']).data
        self.assertValuesMatch(snapshot['summary'], plan_total)

        for item_data in snapshot['items']:
            item = MealItem.objects.get(pk=item_data['meal_item'])
            expected = NutritionalValuesSerializer(item.get_nutritional_values()).data
            self.assertEqual(item_data['status'], 'success')
            self.assertValuesMatch(item_data['values'], expected)

        detail_response = self.client.get(self.detail_url(snapshot['id']))
        self.assertEqual(detail_response.status_code, status.HTTP_200_OK)
        self.assertEqual(detail_response.json(), snapshot)

        list_response = self.client.get(self.list_url, {'plan': str(self.plan.id)})
        self.assertEqual(list_response.status_code, status.HTTP_200_OK)
        self.assertEqual(list_response.json()['count'], 1)

    def test_one_item_failure_does_not_stop_batch_and_retry_recovers(self):
        real_calculate = export_snapshots.calculate_frozen_values

        def failing_calculate(frozen_item):
            if frozen_item['ingredient_id'] == self.ingredient_a.pk:
                raise TypeError('unsupported operand type(s) for *: Decimal and float')
            return real_calculate(frozen_item)

        with patch.object(
            export_snapshots,
            'calculate_frozen_values',
            side_effect=failing_calculate,
        ):
            response = self.create_snapshot()

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.content)
        snapshot = response.json()
        self.assertEqual(snapshot['status'], 'partial')
        self.assertEqual(snapshot['success_count'], 1)
        self.assertEqual(snapshot['failure_count'], 1)
        self.assertEqual(len(snapshot['failures']), 1)

        failed = snapshot['failures'][0]
        self.assertEqual(failed['meal_item'], str(self.item_a.id))
        self.assertEqual(failed['status'], 'failed')
        self.assertEqual(failed['error_code'], 'TypeError')
        self.assertIn('Decimal and float', failed['error_message'])

        successful_item = next(item for item in snapshot['items'] if item['status'] == 'success')
        self.assertEqual(successful_item['meal_item'], str(self.item_b.id))
        expected_b = NutritionalValuesSerializer(self.item_b.get_nutritional_values()).data
        self.assertValuesMatch(snapshot['summary'], expected_b)

        retry_response = self.client.post(self.retry_url(snapshot['id']), format='json')
        self.assertEqual(retry_response.status_code, status.HTTP_200_OK, retry_response.content)
        retried = retry_response.json()

        self.assertEqual(retried['id'], snapshot['id'])
        self.assertEqual(retried['version'], snapshot['version'])
        self.assertEqual(retried['status'], 'completed')
        self.assertEqual(retried['success_count'], 2)
        self.assertEqual(retried['failure_count'], 0)
        self.assertEqual(retried['attempts'], 2)

        failed_item_row = MealExportSnapshotItem.objects.get(pk=failed['id'])
        self.assertEqual(failed_item_row.status, 'success')
        self.assertEqual(failed_item_row.attempts, 2)

    def test_recipe_change_recalculates_new_version_and_reopens_old_record_frozen(self):
        old_response = self.create_snapshot()
        old_snapshot = old_response.json()
        old_energy = old_snapshot['summary']['energy']
        old_kj = old_snapshot['summary']['energy_kilojoule']

        self.ingredient_a.energy = 220
        self.ingredient_a.save()

        recalculate_response = self.client.post(
            self.recalculate_url(old_snapshot['id']),
            format='json',
        )
        self.assertEqual(
            recalculate_response.status_code,
            status.HTTP_201_CREATED,
            recalculate_response.content,
        )
        new_snapshot = recalculate_response.json()
        self.assertEqual(new_snapshot['version'], 2)
        self.assertNotEqual(new_snapshot['recipe_fingerprint'], old_snapshot['recipe_fingerprint'])
        self.assertEqual(new_snapshot['trigger'], 'recalculate')

        current_total = NutritionalValuesSerializer(
            self.plan.get_nutritional_values()['total'],
        ).data
        self.assertValuesMatch(new_snapshot['summary'], current_total)
        self.assertGreater(new_snapshot['summary']['energy'], old_energy)
        self.assertGreater(new_snapshot['summary']['energy_kilojoule'], old_kj)

        reopened_response = self.client.get(self.detail_url(old_snapshot['id']))
        self.assertEqual(reopened_response.status_code, status.HTTP_200_OK)
        reopened = reopened_response.json()
        self.assertEqual(reopened['version'], 1)
        self.assertAlmostEqual(reopened['summary']['energy'], old_energy, places=6)

        old_item_a = next(
            item for item in reopened['items'] if item['meal_item'] == str(self.item_a.id)
        )
        new_item_a = next(
            item for item in new_snapshot['items'] if item['meal_item'] == str(self.item_a.id)
        )
        self.assertEqual(old_item_a['recipe_data']['recipe']['energy'], 176)
        self.assertEqual(new_item_a['recipe_data']['recipe']['energy'], 220)

        export_response = self.client.get(self.export_url(old_snapshot['id']))
        self.assertEqual(export_response.status_code, status.HTTP_200_OK)
        self.assertIn('attachment', export_response['Content-Disposition'])
        self.assertIn(f'v{old_snapshot["version"]}.json', export_response['Content-Disposition'])
        self.assertEqual(export_response.json(), reopened)

    def test_other_user_is_denied_and_bad_plan_id_is_rejected(self):
        snapshot = self.create_snapshot().json()

        self.authenticate('test')
        detail_response = self.client.get(self.detail_url(snapshot['id']))
        self.assertEqual(detail_response.status_code, status.HTTP_404_NOT_FOUND)

        create_response = self.client.post(
            self.list_url,
            {'plan': str(self.plan.id)},
            format='json',
        )
        self.assertEqual(create_response.status_code, status.HTTP_403_FORBIDDEN)

        self.authenticate('admin')
        bad_response = self.client.post(self.list_url, {'plan': 'not-a-uuid'}, format='json')
        self.assertEqual(bad_response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_anonymous_cannot_list_snapshots(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(self.list_url)
        self.assertIn(
            response.status_code,
            {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN},
        )
