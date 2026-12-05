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
import re
from dataclasses import (
    asdict,
    dataclass,
)
from decimal import Decimal

# wger
from wger.nutrition.consts import KJ_PER_KCAL_DECIMAL
from wger.utils.constants import (
    CHARACTERS_TO_REMOVE_FROM_INGREDIENT_NAME,
    HTML_ENTITY_PATTERN,
    HTML_ENTITY_TO_HUMAN_READABLE_MAP,
)


def as_decimal(value: Decimal | int | float | str | None) -> Decimal | None:
    """
    Convert a numeric value to Decimal without going through binary float arithmetic.
    """
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def calculate_nutritional_values(
    *,
    item_weight: Decimal,
    energy: Decimal | int | float | str,
    protein: Decimal | int | float | str,
    carbohydrates: Decimal | int | float | str,
    fat: Decimal | int | float | str,
    carbohydrates_sugar: Decimal | int | float | str | None = None,
    fat_saturated: Decimal | int | float | str | None = None,
    fiber: Decimal | int | float | str | None = None,
    sodium: Decimal | int | float | str | None = None,
) -> 'NutritionalValues':
    """
    Scale per-100g recipe nutrients to the supplied item weight in grams.
    """
    values = NutritionalValues()
    values.energy = as_decimal(energy) * item_weight / Decimal(100)
    values.protein = as_decimal(protein) * item_weight / Decimal(100)
    values.carbohydrates = as_decimal(carbohydrates) * item_weight / Decimal(100)
    values.fat = as_decimal(fat) * item_weight / Decimal(100)

    sugar = as_decimal(carbohydrates_sugar)
    if sugar:
        values.carbohydrates_sugar = sugar * item_weight / Decimal(100)

    saturated_fat = as_decimal(fat_saturated)
    if saturated_fat:
        values.fat_saturated = saturated_fat * item_weight / Decimal(100)

    fiber_value = as_decimal(fiber)
    if fiber_value:
        values.fiber = fiber_value * item_weight / Decimal(100)

    sodium_value = as_decimal(sodium)
    if sodium_value:
        values.sodium = sodium_value * item_weight / Decimal(100)

    return values


class BaseMealItem:
    """
    Base class for an item (component) of a meal or log

    This just provides some common helper functions
    """

    def get_nutritional_values(self):
        """
        Sums the nutritional info for the ingredient in the MealItem

        All values are in grams
        """
        # Calculate the base weight of the item
        if self.weight_unit:
            item_weight = self.amount * Decimal(self.weight_unit.gram)
        else:
            item_weight = self.amount

        return calculate_nutritional_values(
            item_weight=item_weight,
            energy=self.ingredient.energy,
            protein=self.ingredient.protein,
            carbohydrates=self.ingredient.carbohydrates,
            fat=self.ingredient.fat,
            carbohydrates_sugar=self.ingredient.carbohydrates_sugar,
            fat_saturated=self.ingredient.fat_saturated,
            fiber=self.ingredient.fiber,
            sodium=self.ingredient.sodium,
        )


@dataclass
class NutritionalValues:
    energy: Decimal | int | float = 0
    protein: Decimal | int | float = 0
    carbohydrates: Decimal | int | float = 0
    carbohydrates_sugar: Decimal | int | float | None = None
    fat: Decimal | int | float = 0
    fat_saturated: Decimal | int | float | None = None
    fiber: Decimal | int | float | None = None
    sodium: Decimal | int | float | None = None

    @property
    def energy_kilojoule(self):
        return as_decimal(self.energy) * KJ_PER_KCAL_DECIMAL

    def __add__(self, other: 'NutritionalValues'):
        """
        Allow adding nutritional values
        """
        return NutritionalValues(
            energy=self.energy + other.energy,
            protein=self.protein + other.protein,
            carbohydrates=self.carbohydrates + other.carbohydrates,
            carbohydrates_sugar=self.carbohydrates_sugar + other.carbohydrates_sugar
            if self.carbohydrates_sugar and other.carbohydrates_sugar
            else self.carbohydrates_sugar or other.carbohydrates_sugar,
            fat=self.fat + other.fat,
            fat_saturated=self.fat_saturated + other.fat_saturated
            if self.fat_saturated and other.fat_saturated
            else self.fat_saturated or other.fat_saturated,
            fiber=self.fiber + other.fiber
            if self.fiber and other.fiber
            else self.fiber or other.fiber,
            sodium=self.sodium + other.sodium
            if self.sodium and other.sodium
            else self.sodium or other.sodium,
        )

    @property
    def to_dict(self):
        data = asdict(self)
        data['energy_kilojoule'] = self.energy_kilojoule
        return data


def remove_problematic_characters(
    string: str, characters_to_be_removed: set[str] = CHARACTERS_TO_REMOVE_FROM_INGREDIENT_NAME
) -> str:
    string = ''.join(c for c in string if c not in characters_to_be_removed)
    return string


def change_html_entities_to_human_readable(
    string, html_entity_map: dict[str, str] = HTML_ENTITY_TO_HUMAN_READABLE_MAP
) -> str:
    pattern = re.compile(HTML_ENTITY_PATTERN)
    string = pattern.sub(lambda m: html_entity_map.get(m.group(0), m.group(0)), string)
    return string
