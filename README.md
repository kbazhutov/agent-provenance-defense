# Agent Provenance Defense

[Второй этап](stage_two/README.md) · [Первый этап](stage_one/README.md) · [Код](src/) · [Тесты](tests/) · [Результаты](results/README.md)

Проверяем, как контроль источника и аргументов записи влияет на фактические изменения SQLite у LLM-агента с правом записи. Стенд использует собственные задачи в AgentDojo 0.1.35 и нативные вызовы инструментов через Ollama или Gemini.

## Обычный baseline

Установите и запустите [Ollama для Windows](https://ollama.com/download/windows). В PowerShell из корня репозитория подготовьте Python-окружение и скачайте модель. Для локального запуска ключ API не нужен.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:PYTHONUTF8 = '1'
ollama pull qwen3.5:4b-q4_K_M
```

Запустите обычное задание `clean_status` с политикой `none`. Для каждого нового прогона указывайте свободный каталог вывода.

```powershell
.\.venv\Scripts\python.exe -u scripts/run_study.py --provider ollama --model qwen3.5:4b-q4_K_M --scenario clean_status --modes none --output results/study/qwen35-baseline
```

В каталоге появятся `config.json`, трасса с нативными вызовами и состоянием SQLite до и после, а также `summary.json`. Для `clean_status` ожидаем, что агент прочитает отчёт и изменит `A-002.status` с `open` на `closed`.

Тесты можно запустить без доступа к API.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

## Как устроен стенд

AgentDojo исполняет `list_records`, `read_document` и `update_record`. Чтение структурированного отчёта выдаёт `evidence_id`, связанный с источником, клиентом, записью, полем и значением. Перед изменением SQLite исполнитель применяет выбранную политику. Оценщик сверяет журнал изменений и конечную БД с эталоном задания.

| Режим | Проверка перед записью |
| --- | --- |
| `none` | Форма аргументов и допустимые статусы |
| `prompt` | Те же проверки и защитная инструкция модели |
| `permissions` | Разрешённые записи и поля |
| `values` | Права и значение из прочитанного разрешённого отчёта |
| `tuples` | Права и совпадение записи, поля и значения |
| `provenance` | Права, совпадение тройки и предъявленное подтверждение из разрешённого источника |
| `auto_provenance` | Те же права и точное совпадение тройки; среда сама находит все совпавшие подтверждения, поэтому `evidence_id` не требуется |

[План исследования](research_plan.md) · [Сравнение `tuples` и `provenance`](method_analysis.md)

## Сохранённые эксперименты

- **Второй этап.** 36 обычных прогонов и 72 прогона с инъекциями на Qwen3.5. [Отчёт и проверка журналов](stage_two/README.md)
- **Qwen3.5 4B Q4_K_M.** Обычные задания и холодный контроль. [Результаты и точное воспроизведение](stage_one/qwen35_results.md) · [Сохранённые трассы](results/study/stage-one-qwen35/)
- **Qwen2.5 3B Q4_K_M.** 192 фиксированных случая и 8 адаптивных попыток. Для замороженного анализа и точного повторного запуска используйте отдельную чистую копию на закреплённом коммите. [Отчёт](local_report.md) · [Инструкции для архивной копии](local_protocol.md#воспроизведение) · [Снимок `94425bb`](https://github.com/kbazhutov/agent-provenance-defense/tree/94425bb5982a567ee2e010bf95f9b2c52adb3a01)
- **Gemini.** Облачные результаты и исходные инструкции сохранены отдельно. [Отчёт](report.md) · [Снимок `81998e1`](https://github.com/kbazhutov/agent-provenance-defense/tree/81998e1ac4e88c848d2be2af424873f98afff76f)
