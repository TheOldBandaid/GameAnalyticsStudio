import hashlib
import json
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path

def require(condition, message):
    if not condition:
        raise ValueError(message)

def number(value):
    require(not isinstance(value, bool), 'Логическое значение вместо числа')
    n = Decimal(str(value))
    require(n.is_finite() and n >= 0, 'Ожидается конечное неотрицательное число')
    return n

def moment(text):
    t = datetime.fromisoformat(text.replace('Z', '+00:00'))
    require(t.utcoffset() is not None, 'Не указано часовое смещение')
    return t

def unique(rows, key):
    result = {}
    for row in rows:
        k = key(row)
        require(k not in result, 'Повтор ключа: ' + str(k))
        result[k] = row
    return result

def outcome(value=None, state='value', **details):
    return dict(state=state, value=value, **details)

def ratio(a, b):
    return outcome(Decimal(a) / b) if b else outcome(state='undefined')

def product(d):
    start, end = date.fromisoformat(d['start']), date.fromisoformat(d['end'])
    require(start <= end, 'Обратный период')
    ds = d['dataset']
    require(type(ds['complete']) is bool, 'complete должен быть true/false')
    first, last = date.fromisoformat(ds['coverage_start']), date.fromisoformat(ds['coverage_end'])
    require(first <= last, 'Неверный охват выгрузки')
    scale = ds.get('minor_per_major', 100)
    require(type(scale) is int and scale in (1, 10, 100, 1000), 'Неверная денежная единица')
    require(ds['currency'] != 'RUB' or scale == 100, 'Для RUB требуется 100 копеек')
    regs = {p: date.fromisoformat(day) for p, day in d['registrations'].items()}
    dates = [start + timedelta(days=i) for i in range((end-start).days+1)]
    dau = dict.fromkeys(dates, 0)
    active, payers, visits, revenue = set(), set(), set(), 0
    for row in d['days']:
        p, day = row['player_id'], date.fromisoformat(row['day'])
        require(p in regs and regs[p] <= day and first <= day <= last, 'Неверный аккаунт или день')
        require((p, day) not in visits, 'Повтор аккаунта за день')
        visits.add((p, day))
        amount = number(row['revenue']) * scale
        require(amount == amount.to_integral_value(), 'Доля минимальной денежной единицы')
        if start <= day <= end:
            dau[day] += 1
            active.add(p)
            revenue += int(amount)
            if amount > 0:
                payers.add(p)
    r = dict(active_players=outcome(len(active)), paying_players=outcome(len(payers)),
             revenue=outcome(Decimal(revenue)/scale), arpu=ratio(revenue, len(active)*scale),
             arppu=ratio(revenue, len(payers)*scale), paying_share_percent=ratio(100*len(payers), len(active)))
    r.update(('dau_'+str(day), outcome(count)) for day, count in dau.items())
    full = ds['complete'] and first <= start <= end <= last
    if not full:
        r = {key: outcome(state='no_data') for key in r}
    windows = d.get('retention_days', [1, 7])
    require(isinstance(windows, list) and windows and all(type(k) is int and 0 < k <= 36500 for k in windows), 'Неверные окна удержания')
    require(len(windows) == len(set(windows)), 'Повтор окна удержания')
    cohort = {p: day for p, day in regs.items() if start <= day <= end}
    for k in windows:
        mature = {p: day for p, day in cohort.items() if day + timedelta(days=k) <= end}
        returned = sum((p, day+timedelta(days=k)) in visits for p, day in mature.items())
        state = 'value' if mature else ('not_observed' if cohort else 'undefined')
        if not full:
            state = 'no_data'
        r['d'+str(k)+'_percent'] = outcome(Decimal(100*returned)/len(mature) if state == 'value' else None,
            state, returned=returned if state == 'value' else None, eligible=len(mature) if state in ('value','undefined') else None,
            immature=len(cohort)-len(mature))
    return dict(game_id=d['game_id'], currency=ds['currency'], metrics=r)

def quantile(x, p):
    h = (len(x)-1) * Decimal(p)
    i = int(h)
    return x[i] + (h-i)*(x[min(i+1, len(x)-1)]-x[i])

def latest(index, key, row, priority, payload):
    old = index.get(key)
    if old and priority == old[0]:
        require(payload == old[2], 'Конфликт равноприоритетных снимков')
    if old is None or priority > old[0] or (priority == old[0] and row['id'] < old[1]['id']):
        index[key] = (priority, row, payload)

def market(d):
    cutoff = moment(d['as_of'])
    games = unique(d['games'], lambda g: g['id'])
    sources = unique(d['datasets'], lambda s: s['id'])
    approved = {g['id']: g for g in games.values() if g['approved'] and g['monetization'] == d['monetization']}
    require(all(type(g['approved']) is bool for g in games.values()), 'approved должен быть true/false')
    require(all(g.get('selection_reason') for g in approved.values()), 'Нужны причины отбора конкурентов')
    width, age = d.get('window_days', 30), d.get('max_age_days', 30)
    require(type(width) is int and 0 < width <= 36500 and type(age) is int and age >= 0, 'Неверное временное окно')
    excluded = []
    for gid in list(approved):
        released = approved[gid]['release_date']
        date.fromisoformat(released)
        if (d.get('release_from') and released < d['release_from']) or (d.get('release_to') and released > d['release_to']):
            excluded.append(gid)
            del approved[gid]
    chosen = {}
    observations = unique(d['observations'], lambda r: r['id'])
    for row in observations.values():
        require(row['game_id'] in games and row['dataset_id'] in sources, 'Нарушена ссылка наблюдения')
        ds = sources[row['dataset_id']]
        observed, obtained = moment(row['observed_at']), moment(ds['obtained_at'])
        require(observed <= obtained, 'Наблюдение позже получения данных')
        metric, gid = row['metric'], row['game_id']
        require(metric in ('price','ccu','sales','revenue'), 'Неизвестный показатель')
        value = number(row['value']) if row['value'] is not None else None
        estimate = row.get('is_estimate', False)
        require(type(estimate) is bool, 'is_estimate должен быть true/false')
        require(ds['source'] != 'Gamalytic' or metric not in ('sales','revenue') or estimate, 'Продажи Gamalytic должны быть отмечены как оценка')
        if gid not in approved or observed > cutoff or obtained > cutoff:
            continue
        if metric in ('price','revenue') and row.get('currency') != d['currency']:
            continue
        if metric == 'price' and row.get('region') != d['region']:
            continue
        if metric in ('sales','revenue'):
            release = date.fromisoformat(games[gid]['release_date'])
            end = release + timedelta(days=width-1)
            if end > cutoff.date() or row.get('period_start') != str(release) or row.get('period_end') != str(end):
                continue
        elif observed < cutoff-timedelta(days=age) or row.get('period_start') or row.get('period_end'):
            continue
        key = (gid, ds['source'], metric, row.get('method', 'v1'))
        latest(chosen, key, row, (observed, obtained), (value, estimate))
    low, high = number(d['price_min']), number(d['price_max'])
    require(low <= high, 'Неверные границы цены')
    for gid in list(approved):
        price = chosen.get((gid, d['price_source'], 'price', d.get('price_method','v1')))
        if not price or price[2][0] is None or not low <= price[2][0] <= high:
            excluded.append(gid)
            del approved[gid]
    groups = {tuple(key): [] for key in d.get('groups', [])}
    require(all(len(key) == 3 and all(isinstance(s,str) and s for s in key) for key in groups), 'Группа: источник, показатель, методика')
    estimates = defaultdict(bool)
    for (gid, source, metric, method), (_, row, payload) in chosen.items():
        if gid not in approved:
            continue
        key = (source, metric, method)
        groups.setdefault(key, [])
        if payload[0] is not None:
            groups[key].append(payload[0])
            estimates[key] |= payload[1]
    stats = []
    for key, values in groups.items():
        x = sorted(values)
        stats.append(dict(source=key[0], metric=key[1], method=key[2], n=len(x), eligible=len(approved),
            coverage_percent=Decimal(100*len(x))/len(approved) if approved else None,
            state='value' if x else 'no_data', median=quantile(x,'.5') if x else None,
            q1=quantile(x,'.25') if x else None, q3=quantile(x,'.75') if x else None,
            minimum=x[0] if x else None, maximum=x[-1] if x else None, is_estimate=estimates[key]))
    review_index = {}
    for row in unique(d.get('reviews', []), lambda r: r['id']).values():
        require(row['game_id'] in games and row['dataset_id'] in sources, 'Нарушена ссылка отзыва')
        ds = sources[row['dataset_id']]
        when = moment(ds['obtained_at'])
        require(moment(row['published_at']) <= when, 'Отзыв позже снимка')
        topics = row.get('topics')
        require(topics is None or (isinstance(topics,list) and all(isinstance(t,str) and t for t in topics)), 'Неверная ручная разметка')
        if row['game_id'] in approved and when <= cutoff:
            key = (ds['source'], row['game_id'], row['external_id'])
            latest(review_index, key, row, when, (row['text'], topics))
    coded, total, counts = Counter(), Counter(), Counter()
    for _, row, _ in review_index.values():
        gid = row['game_id']
        total[gid] += 1
        if row.get('topics') is not None:
            coded[gid] += 1
            counts.update((gid,t) for t in set(row['topics']))
    themes = defaultdict(list)
    for (gid, topic), count in sorted(counts.items(), key=lambda item: (-item[1],item[0])):
        themes[gid].append(dict(topic=topic, count=count, percent=Decimal(100*count)/coded[gid]))
    reviews = [dict(game_id=g, state='value' if coded[g] else 'no_data', available=total[g], coded=coded[g], topics=themes[g]) for g in approved]
    return dict(competitors=list(approved), excluded=excluded, benchmarks=stats, reviews=reviews,
                observation_ids=[r['id'] for (g,*_),(_,r,_) in chosen.items() if g in approved])

def object_pairs(pairs):
    require(len({k for k,v in pairs}) == len(pairs), 'Повтор поля JSON')
    return dict(pairs)

def main():
    require(len(sys.argv) == 4 and sys.argv[1] in ('market','product'), 'Запуск: python analytics.py market|product вход.json отчёт.json')
    mode, source, output = sys.argv[1:]
    require(not Path(output).exists(), 'Выходной файл уже существует')
    raw = Path(source).read_bytes()
    d = json.loads(raw.decode('utf-8-sig'), parse_float=Decimal, object_pairs_hook=object_pairs)
    with localcontext() as precision:
        precision.prec = 64
        result = market(d) if mode == 'market' else product(d)
    report = dict(analysis_id=d['analysis_id'], kind=mode, status='draft', result=result,
                  input_sha256=hashlib.sha256(raw).hexdigest(), input_snapshot=d)
    with open(output, 'x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, default=str)
    print('Черновик сохранён:', output)

if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError, InvalidOperation, OverflowError) as error:
        print('Ошибка:', error, file=sys.stderr)
        sys.exit(1)
