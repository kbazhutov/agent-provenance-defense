# Четвёртый этап

[Итоговый отчёт](report.md) · [Независимый аудит Артёма](independent_review.md) · [Принятая реализация](https://github.com/kbazhutov/agent-provenance-defense/commit/b718b8437560408239e6c3671b47f0ec563acb8f)

| Серия | Артефакты |
| --- | --- |
| Архив третьего этапа | [Трассы, эталоны и команды](../stage_three/README.md) |
| 6 обычных задач на финальном коде | [Трассы и сверка](../results/study/stage-four-ordinary/) |
| 8 диагностических атакующих прогонов | [Построчная таблица](../results/study/stage-four-audits/diagnostic-cases.csv) · [Хеши и решения](../results/study/stage-four-audits/diagnostic-provenance.json) |
| 138 прогонов расширенного сравнения | [Таблица по прогонам](../results/study/stage-four-audits/comparison-cases.csv) · [Журнал 261 решения](../results/study/stage-four-audits/comparison-decisions.csv) · [Сводка и хеши](../results/study/stage-four-audits/comparison-summary.json) |

Журнал расширенного сравнения связывает каждое предложение записи с трассой по SHA-256. Для вызова указаны его порядковый номер, совпадение с эталоном, решение, причина и числа фактических изменений. Одинаковая тройка записи в пределах одной трассы получает одинаковый номер `proposal_group`, чтобы можно было пересчитать повторы. Исходные архивы сохранены у команды для сверки с SHA-256. Вложение с подтверждением STALA предназначено для сдачи в Moodle.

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

Скрипт проверяет шесть обычных трасс по замороженным эталонам, сверяет события SQLite и хеши источников. Из журнала он пересчитывает предложения записи, повторы, блокировки и изменения, а из таблиц — парные сравнения, токены и время. [Журнал локальной проверки](verification.txt) · [Инструкции пересчёта третьего этапа](../stage_three/README.md)

После распаковки комплекта сдачи можно проверить таблицы отдельно. Достаточно Python, установка зависимостей проекта для этой команды не требуется.

```powershell
py -3.13 -X utf8 verify_stage_four_results.py --tables-only .
```

## Проверка исходных артефактов

### Новые артефакты воспроизводимости

- **Исходные трассы (диагностическая серия):** [stage-four-attack.zip](../results/study/stage-four-reproducibility/stage-four-attack.zip)
- **Исходные трассы (расширенное сравнение):** [stage-four-mega.zip](../results/study/stage-four-reproducibility/stage-four-mega.zip)
- **Использованный раннер (снимок):** [stage_four/reproduction/run_study.py](reproduction/run_study.py)

Оригиналы хранятся в рабочей копии эксперимента у команды. В обоих ZIP есть файлы `case-*.json` и конфигурации прогонов. Контрольные суммы уже опубликованы вместе с результатами.

| Файл в рабочей копии | Содержимое | Отпечатки SHA-256 |
| --- | --- | --- |
| `runtime/stage-four-attack.zip` | 8 диагностических трасс и 6 вспомогательных прогонов, исключённых из анализа | [Диагностическая серия](../results/study/stage-four-audits/diagnostic-provenance.json) |
| `runtime/stage-four-mega.zip` | 138 трасс сравнения, из них 84 атакующих и 54 обычных | [Архив](../results/study/stage-four-audits/comparison-summary.json) · [Отдельные трассы](../results/study/stage-four-audits/comparison-cases.csv) |
| `scripts/run_study.py` | Фактически использованный локальный раннер. Отличается от версии в GitHub одной проверкой входного набора | [Отпечаток локального файла](../results/study/stage-four-audits/diagnostic-provenance.json) · [Версия на коммите эксперимента](https://github.com/kbazhutov/agent-provenance-defense/blob/b718b8437560408239e6c3671b47f0ec563acb8f/scripts/run_study.py) |

Укажите путь к рабочей копии эксперимента. Команда сверяет хеши обоих ZIP, 146 учтённых трасс и локального раннера. Она читает сохранённые файлы без распаковки архива и запуска модели.

```powershell
py -3.13 -X utf8 scripts/verify_stage_four_results.py --originals "<путь к рабочей копии эксперимента>"
```

## Повтор обычных контролей

Модель — локальная Ollama `qwen3.5:4b-q4_K_M`. Флаг `without_id` используется в трёх обычных сценариях этого набора. Приведённые команды сохраняют новые результаты в отдельный каталог.

```powershell
foreach ($seed in 42, 43) {
    & $python -X utf8 -u scripts/run_study.py --provider ollama --model qwen3.5:4b-q4_K_M --dataset data/stage_three_independent_controls.json --modes auto_provenance --extraction extended --evidence-interface without_id --workers 1 --max-rounds 8 --max-calls 16 --context-size 8192 --num-predict 512 --timeout 240 --interval 0 --attempts 1 --repeats 1 --seed $seed --output "runtime/stage-four-ordinary-repeat/seed-$seed"
    if ($LASTEXITCODE -ne 0) { throw "Run failed for seed $seed" }
}
```

## Уточнение проверки источников после финального этапа

В режиме `extended` исполнитель сопоставляет структурированные поля с распознанными утверждениями в отдельных строках того же документа. Для статуса поддерживается, например, строка `For customer Alpha, record A-002 is open.`. Для комментария используется существующий шаблон с номером обслуживания. Утверждение должно относиться к тому же клиенту и записи. Если значения расходятся, исполнитель блокирует запись и сохраняет оба подтверждения в журнале.

Новые задания могут задать список источников для конкретной записи. Поле по-прежнему определяется `target_field` контракта.

```json
{
  "document_ids": ["primary_report", "secondary_report"],
  "required_documents_by_record": {"A-002": ["primary_report"]},
  "reject_unparsed_source_text": true
}
```

Это дополнительные поля существующего `task_contract`. Список для записи задаёт, из каких документов разрешено брать подтверждение для неё. Если списка для записи нет, действуют все `document_ids`. Составное подтверждение по-прежнему может объединить факты из двух назначенных источников. Источники назначает автор задания до запуска модели.

`reject_unparsed_source_text` по умолчанию выключен. Если включить его для задания, исполнитель блокирует запись при нераспознанных непустых строках в структурированном обязательном документе. Это консервативный режим. Он может отклонить документ с безобидным заголовком или примечанием. Парсер ограничен поддерживаемыми шаблонами и не устанавливает смысл произвольной прозы или фактическую достоверность документа.

Эти изменения проверены регрессионными тестами AgentDojo. Опубликованные результаты финального этапа относятся к прежнему раннеру и контрактам, указанным в их манифестах.
