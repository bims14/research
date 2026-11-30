# Воспроизведение Smart Bidding Research

Из корня рабочей папки запустите

```bash
bash research/smart_bidding/scripts/run.sh
```

Требуются Bash, Python 3.10+ со стандартной библиотекой, SQLite из Python и g++ с поддержкой C++20. Рабочие таблицы занимают около 440 МБ. Скрипт читает семь исходных CSV, включая потоковое чтение исходного файла ленты объёмом 3,2 ГиБ. Исходники остаются неизменными. Результаты, модели и SVG перезаписываются в этой папке.

По умолчанию промежуточные файлы сохраняются в .work внутри исследования. Повторный запуск использует завершённый импорт и файл признаков ленты, затем повторяет подготовку, обучение, сравнение и тесты. При смене входных файлов укажите новую рабочую папку. Можно задать DRIVEE_DATA для источника CSV и DRIVEE_WORK для промежуточных данных.

```bash
DRIVEE_WORK=/tmp/drivee-bidding-reproduce bash research/smart_bidding/scripts/run.sh
```

- [Краткий итог](executive_summary.md) и [полный отчёт](report.md)
- [Формулы](mathematical_model.md) и [происхождение цен](price_formation.md)
- [Метрики выигрыша и завершения](bid_probability_metrics.csv), [кривые цен](price_response_curves.csv) и [поддержка ставок](bid_support.csv)
- [Сценарии](sensitivity_analysis.csv), [сравнение стратегий](strategy_comparison.csv) и [условия причинной идентификации](causal_identification.md)
- [Спецификация](product_specification.md), [план эксперимента](ab_test_plan.md) и [литература](literature_review.md)

Для дополнительного сравнения с CatBoost после основного прогона можно запустить скрипт ниже в Python-окружении с CatBoost, NumPy и scikit-learn. Установить пакеты в текущей среде не удалось. Результаты такого сравнения в основной отчёт не включены.

```bash
DRIVEE_WORK="$PWD/research/smart_bidding/.work" python3 research/smart_bidding/scripts/catboost_benchmark.py
```
