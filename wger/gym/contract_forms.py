#  This file is part of wger Workout Manager <https://github.com/wger-project>.
#  Copyright (C) 2013 - 2026 wger Team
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

# Django
from django import forms
from django.utils.translation import gettext_lazy as _

# wger
from wger.gym.contract_revisions import TRACKED_FIELDS
from wger.gym.models import Contract


class ContractUpdateForm(forms.ModelForm):
    """Contract edit form with the optimistic version and an optional note."""

    base_version = forms.IntegerField(
        required=False,
        widget=forms.HiddenInput(),
    )
    change_note = forms.CharField(
        label=_('Change explanation'),
        required=False,
        max_length=500,
        widget=forms.Textarea(attrs={'rows': 2}),
        help_text=_('This note is stored with the contract revision.'),
    )

    class Meta:
        model = Contract
        fields = TRACKED_FIELDS


class ConflictResolutionForm(forms.Form):
    """Form used when a manager confirms or discards a conflict review."""

    explanation = forms.CharField(
        label=_('Resolution note'),
        required=False,
        max_length=1000,
        widget=forms.Textarea(attrs={'rows': 3}),
    )
