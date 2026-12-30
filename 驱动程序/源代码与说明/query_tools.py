"""Read-only traffic analysis used by DeepSeek and the local tool API."""
import math,sqlite3,time
from datetime import datetime,timedelta
from statistics import mean
from direction_trends import resolve_date,CST
from road_model import series,UTC,road_key
from directions import AXES,side

def rank(driver,conn,now,day):
    date=resolve_date(day,now)
    start=datetime.combine(date,datetime.min.time(),tzinfo=CST)
    end=min(now,start+timedelta(days=1)-timedelta(microseconds=1))
    def iso(t):return t.astimezone(UTC).isoformat(timespec='microseconds')
    rows=[]
    for road in driver.roads:
        m,state=driver.model(road)
        if state!='ready':continue
        data=series(conn,road['name'],road['direction'],iso(start),iso(end))
        if not data:continue
        ref=m['v_free_kmh']
        values=[x[1] for x in data.values()]
        ratio=mean(values)/ref
        rows.append(dict(name=road['name'],direction=road['direction'],segment_id=road['road_id'],
                         samples=len(values),avg_speed_kmh=round(mean(values),2),reference_kmh=ref,
                         avg_ratio=round(ratio,5),slow_samples=sum(x<.75*ref for x in values),
                         congested_samples=sum(x<.5*ref for x in values)))
    rows.sort(key=lambda x:x['avg_ratio'])
    times=conn.execute('SELECT min(queried_at),max(queried_at),count(*) FROM source_snapshots WHERE queried_at BETWEEN ? AND ?',(iso(start),iso(end))).fetchone()
    def local(t):return datetime.fromisoformat(t).astimezone(CST).strftime('%H:%M') if t else None
    return dict(day=date.isoformat(),first=local(times[0]),last=local(times[1]),rounds=times[2],
                method='同向平均速度除以该方向参考速度，越小越慢，并列同名次。低于0.75为缓行或更慢，低于0.5为拥堵或更慢。只比较有参考值和有效速度的方向。',items=rows)

TABLES={'roads','road_identities','observations','source_snapshots','latest_forecasts','driver_replay_forecasts',
        'driver_replay_meta','driver_forecast_meta','driver_state','driver_runs','sqlite_master','direction_speeds'}
def sql_query(driver,query,now):
    # Separate read-only connection. Only expose traffic tables and the derived view.
    db=sqlite3.connect(driver.database.as_uri()+'?mode=ro',uri=True,timeout=3)
    try:
        if hasattr(db,"enable_load_extension"):db.enable_load_extension(False)
        db.create_function('direction_of',3,lambda n,p,a:side(n,p,a) if n in AXES else None,deterministic=True)
        db.create_function('direction_id',2,road_key,deterministic=True)
        db.create_function('cutoff',0,lambda:now.astimezone(UTC).isoformat(timespec='microseconds'),deterministic=True)
        refs={(r['road_name'],r['direction']):r['v_free_kmh'] for r in driver.registry['roads']}
        db.create_function('reference_speed',2,lambda n,d:refs.get((n,d)),deterministic=True)
        db.execute("""CREATE TEMP VIEW direction_speeds AS
          WITH per_round AS (
            SELECT o.queried_at,o.snapshot_id,r.name,direction_of(r.name,r.polyline,o.angle) AS heading,
              avg(o.speed_kmh) AS speed_kmh,count(*) AS segment_count
            FROM observations o JOIN roads r USING(road_id)
            WHERE o.queried_at<=cutoff() AND o.quality='present' AND o.speed_kmh BETWEEN 0 AND 180
            GROUP BY o.queried_at,o.snapshot_id,r.name,heading
          ), numbered AS (
            SELECT *,row_number() OVER(PARTITION BY name,heading,unixepoch(queried_at)/300
              ORDER BY queried_at DESC,snapshot_id DESC) AS seq FROM per_round WHERE heading IS NOT NULL
          )
          SELECT name,heading AS direction,direction_id(name,heading) AS segment_id,
           datetime(queried_at,'+8 hours') AS local_time,queried_at,snapshot_id,speed_kmh,segment_count,
           reference_speed(name,heading) AS reference_kmh,
           speed_kmh/reference_speed(name,heading) AS r FROM numbered WHERE seq=1""")
        db.execute('PRAGMA query_only=ON')
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH,2000000)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH,12000)
        def allow(action,table,column,schema,origin):
            if action in (sqlite3.SQLITE_SELECT,sqlite3.SQLITE_RECURSIVE):return sqlite3.SQLITE_OK
            if action==sqlite3.SQLITE_READ and table in TABLES and column!='raw_gzip':return sqlite3.SQLITE_OK
            if action==sqlite3.SQLITE_FUNCTION and column.lower() not in ('load_extension','writefile','readfile','fts3_tokenizer'):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        db.set_authorizer(allow)
        deadline=time.monotonic()+8
        db.set_progress_handler(lambda:time.monotonic()>deadline,5000)
        cursor=db.execute(query)
        if not cursor.description:raise ValueError('请使用 SELECT 或 WITH 查询')
        def cell(v):
            if isinstance(v,bytes):return '[binary]'
            if isinstance(v,float) and not math.isfinite(v):return None
            return v[:500] if isinstance(v,str) else v
        rows=cursor.fetchmany(101)
        return dict(columns=[x[0] for x in cursor.description],rows=[[cell(v) for v in row] for row in rows[:100]],truncated=len(rows)>100)
    finally:db.close()
