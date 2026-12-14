import hashlib
import json
import os
import subprocess
import sys
from datetime import datetime, time
from decimal import Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Python'))
import analytics


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def digest(value):
    return hashlib.sha256(encoded(value).encode('utf-8')).hexdigest()


def connect():
    return psycopg.connect(os.environ['DATABASE_URL'], row_factory=dict_row)


def put(c, table, **row):
    columns = sql.SQL(',').join(map(sql.Identifier, row))
    values = sql.SQL(',').join(sql.Placeholder() for _ in row)
    query = sql.SQL('INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING RETURNING 1')
    if c.execute(query.format(sql.Identifier(table), columns, values), list(row.values())).fetchone():
        return
    where = sql.SQL(' AND ').join(sql.SQL('{} IS NOT DISTINCT FROM %s').format(sql.Identifier(k)) for k in row)
    if not c.execute(sql.SQL('SELECT 1 FROM {} WHERE {}').format(sql.Identifier(table), where), list(row.values())).fetchone():
        raise ValueError('Конфликт сохранённой записи: ' + table)


def metric(c, kind, code, unit):
    mid = kind + ':' + code
    put(c, 'metric', id=mid, code=code, version='v1', name=code, scope=kind, unit=unit, definition=code)
    return mid


def load(c, kind, d, locator):
    with localcontext() as precision:
        precision.prec = 64
        result = analytics.product(d) if kind == 'product' else analytics.market(d)
    aid = d['analysis_id']
    with c.transaction():
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('analysis:' + aid,))
        old = c.execute('SELECT input_hash, kind FROM analysis WHERE id=%s', (aid,)).fetchone()
        if old:
            if old['input_hash'] != digest(d) or old['kind'] != kind:
                raise ValueError('Этот ID анализа уже занят другим пакетом')
            return aid
        put(c, 'employee', id='customer', name='Сотрудник студии', role='producer')
        put(c, 'employee', id='analyst', name='Аналитик', role='analyst')
        zone = d['dataset']['timezone'] if kind == 'product' else analytics.moment(d['as_of']).strftime('%z')
        cutoff = (datetime.combine(datetime.fromisoformat(d['dataset']['coverage_end']).date(), time(23,59,59),
                                   ZoneInfo(zone)) if kind == 'product' else analytics.moment(d['as_of']))
        put(c, 'request', id=aid, customer_id='customer', question='Учебный ' + kind + ' анализ',
            created_at=cutoff, status='in_progress')
        excluded = {'analysis_id','games','datasets','observations','reviews','dataset','registrations','days','game_id','start','end','as_of'}
        params = {k:v for k,v in d.items() if k not in excluded}
        put(c, 'analysis', id=aid, request_id=aid, version=1, analyst_id='analyst', kind=kind,
            niche_key='demo' if kind=='market' else None, niche_name='Учебная ниша' if kind=='market' else None,
            niche_definition='Конкуренты из входного пакета' if kind=='market' else None,
            niche_platform='PC' if kind=='market' else None, criteria='Параметры входного пакета',
            method='A0–A6', as_of_at=cutoff, period_start=d.get('start'), period_end=d.get('end'),
            timezone=zone, status='validated', parameters=Jsonb(params,dumps=encoded), input_hash=digest(d))
        games = d['games'] if kind=='market' else [dict(id=d['game_id'],name=d['game_id'],monetization='internal')]
        for g in games:
            gid = g['id']
            put(c, 'game', id=gid, code=gid, name=g['name'], is_own=kind=='product',
                release_date=g.get('release_date'), monetization=g['monetization'])
            put(c, 'analysis_game', analysis_id=aid, game_id=gid, role='target' if kind=='product' else 'competitor',
                selection_reason=g.get('selection_reason','Собственная игра'), approved=g.get('approved',True),
                included=kind=='product' or gid in result['competitors'])
        datasets = d['datasets'] if kind=='market' else [d['dataset']]
        for ds in datasets:
            sid = ds['source']
            put(c, 'source', id=sid, name=sid, kind='internal' if kind=='product' else 'external')
            records = ([r for r in d['observations']+d.get('reviews',[]) if r['dataset_id']==ds['id']]
                       if kind=='market' else dict(registrations=d['registrations'],days=d['days']))
            put(c, 'dataset', id=ds['id'], source_id=sid, collector_id='analyst',
                obtained_at=ds.get('obtained_at',cutoff), locator=locator, content_hash=digest([ds,records]),
                kind='market' if kind=='market' else 'player_day', origin=ds.get('origin','public' if kind=='market' else 'first_party'),
                coverage_start=ds.get('coverage_start'), coverage_end=ds.get('coverage_end'),
                timezone=ds.get('timezone'), currency=ds.get('currency'),
                completeness='confirmed' if ds.get('complete') else 'unknown',
                minor_per_major=ds.get('minor_per_major',100) if kind=='product' else None)
            put(c, 'analysis_dataset', analysis_id=aid, dataset_id=ds['id'])
        if kind=='product':
            did = d['dataset']['id']
            for pid, registered in d['registrations'].items():
                put(c, 'player', id=pid, game_id=d['game_id'], external_key=pid)
                put(c, 'player_dataset', dataset_id=did, player_id=pid, registered_on=registered)
            for row in d['days']:
                put(c, 'player_day', dataset_id=did, player_id=row['player_id'], day=row['day'], revenue=Decimal(str(row['revenue'])))
        else:
            for row in d['observations']:
                mid = metric(c, 'market', row['metric'], 'currency' if row['metric'] in ('price','revenue') else 'count')
                put(c, 'market_value', id=row['id'], dataset_id=row['dataset_id'], game_id=row['game_id'], metric_id=mid,
                    observed_at=row['observed_at'], period_start=row.get('period_start'), period_end=row.get('period_end'),
                    region=row.get('region'), currency=row.get('currency'), value=None if row['value'] is None else Decimal(str(row['value'])),
                    availability='unavailable' if row['value'] is None else 'available',
                    is_estimate=row.get('is_estimate',False), method_version=row.get('method','v1'))
            for row in d.get('reviews',[]):
                put(c, 'review', id=row['id'], dataset_id=row['dataset_id'], game_id=row['game_id'], external_key=row['external_id'],
                    published_at=row['published_at'], text=row['text'], topics_coded=row.get('topics') is not None)
                for topic in sorted(set(row.get('topics') or [])):
                    put(c, 'topic', id=topic, code=topic, name=topic)
                    put(c, 'review_topic', review_id=row['id'], topic_id=topic)
    return aid


def packet(c, aid):
    a = c.execute('SELECT * FROM analysis WHERE id=%s', (aid,)).fetchone()
    if not a:
        raise ValueError('Анализ не найден')
    d = dict(a['parameters'], analysis_id=aid)
    games = c.execute('SELECT g.*,ag.approved,ag.selection_reason FROM game g JOIN analysis_game ag ON ag.game_id=g.id WHERE ag.analysis_id=%s ORDER BY g.id', (aid,)).fetchall()
    datasets = c.execute('SELECT ds.*,s.name AS source FROM dataset ds JOIN source s ON s.id=ds.source_id JOIN analysis_dataset ad ON ad.dataset_id=ds.id WHERE ad.analysis_id=%s ORDER BY ds.id', (aid,)).fetchall()
    if a['kind']=='product':
        if len(games)!=1 or len(datasets)!=1:
            raise ValueError('Продуктовый анализ требует одну игру и один согласованный набор')
        ds = datasets[0]
        d.update(game_id=games[0]['id'], start=str(a['period_start']), end=str(a['period_end']))
        d['dataset'] = {k:ds[k] for k in ('id','source','origin','currency','timezone','minor_per_major')}
        d['dataset'].update(complete=ds['completeness']=='confirmed', coverage_start=str(ds['coverage_start']), coverage_end=str(ds['coverage_end']))
        d['registrations'] = {r['player_id']:str(r['registered_on']) for r in c.execute('SELECT pd.* FROM player_dataset pd JOIN player p ON p.id=pd.player_id WHERE pd.dataset_id=%s AND p.game_id=%s ORDER BY pd.player_id', (ds['id'],games[0]['id']))}
        d['days'] = [dict(player_id=r['player_id'],day=str(r['day']),revenue=str(r['revenue'])) for r in c.execute('SELECT pd.* FROM player_day pd JOIN player p ON p.id=pd.player_id WHERE pd.dataset_id=%s AND p.game_id=%s ORDER BY pd.player_id,pd.day', (ds['id'],games[0]['id']))]
    else:
        tz = datetime.strptime(a['timezone'],'%z').tzinfo
        d['as_of'] = a['as_of_at'].astimezone(tz).isoformat()
        d['games'] = [dict(id=g['id'],name=g['name'],release_date=str(g['release_date']),monetization=g['monetization'],approved=g['approved'],selection_reason=g['selection_reason']) for g in games]
        d['datasets'] = [dict(id=ds['id'],source=ds['source'],obtained_at=ds['obtained_at'].isoformat(),origin=ds['origin']) for ds in datasets]
        rows = c.execute('SELECT mv.*,m.code FROM market_value mv JOIN metric m ON m.id=mv.metric_id JOIN analysis_dataset ad ON ad.dataset_id=mv.dataset_id JOIN analysis_game ag ON ag.game_id=mv.game_id AND ag.analysis_id=ad.analysis_id WHERE ad.analysis_id=%s ORDER BY mv.id', (aid,))
        d['observations'] = [dict(id=r['id'],dataset_id=r['dataset_id'],game_id=r['game_id'],metric=r['code'],observed_at=r['observed_at'].isoformat(),value=None if r['value'] is None else str(r['value']),period_start=str(r['period_start']) if r['period_start'] else None,period_end=str(r['period_end']) if r['period_end'] else None,region=r['region'],currency=r['currency'],is_estimate=r['is_estimate'],method=r['method_version']) for r in rows]
        rows = c.execute('SELECT r.* FROM review r JOIN analysis_dataset ad ON ad.dataset_id=r.dataset_id JOIN analysis_game ag ON ag.game_id=r.game_id AND ag.analysis_id=ad.analysis_id WHERE ad.analysis_id=%s ORDER BY r.id', (aid,)).fetchall()
        d['reviews'] = [dict(id=r['id'],dataset_id=r['dataset_id'],game_id=r['game_id'],external_id=r['external_key'],published_at=r['published_at'].isoformat(),text=r['text'],topics=[t['topic_id'] for t in c.execute('SELECT topic_id FROM review_topic WHERE review_id=%s ORDER BY topic_id',(r['id'],))] if r['topics_coded'] else None) for r in rows]
    return a['kind'], d


def calculate(kind, d, engine, folder, java_classes=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    source, output = folder/'input.json', folder/'result.json'
    source.write_text(encoded(d), encoding='utf-8')
    command = ([sys.executable,str(ROOT/'Python/analytics.py')] if engine=='python'
               else ['java','-cp',str(java_classes or ROOT/'Java'),'Analytics'])
    subprocess.run(command+[kind,str(source),str(output)], check=True, capture_output=True)
    return json.loads(output.read_text(encoding='utf-8'), parse_float=Decimal), source, output


def save(c, report, source, output):
    aid, result = report['analysis_id'], report['result']
    with c.transaction():
        c.execute('SELECT id FROM analysis WHERE id=%s FOR UPDATE', (aid,)).fetchone()
        version = c.execute('SELECT coalesce(max(version),0)+1 AS n FROM report WHERE analysis_id=%s',(aid,)).fetchone()['n']
        rid = aid + ':' + str(version)
        put(c, 'report', id=rid, analysis_id=aid, version=version, created_at=datetime.now().astimezone(),
            status='draft', artifact_locator=str(output.resolve()), input_sha256=report['input_sha256'], input_snapshot_locator=str(source.resolve()))
        values = []
        if report['kind']=='product':
            for code, item in result['metrics'].items():
                values.append(('product',code,item.get('value'),item['state'],result['game_id'],None,None,
                               item.get('returned'),item.get('eligible'),False,item))
        else:
            for b in result['benchmarks']:
                for code in ('median','q1','q3','minimum','maximum','n','eligible','coverage_percent'):
                    value = b[code]
                    state = 'value' if value is not None else 'no_data'
                    values.append((b['source']+':'+b['metric']+':'+b['method'],b['metric']+'_'+code,value,state,None,b['source'],b['method'],None,None,b['is_estimate'],b))
            for r in result['reviews']:
                for t in r['topics']:
                    values.append(('reviews:'+r['game_id'],'topic:'+t['topic'],t['percent'],'value',r['game_id'],None,None,t['count'],r['coded'],False,t))
        a = c.execute('SELECT * FROM analysis WHERE id=%s',(aid,)).fetchone()
        for order, (context,code,value,state,gid,sid,method,numerator,denominator,estimate,detail) in enumerate(values):
            first, last = a['period_start'], a['period_end']
            currency = result.get('currency') if report['kind']=='product' else (report['input_snapshot']['currency'] if code.startswith(('price_','revenue_')) else None)
            cohort = None
            if code.startswith('dau_'):
                first = last = code[4:]
                context, code = 'day:'+first, 'dau'
            if code.startswith('d') and code.endswith('_percent'):
                cohort = 'registration + '+code[1:-8]+' days = activity_day'
                context = code
            unit = ('percent' if 'percent' in code or code.startswith('topic:') else 'count' if code.endswith(('_n','_eligible'))
                    else 'currency' if code in ('revenue','arpu','arppu') or code.startswith(('price_','revenue_')) else 'count')
            mid = metric(c,report['kind'],code,unit)
            context = context + ':' + rid
            iid = rid+':'+str(order)
            put(c, 'result', id=iid, context_id=context, analysis_id=aid, context_key=context, game_id=gid,
                period_start=first, period_end=last, segment='all', cohort_rule=cohort, currency=currency,
                source_id=sid, method_version=method, metric_id=mid, value=None if value is None else Decimal(str(value)), state=state,
                numerator=numerator, denominator=denominator, is_estimate=estimate, note=encoded(detail))
            put(c, 'report_result', report_id=rid, result_id=iid, display_order=order)
    return rid


def main():
    with connect() as c:
        action, *args = sys.argv[1:]
        if action=='init' and not args:
            c.execute(Path(__file__).with_name('schema.sql').read_text(encoding='utf-8'))
        elif action=='load' and len(args)==2 and args[0] in ('market','product'):
            d = json.loads(Path(args[1]).read_text(encoding='utf-8-sig'), parse_float=Decimal, object_pairs_hook=analytics.object_pairs)
            print(load(c,args[0],d,args[1]))
        elif action=='run' and len(args)==2 and args[1] in ('python','java'):
            kind, d = packet(c,args[0])
            folder = ROOT/'output'/(args[0]+'-'+args[1]+'-'+datetime.now().strftime('%Y%m%d%H%M%S%f'))
            report, source, output = calculate(kind,d,args[1],folder)
            print(save(c,report,source,output),output)
        else:
            raise ValueError('init | load market|product файл.json | run analysis_id python|java')


if __name__=='__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, psycopg.Error, subprocess.CalledProcessError) as error:
        print('Ошибка:', error, file=sys.stderr)
        sys.exit(1)
