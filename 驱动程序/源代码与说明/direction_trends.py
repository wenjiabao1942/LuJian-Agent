"""Compare only observed, same-direction speeds in disjoint local-day windows."""
from datetime import datetime,timezone,timedelta
from statistics import mean
import re
from road_model import series,tick
CST=timezone(timedelta(hours=8))

DAYS={'今天':0,'今日':0,'当天':0,'昨天':1,'昨日':1,'前天':2,'前日':2}
DATE_PATTERN=r'今天|今日|当天|昨天|昨日|前天|前日|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|\d{4}-\d{2}-\d{2}'

def ranking_day(text,followup=False):
    dates=re.findall(DATE_PATTERN,text)
    if len(dates)!=1 or re.search(r'未来|预测|明天|原因|为什么|事故|施工|早高峰|晚高峰|小时后|上午|下午|晚上|凌晨|早上|中午|时段|几点|\d+点|\d+:\d+',text):
        return None
    if followup and re.fullmatch(r'那?('+DATE_PATTERN+r')(呢|的呢|怎么样)?[？?。！! ]*',text.strip()):
        return dates[0]
    if (re.search(r'哪些|哪条|哪几|全网|排名|排行',text) and
            re.search(r'恶化|变堵|降速|下降|变差|变慢|更堵|掉速',text)):
        return dates[0]
    return None

def resolve_date(day,now):
    today=now.astimezone(CST).date()
    if day in DAYS:return today-timedelta(days=DAYS[day])
    parts=re.fullmatch(r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]',day)
    if parts:
        year,month,date=parts.groups()
        value=datetime(int(year or today.year),int(month),int(date)).date()
        if not year and value>today:value=value.replace(year=today.year-1)
    else:value=datetime.strptime(day,'%Y-%m-%d').date()
    if value>today:raise ValueError('日期晚于当前查询时间')
    return value

def trend(adapter,driver,conn,now,limit,day='今天'):
    date=resolve_date(day,now)
    start=datetime.combine(date,datetime.min.time(),tzinfo=CST)
    end=min(now,start+timedelta(days=1)-timedelta(microseconds=1))
    def utc(t):return t.astimezone(timezone.utc).isoformat(timespec='microseconds')
    slots={tick(t):t for t, in conn.execute(
        'SELECT DISTINCT queried_at FROM observations WHERE queried_at>=? AND queried_at<=? ORDER BY queried_at',
        (utc(start),utc(end)))}
    ticks=list(slots)
    n=min(3,len(ticks)//2)
    result=dict(date=date.isoformat(),rounds=len(ticks),window_rounds=n,
                start_at=slots[ticks[0]] if ticks else None,end_at=slots[ticks[-1]] if ticks else None,
                early_end=slots[ticks[n-1]] if n else None,late_start=slots[ticks[-n]] if n else None,
                comparable=0,covered=len(driver.roads),declining=0,items=[])
    if not n:return result
    rows=[]
    for r in driver.roads:
        def values(group):
            data=series(conn,r['name'],r['direction'],slots[group[0]],slots[group[-1]])
            return [data[k][1] for k in group if k in data and data[k][0]==slots[k]]
        early=values(ticks[:n]);late=values(ticks[-n:])
        if min(len(early),len(late))<n:continue
        result['comparable']+=1
        a,b=mean(early),mean(late)
        if round(a-b,2)>0:
            rows.append(dict(road=adapter.road(conn,r['road_id']),early_speed_kmh=round(a,2),
                             late_speed_kmh=round(b,2),drop_kmh=round(a-b,2)))
    rows.sort(key=lambda item:-item['drop_kmh'])
    result.update(declining=len(rows),items=rows[:limit])
    return result

def render(data):
    def clock(t):return datetime.fromisoformat(t).astimezone(CST).strftime('%H:%M')
    def span(a,b):
        return clock(a) if a==b else clock(a)+'–'+clock(b)
    day=data['date']
    if not data['rounds']:return f'{day} 没有采集记录，无法比较各方向的车速变化。'
    if not data['window_rounds']:
        return f"{day} 只有 {clock(data['start_at'])} 一轮采集，还需要至少一轮同方向的有效车速，才能比较哪些路变慢了。"
    first=span(data['start_at'],data['early_end'])
    last=span(data['late_start'],data['end_at'])
    note=f"{day} 仅比较已采集时段。{last} 与 {first} 相比，"
    if not data['comparable']:return note+'没有方向在两组采集中都有完整速度记录，暂时无法比较。'
    if not data['items']:return note+f"有完整观测的 {data['comparable']} 个方向都没有降速。"
    lines=[note+f"可比较的 {data['comparable']} 个方向中，以下方向降速最明显（km/h）。"]
    # Include all ties at the third position.
    for item in data['items']:
        if len(data['items'])>3 and item['drop_kmh']<data['items'][2]['drop_kmh']:break
        r=item['road']
        lines.append(f"{r['name']}（{r['direction']}）从 {item['early_speed_kmh']:g} 降至 {item['late_speed_kmh']:g}，下降 {item['drop_kmh']:g}。")
    if data['window_rounds']<3:lines.append('该日采集轮次较少，暂时只能看出短时变化。')
    return '\n'.join(lines)
