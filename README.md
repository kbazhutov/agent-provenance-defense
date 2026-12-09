# Agent Provenance Defense

[Отчёт за третий этап](stage_three/report.md) · [Воспроизведение](stage_three/README.md) · [Результаты и архив](results/README.md) · [Код](src/) · [Тесты](tests/)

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
.\.venv\Scripts\python.exe -u scripts/run_study.py --provider ollama --model qwen3.5:4b-q4_K_M --scenario clean_status --modes none --output runtime/qwen35-baseline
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

Отчёты и данные по более ранним версиям эксперимента перечислены в [указателе результатов](results/README.md).
