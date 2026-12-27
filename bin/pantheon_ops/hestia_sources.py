"""Match one vetted watch exactly and return only comparable public observations."""
from datetime import date, datetime, timezone
import json
import re
from urllib.parse import urlencode

if __package__:
    from .hestia_watches import comparable, valid_rule
else:
    from hestia_watches import comparable, valid_rule


def key(value):
    return json.dumps(value,sort_keys=True,allow_nan=False)


def check(condition):
    if not condition:
        raise ValueError('invalid observation')


def instant(value):
    stamp=datetime.fromisoformat(value)
    check(stamp.utcoffset() is not None)
    return int(stamp.timestamp())


def positive(n):
    return type(n) is int and n>0


def validate(criteria,rule,source):
    kind=criteria['kind']
    subjects=criteria['subjects']
    check(valid_rule(kind,rule) and not set(criteria)-{'kind','subjects','month'} and
          isinstance(subjects,list) and 1<=len(subjects)<=6 and len(set(subjects))==len(subjects) and
          all(re.fullmatch('[a-z][a-z0-9_-]{0,63}',s) for s in subjects))
    month=criteria.get('month')
    if 'month' in criteria:
        check(isinstance(month,str) and re.fullmatch('20[0-9]{2}-(0[1-9]|1[0-2])',month))
    if kind=='series':
        check(not month and rule['host']=='www.tvmaze.com' and set(source)=={'show'} and positive(source['show'])
              and rule['terms']=='regular')
    elif kind=='concert':
        check(re.fullmatch('[a-z0-9-]+[.]timepad[.]ru',rule['host']) and set(source)=={'event','ticket','currency'}
              and positive(source['event']) and positive(source['ticket']) and source['currency']=='RUB')
    else:
        check(rule['host']=='www.google.com')
        if kind=='flights':
            check(rule['terms']=='direct-economy' and set(source)=={'departure','arrival','date'} and
                  all(re.fullmatch('[A-Z]{3}',source[s]) for s in ('arrival','departure')) and source['departure']!=source['arrival'])
            day=source['date']
        else:
            check(rule['terms']=='lowest' and set(source)=={'name','property','checkin','checkout'} and
                  re.fullmatch(r'[\w -]{1,80}',source['name']) and re.fullmatch('[a-zA-Z0-9_-]{1,150}',source['property']))
            day=source['checkin']
            check(date.fromisoformat(source['checkout'])>date.fromisoformat(day))
        check(date.fromisoformat(day).isoformat()==day and (not month or day[:7]==month))


def episode(fetch,source):
    show='/shows/'+str(source['show'])
    raw,at=fetch('api.tvmaze.com',show+'/episodes')
    episodes=[]
    for row in json.loads(raw):
        if row['type']!='regular' or not row.get('airstamp'):
            continue
        check(row['_links']['show']['href']=='https://api.tvmaze.com'+show)
        released=instant(row['airstamp'])
        if released<=at:
            check(positive(row['season']) and positive(row['number']) and positive(row['id']) and
                  row['url'].startswith(f"https://www.tvmaze.com/episodes/{row['id']}/"))
            episodes.append((row['season'],row['number'],released,row['url']))
    episodes.sort()
    check(episodes and len({x[:2] for x in episodes})==len(episodes))
    _,_,released,url=episodes[-1]
    check(episodes[0][:2]==(1,1))
    for a,b in zip(episodes,episodes[1:]):
        check(b[:2] in ((a[0],a[1]+1),(a[0]+1,1)) and a[2]<=b[2])
    return dict(asOf=at,url=url,proof='released',releasedAt=released,value=len(episodes))


def concert(fetch,source,rule,month,token):
    event=source['event']
    raw,at=fetch('api.timepad.ru',f'/v1/events/{event}?fields=id,url,starts_at,registration_data,ticket_types',
                 auth='Bearer '+token)
    data=json.loads(raw)
    url=f"https://{rule['host']}/event/{event}/"
    check(data['id']==event and data['url']==url and instant(data['starts_at'])>at and
          (not month or data['starts_at'][:7]==month) and data['registration_data']['is_registration_open'] is True)
    ticket,=[row for row in data['ticket_types'] if row['id']==source['ticket']]
    party=rule['party']
    check(ticket['is_active'] is True and ticket['is_promocode_locked'] is False and
          all(positive(ticket[k]) for k in ('buy_amount_min','buy_amount_max','remaining')) and
          ticket['buy_amount_min']<=party<=min(ticket['remaining'],ticket['buy_amount_max']) and
          instant(ticket['sale_starts_at'])<=at<instant(ticket['sale_ends_at']) and
          ticket.get('currency',data.get('currency',source['currency']))=='RUB')
    price=ticket['price']
    check(type(price) is int and price>=0)
    return dict(url=url,asOf=at,proof='price' if price else 'free',value=party*price)


def travel(fetch,source,rule,token,clock):
    flight=rule['unit']=='flight'
    party=rule['party']
    if flight:
        day=source['date']
        params=dict(engine='google_flights',departure_id=source['departure'],arrival_id=source['arrival'],
                    outbound_date=day,type=2)
    else:
        day=source['checkin']
        params=dict(engine='google_hotels',q=source['name'],check_in_date=day,check_out_date=source['checkout'])
    check(date.fromisoformat(day)>datetime.fromtimestamp(clock(),timezone.utc).date())
    params.update(currency='RUB',adults=party)
    raw,stamp=fetch('serpapi.com','/search.json?'+urlencode(dict(params,api_key=token,no_cache='true',hl='en')))
    received=clock()
    data=json.loads(raw)
    meta=data['search_metadata']
    echoed=data['search_parameters']
    check(meta['status']=='Success' and not data.get('error') and all(key(echoed[k])==key(v) for k,v in params.items())
          and not any(echoed.get(k) for k in ('children','infants_in_seat','infants_on_lap')))
    at=int(datetime.strptime(meta['processed_at'],'%Y-%m-%d %H:%M:%S UTC').replace(tzinfo=timezone.utc).timestamp())
    check(at<=received)
    if flight:
        offers=[]
        for row in data.get('best_flights',[])+data.get('other_flights',[]):
            if len(row['flights'])!=1 or not row.get('booking_token') or not positive(row.get('price')):
                continue
            leg=row['flights'][0]
            if (leg['travel_class']=='Economy' and leg['departure_airport']['time'][:10]==day and
                    leg['departure_airport']['id']==source['departure'] and leg['arrival_airport']['id']==source['arrival']):
                offers.append(row['price'])
        price=min(offers)
        query=f"one way nonstop {source['departure']} to {source['arrival']} on {day} {party} adults economy"
        url='https://www.google.com/travel/flights?'+urlencode(dict(q=query,curr='RUB'))
    else:
        details=data.get('search_information',{}).get('hotels_results_state')=='Showing results for property details'
        properties=[data] if details else data['properties']
        room,=[r for r in properties if r['property_token']==source['property'] and r['name']==source['name']]
        check(any(p.get('source') for p in room['prices']))
        price=room['total_rate' if rule['unit']=='stay' else 'rate_per_night']['extracted_lowest']
        check(positive(price))
        url='https://www.google.com/travel/hotels/entity/'+source['property']+'?'+urlencode(
            dict(checkin=day,checkout=source['checkout'],adults=party,curr='RUB'))
    return dict(url=url,asOf=min(stamp,at),proof='price',value=price)


class Catalog:
    def __init__(self,config):
        self.items={}
        self.kinds=set()
        seen=set()
        for row in config['catalog']:
            criteria,rule,source=row['criteria'],row['rule'],row['source']
            validate(criteria,rule,source)
            check(key(criteria) not in seen)
            seen.add(key(criteria))
            kind=criteria['kind']
            token=config.get('timepad' if kind=='concert' else 'serpapi')
            if kind=='series' or token:
                self.kinds.add(kind)
                self.items[key(dict(criteria=criteria,rule=rule))]=(kind,source,rule,token)

    def observe(self,body,fetch,clock):
        try:
            kind,source,rule,token=self.items[key(body)]
            if kind=='series':
                result=episode(fetch,source)
            elif kind=='concert':
                result=concert(fetch,source,rule,body['criteria'].get('month'),token)
            else:
                result=travel(fetch,source,rule,token,clock)
            result.update(rule=rule,available=True)
            if comparable(result,rule,None,int(clock())):
                return result
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,OSError):
            pass
        return {}
