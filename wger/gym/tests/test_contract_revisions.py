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
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
from decimal import Decimal

# Django
from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

# wger
from wger.core.tests.base_testcase import WgerTestCase
from wger.gym.contract_revisions import create_initial_revision
from wger.gym.models import (
    Contract,
    ContractRevision,
    ContractType,
)


class ContractRevisionWorkflowTestCase(WgerTestCase):
    """
    Two managers editing the same contract get a reviewable conflict instead of a
    stale overwrite, and retired/renamed types preserve the contract terms.
    """

    def setUp(self):
        super().setUp()
        self.manager1 = User.objects.get(username='manager1')
        self.manager2 = User.objects.get(username='manager2')
        self.member = User.objects.get(username='member2')
        self.contract_type = ContractType.objects.get(pk=1)
        self.contract = Contract.objects.get(pk=1)

        self.contract.contract_type = self.contract_type
        self.contract.contract_type_name = self.contract_type.name
        self.contract.contract_type_description = self.contract_type.description or ''
        self.contract.amount = Decimal('30.00')
        self.contract.payment = Contract.AMOUNT_TYPE_WEEKLY
        self.contract.version = 1
        self.contract.save()
        ContractRevision.objects.filter(contract=self.contract).delete()
        create_initial_revision(self.contract, self.manager1)

        self.manager1_client = Client()
        self.manager2_client = Client()
        self.assertTrue(
            self.manager1_client.login(username='manager1', password='manager1manager1')
        )
        self.assertTrue(
            self.manager2_client.login(username='manager2', password='manager2manager2')
        )

    def edit_url(self):
        return reverse('gym:contract:edit', kwargs={'pk': self.contract.pk})

    def edit_data(self, amount, base_version, note=''):
        return {
            'contract_type': str(self.contract_type.pk),
            'options': [],
            'amount': str(amount),
            'payment': Contract.AMOUNT_TYPE_WEEKLY,
            'is_active': 'on',
            'date_start': '2014-09-01',
            'date_end': '',
            'email': 'erna@example.com',
            'zip_code': '00000',
            'city': 'The City',
            'street': 'Gassenstr. 14',
            'phone': '01234-567890',
            'profession': '',
            'note': '',
            'base_version': str(base_version),
            'change_note': note,
        }

    def test_stale_submission_is_reviewed_then_confirmed_and_type_terms_are_preserved(self):
        # Both managers open the same edit page before either saves.
        first_page = self.manager1_client.get(self.edit_url())
        second_page = self.manager2_client.get(self.edit_url())
        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(first_page.context['form'].fields['base_version'].initial, 1)
        self.assertEqual(second_page.context['form'].fields['base_version'].initial, 1)

        # Manager one saves a newer amount from the shared initial form version.
        first_response = self.manager1_client.post(
            self.edit_url(),
            self.edit_data(Decimal('120.00'), 1, 'Manager one updated the amount'),
        )
        self.assertRedirects(
            first_response,
            reverse('gym:contract:view', kwargs={'pk': self.contract.pk}),
            fetch_redirect_response=False,
        )
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal('120.00'))
        self.assertEqual(self.contract.version, 2)
        first_revision = self.contract.revisions.filter(
            status=ContractRevision.Status.EFFECTIVE
        ).latest('sequence')
        self.assertEqual(first_revision.sequence, 2)
        self.assertEqual(first_revision.changes[0]['field'], 'amount')
        self.assertEqual(first_revision.changes[0]['old'], '30.00')
        self.assertEqual(first_revision.changes[0]['new'], '120.00')

        detail_response = self.manager1_client.get(
            reverse('gym:contract:view', kwargs={'pk': self.contract.pk})
        )
        self.assertContains(detail_response, '120.00')
        self.assertContains(detail_response, self.contract_type.name)
        self.assertContains(detail_response, self.contract_type.description)

        # Manager two submits the older page with their own amount. It must not overwrite.
        conflict_response = self.manager2_client.post(
            self.edit_url(),
            self.edit_data(Decimal('80.00'), 1, 'Manager two keeps 80'),
        )
        pending = ContractRevision.objects.get(
            contract=self.contract,
            status=ContractRevision.Status.PENDING,
        )
        self.assertRedirects(
            conflict_response,
            reverse('gym:contract:revision-review', kwargs={'pk': pending.pk}),
            fetch_redirect_response=False,
        )

        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal('120.00'))
        self.assertEqual(self.contract.version, 2)
        self.assertEqual(pending.proposed_snapshot['amount'], '80.00')
        self.assertEqual(pending.base_snapshot['amount'], '120.00')
        self.assertEqual(pending.submitted_by, self.manager2)

        review_response = self.manager2_client.get(pending.get_review_url())
        self.assertEqual(review_response.status_code, 200)
        self.assertContains(review_response, 'Original agreement')
        self.assertContains(review_response, 'Manager input')
        self.assertContains(review_response, '120.00')
        self.assertContains(review_response, '80.00')
        self.assertContains(review_response, self.contract_type.name)

        # Re-entering the edit page shows the effective newer value, not the pending draft.
        reopened_edit = self.manager2_client.get(self.edit_url())
        self.assertEqual(reopened_edit.status_code, 200)
        self.assertEqual(reopened_edit.context['form'].fields['base_version'].initial, 2)
        self.assertContains(reopened_edit, 'value="120.00"')
        self.assertContains(reopened_edit, 'Review conflict')

        history_response = self.manager2_client.get(
            reverse('gym:contract:revisions', kwargs={'contract_pk': self.contract.pk})
        )
        self.assertEqual(history_response.status_code, 200)
        self.assertContains(history_response, 'Pending confirmation')
        self.assertContains(history_response, pending.get_review_url())

        # An invalid confirmation does not apply the unconfirmed manager input.
        invalid_confirm = self.manager2_client.post(
            reverse('gym:contract:revision-confirm', kwargs={'pk': pending.pk}),
            {'explanation': 'x' * 1001},
        )
        self.assertEqual(invalid_confirm.status_code, 302)
        self.assertIn(pending.get_review_url(), invalid_confirm['Location'])
        pending.refresh_from_db()
        self.assertEqual(pending.status, ContractRevision.Status.PENDING)
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal('120.00'))

        # A valid confirmation preserves manager two's input and records the explanation.
        confirm_response = self.manager2_client.post(
            reverse('gym:contract:revision-confirm', kwargs={'pk': pending.pk}),
            {'explanation': 'Manager two confirmed the negotiated 80.00 amount.'},
        )
        pending.refresh_from_db()
        self.assertRedirects(
            confirm_response,
            pending.get_absolute_url(),
            fetch_redirect_response=False,
        )
        self.contract.refresh_from_db()
        self.assertEqual(self.contract.amount, Decimal('80.00'))
        self.assertEqual(self.contract.version, 3)
        self.assertEqual(pending.status, ContractRevision.Status.EFFECTIVE)
        self.assertEqual(pending.sequence, 3)
        self.assertEqual(pending.confirmed_by, self.manager2)
        self.assertIn('negotiated 80.00', pending.explanation)
        amount_change = next(row for row in pending.changes if row['field'] == 'amount')
        self.assertEqual(amount_change['old'], '120.00')
        self.assertEqual(amount_change['new'], '80.00')

        revision_detail = self.manager1_client.get(pending.get_absolute_url())
        self.assertEqual(revision_detail.status_code, 200)
        self.assertContains(revision_detail, '120.00')
        self.assertContains(revision_detail, '80.00')
        self.assertContains(revision_detail, self.contract_type.name)

        # Retiring the referenced type removes it only from future choices.
        retire_response = self.manager1_client.post(
            reverse('gym:contract_type:retire', kwargs={'pk': self.contract_type.pk})
        )
        self.assertRedirects(
            retire_response,
            reverse('gym:contract_type:list', kwargs={'gym_pk': self.contract_type.gym_id}),
            fetch_redirect_response=False,
        )
        self.contract_type.refresh_from_db()
        self.assertFalse(self.contract_type.is_active)
        self.assertIsNotNone(self.contract_type.retired_at)
        self.assertEqual(self.contract_type.retired_by, self.manager1)
        self.assertTrue(Contract.objects.filter(pk=self.contract.pk).exists())

        add_page = self.manager1_client.get(
            reverse('gym:contract:add', kwargs={'user_pk': self.member.pk})
        )
        self.assertEqual(add_page.status_code, 200)
        self.assertNotContains(add_page, self.contract_type.name)

        edit_page_with_retired_type = self.manager1_client.get(self.edit_url())
        self.assertEqual(edit_page_with_retired_type.status_code, 200)
        self.assertContains(edit_page_with_retired_type, self.contract_type.name)

        # Renaming the live type must not rewrite the contract's captured terms.
        rename_response = self.manager1_client.post(
            reverse('gym:contract_type:edit', kwargs={'pk': self.contract_type.pk}),
            {
                'name': 'Premium contract 2026',
                'description': 'Renamed and rewritten type terms',
            },
        )
        self.assertRedirects(
            rename_response,
            reverse('gym:contract_type:list', kwargs={'gym_pk': self.contract_type.gym_id}),
            fetch_redirect_response=False,
        )
        self.contract_type.refresh_from_db()
        self.assertEqual(self.contract_type.name, 'Premium contract 2026')
        self.assertEqual(self.contract_type.description, 'Renamed and rewritten type terms')

        contract_detail = self.manager1_client.get(
            reverse('gym:contract:view', kwargs={'pk': self.contract.pk})
        )
        self.assertEqual(contract_detail.status_code, 200)
        self.assertContains(contract_detail, 'Standard contract 12/b')
        self.assertContains(contract_detail, 'A variation of the loved standard 12/a')
        self.assertNotContains(contract_detail, 'Premium contract 2026')
        self.assertNotContains(contract_detail, 'Renamed and rewritten type terms')
        self.assertContains(contract_detail, 'Retired type')

        history_after_rename = self.manager1_client.get(
            reverse('gym:contract:revisions', kwargs={'contract_pk': self.contract.pk})
        )
        self.assertContains(history_after_rename, '30.00')
        self.assertContains(history_after_rename, '120.00')
        self.assertContains(history_after_rename, '80.00')

        reopened_conflict_revision = self.manager1_client.get(pending.get_absolute_url())
        self.assertEqual(reopened_conflict_revision.status_code, 200)
        self.assertContains(reopened_conflict_revision, 'Standard contract 12/b')
        self.assertContains(reopened_conflict_revision, 'A variation of the loved standard 12/a')
        self.assertNotContains(reopened_conflict_revision, 'Premium contract 2026')

        # The legacy delete endpoint also retires a referenced type instead of cascading.
        delete_response = self.manager1_client.post(
            reverse('gym:contract_type:delete', kwargs={'pk': self.contract_type.pk})
        )
        self.assertEqual(delete_response.status_code, 302)
        self.assertTrue(ContractType.objects.filter(pk=self.contract_type.pk).exists())
        self.assertTrue(Contract.objects.filter(pk=self.contract.pk).exists())

        type_list = self.manager1_client.get(
            reverse('gym:contract_type:list', kwargs={'gym_pk': self.contract_type.gym_id})
        )
        self.assertContains(type_list, 'Premium contract 2026')
        self.assertContains(type_list, 'Retired')
        self.assertContains(type_list, 'Referenced by 1 contract')


class ContractRevisionAccessCompatibilityTestCase(WgerTestCase):
    """
    Revision and retirement views enforce same-gym access and keep unclassified contracts usable.
    """

    def test_other_gym_manager_cannot_review_or_confirm(self):
        self.user_login('manager1')
        contract = Contract.objects.get(pk=1)
        contract_type = ContractType.objects.get(pk=1)
        contract.contract_type = contract_type
        contract.contract_type_name = contract_type.name
        contract.contract_type_description = contract_type.description or ''
        contract.save()
        revision = ContractRevision.objects.create(
            contract=contract,
            kind=ContractRevision.Kind.CONFLICT,
            status=ContractRevision.Status.PENDING,
            submitted_by=User.objects.get(username='manager1'),
            base_version=contract.version,
            payload={'values': {'amount': '99.00'}},
            base_snapshot={'amount': '30.00'},
            proposed_snapshot={'amount': '99.00'},
            proposed_changes=[],
        )

        self.user_login('manager3')
        revision_list_url = reverse('gym:contract:revisions', kwargs={'contract_pk': contract.pk})
        review_url = reverse('gym:contract:revision-review', kwargs={'pk': revision.pk})
        confirm_url = reverse('gym:contract:revision-confirm', kwargs={'pk': revision.pk})

        self.assertEqual(self.client.get(revision_list_url).status_code, 403)
        self.assertEqual(self.client.get(review_url).status_code, 403)
        self.assertEqual(self.client.post(confirm_url, {'explanation': 'x'}).status_code, 403)
        revision.refresh_from_db()
        self.assertEqual(revision.status, ContractRevision.Status.PENDING)

    def test_unclassified_contract_remains_viewable_and_has_empty_history(self):
        self.user_login('manager1')
        contract = Contract.objects.get(pk=2)
        self.assertIsNone(contract.contract_type_id)

        detail = self.client.get(reverse('gym:contract:view', kwargs={'pk': contract.pk}))
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, '-/-')

        edit = self.client.get(reverse('gym:contract:edit', kwargs={'pk': contract.pk}))
        self.assertEqual(edit.status_code, 200)
        self.assertEqual(edit.context['form'].fields['base_version'].initial, contract.version)

        history = self.client.get(
            reverse('gym:contract:revisions', kwargs={'contract_pk': contract.pk})
        )
        self.assertEqual(history.status_code, 200)
        self.assertContains(history, 'No revisions found.')

        type_list = self.client.get(reverse('gym:contract_type:list', kwargs={'gym_pk': 1}))
        self.assertEqual(type_list.status_code, 200)
        self.assertContains(type_list, 'Standard contract 12/b')
