import unittest, sqlite3, sys
from pathlib import Path
from datetime import datetime, timezone, timedelta

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'源代码与说明'))
from road_model import series, tick, road_key
from driver import Driver,PROJECT_ROOT
from agent_service import adapter_for

from directions import labels,side

class AggregateTest(unittest.TestCase):
    def test_independent_speed_and_no_leakage(self):
        east,west=labels('剑川路')
        self.assertEqual(side('剑川路','121.36,31.01;121.48,31.04',19),east)
        self.assertIsNone(side('剑川路','121.36,31.01;121.48,31.04',199))
        self.assertEqual(side('上海绕城高速','121.773407,31.1365643;121.774628,31.1333427',287),'南向')
        with sqlite3.connect(':memory:') as c:
            c.executescript('''
            create table roads(road_id,name,polyline);
            insert into roads values(1,'剑川路','1,0;2,0'),(2,'剑川路','2,0;3,0'),(3,'剑川路','3,0;1,0');
            create table observations(road_id,snapshot_id,queried_at,speed_kmh,quality,angle);
            insert into observations values
            (1,1,'2026-11-01T01:00:00+00:00',20,'present',19),
            (2,1,'2026-11-01T01:00:00+00:00',50,'present',19),
            (3,1,'2026-11-01T01:00:00+00:00',88,'present',199),
            (1,2,'2026-11-01T01:05:00+00:00',null,'missing_speed',19),
            (2,2,'2026-11-01T01:05:00+00:00',0,'present',19),
            (3,2,'2026-11-01T01:05:00+00:00',null,'missing_speed',199);
            ''')
            def read(direction):
                return [v[1:] for v in series(c,'剑川路',direction,'','Z').values()]
            self.assertEqual(read(east),[(35.,2),(0.,1)])
            self.assertEqual(read(west),[(88.,1)])
            c.execute("insert into observations values(1,4,'2026-11-01T01:06:00+00:00',15,'present',19)")
            self.assertEqual(read(east),[(35.,2),(15.,1)])
    def test_road_interface(self):
        d=Driver(PROJECT_ROOT)
        self.addCleanup(d.close)
        items=d.listing()['items']
        self.assertEqual(len(items),len({r['name'] for r in items})*2)
        self.assertEqual(len(items),len({r['id'] for r in items}))
        at='2026-12-02T08:02:00+00:00'
        with d.connect() as c:
            ts=c.execute('select max(queried_at) from observations where queried_at<=?',(at,)).fetchone()[0]
            for item in items:
                r=d.detail(item['id'],'replay',at)
                bearings={'东':0,'北':90,'西':180,'南':270}
                row=c.execute('''select avg(speed_kmh),count(speed_kmh) from observations join roads using(road_id)
                    where name=? and queried_at=? and min(abs(angle-?),360-abs(angle-?))<=45''',
                    (item['name'],ts,*[bearings[item['direction'][0]]]*2)).fetchone()
                self.assertEqual(r['speed'],row[0])
                self.assertEqual(r['segment_count'],row[1])
                if not row[1] or item['model_state']!='ready':
                    self.assertEqual(r['forecast'],[])
                    continue
                self.assertEqual([p['minutes'] for p in r['forecast']],[5,10,15,20,25,30])
                self.assertEqual(tick(r['forecast'][-1]['target_at']),tick(r['observed_at'])+6)
                ref=datetime.fromisoformat(at)
                a=adapter_for(d,'replay',ref)
                res=a.execute('traffic_get_segment_history',{'segment_id':r['id'],'start_time':(ref-timedelta(hours=1)).isoformat(),'end_time':at})
                self.assertAlmostEqual(res['data']['items'][-1]['speed_kmh'],r['speed'])
        self.assertIsNone(d.detail(road_key('剑川路',labels('剑川路')[0]),'replay','2026-12-10T08:02:00+00:00')['speed'])
