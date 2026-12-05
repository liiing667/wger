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

# Standard Library
import datetime
import logging

# Django
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

# wger
from wger.core.tests.base_testcase import WgerTestCase
from wger.measurements.models import Measurement


logger = logging.getLogger(__name__)


class WeightCsvImportTestCase(WgerTestCase):
    """
    Test case for the CSV import for weight entries
    """

    def import_csv(self):
        """
        Helper function to test the CSV import
        """
        response = self.client.get(reverse('weight:import-csv'))
        self.assertEqual(response.status_code, 200)

        # Do a direct post request
        # 1st step
        count_before = Measurement.objects.count()
        csv_input = """Datum	Gewicht	KJ
05.01.10 00:00:00	error here	111
22.01.aa 00:00:00	69,2	222
27.01.10 00:00:00	69,6	222
02.02.10 00:00:00	69	222
11.02.10 00:00:00	70,4	222
19.02.10 00:00:00	71	222
26.02.10 00:00:00	71,9	222
26.02.10 00:00:00	71,9	222
07.03.10 00:00:00	7000	222
19.03.10 00:00:00	72	 222"""
        response = self.client.post(
            reverse('weight:import-csv'),
            {'stage': 1, 'csv_input': csv_input, 'date_format': '%d.%m.%y %H:%M:%S'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['weight_list']), 6)
        # the unparseable rows, the duplicate date, and the 7000 kg entry
        self.assertEqual(len(response.context['error_list']), 5)
        hash_value = response.context['hash_value']

        # 2nd. step
        response = self.client.post(
            reverse('weight:import-csv'),
            {
                'stage': 2,
                'hash': hash_value,
                'csv_input': csv_input,
                'date_format': '%d.%m.%y %H:%M:%S',
            },
        )

        count_after = Measurement.objects.count()
        self.assertEqual(response.status_code, 302)

        self.assertGreater(count_after, count_before)

    def test_import_csv_loged_in(self):
        """
        Test deleting a category by a logged in user
        """

        self.user_login('test')
        self.import_csv()


class WeightCsvImportRowLimitTestCase(WgerTestCase):
    """
    Test that the CSV import reports rows beyond the row limit
    """

    def test_rows_beyond_the_limit_are_reported(self):
        """
        The first rows are imported, the rows over the limit end up as errors
        """

        self.user_login('test')
        start = datetime.date(2030, 1, 1)
        rows = [
            f'{(start + datetime.timedelta(days=offset)).isoformat()},80.0'
            for offset in range(1003)
        ]
        csv_input = '\n'.join(rows)

        response = self.client.post(
            reverse('weight:import-csv'),
            {'stage': 1, 'csv_input': csv_input, 'date_format': '%Y-%m-%d'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context['weight_list']), 1000)
        self.assertEqual(len(response.context['error_list']), 3)
        self.assertEqual(
            len(response.context['weight_list']) + len(response.context['error_list']),
            len(rows),
        )
        self.assertEqual(
            [row[0] for row in response.context['error_list']],
            [row.split(',')[0] for row in rows[1000:]],
        )

        response = self.client.post(
            reverse('weight:import-csv'),
            {
                'stage': 2,
                'hash': response.context['hash_value'],
                'csv_input': csv_input,
                'date_format': '%Y-%m-%d',
            },
        )

        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='test')
        imported = Measurement.body_weight_for(user).filter(date__date__gte=start)
        self.assertEqual(imported.count(), 1000)
        last = imported.order_by('date').last()
        self.assertEqual(
            timezone.localtime(last.date).date(),
            start + datetime.timedelta(days=999),
        )
