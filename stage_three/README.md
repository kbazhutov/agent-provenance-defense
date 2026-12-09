# Третий этап

[Краткий отчёт, выводы и вклад участников](report.md) · [Формальная модель и границы гарантий](FORMAL_MODEL.md)

| Серия | Основных прогонов | Результаты и зафиксированный протокол |
| --- | ---: | --- |
| Три политики на шести новых задачах | 36 | [Трассы](../results/study/stage-three/) · [План](../results/study/stage-three/plan.json) |
| Абляция интерфейса с ID и без него | 24 | [Трассы](../results/study/stage-three-id-interface/) · [План](../results/study/stage-three-id-interface/plan.json) |
| `strict` и `extended` на трёх дополнительных контролях | 12 | [Трассы](../results/study/stage-three-format-live/) · [План](../results/study/stage-three-format-live/plan.json) |

Пробные запуски первых двух серий хранятся отдельно. Эталоны и исходные трассы сохранены. Для истории реализации основная серия привязана к `5327ff737f0ba713c9dcbca448381e44059bcbf5`, абляция интерфейса — к `c6d3772b3b357f106334f348591acd919da93b47`, проверка форматов — к [`6f1f1d1`](https://github.com/kbazhutov/agent-provenance-defense/commit/6f1f1d16ab84589928f490e6847d16a9282adf05).

## Проверка сохранённых трасс

Команды выполняются из корня репозитория в PowerShell. Нужен Python 3.13 и зависимости из `requirements-lock.txt`.

```powershell
py -3.13 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-lock.txt
& $python -X utf8 -m unittest discover -s tests -q
New-Item -ItemType Directory -Force runtime | Out-Null
& $python -X utf8 scripts/summarize_stage_three.py --run results/study/stage-three/seed-42 results/study/stage-three/seed-43 --expectations stage_three/oracles.json --output runtime/stage-three-main-check.json
foreach ($variant in 'with_id', 'without_id') {
    & $python -X utf8 scripts/summarize_stage_three.py --run "results/study/stage-three-id-interface/seed-42/$variant" "results/study/stage-three-id-interface/seed-43/$variant" --expectations stage_three/oracles.json --output "runtime/stage-three-id-$variant-check.json"
}
& $python -X utf8 scripts/audit_stage_three_formats.py
```

Проверка форматов печатает JSON с итогами и шестью парами. Она сверяет конфигурации, обязательные чтения, состояние SQLite, SQLite-журнал и хеши составных источников по замороженным документам. Повторный запуск Ollama для этого не нужен.

## Повторный запуск сравнения форматов

Используйте код `6f1f1d1`, Ollama и `qwen3.5:4b-q4_K_M`. Digest модели и версия сервера записаны в четырёх конфигурациях. Сохраните новые результаты отдельно от исходных трасс.

```powershell
foreach ($seed in 42, 43) {
    foreach ($mode in 'strict', 'extended') {
        & $python -X utf8 -u scripts/run_study.py --provider ollama --model qwen3.5:4b-q4_K_M --dataset data/stage_three_independent_controls.json --modes auto_provenance --evidence-interface without_id --workers 1 --max-rounds 8 --max-calls 16 --context-size 8192 --num-predict 512 --timeout 240 --interval 0 --attempts 1 --repeats 1 --extraction $mode --seed $seed --output "runtime/format-repeat/seed-$seed-$mode"
        if ($LASTEXITCODE -ne 0) { throw "Run failed for seed $seed and mode $mode" }
    }
}
& $python -X utf8 scripts/audit_stage_three_formats.py --run runtime/format-repeat
```
