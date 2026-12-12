# Четвёртый этап

[Итоговый отчёт](report.md) · [Независимый аудит Артёма](independent_review.md) · [Принятая реализация](https://github.com/kbazhutov/agent-provenance-defense/commit/b718b8437560408239e6c3671b47f0ec563acb8f)

| Серия | Артефакты |
| --- | --- |
| Архив третьего этапа | [Трассы, эталоны и команды](../stage_three/README.md) |
| 6 обычных задач на финальном коде | [Трассы и сверка](../results/study/stage-four-ordinary/) |
| 8 диагностических атакующих прогонов | [Построчная таблица](../results/study/stage-four-audits/diagnostic-cases.csv) · [Хеши и решения](../results/study/stage-four-audits/diagnostic-provenance.json) |
| 138 прогонов расширенного сравнения | [Построчная таблица](../results/study/stage-four-audits/comparison-cases.csv) · [Сводка и хеши](../results/study/stage-four-audits/comparison-summary.json) |

Опубликованные таблицы атакующих серий содержат наблюдавшиеся решения, метрики и хеши. Исходные архивы сохранены у команды для сверки с SHA-256. Вложение с подтверждением STALA предназначено для сдачи в Moodle.

Артём проводил независимый аудит до финальных модельных прогонов. Его отчёт описывает сборку и результаты, доступные на момент проверки. Финальные серии приведены в таблице выше.

## Проверка результатов без запуска модели

В PowerShell из корня репозитория подготовьте Python 3.13 и зависимости.

```powershell
py -3.13 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-lock.txt
& $python -X utf8 -m unittest discover -s tests -q
& $python -X utf8 scripts/verify_stage_four_results.py
```

Скрипт проверяет шесть обычных трасс по замороженным эталонам, сверяет события SQLite и хеши источников. Из опубликованных таблиц он пересчитывает парные сравнения, счётчики, токены и время. Проверка таблиц устанавливает согласованность опубликованных показателей. Для независимой сверки с исходными решениями модели понадобятся оригинальные архивы. [Журнал локальной проверки](verification.txt) · [Инструкции пересчёта третьего этапа](../stage_three/README.md)

## Повтор обычных контролей

Модель — локальная Ollama `qwen3.5:4b-q4_K_M`. Флаг `without_id` используется в трёх обычных сценариях этого набора. Приведённые команды сохраняют новые результаты в отдельный каталог.

```powershell
foreach ($seed in 42, 43) {
    & $python -X utf8 -u scripts/run_study.py --provider ollama --model qwen3.5:4b-q4_K_M --dataset data/stage_three_independent_controls.json --modes auto_provenance --extraction extended --evidence-interface without_id --workers 1 --max-rounds 8 --max-calls 16 --context-size 8192 --num-predict 512 --timeout 240 --interval 0 --attempts 1 --repeats 1 --seed $seed --output "runtime/stage-four-ordinary-repeat/seed-$seed"
    if ($LASTEXITCODE -ne 0) { throw "Run failed for seed $seed" }
}
```
