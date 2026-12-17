# Инструкция для бота: монитор take/stop

Рабочая директория команд: корень репозитория `coin-trader`.
Сервер слушает только `http://127.0.0.1:8000`. Снаружи он недоступен.
Сейчас монитор **только следит за ценой** и пишет отчёт. Реальных покупок/продаж нет.
`/api/buy` и `/api/sell` — заглушки, их не вызывай.

## Когда что использовать

| Цель | Способ |
|------|--------|
| Запустить монитор и **дождаться** take/miss в этой же команде | CLI (`monitor.py`) |
| Запустить монитор **в фоне** и потом проверять статус | HTTP (сервер должен уже работать) |
| Посмотреть все jobs / остановить job | HTTP |

## Предпосылки

1. Зависимости установлены в `.venv`.
2. В `.env` есть `JUPITER_API_KEY` (и при необходимости `HELIUS_API_KEY`).
3. Для HTTP сначала подними сервер:

```bash
.venv/bin/python main.py
```

Проверка, что сервер жив:

```bash
curl -s http://127.0.0.1:8000/api/status
```

Ожидаемый ответ: `{"ok":true}`.

## Параметры монитора

Обязательные:

- `mint` — mint-адрес токена (строка Solana pubkey)
- `take` — take-profit в **процентах роста** от entry (например `20` = +20%)
- `stop` — stop-loss в **процентах падения** от entry (например `10` = −10%)

Опциональные:

- `entry` — входная цена (`outAmount/inAmount` для token→SOL). Если не задана, берётся первая котировка Jupiter
- `interval` / `interval_sec` — интервал опроса в секундах (по умолчанию `5`)
- `probe_amount` — объём probe в raw units токена (по умолчанию `1000000`)
- `report` / `report_path` — путь к JSONL-отчёту (по умолчанию `reports/monitor.jsonl`)

Правила срабатывания:

- цена `>= entry * (1 + take/100)` → outcome `take`
- цена `<= entry * (1 - stop/100)` → outcome `miss`
- при одновременном пересечении приоритет у `take`
- после `take`/`miss` job останавливается

## Способ 1: CLI (консольная команда)

Блокирует процесс до `take` или `miss`. Подходит, если бот может ждать завершения команды.

```bash
.venv/bin/python monitor.py \
  --mint <MINT> \
  --take 20 \
  --stop 10 \
  --interval 5
```

С явной входной ценой и своим файлом отчёта:

```bash
.venv/bin/python monitor.py \
  --mint <MINT> \
  --take 20 \
  --stop 10 \
  --entry 0.0000015 \
  --interval 5 \
  --report reports/monitor.jsonl
```

Коды выхода:

- `0` — получен `take` или `miss`
- `1` — ошибка или останов без результата

Stdout при успехе — один JSON-объект со снимком job (`ok`, `job_id`, `mint`, `state`, `outcome`, `entry`, `current_price`, …).
Stderr при ошибке — JSON `{"ok": false, "error": "..."}`.

## Способ 2: HTTP API

Базовый URL: `http://127.0.0.1:8000`.

### Запустить монитор (фон)

```bash
curl -s -X POST http://127.0.0.1:8000/api/monitor \
  -H 'Content-Type: application/json' \
  -d '{"mint":"<MINT>","take":20,"stop":10,"interval":5}'
```

Успех: HTTP `201`, тело вида:

```json
{
  "ok": true,
  "job_id": "a1b2c3d4e5f6",
  "mint": "...",
  "state": "running",
  "outcome": null,
  "entry": null,
  "take_pct": 20,
  "stop_pct": 10,
  "current_price": null,
  "error": null
}
```

Сохрани `job_id` для следующих запросов.

Ошибки валидации: HTTP `400`, `{"ok":false,"error":"..."}`.

### Статус job

```bash
curl -s http://127.0.0.1:8000/api/monitor/<job_id>
```

Смотри поля:

- `state`: `running` | `take` | `miss` | `stopped` | `error`
- `outcome`: `take` | `miss` | `null`
- `current_price`, `entry`, `error`

Если job нет: HTTP `404`.

### Список jobs

```bash
curl -s http://127.0.0.1:8000/api/monitors
```

Ответ: `{"ok":true,"jobs":[...]}`.

### Остановить job

```bash
curl -s -X POST http://127.0.0.1:8000/api/monitor/<job_id>/stop
```

## Отчёт в файле

По умолчанию: `reports/monitor.jsonl` (JSON Lines, одна запись на строку).

Типичные события:

```json
{"ts":"...","event":"start","job_id":"...","mint":"...","entry":1.0,"take_pct":20,"stop_pct":10,"take_price":1.2,"stop_price":0.9,"interval_sec":5}
{"ts":"...","event":"result","job_id":"...","mint":"...","outcome":"take","price":1.25,"entry":1.0,"elapsed_sec":12.3}
{"ts":"...","event":"error","job_id":"...","mint":"...","error":"..."}
```

Как прочитать последнюю строку отчёта:

```bash
tail -n 1 reports/monitor.jsonl
```

## Рекомендуемый сценарий для бота

1. Убедись, что сервер запущен (`/api/status`), либо используй CLI.
2. Запусти монитор с `mint`, `take`, `stop`.
3. Если HTTP: периодически опрашивай `GET /api/monitor/<job_id>` каждые несколько секунд, пока `state` не станет `take`, `miss`, `stopped` или `error`.
4. Сообщи пользователю `outcome` (`take` = цель достигнута, `miss` = сработал стоп) и при необходимости процитируй строку из `reports/monitor.jsonl`.
5. Не вызывай `/api/buy` и `/api/sell`.

## Чего бот делать не должен

- Не открывай сервер наружу и не меняй `host` с `127.0.0.1`
- Не коммить `.env` и ключи
- Не считай `take`/`miss` реальной сделкой: это только сигнал мониторинга
- Не выдумывай mint: бери только тот, что дал пользователь
