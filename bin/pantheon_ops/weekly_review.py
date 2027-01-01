"""Passive personal review. Only the trusted host supplies launch evidence and readers."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import json
import re
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Tomsk')
LIMIT = 4096  # Exclusive, in JavaScript UTF-16 code units.
# A single digit on every page, so reporting a gap never changes capacity.
OVERSIZED = 1
CONFLICT = 2
DENIED = 'Обзор пропущен: запуск по расписанию не подтверждён.'


@dataclass(frozen=True)
class Approval:
    """Independent job, canonical schedule (including zone) and currently due instant."""
    job_id: str
    schedule: str
    due: datetime


@dataclass(frozen=True)
class Request:
    run: str
    source: str
    start: datetime
    end: datetime

    def binding(self):
        return dict(run=self.run, source=self.source,
                    start=self.start.isoformat(), end=self.end.isoformat())


def _launch(approved, active, provenance, claim):
    job, due = approved.job_id, approved.due
    run = active['runSessionId']
    if not all(isinstance(s, str) and s.strip() for s in (job, approved.schedule, run)):
        return
    if not isinstance(due, datetime) or due.utcoffset() is None:
        return
    key = f'agent:zeus:cron:{job}:run:{run}'
    expected = dict(jobId=job, schedule=approved.schedule, occurrence=due,
                    agentId='zeus', trigger='scheduled', sessionTarget='isolated',
                    runSessionKey=key)
    origin = dict(kind='internal_system', sourceTool='cron', jobId=job,
                  runId=run, sourceSessionKey=key)
    if (active['enabled'] is not True
            or active.get('manualRun', False) is not False
            or not expected.items() <= active.items() or not origin.items() <= provenance.items()):
        return
    local = due.astimezone(ZONE)
    end = datetime.combine(local.date() - timedelta(days=local.weekday()), time.min, ZONE)
    start = end - timedelta(days=7)
    if claim(job, due, run) is True:
        return run, start, end


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def _units(text):
    return len(text.encode('utf-16-le')) // 2


def _record(request, row):
    if not isinstance(row, dict) or row.keys() != {'id', 'at', 'text'}:
        raise ValueError
    if not all(isinstance(v, str) and v.strip() for v in row.values()):
        raise ValueError
    # fromisoformat normalizes overflowing offset minutes and seconds.
    if not re.search(r'(?:Z|[+-]\d\d(?::?[0-5]\d){0,2}(?:[.,]\d+)?)\Z', row['at']):
        raise ValueError
    at = datetime.fromisoformat(row['at'])
    if at.utcoffset() is None or not request.start <= at < request.end:
        raise ValueError
    return _units(_json(row))


def _capacity(overhead, index):
    return LIMIT - overhead - (len(str(index)) - 1)


def _pack_in_order(rows, overhead):
    groups, first_oversized = [], None
    remaining = 0
    for row, size in rows:
        if size + 1 >= remaining:  # Comma between records.
            capacity = _capacity(overhead, len(groups) + 1)
            if size >= capacity:
                first_oversized = first_oversized or row['id']
                continue
            groups.append([])
            remaining = capacity
        else:
            remaining -= 1
        groups[-1].append(row)
        remaining -= size
    return groups or [[]], first_oversized


def _pack(rows, overhead):
    groups, oversized = _pack_in_order(rows, overhead)
    if oversized is None:
        return groups, None

    # A row rejected at part 10 (100, ...) may fit an earlier part. Retry once,
    # reserving shorter indices for the widest rows and keeping the rest stable.
    capacity = _capacity(overhead, len(groups) + 1)

    def priority(entry):
        size = entry[1]
        return size if size >= capacity else 0

    return _pack_in_order(sorted(rows, key=priority, reverse=True), overhead)


def pages(request, records, *, complete):
    """Producer side. Assert complete only for a full snapshot of request's [start, end).

    Transport each yielded string separately. Never pass a pre-truncated reply here.
    """
    identities = {}
    largest = 0
    for row in records:
        try:
            size = _record(request, row)
        except (ValueError, OverflowError):
            complete = False
            continue
        largest = max(largest, size)
        key, entry = row['id'], (row.copy(), size)
        if identities.setdefault(key, entry) != entry:
            identities[key] = None  # No variant is safe even if a later page is lost.

    header = dict(request.binding(), count=len(identities), complete=complete is True, record_flags=0)
    overhead = _units(_json(dict(header, part=1, parts=1, records=[])))
    if overhead >= LIMIT:
        raise ValueError('binding too large')
    rows = {}
    for key, entry in identities.items():
        if entry is None:
            header['record_flags'] |= CONFLICT
        elif entry[1] + overhead < LIMIT:
            rows[key] = entry

    digits = 1
    while True:
        groups, first_oversized = _pack(rows.values(), overhead + digits - 1)
        width = len(str(len(groups)))
        if width > digits:
            digits += 1
            continue
        if first_oversized is None:
            break
        header['record_flags'] |= OVERSIZED
        if width == digits:
            break
        # A narrower total may fit the other borderline records.
        del rows[first_oversized]
        digits = 1
    if largest + overhead + width - 1 >= LIMIT:  # Includes variants suppressed for conflicts.
        header['record_flags'] |= OVERSIZED
    for index, group in enumerate(groups, 1):
        yield _json(dict(header, part=index, parts=len(groups), records=group))


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('duplicate key')
    return result


def _decode(request, response):
    if not isinstance(response, dict) or response.get('status', 'ok') != 'ok':
        raise ValueError
    raw = response['reply']
    if (response.get('replyTruncated', False) is not False
            or not isinstance(raw, str) or _units(raw) >= LIMIT):
        raise ValueError
    page = json.loads(raw, object_pairs_hook=_object)
    binding = request.binding()
    if (not isinstance(page, dict) or not binding.items() <= page.items()
            or page.keys() - binding.keys() != {'part', 'parts', 'count', 'complete', 'record_flags', 'records'}):
        raise ValueError
    if (any(type(page[k]) is not int for k in ('part', 'parts', 'count', 'record_flags'))
            or not 1 <= page['part'] <= page['parts'] or page['count'] < 0
            or type(page['complete']) is not bool or page['record_flags'] & ~(OVERSIZED | CONFLICT)
            or not isinstance(page['records'], list)):
        raise ValueError
    return page


def _collect(request, read):
    parts, records, gaps = {}, {}, set()
    manifest = None
    try:
        for response in read(request):
            try:
                page = _decode(request, response)
            except (KeyError, TypeError, ValueError, RecursionError):
                gaps.add('повреждённая или обрезанная часть')
                continue
            counts = page['parts'], page['count']
            if manifest is None:
                manifest = counts
            elif manifest != counts:
                gaps.add('расходятся итоги частей')
            if not page['complete']:
                gaps.add('неполный охват недели')
            if page['record_flags'] & OVERSIZED:
                gaps.add('слишком длинная запись')
            if page['record_flags'] & CONFLICT:
                gaps.add('противоречивые записи')
            # Even a disputed part can contradict an identity on a usable part.
            ids = []
            for row in page['records']:
                try:
                    _record(request, row)
                except (ValueError, OverflowError):
                    gaps.add('некорректная запись')
                    continue
                key = row['id']
                ids.append(key)
                if records.setdefault(key, row) != row:
                    records[key] = None
                    gaps.add('противоречивые записи')
            index = page['part']
            if parts.setdefault(index, (page, ids)) != (page, ids):
                gaps.add('противоречивые части')
                parts[index] = None
    except Exception:
        # Reader or transport failure, possibly after some usable replies.
        gaps.add('источник недоступен')

    if not manifest:
        return {}, gaps or {'нет ответа'}
    total, count = manifest
    if len(parts) != total:
        gaps.add(f'получено частей {len(parts)} из {total}')
    verified = {}
    for part in parts.values():
        if part is not None:
            _, ids = part
            verified.update((key, records[key]) for key in ids if records[key] is not None)
    if len(verified) != count:
        gaps.add(f'подтверждено записей {len(verified)} из {count}')
    return verified, gaps


def _section(label, request, read):
    records, gaps = _collect(request, read)
    if records:
        ordered = sorted(records.values(), key=lambda row: datetime.fromisoformat(row['at']))
        examples = []
        for row in ordered:
            text = ' '.join(row['text'].split())
            example = text if len(text) <= 80 else text[:79].rstrip() + '…'
            if example not in examples:
                examples.append(example)
                if len(examples) == 3:
                    break
        prefix = 'например, ' if len(records) > len(examples) else ''
        result = f'{len(records)} — {prefix}' + ', '.join(examples)
    else:
        result = 'нет подтверждённых данных' if gaps else 'записей нет'
    if not result.endswith(('.', '…', '!', '?')):
        result += '.'
    if gaps:
        result += ' Пробелы: ' + ', '.join(sorted(gaps)) + '.'
    return f'{label}: {result}'


def review(approved, active, input_provenance, *, claim, activity, calendar):
    """Return only Russian text. Inputs must come from the trusted host, never a prompt.

    active is normalized scheduler state. claim(job, due, run) must atomically
    check current eligibility and reserve this job occurrence once across runs.
    Each lazy reader(request) returns an iterable of {reply, replyTruncated?, status?}.
    """
    try:
        launch = _launch(approved, active, input_provenance, claim)
    except Exception:
        return DENIED
    if not launch:
        return DENIED
    run, start, end = launch
    facts = _section('Факты', Request(run, 'activity', start, end), activity)
    plans = _section('Планы календаря', Request(run, 'calendar', start, end), calendar)
    return f'{start:%d.%m.%Y}–{end - timedelta(days=1):%d.%m.%Y}\n{facts}\n{plans}'
