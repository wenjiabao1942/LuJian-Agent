"""Offline coordinator checks against the delivered database, read-only; no paid calls."""
import io
import json
import sys
import unittest
from datetime import datetime,timezone
from unittest.mock import patch
from pathlib import Path

_home=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(_home/"源代码与说明" if (_home/"源代码与说明").is_dir() else _home))
from driver import Driver,App
from agent_service import AgentCoordinator,AgentError,adapter_for


class ReplyClient:
    def __init__(self,*actions):
        self.actions=list(actions)
        self.log=[]
    def complete(self,messages,tools,remaining):
        self.log.append(list(messages))
        if not self.actions:return {'role':'assistant','content':'可以继续提问。'}
        action=self.actions.pop(0)
        if isinstance(action,str):return {'role':'assistant','content':action}
        name,args=action
        return dict(role='assistant',content=None,tool_calls=[dict(id='t'+str(len(self.log)),type='function',
            function=dict(name=name,arguments=json.dumps(args)))])

class AgentChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root=Path(__file__).resolve().parents[2]
        if not (cls.root/'agent设置/traffic_agent_instruction.py').is_file():raise unittest.SkipTest('需要本项目的instruction配置')
        cls.d = Driver(cls.root)
        cls.sid = next(r['id'] for r in cls.d.listing()['items'] if r['name']=='东川路' and r['model_state']=='ready')
        # Stable clock within the archived coverage, independent of the live collector.
        original=cls.d.reference
        cls.d.reference=lambda mode,at=None: datetime(2026,12,2,8,1,tzinfo=timezone.utc) if mode=='live' else original(mode,at)
        cls.display = cls.d.detail(cls.sid, 'auto')
        cls.ref = datetime.fromisoformat(cls.display['reference_at'])

    def setUp(self):
        self.client=ReplyClient();self.agent=AgentCoordinator(self.d,self.client)
        self.body={'text':'这段路当时速度怎样？','mode':'auto','selected_segment_id':self.sid}

    def test_known_publication_metadata_and_cards(self):
        a=adapter_for(self.d,'replay',self.ref,self.display,automatic=True)
        r=a.execute('traffic_get_segment_context',{'segment_id':self.sid,'view':'forecast'})
        self.assertEqual(r['data']['forecast']['availability'],'available')
        self.assertIn(r['data']['forecast']['publication_input_quality'],('complete','imputed'))
        self.assertEqual(r['data']['forecast']['points'][5]['speed_kmh'],a.cards[self.sid]['forecast'][5]['speed'])

    def test_replay_does_not_read_later_ground_truth(self):
        a=adapter_for(self.d,'replay',self.ref,self.display,automatic=True);r=a.execute('traffic_get_segment_context',{'segment_id':self.sid})
        self.assertNotEqual(r['data']['health']['reason'],'future_timestamp')
        for point in r['data']['history']['items']:self.assertLess(datetime.fromisoformat(point['queried_at']),self.ref)

    def test_unknown_session_rejected(self):
        with self.assertRaises(ValueError):self.agent.chat(dict(self.body,session_id='A'*24))

    def test_http_origin_and_json_constraints(self):
        previous=self.d.agent;self.d.agent=self.agent
        try:
            app=App(self.d);raw=json.dumps(self.body).encode()
            for origin,ctype in [('https://untrusted.invalid','application/json'),('http://127.0.0.1:8780','text/plain')]:
                statuses=[];b=b''.join(app({'REQUEST_METHOD':'POST','PATH_INFO':'/api/agent/chat','HTTP_ORIGIN':origin,'SERVER_PORT':'8780',
                  'CONTENT_TYPE':ctype,'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)},lambda s,h:statuses.append(s)))
                self.assertTrue(statuses[0].startswith('400'));self.assertIn('error',json.loads(b))
        finally:self.d.agent=previous

    def test_client_cannot_supply_tool_results_or_key(self):
        with self.assertRaises(ValueError):self.agent.chat(dict(self.body,tools=[{}]))
        with self.assertRaises(ValueError):self.agent.chat(dict(self.body,api_key='never-accepted'))

    def test_expired_session_has_machine_readable_error(self):
        previous=self.d.agent;self.d.agent=self.agent
        try:
            raw=json.dumps(dict(self.body,session_id='A'*24)).encode();statuses=[]
            body=b''.join(App(self.d)({'REQUEST_METHOD':'POST','PATH_INFO':'/api/agent/chat','CONTENT_TYPE':'application/json',
                'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw)},lambda s,h:statuses.append(s)))
            self.assertTrue(statuses[0].startswith('400'))
            self.assertEqual(json.loads(body)['code'],'SESSION_EXPIRED')
        finally:self.d.agent=previous

    def test_plain_language_no_json_or_keyword_routing(self):
        self.agent.injected_client=ReplyClient('先比较各方向。')
        r=self.agent.chat(dict(self.body,text='昨天哪些道路恶化最明显'))
        self.assertEqual(r['text'],'先比较各方向。')
        self.assertFalse(r['tool_calls'])
        self.assertNotIn('facts',self.agent.injected_client.log[0][0]['content'])

    def test_followup_sql(self):
        self.agent.injected_client=ReplyClient(('traffic_rank_congestion',{'day':'昨天'}),'先看东川路。',
            ('traffic_query_sql',{'sql':'SELECT count(*) FROM observations'}),'已统计有效记录。')
        a=self.agent.chat(dict(self.body,text='今天哪条道路最拥堵'))
        b=self.agent.chat(dict(self.body,text='一共多少条？',session_id=a['session_id']))
        self.assertEqual(a['tool_calls'],['traffic_rank_congestion'])
        self.assertEqual(b['tool_calls'],['traffic_query_sql'])
        self.assertIn('先看东川路。',[m.get('content') for m in self.agent.injected_client.log[-1]])
        self.assertEqual(json.loads(self.agent.injected_client.log[-1][-1]['content'])['status'],'ok')

    def test_model_chooses_direction_and_rounds(self):
        self.agent.injected_client=ReplyClient(('traffic_get_segment_context',{'segment_id':self.sid}),'现在通行正常。')
        r=self.agent.chat(self.body)
        self.assertEqual(r['cards'][0]['id'],self.sid)
        self.assertEqual(r['text'],'现在通行正常。')

    def test_sql_errors_return_to_model(self):
        client=ReplyClient(('traffic_query_sql',{'sql':'select nonexistent from roads'}),
                           ('traffic_query_sql',{'sql':'select count(*) from roads'}),'查询成功。')
        self.agent.injected_client=client
        r=self.agent.chat(self.body)
        self.assertEqual(r['text'],'查询成功。')
        results=[json.loads(m['content'])['status'] for m in client.log[-1] if m['role']=='tool']
        self.assertEqual(results,['error','ok'])
