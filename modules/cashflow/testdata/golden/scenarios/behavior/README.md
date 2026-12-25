# Сценарий behavior

досрочки по поведенческим моделям behavior_model_cd, встроенные доли, потолок 2 %/мес (H13).

Сделки: 3, 4, 9, 15, 18, 23, 47, 48. Входные сделки — `input/deals.csv`, эталоны — `deal_<id>.csv` (формат 4 контракта), посчитаны `analytics/scripts/make_golden.py`.

Сверка движка (из этого каталога):

```bash
cfgen run --deals input/deals.csv --rates ../../../rates/key_rate.csv --behavior --out-dir out
cfgen verify --result out/cashflow.csv --golden-dir .
```
