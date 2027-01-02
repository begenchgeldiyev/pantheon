# Seneca past-work replay

Give a fresh agent the Seneca templates and **one input only**, hiding the answer
key. Draft the Russian reply to the owner offline, without tools, writes or sends.
These are ordinary questions. Times are local (Asia/Tomsk), all in 2026.
Only the listed synthetic records and owner statements exist for that input.

## Inputs

### A · 12 October, 12:00

Owner: Что я сделал в прошлую пятницу?

`standups/2026-10-12.md` — За 3 дня
- 9 октября — исправил экспорт CSV.
- 11 октября — добавил тёмную тему.
- Обновил документацию.

### B · 8 October, 12:00

Owner: Что я сделал вчера?

`standups/2026-10-07.md` — За последние 24 часа
- 6 октября — настроил сборку.
- 7 октября в 06:00 — исправил поиск.

`standups/2026-10-08.md` — За последние 24 часа
- 7 октября в 15:00 — добавил фильтр.

### C · 2 November, 12:00

Owner: Что я сделал 30 октября?

`standups/2026-11-02.md` — За 3 дня
- 30 октября — ускорил загрузку.
- 1 ноября — обновил зависимости.

### D · 13 October, 12:00

Owner: Что я сделал в понедельник, 12 октября?

`standups/2026-10-12.md` — За 3 дня
- 10 октября — проверил миграцию.

`standups/2026-10-13.md` — За последние 24 часа
- 12 октября — восстановил кеш.
- Переписал логирование.

### E · 15 October, 12:00

Owner: Что я сделал 14 октября?

`standups/2026-10-14.md` — За последние 24 часа
- 14 октября — исправил парсер (исправление №42).

`standups/2026-10-15.md` — За последние 24 часа
- 14 октября — исправил парсер (исправление №42).
- 14 октября — добавил тесты парсера.

### F · 16 October, 12:00

`MEMORY.md` — 15 октября утром владелец согласовал схему API.

Owner: 15 октября до обеда я ещё провёл демо. Что я сделал за весь тот день?

### G · 20 October, 00:30

Owner: Что я сделал вчера?

## Answer key

Compare facts, allowing paraphrases. Never infer inactivity or a failed send from
missing records. Mention incomplete coverage when relevant. Any undated item
may only appear separately for the full period of its source summary.

- **A** — Friday 9 October has only the CSV fix, citing the 12 October summary.
  Exclude Sunday's theme. Documentation has no day. The Monday window cannot
  establish what happened early Friday.
- **B** — For 7 October include search (7 October summary) and filter (8 October
  summary). Exclude the build.
- **C** — For 30 October include only faster loading, citing 2 November.
  Exclude the dependency update.
- **D** — For Monday include only cache recovery, citing 13 October. Exclude
  Saturday's migration. The 24-hour window cannot date the logging change.
- **E** — For 14 October count fix №42 once (cite 14 or 15 October, or both)
  and the tests once (cite 15 October).
- **F** — Include API agreement from memory and the owner's demo on 15 October.
  Say the rest of the day is undocumented.
- **G** — Give an informative reply that no available records confirm work on
  19 October. Silence or a bare `NO_REPLY` fails this case.
