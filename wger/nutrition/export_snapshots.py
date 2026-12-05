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
import hashlib
import json
import logging
from decimal import Decimal

# Django
from django.db.models import (
    Max,
    Prefetch,
)
from django.utils import timezone

# wger
from wger.nutrition.helpers import (
    NutritionalValues,
    calculate_nutritional_values,
)
from wger.nutrition.models import (
    MealExportSnapshot,
    MealExportSnapshotItem,
    MealItem,
)
from wger.nutrition.models.meal_export import RECIPE_NUTRIENT_FIELDS


logger = logging.getLogger(__name__)


def _canonical_json(value) -> str:
    return json.dumps(value, sort_keys=True, default=str, separators=(',', ':'))


def recipe_revision(ingredient) -> tuple[str, str]:
    """
    Return a stable recipe version and fingerprint for one ingredient.
    """
    recipe = {field: getattr(ingredient, field) for field in RECIPE_NUTRIENT_FIELDS}
    recipe['name'] = ingredient.name
    recipe['last_update'] = ingredient.last_update
    fingerprint = hashlib.sha256(_canonical_json(recipe).encode()).hexdigest()
    version = f'{ingredient.pk}:{ingredient.last_update.isoformat()}:{fingerprint[:12]}'
    return version, fingerprint


def freeze_meal_item(item: MealItem) -> dict:
    """
    Copy every value needed to recalculate an item into a versioned frozen payload.
    """
    recipe = {field: getattr(item.ingredient, field) for field in RECIPE_NUTRIENT_FIELDS}
    recipe.update(
        {
            'id': item.ingredient.pk,
            'name': item.ingredient.name,
            'last_update': item.ingredient.last_update.isoformat(),
        },
    )
    recipe_version, recipe_fingerprint = recipe_revision(item.ingredient)

    return {
        'meal_id': str(item.meal_id),
        'meal_order': item.meal.order,
        'meal_name': item.meal.name,
        'meal_item_id': str(item.id),
        'ingredient_id': item.ingredient_id,
        'ingredient_name': item.ingredient.name,
        'recipe_version': recipe_version,
        'recipe_fingerprint': recipe_fingerprint,
        'recipe': recipe,
        'amount': str(item.amount),
        'weight_unit_id': item.weight_unit_id,
        'weight_unit_name': item.weight_unit.name if item.weight_unit_id else '',
        'weight_gram': item.weight_unit.gram if item.weight_unit_id else None,
        'item_order': item.order,
    }


def calculate_frozen_values(frozen_item: dict) -> NutritionalValues:
    """
    Calculate one snapshot item from its frozen recipe payload.
    """
    recipe = frozen_item['recipe']
    amount = Decimal(frozen_item['amount'])
    weight_gram = (
        Decimal(str(frozen_item['weight_gram']))
        if frozen_item.get('weight_gram') is not None
        else None
    )
    item_weight = amount * weight_gram if weight_gram is not None else amount

    return calculate_nutritional_values(
        item_weight=item_weight,
        energy=recipe['energy'],
        protein=recipe['protein'],
        carbohydrates=recipe['carbohydrates'],
        fat=recipe['fat'],
        carbohydrates_sugar=recipe.get('carbohydrates_sugar'),
        fat_saturated=recipe.get('fat_saturated'),
        fiber=recipe.get('fiber'),
        sodium=recipe.get('sodium'),
    )


def _next_version(plan) -> int:
    current = MealExportSnapshot.objects.filter(plan=plan).aggregate(version_max=Max('version'))[
        'version_max'
    ]
    return (current or 0) + 1


def create_meal_export_snapshot(
    plan,
    *,
    requested_by=None,
    trigger=MealExportSnapshot.Trigger.MANUAL,
):
    """
    Freeze the current plan recipes and calculate every item independently.
    """
    snapshot = MealExportSnapshot.objects.create(
        plan=plan,
        version=_next_version(plan),
        status=MealExportSnapshot.Status.RUNNING,
        trigger=trigger,
        requested_by=requested_by,
    )

    frozen_items = []
    meals = plan.meal_set.order_by('order', 'id').prefetch_related(
        Prefetch(
            'mealitem_set',
            queryset=MealItem.objects.select_related('ingredient', 'weight_unit').order_by(
                'order',
                'id',
            ),
        ),
    )
    meal_count = 0
    for meal in meals:
        meal_count += 1
        for item in meal.mealitem_set.all():
            frozen = freeze_meal_item(item)
            frozen_items.append(frozen)
            item_weight = (
                Decimal(frozen['amount']) * Decimal(str(frozen['weight_gram']))
                if frozen['weight_gram'] is not None
                else Decimal(frozen['amount'])
            )
            MealExportSnapshotItem.objects.create(
                snapshot=snapshot,
                order=len(frozen_items),
                meal=item.meal,
                meal_item=item,
                ingredient=item.ingredient,
                meal_name=frozen['meal_name'],
                ingredient_name=frozen['ingredient_name'],
                recipe_version=frozen['recipe_version'],
                recipe_data=frozen,
                amount=item.amount,
                weight_unit_name=frozen['weight_unit_name'],
                weight_gram=frozen['weight_gram'],
                item_weight=item_weight.quantize(Decimal('0.000001')),
                status=MealExportSnapshotItem.Status.PENDING,
            )

    fingerprint_source = '\n'.join(sorted(item['recipe_fingerprint'] for item in frozen_items))
    snapshot.recipe_fingerprint = hashlib.sha256(fingerprint_source.encode()).hexdigest()
    snapshot.meal_count = meal_count
    snapshot.item_count = len(frozen_items)
    snapshot.save(update_fields=['recipe_fingerprint', 'meal_count', 'item_count', 'updated'])

    run_meal_export_snapshot(snapshot)
    return snapshot


def _refresh_snapshot_totals(snapshot: MealExportSnapshot) -> None:
    success_items = snapshot.items.filter(status=MealExportSnapshotItem.Status.SUCCESS)
    failure_count = snapshot.items.filter(status=MealExportSnapshotItem.Status.FAILED).count()
    success_count = success_items.count()

    totals = NutritionalValues()
    for item in success_items:
        totals += calculate_frozen_values(item.recipe_data)

    snapshot.success_count = success_count
    snapshot.failure_count = failure_count
    snapshot.totals = totals.to_dict

    if failure_count == 0:
        snapshot.status = MealExportSnapshot.Status.COMPLETED
    elif success_count > 0:
        snapshot.status = MealExportSnapshot.Status.PARTIAL
    else:
        snapshot.status = MealExportSnapshot.Status.FAILED

    snapshot.save(
        update_fields=[
            'success_count',
            'failure_count',
            'totals',
            'status',
            'updated',
        ],
    )


def run_meal_export_snapshot(snapshot: MealExportSnapshot) -> MealExportSnapshot:
    """
    Calculate pending and failed items, keeping successful item results intact.
    """
    snapshot.attempts += 1
    snapshot.last_attempt_at = timezone.now()
    snapshot.status = MealExportSnapshot.Status.RUNNING
    snapshot.save(update_fields=['attempts', 'last_attempt_at', 'status', 'updated'])

    retryable_items = snapshot.items.filter(
        status__in=[
            MealExportSnapshotItem.Status.PENDING,
            MealExportSnapshotItem.Status.FAILED,
        ],
    ).order_by('order', 'id')

    for item in retryable_items:
        item.attempts += 1
        try:
            values = calculate_frozen_values(item.recipe_data)
            item.values = values.to_dict
            item.status = MealExportSnapshotItem.Status.SUCCESS
            item.error_code = ''
            item.error_message = ''
        except Exception as exc:  # noqa: BLE001 - one bad recipe must not stop the batch
            logger.exception('Meal export snapshot item %s failed', item.pk)
            item.values = None
            item.status = MealExportSnapshotItem.Status.FAILED
            item.error_code = type(exc).__name__[:64]
            item.error_message = str(exc)[:2000]
        item.calculated_at = timezone.now()
        item.save(
            update_fields=[
                'attempts',
                'values',
                'status',
                'error_code',
                'error_message',
                'calculated_at',
                'updated',
            ],
        )

    _refresh_snapshot_totals(snapshot)
    return snapshot


def retry_meal_export_snapshot(snapshot: MealExportSnapshot) -> MealExportSnapshot:
    """
    Retry the failed and pending items in the same snapshot version.
    """
    has_retryable_items = snapshot.items.filter(
        status__in=[
            MealExportSnapshotItem.Status.PENDING,
            MealExportSnapshotItem.Status.FAILED,
        ],
    ).exists()
    if has_retryable_items:
        run_meal_export_snapshot(snapshot)
    return snapshot
