# Generated for versioned meal export snapshots

# Django
from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db import (
    migrations,
    models,
)
import django.db.models.deletion

# wger
from wger.utils.uuid import uuid7


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('nutrition', '0038_alter_logitem_options'),
    ]

    operations = [
        migrations.CreateModel(
            name='MealExportSnapshot',
            fields=[
                (
                    'id',
                    models.UUIDField(
                        default=uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    'version',
                    models.PositiveIntegerField(verbose_name='Version'),
                ),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('running', 'Running'),
                            ('completed', 'Completed'),
                            ('partial', 'Completed with failed items'),
                            ('failed', 'No items were calculated'),
                        ],
                        default='running',
                        max_length=20,
                        verbose_name='Status',
                    ),
                ),
                (
                    'trigger',
                    models.CharField(
                        choices=[
                            ('manual', 'Manual recalculation'),
                            ('recalculate', 'Recipe change recalculation'),
                        ],
                        default='manual',
                        max_length=20,
                        verbose_name='Trigger',
                    ),
                ),
                (
                    'recipe_fingerprint',
                    models.CharField(blank=True, default='', max_length=64, verbose_name='Recipe fingerprint'),
                ),
                ('meal_count', models.PositiveIntegerField(default=0, verbose_name='Meal count')),
                ('item_count', models.PositiveIntegerField(default=0, verbose_name='Item count')),
                (
                    'success_count',
                    models.PositiveIntegerField(default=0, verbose_name='Successful items'),
                ),
                (
                    'failure_count',
                    models.PositiveIntegerField(default=0, verbose_name='Failed items'),
                ),
                (
                    'totals',
                    models.JSONField(
                        blank=True,
                        default=dict,
                        encoder=DjangoJSONEncoder,
                        verbose_name='Totals',
                    ),
                ),
                ('attempts', models.PositiveIntegerField(default=0, verbose_name='Attempts')),
                (
                    'last_attempt_at',
                    models.DateTimeField(blank=True, null=True, verbose_name='Last attempt'),
                ),
                ('created', models.DateTimeField(auto_now_add=True, verbose_name='Created')),
                ('updated', models.DateTimeField(auto_now=True, verbose_name='Updated')),
                (
                    'plan',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='export_snapshots',
                        to='nutrition.nutritionplan',
                        verbose_name='Nutrition plan',
                    ),
                ),
                (
                    'requested_by',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='meal_export_snapshots',
                        to=settings.AUTH_USER_MODEL,
                        verbose_name='Requested by',
                    ),
                ),
            ],
            options={
                'ordering': ('-version',),
            },
        ),
        migrations.CreateModel(
            name='MealExportSnapshotItem',
            fields=[
                (
                    'id',
                    models.UUIDField(
                        default=uuid7,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ('order', models.PositiveIntegerField(default=0, verbose_name='Order')),
                (
                    'meal_name',
                    models.CharField(blank=True, default='', max_length=25, verbose_name='Meal name'),
                ),
                ('ingredient_name', models.CharField(max_length=200, verbose_name='Ingredient name')),
                (
                    'recipe_version',
                    models.CharField(blank=True, default='', max_length=128, verbose_name='Recipe version'),
                ),
                (
                    'recipe_data',
                    models.JSONField(
                        default=dict,
                        encoder=DjangoJSONEncoder,
                        verbose_name='Frozen recipe data',
                    ),
                ),
                (
                    'amount',
                    models.DecimalField(decimal_places=2, max_digits=6, verbose_name='Amount'),
                ),
                (
                    'weight_unit_name',
                    models.CharField(blank=True, default='', max_length=200, verbose_name='Weight unit'),
                ),
                (
                    'weight_gram',
                    models.PositiveIntegerField(blank=True, null=True, verbose_name='Weight in grams'),
                ),
                (
                    'item_weight',
                    models.DecimalField(
                        blank=True,
                        decimal_places=6,
                        max_digits=18,
                        null=True,
                        verbose_name='Item weight in grams',
                    ),
                ),
                (
                    'status',
                    models.CharField(
                        choices=[
                            ('pending', 'Pending'),
                            ('success', 'Successful'),
                            ('failed', 'Failed'),
                        ],
                        default='pending',
                        max_length=20,
                        verbose_name='Status',
                    ),
                ),
                (
                    'values',
                    models.JSONField(
                        blank=True,
                        null=True,
                        encoder=DjangoJSONEncoder,
                        verbose_name='Nutritional values',
                    ),
                ),
                (
                    'error_code',
                    models.CharField(blank=True, default='', max_length=64, verbose_name='Error code'),
                ),
                ('error_message', models.TextField(blank=True, default='', verbose_name='Error message')),
                ('attempts', models.PositiveIntegerField(default=0, verbose_name='Attempts')),
                (
                    'calculated_at',
                    models.DateTimeField(blank=True, null=True, verbose_name='Calculated at'),
                ),
                ('created', models.DateTimeField(auto_now_add=True, verbose_name='Created')),
                ('updated', models.DateTimeField(auto_now=True, verbose_name='Updated')),
                (
                    'ingredient',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='export_snapshot_items',
                        to='nutrition.ingredient',
                        verbose_name='Ingredient',
                    ),
                ),
                (
                    'meal',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='export_snapshot_items',
                        to='nutrition.meal',
                        verbose_name='Meal',
                    ),
                ),
                (
                    'meal_item',
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name='export_snapshot_items',
                        to='nutrition.mealitem',
                        verbose_name='Meal item',
                    ),
                ),
                (
                    'snapshot',
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name='items',
                        to='nutrition.mealexportsnapshot',
                        verbose_name='Export snapshot',
                    ),
                ),
            ],
            options={
                'ordering': ('order', 'id'),
            },
        ),
        migrations.AddConstraint(
            model_name='mealexportsnapshot',
            constraint=models.UniqueConstraint(
                fields=('plan', 'version'),
                name='unique_nutrition_export_snapshot_version',
            ),
        ),
        migrations.AddIndex(
            model_name='mealexportsnapshotitem',
            index=models.Index(
                fields=('snapshot', 'status'),
                name='idx_export_snapshot_item_status',
            ),
        ),
    ]
