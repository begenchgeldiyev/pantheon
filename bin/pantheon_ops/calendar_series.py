"""Pure planning and readback checks for bounded weekly Tomsk meetings."""
import datetime as dt
import re
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Tomsk')
TIMESTAMP = re.compile(
    r'\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d(?:[.,]\d+)?)?'
    r'(?:Z|[+-](?:[01]\d|2[0-3])(?::?[0-5]\d)?)', re.ASCII)
DAYS = ('MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU')


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError('nonempty text required')
    return value


def _date(value):
    day = dt.date.fromisoformat(_text(value))
    if day.isoformat() != value:
        raise ValueError('expected YYYY-MM-DD')
    return day


def _time(value):
    if not re.fullmatch(r'[0-9]{2}:[0-9]{2}', _text(value)):
        raise ValueError('expected HH:MM')
    return dt.time.fromisoformat(value)


def _validate_rules(rules):
    if not isinstance(rules, list) or not rules:
        raise ValueError('rules required')
    items, used = set(), set()
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {'item', 'days', 'start', 'end'}:
            raise ValueError('invalid rule')
        key, days = _text(rule.get('item')), rule.get('days')
        if key in items or not isinstance(days, list) or not days:
            raise ValueError('distinct items and nonempty weekdays required')
        items.add(key)
        for day in days:
            if day not in DAYS or day in used:
                raise ValueError('invalid or repeated weekday')
            used.add(day)
        if _time(rule.get('end')) <= _time(rule.get('start')):
            raise ValueError('expected positive same-day interval')


def _overrides(year, values):
    if not isinstance(values, list):
        raise ValueError('expected a date list')
    dates = {_date(value) for value in values}
    if len(dates) != len(values) or any(day.year != year for day in dates):
        raise ValueError('duplicate or wrong-year date')
    return dates


def _utc_stamp(instant):
    return instant.astimezone(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def _plan_rule(rule, summary, start, through, off, working):
    days = list(rule['days'])
    first = last = None
    skipped = []
    for ordinal in range(start.toordinal(), through.toordinal() + 1):
        day = dt.date.fromordinal(ordinal)
        if DAYS[day.weekday()] not in days:
            continue
        if day in off or (day.weekday() >= 5 and day not in working):
            skipped.append(day)
        else:
            first = first or day
            last = day
    if not first:
        raise ValueError('no eligible meetings for rule')

    begin, end = _time(rule['start']), _time(rule['end'])
    until = _utc_stamp(dt.datetime.combine(last, begin, ZONE))
    recurrence = [f"RRULE:FREQ=WEEKLY;BYDAY={','.join(days)};UNTIL={until}"]
    exclusions = [day for day in skipped if first <= day <= last]
    if exclusions:
        recurrence.append('EXDATE:' + ','.join(
            _utc_stamp(dt.datetime.combine(day, begin, ZONE)) for day in exclusions))
    fields = {'summary': summary, 'recurrence': recurrence}
    for name, clock in [('start', begin), ('end', end)]:
        fields[name] = {'dateTime': dt.datetime.combine(first, clock, ZONE).isoformat(),
                        'timeZone': ZONE.key}
    return dict(item=rule['item'], days=days, start=rule['start'], end=rule['end'],
                first=first.isoformat(), last=last.isoformat(),
                skipped=[day.isoformat() for day in skipped], fields=fields)


def plan_schedule(item):
    """Build one master per rule only after every year has explicit evidence."""
    if not isinstance(item, dict) or item.get('timeZone') != ZONE.key:
        raise ValueError('Asia/Tomsk required')
    summary = _text(item.get('summary'))
    start, through = _date(item.get('startDate')), _date(item.get('through'))
    if through < start:
        raise ValueError('inverted term')
    _validate_rules(item.get('rules'))
    years = item.get('years', {})
    if not isinstance(years, dict):
        raise ValueError('invalid years')
    sources, missing = {}, []
    off, working = set(), set()
    for year in range(start.year, through.year + 1):
        evidence = years.get(str(year), {})
        if not isinstance(evidence, dict):
            raise ValueError('invalid year evidence')
        source = evidence.get('source')
        if (evidence.get('verified') is not True or not isinstance(source, str)
                or not source.strip() or 'daysOff' not in evidence or 'workingDays' not in evidence):
            missing.append(year)
            continue
        sources[str(year)] = source
        off.update(_overrides(year, evidence['daysOff']))
        working.update(_overrides(year, evidence['workingDays']))
    if off & working:
        raise ValueError('contradictory working days')
    if missing:
        return {'ask': 'source', 'years': missing}

    rules = [_plan_rule(rule, summary, start, through, off, working) for rule in item['rules']]
    return dict(summary=summary, timeZone=ZONE.key, startDate=start.isoformat(),
                through=through.isoformat(), first=min(rule['first'] for rule in rules),
                last=max(rule['last'] for rule in rules), sources=sources, rules=rules,
                skipped=sorted(day for rule in rules for day in rule['skipped']))


def _recurrence(lines):
    """Compare the emitted subset, preserving duplicates and rejecting extra rules."""
    if not isinstance(lines, list):
        raise ValueError('expected recurrence list')
    parts, exclusions = {}, []
    for line in lines:
        name, values = line.split(':', 1)
        if name == 'RRULE' and not parts:
            for pair in values.split(';'):
                key, value = pair.split('=', 1)
                if key in parts:
                    raise ValueError('duplicate rule part')
                parts[key] = sorted(value.split(',')) if key == 'BYDAY' else value
        elif name == 'EXDATE':
            exclusions.extend(values.split(','))
        elif name == f'EXDATE;TZID={ZONE.key}':
            for value in values.split(','):
                if not re.fullmatch(r'[0-9]{8}T[0-9]{6}', value):
                    raise ValueError('invalid timed exclusion')
                local = dt.datetime.strptime(value, '%Y%m%dT%H%M%S')
                exclusions.append(_utc_stamp(local.replace(tzinfo=ZONE)))
        else:
            raise ValueError('unexpected recurrence')
    if set(parts) != {'FREQ', 'BYDAY', 'UNTIL'} or parts['FREQ'] != 'WEEKLY':
        raise ValueError('expected bounded weekly rule')
    return parts, sorted(exclusions)


def normalized_fields(fields):
    """Compare planned writes without changing the saved rule or its weekday order."""
    return dict(fields, recurrence=_recurrence(fields['recurrence']))


def _local(value):
    if not TIMESTAMP.fullmatch(_text(value)):
        raise ValueError('invalid calendar timestamp')
    instant = dt.datetime.fromisoformat(value)
    if instant.utcoffset() != instant.replace(tzinfo=ZONE).utcoffset():
        raise ValueError('Tomsk offset required')
    return instant


def _endpoint(point):
    if point['timeZone'] != ZONE.key or 'date' in point:
        raise ValueError('expected timed Tomsk event')
    return _local(point['dateTime'])


def series_matches(fields, event):
    """Verify an identified master against the saved, marked provider fields."""
    try:
        target = _text(event['id'])
        marker = _text(fields['extendedProperties']['private']['pantheonRequest'])
        return (fields.get('eventId', target) == target
                and event.get('status', 'confirmed') in ('confirmed', 'tentative')
                and 'recurringEventId' not in event and 'originalStartTime' not in event
                and not event.get('endTimeUnspecified')
                and event['extendedProperties']['private']['pantheonRequest'] == marker
                and event['summary'] == fields['summary']
                and _endpoint(event['start']) == _endpoint(fields['start'])
                and _endpoint(event['end']) == _endpoint(fields['end'])
                and _recurrence(event['recurrence']) == _recurrence(fields['recurrence']))
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return False


def next_window(rule, weekday, as_of):
    """Find the first eligible start strictly after an explicit local instant."""
    now = _local(as_of)
    if weekday not in DAYS:
        raise ValueError('invalid weekday')
    if weekday not in rule['days']:
        return None
    day = max(_date(rule['first']), now.date())
    last = _date(rule['last'])
    skipped = set(rule['skipped'])
    begin, end = _time(rule['start']), _time(rule['end'])
    offset = (DAYS.index(weekday) - day.weekday()) % 7
    for ordinal in range(day.toordinal() + offset, last.toordinal() + 1, 7):
        candidate = dt.date.fromordinal(ordinal)
        start = dt.datetime.combine(candidate, begin, ZONE)
        if start > now and candidate.isoformat() not in skipped:
            return {'start': start.isoformat(),
                    'end': dt.datetime.combine(candidate, end, ZONE).isoformat()}
    return None


def instance_matches(plan, event, *, cancelled):
    """Require the parent's exact slot and identity, including on sparse tombstones."""
    try:
        if ('recurrence' in event or event.get('endTimeUnspecified') or event.get('recurringEventId') != plan['series']
                or _text(event['id']) != plan['fields']['eventId'] or event['id'] == plan['series']):
            return False
        if event.get('status', 'confirmed') != ('cancelled' if cancelled else 'confirmed'):
            return False
        private = event.get('extendedProperties', {}).get('private', {})
        if not isinstance(private, dict) or ('pantheonRequest' in private and
                private['pantheonRequest'] != plan['marker']['pantheonRequest']):
            return False
        for key, expected in (('originalStartTime', 'start'), ('start', 'start'), ('end', 'end')):
            if cancelled and key != 'originalStartTime' and key not in event:
                continue
            value = event[key]
            if isinstance(value, dict):
                if 'date' in value or value.get('timeZone', ZONE.key) != ZONE.key:
                    return False
                value = value['dateTime']
            if _local(value) != _local(plan['original'][expected]):
                return False
        return True
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return False
