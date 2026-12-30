"""DeepSeek coordinator. Credentials stay in their original local file, never in prompts."""
from __future__ import annotations

import copy
import importlib.util
import json
import math
import re
import secrets
import sqlite3
import sys
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
from jsonschema import Draft202012Validator, FormatChecker


STATUS_ZH={'free':'畅通','slow':'缓行','congested':'拥堵','severe':'严重拥堵','missing':'暂无判断'}

def beijing(value):
    if not value:return None
    return datetime.fromisoformat(value).astimezone(timezone(timedelta(hours=8))).isoformat(timespec='seconds')

def shown_speed(value):
    if value is None:return None
    from decimal import Decimal, ROUND_HALF_UP
    return float(Decimal.from_float(float(value)).quantize(Decimal('0.1'),rounding=ROUND_HALF_UP))

class AgentError(Exception):
    pass


def load_module(name: str, path: Path):
    spec=importlib.util.spec_from_file_location(name,path)
    if spec is None or spec.loader is None:raise AgentError('无法加载Agent配置模块')
    module=importlib.util.module_from_spec(spec);sys.modules[name]=module;spec.loader.exec_module(module)
    return module


def strict_json(raw: str):
    def pairs(values):
        result={}
        for k,v in values:
            if k in result:raise ValueError('重复JSON字段')
            result[k]=v
        return result
    def invalid(_):raise ValueError('非有限JSON数值')
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=invalid)


class DeepSeekClient:
    def __init__(self,key_path: Path,model: str):
        self.key_path,self.model=key_path,model
        self.http=httpx.Client(follow_redirects=False,limits=httpx.Limits(max_connections=4,max_keepalive_connections=4))

    def key(self) -> str:
        try:
            raw=self.key_path.read_bytes()
            text=raw.decode('utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig')
        except (OSError,UnicodeError):raise AgentError('密钥文件无法读取，请检查本机配置') from None
        keys=set(re.findall(r'sk-[A-Za-z0-9_-]{16,}',text))
        if len(keys)!=1:raise AgentError('密钥文件为空或格式不正确，请保存一个有效密钥')
        return keys.pop()

    def complete(self,messages,tools,remaining: float):
        body={'model':self.model,'messages':messages,'tools':tools,'max_tokens':1200,'temperature':0.2,
              'tool_choice':'auto','thinking':{'type':'disabled'}}
        started=time.monotonic()
        try:
            for attempt in range(2):
                try:
                    budget=remaining-(time.monotonic()-started)
                    if budget<=0:raise AgentError('DeepSeek响应超时，请稍后重试')
                    response=self.http.post('https://api.deepseek.com/chat/completions',json=body,
                        headers={'Authorization':'Bearer '+self.key(),'Content-Type':'application/json'},
                        timeout=httpx.Timeout(min(180,budget),connect=min(8,budget)))
                    break
                except (httpx.ConnectError,httpx.ReadError,httpx.RemoteProtocolError):
                    if attempt:raise
                    time.sleep(.2)
            if response.status_code in (401,403):raise AgentError('DeepSeek认证失败，请检查密钥或账户权限')
            if response.status_code==402:raise AgentError('DeepSeek账户额度不足，请检查余额')
            if response.status_code==429:raise AgentError('DeepSeek请求过于频繁，请稍后重试')
            if response.status_code!=200:raise AgentError(f'DeepSeek暂时无法服务（HTTP {response.status_code}）')
            return response.json()['choices'][0]['message']
        except httpx.TimeoutException:raise AgentError('DeepSeek响应超时，请稍后重试') from None
        except httpx.HTTPError:raise AgentError('暂时无法连接DeepSeek，请检查网络后重试') from None
        except (ValueError,KeyError,IndexError):raise AgentError('DeepSeek返回格式异常，请重试') from None


def adapter_for(driver,mode,reference,display=None,automatic=False):
    """Use the existing input/output validators, but read the driver's publication metadata."""
    module=load_module('road_agent_tools_runtime',driver.root/'后端/tools/runtime.py')
    mappings={}
    for road in driver.roads:
        model,reason=driver.model(road)
        if reason=='ready':
            mappings[road['road_id']]={'verified':True,'enabled':True,
                                     'model':dict(model,model_version=driver.registry['run_id'])}

    class Adapter(module.TrafficTools):
        def __init__(self):
            super().__init__(driver.database,mappings,clock=lambda:reference)
            self.cards={};self.cache={}

        def road(self,conn,segment_id):
            if not getattr(driver,'road_level',False):
                return super().road(conn,segment_id)
            road=driver.road_by_id.get(segment_id)
            if not road:
                raise module.ToolError('ROAD_NOT_FOUND','未找到道路','请重新按路名搜索')
            return dict(segment_id=segment_id,direction_id=segment_id,scope='direction',
                        model_state=driver.model(road)[1],name=road['name'],direction=road['direction'])

        def history(self,conn,args):
            if not getattr(driver,'road_level',False):
                return super().history(conn,args)
            from road_model import series
            road=self.road(conn,args['segment_id'])
            start,end=args['start_time'],args['end_time']
            rows=series(conn,road['name'],road['direction'],start,module.iso(datetime.fromisoformat(end)-timedelta(microseconds=1)))
            cap=min(args['max_points'],12 if args['response_format']=='concise' else 50)
            items=[dict(queried_at=t,speed_kmh=v,quality='present',segment_count=count) for t,v,count in list(rows.values())[-cap:]]
            more=len(rows)>len(items)
            return dict(road=road,start_time=start,end_time=end,items=items,total_matching=len(rows),
                        returned_count=len(items),truncated=more,next_end_time=items[0]['queried_at'] if more else None)

        def context(self,conn,args,now):
            sid=args['segment_id'];road=self.road(conn,sid)
            if sid not in self.cache:
                @contextmanager
                def same_connection(write=False):
                    if write:raise ValueError('Agent工具只读')
                    yield conn
                proxy=copy.copy(driver);proxy.connect=same_connection
                selected = display is not None and display['id'] == sid
                if selected:
                    d = copy.deepcopy(display)
                elif automatic:
                    d = proxy.detail(sid, 'auto')
                elif getattr(driver,'road_level',False) and mode=='live':
                    d = proxy.detail(sid, 'live')
                else:
                    d = proxy.detail(sid, 'replay', module.iso(now))
                    d['mode'] = mode
                self.cards[sid] = d
                now = datetime.fromisoformat(d['reference_at'])
                if getattr(driver,'road_level',False):
                    health=dict(reason=None if d['speed'] is not None else 'no_observation',
                                input_window_steps=d['window_steps'],notice=None)
                else:
                    health, current = self.health(conn, sid, now)
                if d.get('observation_source'):
                    health.update(imputed_steps=d['imputed_steps'], input_ready=bool(d['forecast']), missing_steps=0 if d['speed'] is not None else 1)
                unhealthy=d['data_state']=='unreliable' or (d['mode']=='live' and health['reason']=='future_timestamp')
                # Later rows are valid ground truth in replay, not a clock error. Input rows remain <= reference.
                health['state']='unreliable' if unhealthy else 'delayed' if health['imputed_steps'] else 'normal'
                if not unhealthy:
                    health['reason']=None
                    health['notice']='imputed_input' if health['imputed_steps'] else None
                elif d['data_state']!='unreliable':
                    d.update(data_state='unreliable',speed=None,forecast=[],forecast_state='future_timestamp')
                health['can_answer_current']=d['speed'] is not None and not unhealthy
                current={'speed_kmh':d['speed'],'queried_at':d['observed_at'],'is_current_observation':health['can_answer_current']}
                current.update(r=d['r'],status=d['status'],reference_speed_kmh=d['reference_speed'],
                               status_basis='training_p85_ratio' if d['reference_speed'] else 'unknown')
                if driver.road_level:
                    current.update(mode=d['mode'],segment_count=d['segment_count'],status_zh=STATUS_ZH[d['status']],
                                   queried_at_beijing=beijing(d['observed_at']),speed_kmh_display=shown_speed(d['speed']))
                health['can_show_forecast']=d['forecast_state']=='available' and not unhealthy
                translated={'ambiguous_identity':'mapping_unverified','no_matching_model':'model_unavailable',
                            'different_reference':'stale','different_model_version':'metadata_missing'}
                availability=translated.get(d['forecast_state'],d['forecast_state'])
                forecast={'availability':availability,'points':[],'model_quality':d['model_quality'],
                          'model_warnings':list(d['warnings']),'model_version':None,'publication_input_quality':'unknown'}
                _,row=([],None) if getattr(driver,'road_level',False) else proxy.read_publication(conn,sid,d['mode'])
                published=json.loads(row['payload_json']) if row else None
                if d.get('observation_source') and d.get('forecast'):
                    forecast.update(publication_input_quality=d['data_state'], model_version=d['model_version'])
                elif published:
                    forecast['publication_input_quality']=published.get('quality',{}).get('status','unknown')
                    forecast['model_version']=published.get('model_version')
                if health['can_show_forecast']:
                    forecast['points']=[{'step':i+1,'minutes':p['minutes'],'slowdown_alert':p.get('slowdown_alert',False),
                        'target_at_beijing':beijing(p['target_at']),'status_zh':STATUS_ZH[p['status']],'target_at':p['target_at'],'speed_kmh':p['speed'],'r':p['r'],'status':p['status'],'interval':None} for i,p in enumerate(d['forecast'])]
                else:forecast['points']=[]
                health['can_give_departure_advice']=bool(health['can_answer_current'] and health['can_show_forecast'] and
                    d['model_quality']=='held_out_evaluated' and forecast['publication_input_quality']=='complete' and not health['imputed_steps'])
                if unhealthy:
                    health.update(can_answer_current=False,can_show_forecast=False,can_give_departure_advice=False)
                    current['speed_kmh']=None;current['is_current_observation']=False
                    health['notice']='该方向本轮无有效观测，不使用反向或历史速度补齐。' if driver.road_level else 'unreliable_input'
                history=None if unhealthy else self.history(conn,{'segment_id':sid,'start_time':module.iso(now-timedelta(minutes=60)),
                    'end_time':module.iso(now),'max_points':100,'response_format':args['response_format']})
                self.cache[sid]={'road':road,'view':'analysis','current':current,'forecast':forecast,'history':history,'health':health,'reason_assessment':'not_determined'}
            result=copy.deepcopy(self.cache[sid]);result['view']=args['view']
            if args['view']=='current':result['forecast']=None;result['history']=None
            elif args['view']=='forecast':result['history']=None
            return result

        def search(self, conn, args):
            # Use the same road choices as the map, including pagination totals.
            name = args['road_name'].strip()
            direction = args.get('direction_hint', '').strip()
            from directions import norm,match_direction
            matches = [road for road in driver.roads if name in road['name'] and
                       (norm(direction) in norm(road['direction'] or '') or
                        (driver.road_level and match_direction(road,direction)))]
            start = args['page_offset']
            selected = matches[start:start + args['page_size']]
            return self.page([self.road(conn, road['road_id']) for road in selected], len(matches), args)

        def analysis_query(self,name,conn,args,now):
            from query_tools import rank,sql_query
            try:
                if name=='traffic_rank_congestion':
                    return rank(driver,conn,now,args.get('day','今天'))
                return sql_query(driver,args['sql'],now)
            except (sqlite3.Error,ValueError,OverflowError) as exc:
                raise module.ToolError('INVALID_ARGUMENT',str(exc)[:240],'检查日期或改写只读查询后重试') from None

        def trends(self,conn,args,now):
            from direction_trends import trend
            try:
                return trend(self,driver,conn,now,args['limit'],args.get('day','今天'))
            except (ValueError,OverflowError):
                raise module.ToolError('INVALID_ARGUMENT','日期无效或晚于查询时间','请用今天、昨天、前天或 YYYY-MM-DD') from None

        def overview(self, conn, args, now):
            cap = min(args['page_size'],20)
            matches = self.search(conn, dict(args, road_name=args['road_name_filter'], page_size=cap))
            items = []
            for road in matches['items']:
                data = self.context(conn, {'segment_id':road['segment_id'], 'view':'current',
                                           'response_format':args['response_format']}, now)
                item={key:data[key] for key in ('road','current','health')}
                points=self.cache[road['segment_id']]['forecast']['points']
                item['alert_minutes']=[p['minutes'] for p in points if p['slowdown_alert']]
                items.append(item)
            return self.page(items, matches['total_matching'], args)

        @staticmethod
        def warnings(data):
            warnings=[]
            if data.get('health',{}).get('notice'):warnings.append(data['health']['notice'])
            if data.get('forecast'):
                warnings.extend(data['forecast']['model_warnings'])
                if data['forecast']['model_quality'] in ('experimental_minimal_samples','unvalidated'):
                    warnings.append('估计尚未充分验证，不能给出确定出发时机建议。')
            if data.get('truncated') or data.get('has_more'):warnings.append('结果仅覆盖已返回记录，未返回部分不能概括。')
            return list(dict.fromkeys(warnings))

    return Adapter()


class AgentCoordinator:
    def __init__(self,driver,client=None):
        self.driver=driver;self.root=driver.root;self.injected_client=client
        self.sessions={};self.lock=threading.Lock()
        self._provider=None
        path=self.root/'agent设置/agent_config.json'
        try:self.config=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        except (OSError,ValueError):self.config={'enabled':False}

    def close(self):
        if self._provider is not None:
            self._provider.http.close()
            self._provider = None

    def client(self):
        if self.injected_client is not None:return self.injected_client
        if self._provider is None:
            p=Path(self.config.get('key_file','agent设置/api key deepseek.txt'))
            self._provider=DeepSeekClient((p if p.is_absolute() else self.root/p).resolve(),self.config.get('model','deepseek-flash'))
        return self._provider

    def status(self):
        try:
            if self.config.get('enabled',True) is not True:return False
            if self.injected_client is None:self.client().key()
            return (self.root/'agent设置/traffic_agent_instruction.py').is_file()
        except AgentError:return False

    def validate(self,body):
        if not isinstance(body,dict) or set(body)-{'text','session_id','selected_segment_id','mode','at'}:raise ValueError('问答参数格式错误')
        if not isinstance(body.get('text'),str) or not 0<len(body['text'].strip())<=2000:raise ValueError('问题长度须为1至2000字')
        if body.get('mode','live') not in ('live','replay','auto'):raise ValueError('数据模式错误')
        selected=body.get('selected_segment_id')
        if selected is not None and (not isinstance(selected,str) or selected not in self.driver.road_by_id):raise ValueError('已选道路不存在')
        sid=body.get('session_id')
        if sid is not None and (not isinstance(sid,str) or not re.fullmatch(r'[A-Za-z0-9_-]{20,80}',sid)):raise ValueError('会话编号格式错误')
        if body.get('at') is not None and not isinstance(body['at'],str):raise ValueError('回放时间格式错误')

    def chat(self,body):
        self.driver.refresh_roads()
        self.validate(body)
        if not self.status():raise AgentError('请先配置 DeepSeek 服务')
        mode=body.get('mode','auto')
        automatic=mode=='auto'
        if automatic:mode='live'
        ref=self.driver.reference(mode,body.get('at'))
        if ref is None:raise ValueError('未找到回放时间')
        now=datetime.now(timezone.utc)

        with self.lock:
            self.sessions={k:v for k,v in self.sessions.items() if time.monotonic()-v['touched']<7200 or v['lock'].locked()}
            sid=body.get('session_id')
            if sid is not None and sid not in self.sessions:raise ValueError('会话已失效，请开启新对话')
            if sid is None:
                if len(self.sessions)>=100:raise AgentError('当前会话较多，请稍后重试')
                sid=secrets.token_urlsafe(24);self.sessions[sid]={'messages':[],'lock':threading.Lock(),'touched':time.monotonic(),'mode':None}
            session=self.sessions[sid]
        if not session['lock'].acquire(blocking=False):raise AgentError('上一条问题仍在处理，请稍候')
        try:
            return self.turn(body,sid,session,ref,now,mode,automatic)
        finally:
            session['touched']=time.monotonic()
            session['lock'].release()

    def turn(self,body,sid,session,ref,now,mode,automatic):
        selected=body.get('selected_segment_id')
        instruction=load_module('road_agent_instruction',self.root/'agent设置/traffic_agent_instruction.py')
        config=instruction.get_agent_configuration(self.root,data_mode=mode,current_time=now,
                    replay_at=ref if mode=='replay' else None,selected_segment_id=None)
        adapter=adapter_for(self.driver,mode,ref,None,automatic)
        messages=config['messages']+session['messages'][-16:]
        context={'北京时间':ref.astimezone(timezone(timedelta(hours=8))).isoformat()}
        if selected:
            road=self.driver.road_by_id[selected]
            context['地图提示（仅当对话缺少对象时参考）']=dict(name=road['name'],direction=road['direction'])
        if session.get('last_roads'):
            context['上轮查询方向（以本轮用户问题为准）']=session['last_roads']
        context['指代规则']='只说方向时保留对话中的路名，查用户说的方向；地图不能覆盖用户的方向。'
        messages.append({'role':'system','content':json.dumps(context,ensure_ascii=False)})
        question={'role':'user','content':body['text'].strip()}
        messages.append(question)
        client=self.client()
        calls=[];evidence=[];chosen=[];choices=[]
        deadline=time.monotonic()+600
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:raise AgentError('查询超时，请稍后重试。')
            msg=client.complete(messages,config['tools'],remaining)
            batch=msg.get('tool_calls') or []
            if not batch:
                answer=(msg.get('content') or '').strip()
                if not answer:raise AgentError('DeepSeek 未返回回答，请重试。')
                break
            messages.append({k:v for k,v in msg.items() if k in ('role','tool_calls','content','reasoning_content')})
            for call in batch:
                fn=call['function']
                name=fn['name']
                calls.append(name)
                try:
                    args=strict_json(fn['arguments'])
                    packet=adapter.execute(name,args)
                except (TypeError,ValueError,KeyError):
                    packet={'status':'error','error':'请检查工具参数并重新调用'}
                if packet.get('status')=='ok':
                    evidence.append(packet['evidence_id'])
                    data=packet['data']
                    if name=='traffic_get_segment_context':
                        chosen.append(data['road']['segment_id'])
                    elif name=='traffic_search_road_segments':
                        choices.extend(data['items'])
                messages.append({'role':'tool','tool_call_id':call['id'],
                                 'content':json.dumps(packet,ensure_ascii=False,allow_nan=False)})
        ids=list(dict.fromkeys(chosen))
        cards=[adapter.cards[i] for i in ids]
        candidates=[] if ids else list({r['segment_id']:dict(id=r['segment_id'],name=r['name'],
                           direction=r['direction']) for r in choices}.values())
        if cards:
            session['last_roads']=[dict(name=c['name'],direction=c['direction'],segment_id=c['id']) for c in cards]
        session['messages']=(session['messages']+[question,{'role':'assistant','content':answer}])[-16:]
        return dict(session_id=sid,text=answer,segment_ids=ids,evidence_ids=evidence,tool_calls=calls,
                    cards=cards,candidates=candidates,data_mode=mode,reference_at=ref.isoformat(),guarded=False)
