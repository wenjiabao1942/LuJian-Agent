"""Allowlisted, read-only tools for the future DeepSeek coordinator."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from traffic_db import DataError, TrafficDB

TOOLS = json.loads((Path(__file__).parent / 'tools.json').read_text(encoding='utf-8'))


def execute_tool(db: TrafficDB, name: str, arguments: dict[str, Any]) -> dict:
    definitions = {t['function']['name']: t['function']['parameters'] for t in TOOLS}
    if name not in definitions or not isinstance(arguments, dict):
        raise DataError('未知工具或 arguments 不是对象')
    if name.startswith('traffic_'):return direction_call(db,name,arguments)
    schema = definitions[name]
    properties = schema['properties']
    if set(arguments) - set(properties) or set(schema.get('required', [])) - set(arguments):
        raise DataError('工具参数缺失或含有未声明字段')
    for key, value in arguments.items():
        spec = properties[key]
        if spec['type'] == 'string' and (not isinstance(value, str) or len(value) > spec.get('maxLength', 200)):
            raise DataError(f'{key} 字符串无效')
        if spec['type'] == 'integer':
            if type(value) is not int or not spec.get('minimum', 0) <= value <= spec.get('maximum', 10000):
                raise DataError(f'{key} 整数超出范围')
    return direction_call(db,name,arguments)


def direction_call(db,name,args):
    import sys
    from contextlib import closing
    import sqlite3
    folder=Path(__file__).resolve().parents[1]/'tools'
    if str(folder) not in sys.path:sys.path.insert(0,str(folder))
    from runtime import TrafficTools
    runtime=TrafficTools(db.path)
    if name.startswith('traffic_'):
        return runtime.execute(name,args)
    def unwrap(tool,params):
        packet=runtime.execute(tool,params)
        if packet['status']!='ok':raise DataError(packet['error']['message'])
        return packet['data']
    def with_id(road):
        return dict(road,road_id=road['segment_id'])
    if name in ('resolve_road','get_traffic_overview'):
        search=name=='resolve_road'
        key='road_name' if search else 'road_name_filter'
        query=args.get('query','').strip()
        if search and not query:raise DataError('请提供路名')
        page=unwrap('traffic_search_road_segments' if search else 'traffic_get_network_overview',
                    {key:query,'page_size':min(args.get('limit',20),20),'page_offset':args.get('offset',0)})
        for i,item in enumerate(page['items']):
            if search:page['items'][i]=with_id(item)
            else:item.update(road=with_id(item['road']),road_id=item['road']['segment_id'])
        return page
    if name=='resolve_road_identity':
        namespace=args['namespace']
        rid=args['external_id']
        if namespace!='direction:v2':
            raw=db.resolve_identity(**args)
            if raw['status']!='resolved':return raw
            source=str(folder.parents[1]/'驱动程序/源代码与说明')
            if source not in sys.path:sys.path.insert(0,source)
            from road_model import road_key
            from directions import AXES,side
            with closing(sqlite3.connect(Path(db.path).resolve().as_uri()+'?mode=ro',uri=True)) as c:
                row=c.execute('''SELECT r.name,r.polyline,o.angle FROM roads r JOIN observations o USING(road_id)
                    WHERE road_id=? ORDER BY o.queried_at DESC LIMIT 1''',(raw['road_id'],)).fetchone()
            direction=side(*row) if row and row[0] in AXES else None
            rid=road_key(row[0],direction) if direction else None
        page=unwrap('traffic_get_network_overview',{})
        match=next((item['road'] for item in page['items'] if item['road']['segment_id']==rid),None)
        if not match:return dict(status='unmapped',road_id=None,**args)
        return dict(status='resolved',road_id=rid,road=with_id(match),**args)
    sid=args['road_id']
    if name=='get_traffic_history':
        result=unwrap('traffic_get_segment_history',dict(segment_id=sid,start_time=args['start'],end_time=args['end'],
                      max_points=min(500,args.get('limit',50)),response_format='detailed'))
    else:
        result=unwrap('traffic_get_segment_context',dict(segment_id=sid,view='current' if name=='get_current_traffic' else 'forecast'))
    result['road']=with_id(result['road'])
    return dict(result,road_id=sid)
