"""Offline, read-only tests for both tool protocols and chat. No external LLM calls."""
import sys,json,unittest
from pathlib import Path
from datetime import datetime
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'驱动程序/源代码与说明'),str(root/'后端/tools'),str(root/'后端/SQL数据库')]
from driver import Driver
from runtime import TrafficTools
from protocol_bridge import deepseek_tool_result,anthropic_tool_result
from agent_service import AgentCoordinator,adapter_for
from traffic_db import TrafficDB
from tool_dispatch import execute_tool

class DirectionToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.driver=Driver(root)
        cls.addClassCleanup(cls.driver.close)
        cls.ref=datetime.fromisoformat('2026-12-02T08:01:00+08:00')
        cls.tools=TrafficTools(cls.driver.database,clock=lambda:cls.ref)
        cls.east=next(r['road_id'] for r in cls.driver.roads if r['name']=='剑川路' and r['direction'].startswith('东'))

    def test_protocols_and_sql_agree(self):
        args={'road_name':'剑川路'}
        name='traffic_search_road_segments'
        a=json.loads(deepseek_tool_result(self.tools,{'id':'a','function':{'name':name,'arguments':json.dumps(args)}})['content'])
        b=json.loads(anthropic_tool_result(self.tools,{'id':'b','name':name,'input':args})['content'])
        self.assertEqual(a['data'],b['data'])
        self.assertEqual([r['direction'][0] for r in a['data']['items']],['东','西'])
        sql=execute_tool(TrafficDB(self.driver.database),'resolve_road',{'query':'剑川路'})
        self.assertEqual([r['road_id'] for r in sql['items']],[r['segment_id'] for r in a['data']['items']])

    def test_risk_and_history_match_driver(self):
        q=self.tools.execute('traffic_get_segment_context',{'segment_id':self.east})['data']
        card=self.driver.detail(self.east,'replay',self.ref.isoformat())
        self.assertEqual(q['current']['speed_kmh'],card['speed'])
        self.assertEqual(q['current']['segment_count'],card['segment_count'])
        self.assertEqual([p['slowdown_alert'] for p in q['forecast']['points']],[p['slowdown_alert'] for p in card['forecast']])
        self.assertTrue(all(r['segment_count']>0 for r in q['history']['items']))
        overview=self.tools.execute('traffic_get_network_overview',{})['data']
        self.assertEqual(overview['returned_count'],20)
        self.assertFalse(overview['has_more'])

    def test_single_round_and_ranked_changes(self):
        x=TrafficTools(self.driver.database,clock=lambda:datetime.fromisoformat('2026-12-02T00:03:00+08:00'))
        single=x.execute('traffic_get_direction_trends',{})['data']
        self.assertEqual(single['rounds'],1)
        self.assertEqual(single['items'],[])
        z=self.tools.execute('traffic_get_direction_trends',{})['data']
        drops=[i['drop_kmh'] for i in z['items']]
        self.assertTrue(drops)
        self.assertEqual(drops,sorted(drops,reverse=True))
        for i in z['items']:self.assertAlmostEqual(i['early_speed_kmh']-i['late_speed_kmh'],i['drop_kmh'],delta=.011)

    def test_previous_day_and_followup(self):
        for day in ['昨天','昨日','2026-12-01','12月1日']:
            data=self.tools.execute('traffic_get_direction_trends',{'day':day})['data']
            self.assertEqual(data['date'],'2026-12-01')
            self.assertEqual(data['rounds'],288)
        for day in ['2026-12-03','2026-02-30']:
            self.assertEqual(self.tools.execute('traffic_get_direction_trends',{'day':day})['status'],'error')


    def test_sql_authorization(self):
        for sql in ["delete from roads where 0","ATTACH ':memory:' AS other","pragma query_only=off",
                    "select load_extension('x')","select 1; select 2","select raw_gzip from source_snapshots limit 1"]:
            self.assertEqual(self.tools.execute('traffic_query_sql',dict(sql=sql))['status'],'error')
        query="select count(*) from direction_speeds where local_time > '2026-12-02 08:01:00'"
        self.assertEqual(self.tools.execute('traffic_query_sql',dict(sql=query))['data']['rows'],[[0]])

    def test_ranking(self):
        data=self.tools.execute('traffic_rank_congestion',{})['data']
        ratios=[i['avg_ratio'] for i in data['items']]
        self.assertGreater(len(ratios),1)
        self.assertEqual(ratios,sorted(ratios))
