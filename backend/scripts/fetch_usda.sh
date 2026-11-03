#!/usr/bin/env bash
# Download the USDA FoodData Central releases Carefity imports (prd/03 §6.1) into .data/usda.
#
# Public domain (CC0). Foundation is pinned to 2026-04-30: the 2026-10-29 Foundation zip
# ships without food.csv and food_nutrient.csv. Change a release here, and the CI cache key
# changes with it. Skips files already present.
set -euo pipefail
cd "$(dirname "$0")/.."
dest=.data/usda
mkdir -p "$dest"
for name in \
  FoodData_Central_foundation_food_csv_2026-04-30 \
  FoodData_Central_sr_legacy_food_csv_2018-04 \
  FoodData_Central_survey_food_csv_2024-10-31; do
  if [ ! -f "$dest/$name/$name/food.csv" ] && [ ! -f "$dest/$name/food.csv" ]; then
    curl -sfL --retry 3 -o "$dest/$name.zip" "https://fdc.nal.usda.gov/fdc-datasets/$name.zip"
    unzip -oq "$dest/$name.zip" -d "$dest/$name"
    rm "$dest/$name.zip"
  fi
done
