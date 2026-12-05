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
import logging

# Django
from django.contrib.auth.models import User
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils.translation import gettext_lazy as _

# wger
from wger.utils.uuid import uuid7

# Local
from .ingredient import Ingredient
from .meal import Meal
from .meal_item import MealItem
from .plan import NutritionPlan


logger = logging.getLogger(__name__)


RECIPE_NUTRIENT_FIELDS = (
    'energy',
    'protein',
    'carbohydrates',
    'carbohydrates_sugar',
    'fat',
    'fat_saturated',
    'fiber',
    'sodium',
)


class MealExportSnapshot(models.Model):
    """
    An immutable, retryable recalculation and export record for one plan version.
    """

    class Status(models.TextChoices):
        RUNNING = 'running', _('Running')
        COMPLETED = 'completed', _('Completed')
        PARTIAL = 'partial', _('Completed with failed items')
        FAILED = 'failed', _('No items were calculated')

    class Trigger(models.TextChoices):
        MANUAL = 'manual', _('Manual recalculation')
        RECALCULATE = 'recalculate', _('Recipe change recalculation')

    id = models.UUIDField(
        primary_key=True,
        default=uuid7,
        editable=False,
    )
    plan = models.ForeignKey(
        NutritionPlan,
        verbose_name=_('Nutrition plan'),
        on_delete=models.CASCADE,
        related_name='export_snapshots',
    )
    version = models.PositiveIntegerField(
        verbose_name=_('Version'),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.RUNNING,
        verbose_name=_('Status'),
    )
    trigger = models.CharField(
        max_length=20,
        choices=Trigger.choices,
        default=Trigger.MANUAL,
        verbose_name=_('Trigger'),
    )
    requested_by = models.ForeignKey(
        User,
        verbose_name=_('Requested by'),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='meal_export_snapshots',
    )
    recipe_fingerprint = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name=_('Recipe fingerprint'),
    )
    meal_count = models.PositiveIntegerField(default=0, verbose_name=_('Meal count'))
    item_count = models.PositiveIntegerField(default=0, verbose_name=_('Item count'))
    success_count = models.PositiveIntegerField(default=0, verbose_name=_('Successful items'))
    failure_count = models.PositiveIntegerField(default=0, verbose_name=_('Failed items'))
    totals = models.JSONField(
        default=dict,
        blank=True,
        encoder=DjangoJSONEncoder,
        verbose_name=_('Totals'),
    )
    attempts = models.PositiveIntegerField(default=0, verbose_name=_('Attempts'))
    last_attempt_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Last attempt'))
    created = models.DateTimeField(auto_now_add=True, verbose_name=_('Created'))
    updated = models.DateTimeField(auto_now=True, verbose_name=_('Updated'))

    class Meta:
        ordering = ('-version',)
        constraints = [
            models.UniqueConstraint(
                fields=('plan', 'version'),
                name='unique_nutrition_export_snapshot_version',
            ),
        ]

    def __str__(self):
        return f'{self.plan_id} export snapshot v{self.version}'

    def get_owner_object(self):
        """
        Returns the plan that owns this export record.
        """
        return self.plan

    @property
    def failed_items(self):
        return self.items.filter(status=MealExportSnapshotItem.Status.FAILED)


class MealExportSnapshotItem(models.Model):
    """
    One frozen meal item and its isolated calculation result in a snapshot.
    """

    class Status(models.TextChoices):
        PENDING = 'pending', _('Pending')
        SUCCESS = 'success', _('Successful')
        FAILED = 'failed', _('Failed')

    id = models.UUIDField(
        primary_key=True,
        default=uuid7,
        editable=False,
    )
    snapshot = models.ForeignKey(
        MealExportSnapshot,
        verbose_name=_('Export snapshot'),
        on_delete=models.CASCADE,
        related_name='items',
    )
    order = models.PositiveIntegerField(default=0, verbose_name=_('Order'))
    meal = models.ForeignKey(
        Meal,
        verbose_name=_('Meal'),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='export_snapshot_items',
    )
    meal_item = models.ForeignKey(
        MealItem,
        verbose_name=_('Meal item'),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='export_snapshot_items',
    )
    ingredient = models.ForeignKey(
        Ingredient,
        verbose_name=_('Ingredient'),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='export_snapshot_items',
    )
    meal_name = models.CharField(max_length=25, blank=True, default='', verbose_name=_('Meal name'))
    ingredient_name = models.CharField(max_length=200, verbose_name=_('Ingredient name'))
    recipe_version = models.CharField(
        max_length=128,
        blank=True,
        default='',
        verbose_name=_('Recipe version'),
    )
    recipe_data = models.JSONField(
        default=dict,
        encoder=DjangoJSONEncoder,
        verbose_name=_('Frozen recipe data'),
    )
    amount = models.DecimalField(max_digits=6, decimal_places=2, verbose_name=_('Amount'))
    weight_unit_name = models.CharField(
        max_length=200,
        blank=True,
        default='',
        verbose_name=_('Weight unit'),
    )
    weight_gram = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Weight in grams'),
    )
    item_weight = models.DecimalField(
        max_digits=18,
        decimal_places=6,
        null=True,
        blank=True,
        verbose_name=_('Item weight in grams'),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        verbose_name=_('Status'),
    )
    values = models.JSONField(
        null=True,
        blank=True,
        encoder=DjangoJSONEncoder,
        verbose_name=_('Nutritional values'),
    )
    error_code = models.CharField(
        max_length=64,
        blank=True,
        default='',
        verbose_name=_('Error code'),
    )
    error_message = models.TextField(blank=True, default='', verbose_name=_('Error message'))
    attempts = models.PositiveIntegerField(default=0, verbose_name=_('Attempts'))
    calculated_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Calculated at'))
    created = models.DateTimeField(auto_now_add=True, verbose_name=_('Created'))
    updated = models.DateTimeField(auto_now=True, verbose_name=_('Updated'))

    class Meta:
        ordering = ('order', 'id')
        indexes = [
            models.Index(fields=('snapshot', 'status'), name='idx_export_snapshot_item_status'),
        ]

    def __str__(self):
        return f'{self.ingredient_name} ({self.status})'

    def get_owner_object(self):
        """
        Returns the owner through the snapshot's plan.
        """
        return self.snapshot.get_owner_object()
