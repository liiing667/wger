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

# Django
from django.contrib.auth.models import User
from django.db import models as m
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# Local
from .gym import Gym


class ContractType(m.Model):
    """
    Model for a contract's type

    A contract type is a user-editable way of enhancing the contract to
    specify types, such as e.g. 'with personal trainer', 'regular', etc.
    """

    class Meta:
        """
        Order by name
        """

        ordering = [
            'name',
        ]

    gym = m.ForeignKey(Gym, editable=False, on_delete=m.CASCADE)
    """
    The gym this contract type belongs to
    """

    name = m.CharField(verbose_name=_('Name'), max_length=25)
    """
    The contract type's short name
    """

    description = m.TextField(
        verbose_name=_('Description'),
        blank=True,
        null=True,
    )
    """
    Free text field for additional information
    """

    is_active = m.BooleanField(
        verbose_name=_('Active'),
        default=True,
        help_text=_('Inactive types can no longer be selected for new contracts.'),
    )
    """Whether the type is available for future contracts"""

    retired_at = m.DateTimeField(
        verbose_name=_('Retired at'),
        blank=True,
        null=True,
    )
    """When the type was retired"""

    retired_by = m.ForeignKey(
        User,
        verbose_name=_('Retired by'),
        blank=True,
        null=True,
        related_name='retired_contract_types',
        on_delete=m.SET_NULL,
    )
    """Manager who retired the type"""

    def __str__(self):
        """
        Return a more human-readable representation
        """
        return self.name

    def retire(self, user=None):
        """
        Stop the type from being offered to new contracts while keeping references.
        """
        if not self.is_active:
            return
        self.is_active = False
        self.retired_at = timezone.now()
        self.retired_by = user
        self.save(update_fields=['is_active', 'retired_at', 'retired_by'])

    def reactivate(self):
        """
        Make the type available for new contracts again.
        """
        self.is_active = True
        self.retired_at = None
        self.retired_by = None
        self.save(update_fields=['is_active', 'retired_at', 'retired_by'])

    def get_owner_object(self):
        """
        Contract type has no owner information
        """
        return None


class ContractOption(m.Model):
    """
    Model for a contract Option

    A contract option is a user-editable way of enhancing the contract to
    specify options, such as e.g. 'cash', 'bank withdrawal', etc. The
    difference with a contract type is that a contract can only be of one
    type but can have different options.
    """

    class Meta:
        """
        Order by name
        """

        ordering = [
            'name',
        ]

    gym = m.ForeignKey(Gym, editable=False, on_delete=m.CASCADE)
    """
    The gym this contract option belongs to
    """

    name = m.CharField(verbose_name=_('Name'), max_length=25)
    """
    The contract options short name
    """

    description = m.TextField(
        verbose_name=_('Description'),
        blank=True,
        null=True,
    )
    """
    Free text field for additional information
    """

    def __str__(self):
        """
        Return a more human-readable representation
        """
        return self.name

    def get_owner_object(self):
        """
        Contract type has no owner information
        """
        return None


class Contract(m.Model):
    """
    Model for a member's contract in a gym
    """

    AMOUNT_TYPE_YEARLY = '1'
    AMOUNT_TYPE_HALFYEARLY = '2'
    AMOUNT_TYPE_MONTHLY = '3'
    AMOUNT_TYPE_BIWEEKLY = '4'
    AMOUNT_TYPE_WEEKLY = '5'
    AMOUNT_TYPE_DAILY = '6'

    AMOUNT_TYPE = (
        (AMOUNT_TYPE_YEARLY, _('Yearly')),
        (AMOUNT_TYPE_HALFYEARLY, _('Half yearly')),
        (AMOUNT_TYPE_MONTHLY, _('Monthly')),
        (AMOUNT_TYPE_BIWEEKLY, _('Biweekly')),
        (AMOUNT_TYPE_WEEKLY, _('Weekly')),
        (AMOUNT_TYPE_DAILY, _('Daily')),
    )

    class Meta:
        """
        Order by time
        """

        ordering = [
            '-date_start',
        ]

    user = m.ForeignKey(
        User,
        editable=False,
        related_name='contract_user',
        on_delete=m.CASCADE,
    )
    """
    User that originally created the contract
    """

    member = m.ForeignKey(
        User,
        editable=False,
        related_name='contract_member',
        on_delete=m.CASCADE,
    )
    """
    Gym member this contract refers to
    """

    timestamp_created = m.DateTimeField(auto_now_add=True)
    """
    Time when the contract was created
    """

    timestamp_edited = m.DateTimeField(auto_now=True)
    """
    Last time when the contract was edited
    """

    contract_type = m.ForeignKey(
        ContractType,
        blank=True,
        null=True,
        verbose_name=_('Contract type'),
        on_delete=m.PROTECT,
    )
    """
    Optional type of contract
    """

    contract_type_name = m.CharField(
        verbose_name=_('Contract type name at agreement'),
        max_length=25,
        blank=True,
        default='',
    )
    """Name of the type terms captured when the contract revision was agreed"""

    contract_type_description = m.TextField(
        verbose_name=_('Contract type terms at agreement'),
        blank=True,
        default='',
    )
    """Description of the type terms captured when the contract revision was agreed"""

    version = m.PositiveIntegerField(
        verbose_name=_('Version'),
        default=1,
        editable=False,
    )
    """Optimistic concurrency version represented by the current effective revision"""

    options = m.ManyToManyField(
        ContractOption,
        verbose_name=_('Options'),
        blank=True,
    )
    """
    Options for the contract
    """

    amount = m.DecimalField(
        verbose_name=_('Amount'),
        decimal_places=2,
        max_digits=12,
        default=0,
    )
    """
    The amount to pay
    """

    payment = m.CharField(
        verbose_name=_('Payment type'),
        max_length=2,
        choices=AMOUNT_TYPE,
        default=AMOUNT_TYPE_MONTHLY,
        help_text=_('How often the amount will be charged to the member'),
    )
    """
    How often the amount will be charged to the member
    """

    is_active = m.BooleanField(verbose_name=_('Contract is active'), default=True)
    """
    Flag showing whether the contract is currently active
    """

    date_start = m.DateField(
        verbose_name=_('Start date'),
        default=datetime.date.today,
        blank=True,
        null=True,
    )
    """
    The date when the contract starts
    """

    date_end = m.DateField(
        verbose_name=_('End date'),
        blank=True,
        null=True,
    )
    """
    The date when the contract ends
    """

    email = m.EmailField(
        verbose_name=_('Email'),
        blank=True,
        null=True,
    )
    """The member's email"""

    zip_code = m.CharField(
        _('ZIP code'),
        max_length=10,
        blank=True,
        null=True,
    )
    """ZIP code"""

    city = m.CharField(
        _('City'),
        max_length=30,
        blank=True,
        null=True,
    )
    """City"""

    street = m.CharField(
        _('Street'),
        max_length=30,
        blank=True,
        null=True,
    )
    """Street"""

    phone = m.CharField(
        verbose_name=_('Phone'),
        max_length=20,
        blank=True,
        null=True,
    )
    """Phone number"""

    profession = m.CharField(
        verbose_name=_('Profession'),
        max_length=50,
        blank=True,
        null=True,
    )
    """
    The member's profession
    """

    note = m.TextField(
        verbose_name=_('Note'),
        blank=True,
        null=True,
    )
    """
    Free text note with additional information
    """

    def __str__(self):
        """
        Return a more human-readable representation
        """
        return f'#{self.id}'

    def get_absolute_url(self):
        """
        Return the URL for this object
        """
        return reverse('gym:contract:view', kwargs={'pk': self.pk})

    def get_owner_object(self):
        """
        While the model has a user foreign key, this is editable by all
        managers in the gym.
        """
        return None
