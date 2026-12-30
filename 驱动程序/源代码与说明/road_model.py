"""Road-level speed forecasts. Direction-specific speed models and a shared risk classifier."""
from pathlib import Path
import sqlite3, json, hashlib, os
from datetime import datetime, timezone, timedelta
import numpy as np
import xgboost as xgb

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT/'驱动程序/道路模型'
UTC = timezone.utc
CST = timezone(timedelta(hours=8))
from directions import AXES, labels, side

def road_key(name,direction):
    return 'r_' + hashlib.sha256(('directed:'+name+':'+direction).encode()).hexdigest()[:24]

def tick(ts):
    return int(datetime.fromisoformat(ts).timestamp() // 300)

def series(conn, name, direction, start, end):
    """One mean per snapshot. Newest snapshot wins within a five-minute bucket."""
    if not conn.execute("SELECT 1 FROM pragma_function_list WHERE name='travel_side'").fetchone():
        conn.create_function("travel_side",3,side,deterministic=True)
    rows = conn.execute("""
        SELECT o.queried_at,o.snapshot_id,avg(o.speed_kmh),count(*)
        FROM roads r JOIN observations o ON o.road_id=r.road_id
        WHERE r.name=? AND o.queried_at>=? AND o.queried_at<=?
          AND o.speed_kmh BETWEEN 0 AND 180 AND o.quality='present'
          AND travel_side(r.name,r.polyline,o.angle)=?
        GROUP BY o.queried_at,o.snapshot_id ORDER BY o.queried_at,o.snapshot_id
    """,(name,start,end,direction))
    return {tick(t):(t,float(v),k) for t,_,v,k in rows}

def features(data, slots, steps):
    target = slots + steps
    local = target + 96
    cols = [steps,local%288,(local//288+3)%7,((local//288+3)%7>=5).astype(int)]
    for lag in (0,1,2,3,6,12):
        cols.append([data.get(int(t)-lag,(None,np.nan))[1] for t in slots])
    cols.append([data[int(t)][2] for t in slots])
    return np.array(cols,dtype=np.float32).T.copy()

def forecast(booster, data, origin, meta):
    steps = np.arange(1,7)
    pred = booster.inplace_predict(features(data,np.full(6,origin),steps))
    current = data[origin][1]
    return np.clip(current + np.asarray(meta['weights'])*(pred-current),0,180)

def main():
    run = datetime.now(UTC).strftime('direction-v2-%Y%m%dT%H%M%S%fZ')
    folder = STORE/'runs'/run
    folder.mkdir(parents=True)
    db = ROOT/'后端/SQL数据库/traffic.sqlite3'
    from train_plus import train_all
    with sqlite3.connect(db.as_uri()+'?mode=ro',uri=True) as c:
        c.execute('BEGIN')
        cutoff = datetime.now(UTC).isoformat(timespec='microseconds')
        datasets = {(n,d):series(c,n,d,'',cutoff) for n, in c.execute('SELECT DISTINCT name FROM roads ORDER BY name')
                    if n in AXES for d in labels(n)}
    c.close()
    train_all(datasets,folder,run,cutoff,'direction')
    # Validate all files before changing the active pointer.
    staged=json.loads((folder/'registry.json').read_text(encoding='utf8'))
    for path in {folder/m[key] for m in staged['roads'] for key in ('model_file','median_file','risk_file')}:
        xgb.Booster(model_file=path)
    temp = STORE/(run+'.tmp')
    temp.write_text(json.dumps(dict(run_id=run)),encoding='utf8')
    os.replace(temp,STORE/'active.json')

if __name__=='__main__':
    main()
