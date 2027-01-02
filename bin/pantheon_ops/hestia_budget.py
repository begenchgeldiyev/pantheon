"""One forum ledger. All amounts are minor units; rates are decimal strings."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import json
import re
from uuid import uuid4

if __package__:
    from . import hestia_state as state, hestia_memory as memory, hestia_access as access
else:
    import hestia_state as state
    import hestia_memory as memory
    import hestia_access as access


KEY='account=? AND forum=?'
SCALES={code:2 for code in ('RUB USD LKR EUR GBP CNY HKD INR TRY AED THB IDR KZT UZS BYN KGS AMD GEL AZN '
                             'MVR MYR PHP SGD AUD CAD CHF NZD TWD BDT NPR PKR PLN CZK HUF SEK NOK DKK '
                             'ILS QAR SAR EGP BRL MXN ZAR RSD MAD TJS TMT').split()}
SCALES.update(dict.fromkeys('JPY KRW VND ISK CLP XOF XAF'.split(),0))
SCALES.update(dict.fromkeys('BHD KWD OMR JOD TND'.split(),3))


def _init(db):
    db.execute('''CREATE TABLE IF NOT EXISTS topic_trips(
        account TEXT,forum TEXT,topic TEXT,sequence INTEGER NOT NULL,trip TEXT,
        PRIMARY KEY(account,forum,topic), FOREIGN KEY(account,forum,topic) REFERENCES topics) WITHOUT ROWID''')
    db.execute('''CREATE TABLE IF NOT EXISTS purchases(
        account TEXT,forum TEXT,ref TEXT,revision INTEGER NOT NULL,origin TEXT NOT NULL,
        day TEXT NOT NULL,currency TEXT NOT NULL,minor INTEGER NOT NULL,details TEXT NOT NULL,
        PRIMARY KEY(account,forum,ref)) WITHOUT ROWID''')


def _day(value):
    if not isinstance(value,str) or date.fromisoformat(value).isoformat()!=value:
        raise ValueError('invalid date')
    return value


def _text(value):
    if not isinstance(value,str) or not 1<=len(value.strip())<=160:
        raise ValueError('missing description')
    return value.strip()


def _decimal(value,digits,*,allow_zero=False):
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,12}(?:\.\d{1,12})?',value):
        raise ValueError('invalid amount')
    number=Decimal(value)
    if (number<=0 and not allow_zero) or -number.as_tuple().exponent>digits:
        raise ValueError('invalid precision')
    return number


def _rate(args,quote):
    if args['currency']=='RUB':
        if 'rate' in args:
            raise ValueError('RUB is already the base currency')
        return Decimal(1),1,'RUB'
    if 'rate' in args:
        return _decimal(args['rate'],12),1,'manual'
    if (type(quote) is dict and quote.get('currency')==args['currency'] and quote.get('date')==args['date'] and
            type(quote.get('nominal')) is int and 1<=quote['nominal']<=1000000 and
            isinstance(quote.get('source'),str) and re.fullmatch('[a-zA-Z0-9_-]{1,64}',quote['source'])):
        try:
            return _decimal(quote.get('amount'),12),quote['nominal'],quote['source']
        except ValueError:
            pass
    return None,1,None


def _uses_quote(details):
    # Provider labels can also be "manual" or "RUB".
    return details['kopecks'] is not None and details['currency']!='RUB' and 'rate' not in details['input']


def _allocate(lines,numerator,denominator,total,*,weight='minor',target='kopecks'):
    # Largest remainder, with receipt order breaking ties.
    shares=[divmod(line[weight]*numerator,denominator) for line in lines]
    shares=[(int(q),r) for q,r in shares]
    remainder=total-sum(q for q,r in shares)
    winners=set(sorted(range(len(lines)),key=lambda i:-shares[i][1])[:remainder])
    for i,line in enumerate(lines):
        line[target]=shares[i][0]+int(i in winners)


def _details(args,quote,pair):
    day=_day(args['date'])
    currency=args['currency']
    scale=SCALES[currency]
    minor=int(_decimal(args['amount'],scale)*10**scale)
    payer=args.get('payer')
    if payer is not None and payer not in pair:
        raise ValueError('invalid payer')
    gift_minor=0
    if 'gift' in args:
        gift=args['gift']
        state._fields(gift,'from amount')
        if payer is None or gift['from'] not in pair or gift['from']==payer:
            raise ValueError('invalid gift participants')
        gift_minor=int(_decimal(gift['amount'],scale)*10**scale)
        if gift_minor>minor:
            raise ValueError('gift exceeds purchase')
    trip=args.get('trip')
    category=_text(args['category'])
    raw=args.get('lines',[dict(amount=args['amount'],category=category)])
    if type(raw) is not list or not 1<=len(raw)<=200:
        raise ValueError('invalid receipt')
    lines=[]
    for line in raw:
        state._fields(line,'amount category')
        lines.append(dict(minor=int(_decimal(line['amount'],scale)*10**scale),category=_text(line['category'])))
    if sum(line['minor'] for line in lines)!=minor:
        raise ValueError('receipt mismatch')
    with localcontext() as ctx:
        ctx.prec=60
        amount,nominal,source=_rate(args,quote)
        total=rate=None
        if amount is not None:
            # A normalized repeating decimal is for display only. Keep the
            # original ratio through multiplication and remainder comparison.
            rate=amount/nominal
            numerator,denominator=amount*100,nominal*10**scale
            total=int((minor*numerator/denominator).to_integral_value(rounding=ROUND_HALF_UP))
            state._integer(total)
            _allocate(lines,numerator,denominator,total)
            if gift_minor:
                # Convert once, then apportion against actual line kopecks so
                # even a fully covered receipt never overdraws a rounded line.
                covered=int((gift_minor*numerator/denominator).to_integral_value(rounding=ROUND_HALF_UP))
                _allocate(lines,covered,total or 1,covered,weight='kopecks',target='giftKopecks')
    return dict(date=day,currency=currency,minor=minor,payer=payer or 'unknown',purpose=_text(args['purpose']),
                category=category,trip=None if trip is None else _text(trip),lines=lines,kopecks=total,
                rate=str(rate) if rate else None,rateSource=source)


def topic_trip(db,src):
    return db.execute('SELECT sequence,trip FROM topic_trips WHERE '+KEY+' AND topic=?',
                      (*access._scope(src),src['topic'])).fetchone() or (0,None)


def _patch_cashback(details,args,pair):
    recipient=args['recipient']
    if recipient not in pair:
        raise ValueError('invalid recipient')
    records=details.setdefault('cashback',{})
    entry=records.get(recipient,dict(expected=0,received=0,expectedDate=None,receivedDate=None,final=False))
    # Both amounts are absolute. Dates never imply a receipt or close a promise.
    for field in ('expected','received'):
        if field in args:
            entry[field]=int(_decimal(args[field],2,allow_zero=True)*100)
    if recipient not in records and not (entry['expected'] or entry['received']):
        raise ValueError('missing cashback amount')
    for field in ('expectedDate','receivedDate'):
        if field in args:
            entry[field]=None if args[field] is None else _day(args[field])
    if 'final' in args:
        if type(args['final']) is not bool:
            raise ValueError('invalid final flag')
        entry['final']=args['final']
    records[recipient]=entry


def _apply(db,cmd,quote,key,pair):
    args,revision,op=cmd['args'],cmd['revision'],cmd['op']
    src=cmd['source']
    if op=='budget.trip':
        if revision or set(args)!={'trip'}:
            return memory.DENIED
        try:
            trip=None if args['trip'] is None else _text(args['trip'])
        except ValueError:
            return dict(status='clarify',data={})
        # Retain the sequence on stop so an older delayed turn cannot restart grouping.
        changed=state.change(db,'topic_trips','''INSERT INTO topic_trips VALUES(?,?,?,?,?)
            ON CONFLICT(account,forum,topic) DO UPDATE SET sequence=excluded.sequence,trip=excluded.trip
            WHERE excluded.sequence>topic_trips.sequence''',(*key,src['topic'],int(src['message']),trip))
        return dict(status='ok',data=dict(trip=trip)) if changed else memory.CONFLICT
    if op=='budget.delete':
        state._fields(args,'ref')
        state._token(args['ref'])
        removed=state.change(db,'purchases','DELETE FROM purchases WHERE '+KEY+' AND ref=? AND revision=?',(*key,args['ref'],revision))
        return dict(status='ok',data={}) if removed else memory.CONFLICT
    if op not in ('budget.add','budget.correct','budget.cashback'):
        return memory.DENIED
    add=op=='budget.add'
    if add!=(revision==0):
        return memory.DENIED
    if op=='budget.cashback':
        patch=args.keys()-{'ref','recipient'}
        if not patch or patch-{'expected','received','expectedDate','receivedDate','final'}:
            return memory.DENIED
    elif set(args)-{'completed','date','currency','amount','category','purpose','payer',
                    'trip','lines','rate','gift','distinct' if add else 'ref'}:
        return memory.DENIED
    if add and 'trip' not in args:
        sequence,trip=topic_trip(db,src)
        if sequence>int(src['message']):
            return memory.CONFLICT
        args={**args,'trip':trip}
    if not add:
        ref=args['ref']
        state._token(ref)
        row=db.execute('SELECT details FROM purchases WHERE '+KEY+' AND ref=? AND revision=?',(*key,ref,revision)).fetchone()
        if not row:
            return memory.CONFLICT
        old=json.loads(row[0])
        if op=='budget.cashback':
            try:
                _patch_cashback(old,args,pair)
            except ValueError:
                return dict(status='clarify',data={})
            changed=state.change(db,'purchases','UPDATE purchases SET revision=revision+1,details=? WHERE '+KEY+
                                 ' AND ref=? AND revision=?',(json.dumps(old),*key,ref,revision))
            return dict(status='ok',data=dict(ref=ref,revision=revision+1)) if changed else memory.CONFLICT
        original=old['input']
        currency_changed=args.get('currency',old['currency'])!=old['currency']
        if currency_changed and original.get('gift') and 'gift' not in args:
            return dict(status='clarify',data={})
        if currency_changed or args.get('date',old['date'])!=old['date']:
            original.pop('rate',None)
        elif old.get('quote'):
            quote=old['quote']
        elif 'gift' in args and 'rate' not in args and _uses_quote(old):
            # Older rows can lack the original ratio. The display rate may be rounded.
            return dict(status='clarify',data=dict(missing='rate'))
        args={**original,**args}
        if args.get('gift') is None:
            args.pop('gift',None)
    if args.get('completed') is not True:
        return memory.DENIED
    try:
        details=_details(args,quote,pair)
    except (ValueError,TypeError,KeyError):
        return dict(status='clarify',data={})
    details['input']={k:v for k,v in args.items() if k not in ('ref','distinct')}
    if _uses_quote(details):
        details['quote']={k:quote[k] for k in ('currency','date','nominal','amount','source')}
    values=details['date'],details['currency'],details['minor']
    if add:
        matches=[row[0] for row in db.execute('SELECT ref FROM purchases WHERE '+KEY+
                 ' AND day=? AND currency=? AND minor=? ORDER BY ref',(*key,*values))]
        if sorted(args.get('distinct',[]))!=matches:
            return dict(status='clarify',data=dict(matches=matches))
        ref=uuid4().hex
        state.change(db,'purchases','INSERT INTO purchases VALUES(?,?,?,1,?,?,?,?,?)',
                   (*key,ref,json.dumps(cmd['source']),*values,json.dumps(details)))
    else:
        ref=args['ref']
        state._token(ref)
        if 'cashback' in old:
            details['cashback']=old['cashback']
        changed=state.change(db,'purchases','UPDATE purchases SET revision=revision+1,day=?,currency=?,minor=?,details=? WHERE '+KEY+
                           ' AND ref=? AND revision=?',(*values,json.dumps(details),*key,ref,revision))
        if not changed:
            return memory.CONFLICT
    data=dict(ref=ref,revision=revision+1,pending=details['kopecks'] is None)
    if details['payer']=='unknown':
        return dict(status='clarify',data=dict(data,missing='payer'))
    return dict(status='ok',data=data)


def record_purchase(db,cmd:dict,quote:dict|None=None)->dict:
    try:
        src=state.command(cmd)['source']
        key=access._scope(src)
        with state.write(db):
            grant=memory._active(db,key)
            if not grant or src['epoch']!=grant['epoch'] or src['actor'] not in grant['pair'] or not (
                    memory.lookup(db,src,src['topic']) or {}).get('open'):
                return memory.DENIED
            _init(db)
            if state.claim_in_transaction(db,cmd)!='claimed':
                return state.receipt(db,cmd)
            result=_apply(db,cmd,quote,key,grant['pair'])
            state.settle_in_transaction(db,cmd,result)
            return result
    except (ValueError,TypeError,KeyError):
        return memory.DENIED


def totals(db,scope:dict,filters:dict)->dict:
    key=access._scope(scope)
    if set(filters)-{'start','end','trip','payer','category','limit'}:
        raise ValueError('invalid filter')
    start,end=_day(filters.get('start','0001-01-01')),_day(filters.get('end','9999-12-31'))
    limit=filters.get('limit')
    if limit is not None:
        state._integer(limit)
    categories,pending,payers,contributions={},{},{},{}
    outstanding=received=0
    with state.write(db):
        if not memory._active(db,key):
            return {}
        _init(db)
        for raw, in db.execute('SELECT details FROM purchases WHERE '+KEY+' AND day BETWEEN ? AND ?',(*key,start,end)):
            item=json.loads(raw)
            if any(k in filters and item[k]!=filters[k] for k in ('trip','payer')):
                continue
            if item['kopecks'] is not None and 'category' not in filters:
                for entry in item.get('cashback',{}).values():
                    received+=entry['received']
                    if not entry['final']:
                        outstanding+=max(0,entry['expected']-entry['received'])
            for line in item['lines']:
                category=line['category']
                if 'category' in filters and filters['category']!=category:
                    continue
                if item['kopecks'] is None:
                    code=item['currency']
                    pending[code]=pending.get(code,0)+line['minor']
                else:
                    categories[category]=categories.get(category,0)+line['kopecks']
                    payer=item['payer']
                    payers[payer]=payers.get(payer,0)+line['kopecks']
                    covered=line.get('giftKopecks',0)
                    contributions[payer]=contributions.get(payer,0)+line['kopecks']-covered
                    if item['input'].get('gift'):
                        donor=item['input']['gift']['from']
                        contributions[donor]=contributions.get(donor,0)+covered
    total=sum(categories.values())
    report=dict(kopecks=total,categories=categories,payers=payers,contributions=contributions,
                pending=pending,remaining=None if limit is None else limit-total)
    if 'category' not in filters:
        net=total-received
        report['cashback']=dict(expected=outstanding,received=received,net=net,forecast=net-outstanding)
    return report
