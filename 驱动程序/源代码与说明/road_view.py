"""Read-only projection of segment observations for the road dashboard and agent."""
from collections import Counter
from datetime import datetime, timezone, timedelta
from functools import lru_cache
from pathlib import Path
import math
import xgboost as xgb
from road_model import road_key, series, forecast, tick
from directions import AXES,labels,side

UTC=timezone.utc

def iso(t):
    return t.astimezone(UTC).isoformat(timespec='microseconds')

def when(k):
    return iso(datetime.fromtimestamp(k*300,UTC))

@lru_cache(maxsize=512)
def extent(line):
    try:
        xy = [tuple(map(float,p.split(','))) for p in (line or '').split(';')]
        return sum(math.hypot(.86*(x-a),y-b) for (x,y),(a,b) in zip(xy,xy[1:]))
    except ValueError:
        return 0

def refresh(driver,conn):
    groups={}
    for row in conn.execute("""SELECT r.*,
        (SELECT max(o.queried_at) FROM observations o WHERE o.road_id=r.road_id
         AND o.queried_at<=? AND o.quality='present' AND o.speed_kmh BETWEEN 0 AND 180) AS valid_at
        ,(SELECT o.angle FROM observations o WHERE o.road_id=r.road_id
          ORDER BY o.queried_at DESC LIMIT 1) AS heading
        FROM roads r ORDER BY name,road_id""",(iso(datetime.now(UTC)),)):
        groups.setdefault(row['name'],[]).append(dict(row))
    roads=[]
    for name,parts in groups.items():
        if name not in AXES: continue
        for direction in labels(name):
            group=[p for p in parts if side(name,p['polyline'],p['heading'])==direction]
            road=(max(group,key=lambda p:extent(p['polyline'])).copy() if group
                  else dict(name=name,polyline=None,coordinate_system='unverified'))
            latest=max((p['valid_at'] for p in group if p['valid_at']),default=None)
            road.update(road_id=road_key(name,direction),direction=direction,last_speed_at=latest,
                        aliases=[p['direction'] for p in group if p['direction']],
                        observation_latest_at=latest,identity_basis='road_direction')
            roads.append(road)
    with driver._state_lock:
        driver._road_state=(roads,{r['road_id']:r for r in roads},Counter((r['name'],r['direction']) for r in roads))
    return roads

@lru_cache(maxsize=64)
def load(path:Path):
    model=xgb.Booster(params={'nthread':1})
    model.load_model(path)
    model.set_param({'nthread':1})
    return model

def detail(driver,rid,mode,at,status):
    road=driver.road_by_id[rid]
    meta,state=driver.model(road)
    if mode=='auto' and at is not None:
        raise ValueError('自动展示不接受指定时间')
    ref=driver.reference('live' if mode=='auto' else mode,at) or datetime.now(UTC)
    with driver.connect() as conn:
        # Anchor every road to the same collection round, never to an older available model window.
        ts=conn.execute('SELECT max(queried_at) FROM observations WHERE queried_at<=?',(iso(ref),)).fetchone()[0]
        recent=bool(ts and (ref-datetime.fromisoformat(ts)).total_seconds()<300)
        if mode=='auto':
            mode='live' if recent or not ts else 'replay'
            if ts: ref=datetime.fromisoformat(ts)
        origin=tick(ts) if ts and (ref-datetime.fromisoformat(ts)).total_seconds()<300 else tick(iso(ref))
        data=series(conn,road['name'],road['direction'],when(origin-12),iso(ref))
    observed,value,count=data.get(origin,(None,None,0))
    if observed!=ts or (mode=='live' and not recent):
        observed,value,count=None,None,0
        data.pop(origin,None)
    refspeed=meta['v_free_kmh'] if meta else None
    ratio=value/refspeed if value is not None and refspeed else None
    points=[]
    notes=[]
    if value is None:
        notes.append('该方向本轮没有有效速度，暂停判断和预测。')
    elif state=='ready':
        path=driver.models/'runs'/driver.registry['run_id']/meta['model_file']
        flags=[False]*6
        if meta.get('median_file'):
            from advanced import predict_v2
            speeds,flags=predict_v2(load,path.parent,meta,data,origin)
            times=[str(j*5) for j,warn in enumerate(flags,1) if warn]
            if times:
                notes.append('缓行风险提示：'+'、'.join(times)+' 分钟后的路况可能达到缓行或更慢。风险单独估计，实际速度可能不同。')
        else:
            speeds=forecast(load(path),data,origin,meta)
        for step,v in enumerate(speeds,1):
            v=round(float(v),2)
            points.append(dict(slowdown_alert=bool(flags[step-1]),minutes=step*5,speed=v,r=v/refspeed,status=status(v/refspeed),
                               target_at=when(origin+step),low=None,high=None))
    history=[dict(at=when(k),speed=data[k][1] if k in data else None,
                  source_at=data[k][0] if k in data else None) for k in range(origin-12,origin+1)]
    return dict(id=rid,name=road['name'],direction=road['direction'],mode=mode,reference_at=iso(ref),
                observed_at=observed,historical_at=observed if mode=='replay' else None,
                observation_source='sqlite',segment_count=count,latest_observed_speed=value,
                speed=value,r=ratio,reference_speed=refspeed,status=status(ratio),
                data_state='complete' if count else 'unreliable',imputed_steps=0,
                model_state=state,model_quality=meta.get('model_quality') if meta else None,
                window_steps=1 if meta else None,model_version=driver.registry['run_id'],
                forecast_state='available' if points else 'data_unreliable' if not count else 'model_unavailable',
                history=history,forecast=points,warnings=notes,tti=None,duration=None,causes=[],interval=None,
                reason_notice='没有事故、施工或信号配时证据，暂不作原因判断。',
                coordinate_system=road['coordinate_system'],geometry=driver.geometry(road))
