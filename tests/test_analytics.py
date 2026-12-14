import copy
import json
import subprocess
import sys
import tempfile
import unittest
import uuid
from decimal import Decimal, localcontext
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'Database'))
import storage


def sample(kind):
    return json.loads((ROOT/'examples'/(kind+'.json')).read_text(encoding='utf-8'),parse_float=Decimal)


def normalized(value):
    if isinstance(value,dict):
        return {k:normalized(v) for k,v in sorted(value.items())}
    if isinstance(value,list):
        return sorted((normalized(v) for v in value),key=repr)
    if isinstance(value,str):
        try:
            return Decimal(value)
        except ArithmeticError:
            pass
    return value


class AnalyticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.classes = Path(cls.temp.name)/'classes'
        cls.classes.mkdir()
        subprocess.run(['javac','--release','11','-encoding','UTF-8','-d',str(cls.classes),str(ROOT/'Java/Analytics.java')],check=True,capture_output=True)
        cls.c = storage.connect()
        cls.schema = 'test_analytics_'+uuid.uuid4().hex
        cls.c.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(cls.schema)))
        cls.c.execute(sql.SQL('SET search_path TO {}').format(sql.Identifier(cls.schema)))
        cls.c.execute((ROOT/'Database/schema.sql').read_text(encoding='utf-8'))
        cls.c.commit()

    @classmethod
    def tearDownClass(cls):
        cls.c.rollback()
        if not cls.schema.startswith('test_analytics_'):
            raise ValueError('Неверная тестовая схема')
        cls.c.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(cls.schema)))
        cls.c.commit()
        cls.c.close()
        cls.temp.cleanup()

    def setUp(self):
        self.c.execute('SELECT 1')
        for kind in ('product','market'):
            storage.load(self.c,kind,sample(kind),'examples/'+kind+'.json')

    def tearDown(self):
        self.c.rollback()

    def both(self,kind,data):
        reports = []
        for engine in ('python','java'):
            folder = Path(self.temp.name)/uuid.uuid4().hex
            reports.append(storage.calculate(kind,data,engine,folder,self.classes))
        self.assertEqual(normalized(reports[0][0]['result']),normalized(reports[1][0]['result']))
        return reports[0]

    def test_database_roundtrip(self):
        storage.put(self.c,'game',id='other',code='other',name='Другая игра',is_own=True,monetization='internal')
        storage.put(self.c,'player',id='other:p1',game_id='other',external_key='p1')
        storage.put(self.c,'player_dataset',dataset_id='days',player_id='other:p1',registered_on='2026-11-01')
        storage.put(self.c,'player_day',dataset_id='days',player_id='other:p1',day='2026-11-02',revenue=500)
        for kind in ('product','market'):
            _, data = storage.packet(self.c,kind+'-demo')
            report, source, output = self.both(kind,data)
            with localcontext() as precision:
                precision.prec = 64
                expected = getattr(storage.analytics,kind)(sample(kind))
            self.assertEqual(normalized(report['result']),normalized(expected))
            storage.save(self.c,report,source,output)
        row = self.c.execute("SELECT value FROM result WHERE metric_id='product:revenue'").fetchone()
        self.assertEqual(row['value'],Decimal('350'))
        self.assertEqual(self.c.execute('SELECT count(*) AS n FROM report').fetchone()['n'],2)

    def test_retention_without_activity(self):
        data = sample('product')
        data['registrations']['space:inactive'] = '2026-11-01'
        report, _, _ = self.both('product',data)
        metrics = report['result']['metrics']
        self.assertEqual(Decimal(metrics['d1_percent']['value']),Decimal(60))
        self.assertEqual(Decimal(metrics['d7_percent']['value']),Decimal(50))
        self.assertEqual(metrics['active_players']['value'],5)
        data['end'] = '2026-11-02'
        report, _, _ = self.both('product',data)
        self.assertEqual(report['result']['metrics']['d7_percent']['state'],'not_observed')
        self.assertEqual(Decimal(report['result']['metrics']['revenue']['value']),Decimal(300))
        data['dataset']['complete'] = False
        report, _, _ = self.both('product',data)
        self.assertTrue(all(v['state']=='no_data' for v in report['result']['metrics'].values()))

    def test_money_scale_and_exactness(self):
        data = sample('product')
        for row in data['days']:
            row['revenue'] = '0.10' if row['revenue']!='0.00' else '0.00'
        report, _, _ = self.both('product',data)
        self.assertEqual(Decimal(report['result']['metrics']['revenue']['value']),Decimal('0.30'))
        data['days'][0]['revenue'] = '0.001'
        for engine in ('python','java'):
            with self.assertRaises(subprocess.CalledProcessError):
                storage.calculate('product',data,engine,Path(self.temp.name)/uuid.uuid4().hex,self.classes)
        with self.assertRaises(psycopg.Error), self.c.transaction():
            self.c.execute("INSERT INTO player_day VALUES ('days','space:p2','2026-11-02',0.001)")
        data['dataset'].update(currency='KWD',minor_per_major=1000)
        self.both('product',data)

    def test_snapshot_ties_and_offsets(self):
        data = sample('market')
        ds = copy.deepcopy(next(s for s in data['datasets'] if s['id']=='steam_new'))
        ds.update(id='same-instant',obtained_at='2026-12-09T09:00:00Z')
        data['datasets'].append(ds)
        row = copy.deepcopy(next(r for r in data['observations'] if r['id']=='a_price'))
        row.update(id='00-tie',dataset_id=ds['id'],observed_at='2026-12-09T07:00:00Z',value='10.00')
        data['observations'].append(row)
        report, _, _ = self.both('market',data)
        self.assertIn('00-tie',report['result']['observation_ids'])
        self.assertNotIn('a_price',report['result']['observation_ids'])
        data['observations'].reverse()
        reverse, _, _ = self.both('market',data)
        self.assertEqual(normalized(report['result']),normalized(reverse['result']))
        row['value'] = '11'
        for engine in ('python','java'):
            with self.assertRaises(subprocess.CalledProcessError):
                storage.calculate('market',data,engine,Path(self.temp.name)/uuid.uuid4().hex,self.classes)

    def test_historical_cutoff_and_region(self):
        data = sample('market')
        original = next(r for r in data['observations'] if r['id']=='a_price')
        for rid,region,when,value in [('other-region','EU','2026-12-09T11:00:00+03:00','99'),
                                      ('future','US','2026-12-11T11:00:00+03:00','88')]:
            row = dict(original,id=rid,region=region,observed_at=when,value=value,dataset_id=rid)
            data['datasets'].append(dict(id=rid,source='SteamDB',obtained_at=when,origin='synthetic'))
            data['observations'].append(row)
        report, _, _ = self.both('market',data)
        self.assertIn('a',report['result']['competitors'])
        price = next(b for b in report['result']['benchmarks'] if b['metric']=='price')
        self.assertEqual(Decimal(price['median']),Decimal(10))
        self.assertFalse({'future','other-region'} & set(report['result']['observation_ids']))

    def test_import_is_atomic_and_idempotent(self):
        data = sample('product')
        storage.load(self.c,'product',data,'examples/product.json')
        self.assertEqual(self.c.execute('SELECT sum(revenue) AS n FROM player_day').fetchone()['n'],Decimal(350))
        data['analysis_id'] = 'conflicting-import'
        data['days'][0]['revenue'] = '0.01'
        with self.assertRaises(ValueError):
            storage.load(self.c,'product',data,'examples/product.json')
        self.assertIsNone(self.c.execute("SELECT id FROM analysis WHERE id='conflicting-import'").fetchone())
        self.assertEqual(self.c.execute('SELECT sum(revenue) AS n FROM player_day').fetchone()['n'],Decimal(350))

    def test_relationships_and_context(self):
        _, data = storage.packet(self.c,'product-demo')
        report, source, output = self.both('product',data)
        storage.save(self.c,report,source,output)
        storage.metric(self.c,'product','unused','count')
        statements = [
            ("INSERT INTO player_day VALUES ('steam_new','space:p1','2026-11-01',0)",'23503'),
            ("INSERT INTO market_value SELECT 'duplicate-null-context',dataset_id,game_id,metric_id,observed_at,period_start,period_end,region,currency,value,availability,is_estimate,method_note,source_locator,method_version FROM market_value WHERE id='a_ccu'",'23505'),
            ("INSERT INTO report VALUES ('other','market-demo',1,now(),'draft',null,null,'test',null,null,null); INSERT INTO report_result VALUES ('other','product-demo:1:0',0)",'P0001'),
            ("INSERT INTO result SELECT 'wrong-context',context_id,analysis_id,context_key,game_id,period_start,period_end,segment,cohort_rule,currency,'SteamDB',method_version,'product:unused',value,state,numerator,denominator,is_estimate,note FROM result WHERE id='product-demo:1:0'",'P0001'),
            ("INSERT INTO review_topic VALUES ('r3','ui')",'P0001')
        ]
        for statement, state in statements:
            with self.subTest(sql=statement):
                with self.assertRaises(psycopg.Error) as caught, self.c.transaction():
                    self.c.execute(statement)
                self.assertEqual(caught.exception.sqlstate,state)

    def test_failed_report_leaves_no_rows(self):
        _, data = storage.packet(self.c,'product-demo')
        report, source, output = self.both('product',data)
        report['result']['metrics']['arpu']['value'] = -1
        with self.assertRaises(psycopg.Error):
            storage.save(self.c,report,source,output)
        self.assertEqual(self.c.execute('SELECT count(*) AS n FROM report').fetchone()['n'],0)
        self.assertEqual(self.c.execute('SELECT count(*) AS n FROM result').fetchone()['n'],0)


if __name__=='__main__':
    unittest.main(verbosity=2)
