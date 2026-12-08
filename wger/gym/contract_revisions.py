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

# Standard Library
from datetime import date, datetime
from decimal import Decimal

# Django
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# Local
from .models import (
    Contract,
    ContractOption,
    ContractRevision,
    ContractType,
)


TRACKED_FIELDS = (
    'contract_type',
    'options',
    'amount',
    'payment',
    'is_active',
    'date_start',
    'date_end',
    'email',
    'zip_code',
    'city',
    'street',
    'phone',
    'profession',
    'note',
)

FIELD_LABELS = {
    'contract_type': _('Contract type'),
    'options': _('Options'),
    'amount': _('Amount'),
    'payment': _('Payment type'),
    'is_active': _('Contract is active'),
    'date_start': _('Start date'),
    'date_end': _('End date'),
    'email': _('Email'),
    'zip_code': _('ZIP code'),
    'city': _('City'),
    'street': _('Street'),
    'phone': _('Phone'),
    'profession': _('Profession'),
    'note': _('Note'),
}

EMPTY_VALUE = '-/-'


class ContractRevisionError(Exception):
    """Raised when a contract revision cannot be applied safely."""


def json_safe_value(value):
    """Convert model and form values into JSON-serializable values."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def type_snapshot(contract_type):
    """Return the displayable terms of a contract type."""
    if contract_type is None:
        return None
    return {
        'id': contract_type.pk,
        'name': contract_type.name,
        'description': contract_type.description or '',
        'is_active': contract_type.is_active,
    }


def option_snapshot(option):
    """Return the displayable terms of a contract option."""
    return {
        'id': option.pk,
        'name': option.name,
        'description': option.description or '',
    }


def contract_type_snapshot(contract):
    """
    Return the terms agreed for the contract's type.

    The snapshot fields preserve the name and description at agreement time even
    when the live type is renamed or retired.
    """
    if not contract.contract_type_id:
        return None
    name = contract.contract_type_name or contract.contract_type.name
    description = contract.contract_type_description
    if description == '':
        description = contract.contract_type.description or ''
    return {
        'id': contract.contract_type_id,
        'name': name,
        'description': description,
        'is_active': contract.contract_type.is_active,
    }


def contract_snapshot(contract):
    """Return a JSON-safe snapshot of all tracked contract terms."""
    snapshot = {
        'contract_type': contract_type_snapshot(contract),
        'options': [option_snapshot(option) for option in contract.options.all().order_by('name')],
    }
    for field in TRACKED_FIELDS:
        if field in ('contract_type', 'options'):
            continue
        snapshot[field] = json_safe_value(getattr(contract, field))
    return snapshot


def values_from_form(form):
    """Extract serializable field values from a validated contract form."""
    values = {}
    for field in TRACKED_FIELDS:
        value = form.cleaned_data[field]
        if field == 'contract_type':
            values[field] = value.pk if value is not None else None
        elif field == 'options':
            values[field] = [option.pk for option in value]
        else:
            values[field] = json_safe_value(value)
    return values


def snapshot_from_values(values):
    """Build a displayable snapshot from serialized form values."""
    type_id = values.get('contract_type')
    contract_type = ContractType.objects.filter(pk=type_id).first() if type_id else None
    option_ids = values.get('options', []) or []
    options = ContractOption.objects.filter(pk__in=option_ids).order_by('name')
    snapshot = {
        'contract_type': type_snapshot(contract_type),
        'options': [option_snapshot(option) for option in options],
    }
    for field in TRACKED_FIELDS:
        if field in ('contract_type', 'options'):
            continue
        snapshot[field] = values.get(field)
    return snapshot


def display_value(field, value):
    """Format one snapshot value for a review or revision page."""
    if value is None or value == '' or value == []:
        return EMPTY_VALUE
    if field == 'payment':
        return dict(Contract.AMOUNT_TYPE).get(value, value)
    if field == 'is_active':
        return str(_('Yes')) if value else str(_('No'))
    if field == 'contract_type':
        name = value.get('name') or EMPTY_VALUE
        description = value.get('description') or ''
        return f'{name} ({description})' if description else name
    if field == 'options':
        return ', '.join(option.get('name', '') for option in value) or EMPTY_VALUE
    if isinstance(value, list):
        return ', '.join(str(item) for item in value)
    return str(value)


def comparison_key(field, value):
    """Return the business value used to decide whether a tracked field changed."""
    if field == 'contract_type' and value:
        return (value.get('id'), value.get('name'), value.get('description'))
    if field == 'options':
        return tuple(option.get('id') for option in value)
    return value


def build_comparison(before, after):
    """Build ordered, human-readable comparison rows for two snapshots."""
    rows = []
    for field in TRACKED_FIELDS:
        old_value = before.get(field)
        new_value = after.get(field)
        rows.append(
            {
                'field': field,
                'label': str(FIELD_LABELS[field]),
                'old': display_value(field, old_value),
                'new': display_value(field, new_value),
                'changed': comparison_key(field, old_value) != comparison_key(field, new_value),
            }
        )
    return rows


def changed_rows(comparison):
    """Return only the changed comparison rows."""
    return [row for row in comparison if row['changed']]


def pending_revisions(contract):
    """Return unresolved conflict submissions for a contract."""
    return contract.revisions.filter(status=ContractRevision.Status.PENDING).order_by(
        '-submitted_at'
    )


def create_initial_revision(contract, user=None):
    """Create the immutable first effective revision for a new contract."""
    snapshot = contract_snapshot(contract)
    return ContractRevision.objects.create(
        contract=contract,
        sequence=1,
        kind=ContractRevision.Kind.INITIAL,
        status=ContractRevision.Status.EFFECTIVE,
        submitted_by=user or contract.user,
        confirmed_by=user or contract.user,
        confirmed_at=timezone.now(),
        base_version=contract.version,
        base_snapshot=snapshot,
        before_snapshot=snapshot,
        after_snapshot=snapshot,
        changes=[],
    )


def _validate_references(contract, values):
    """Validate that submitted type and options belong to the contract's gym."""
    gym_id = contract.member.userprofile.gym_id
    type_id = values.get('contract_type')
    contract_type = None
    if type_id is not None:
        contract_type = ContractType.objects.filter(pk=type_id, gym_id=gym_id).first()
        if contract_type is None:
            raise ContractRevisionError('The selected contract type is not available in this gym.')

    option_ids = list(values.get('options', []) or [])
    options = list(ContractOption.objects.filter(pk__in=option_ids, gym_id=gym_id))
    if len(options) != len(set(option_ids)):
        raise ContractRevisionError('One or more selected options are not available in this gym.')
    return contract_type, options


def _apply_values_to_contract(contract, values, contract_type, options):
    """Apply validated values and preserve the agreed type terms unless type changes."""
    old_version = contract.version
    for field in TRACKED_FIELDS:
        if field in ('contract_type', 'options'):
            continue
        setattr(contract, field, values[field])

    if contract_type is None:
        contract.contract_type = None
        contract.contract_type_name = ''
        contract.contract_type_description = ''
    elif contract.contract_type_id == contract_type.pk and contract.contract_type_name:
        # A renamed or retired type must not rewrite the terms already agreed.
        contract.contract_type = contract_type
    else:
        contract.contract_type = contract_type
        contract.contract_type_name = contract_type.name[:25]
        contract.contract_type_description = contract_type.description or ''

    contract.version = old_version + 1
    contract.save()
    contract.options.set(options)
    return old_version


def apply_values(contract, values, user, explanation='', revision=None):
    """
    Apply validated contract values and record the effective revision.

    When ``revision`` is a pending conflict, that same review record is completed.
    """
    with transaction.atomic():
        contract = Contract.objects.select_for_update().get(pk=contract.pk)
        contract_type, options = _validate_references(contract, values)
        before_snapshot = contract_snapshot(contract)
        old_version = _apply_values_to_contract(
            contract,
            values,
            contract_type,
            options,
        )
        after_snapshot = contract_snapshot(contract)
        comparison = build_comparison(before_snapshot, after_snapshot)
        sequence = (
            ContractRevision.objects.filter(contract=contract)
            .aggregate(max_sequence=Max('sequence'))
            .get('max_sequence')
            or 0
        ) + 1
        now = timezone.now()

        if revision is None:
            revision = ContractRevision(
                contract=contract,
                kind=ContractRevision.Kind.EDIT,
                status=ContractRevision.Status.EFFECTIVE,
                submitted_by=user,
                confirmed_by=user,
                confirmed_at=now,
                base_version=old_version,
                explanation=explanation or '',
            )

        revision.sequence = sequence
        revision.status = ContractRevision.Status.EFFECTIVE
        revision.confirmed_by = user
        revision.confirmed_at = now
        if explanation:
            revision.explanation = explanation
        revision.before_snapshot = before_snapshot
        revision.after_snapshot = after_snapshot
        revision.changes = changed_rows(comparison)
        revision.save()
        return revision


def create_conflict_revision(contract, form, user):
    """Store a stale but valid submission as a pending conflict review."""
    values = values_from_form(form)
    # ModelForm validation mutates the in-memory instance, so read the effective
    # database terms for the original agreement snapshot.
    contract.refresh_from_db()
    base_snapshot = contract_snapshot(contract)
    proposed_snapshot = snapshot_from_values(values)
    comparison = build_comparison(base_snapshot, proposed_snapshot)
    explanation = form.cleaned_data.get('change_note', '') or ''
    return ContractRevision.objects.create(
        contract=contract,
        kind=ContractRevision.Kind.CONFLICT,
        status=ContractRevision.Status.PENDING,
        submitted_by=user,
        base_version=contract.version,
        payload={'values': values},
        base_snapshot=base_snapshot,
        proposed_snapshot=proposed_snapshot,
        proposed_changes=changed_rows(comparison),
        explanation=explanation,
    )


def confirm_conflict(revision, user, explanation=''):
    """Apply the manager input preserved by a pending conflict."""
    with transaction.atomic():
        revision = ContractRevision.objects.select_for_update().get(pk=revision.pk)
        if revision.status != ContractRevision.Status.PENDING:
            raise ContractRevisionError('This conflict has already been resolved.')
        values = revision.payload.get('values', {})
        if not values:
            raise ContractRevisionError('The conflict does not contain a submitted form.')
        return apply_values(
            revision.contract,
            values,
            user,
            explanation=explanation or revision.explanation,
            revision=revision,
        )


def discard_conflict(revision, user, explanation=''):
    """Mark a pending conflict as discarded without changing the contract."""
    with transaction.atomic():
        revision = ContractRevision.objects.select_for_update().get(pk=revision.pk)
        if revision.status != ContractRevision.Status.PENDING:
            raise ContractRevisionError('This conflict has already been resolved.')
        revision.status = ContractRevision.Status.DISCARDED
        revision.confirmed_by = user
        revision.confirmed_at = timezone.now()
        if explanation:
            revision.explanation = explanation
        revision.save(update_fields=['status', 'confirmed_by', 'confirmed_at', 'explanation'])
        return revision
