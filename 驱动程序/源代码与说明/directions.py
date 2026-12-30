"""Local direction convention verified against AMap angle and ordered polyline endpoints."""
import math
import unicodedata
from functools import lru_cache

# Positive axis, then destinations in positive and negative directions.
# Names are display anchors, not assertions that every section spans the entire route.
AXES={
    '剑川路':('东','贡山路','昆阳路'),
    '东川路':('东','星乐路','汇江路'),
    '元江路':('东','',''),
    '申嘉湖高速':('东','G1501上海绕城高速出入口','白滩港大桥'),
    '沪金高速':('北','莘庄立交','G15沈海高速出入口'),
    '沪闵路':('北','龙漕路','浦江路'),
    '莲花南路':('北','沪闵路','莲花南路南口'),
    '虹梅南路':('北','梅陇立交桥','东川路'),
    '龙吴路':('北','龙华西路','210县道'),
    '上海绕城高速':('北','','')
}

def labels(name):
    axis,positive,negative=AXES[name]
    other='西' if axis=='东' else '南'
    return tuple(compass+'向'+(' · 往'+end if end else '') for compass,end in [(axis,positive),(other,negative)])

@lru_cache(maxsize=1024)
def side(name,polyline,angle):
    """Reject conflicting or perpendicular headings. No global assumption on lcode signs."""
    east=AXES[name][0]=='东'
    votes=[]
    if angle is not None and 0<=angle<=360:
        theta=math.radians(angle)
        votes.append(math.cos(theta) if east else math.sin(theta))
    if polyline:
        try:
            parts=polyline.split(';')
            x,y=map(float,parts[0].split(','))
            a,b=map(float,parts[-1].split(','))
            dx,dy=(a-x)*.86,b-y
            length=math.hypot(dx,dy)
            if length:votes.append((dx if east else dy)/length)
        except (ValueError,IndexError):
            pass
    if not votes:return None
    if min(votes)>.15:return labels(name)[0]
    if max(votes)<-.15:return labels(name)[1]
    return None

def norm(s):
    return ''.join(unicodedata.normalize('NFKC',s).split()).upper()

def match_direction(road,query):
    q=norm(query)
    compass=road['direction'][0]
    if q in (compass, '往'+compass) or any(word in q for word in (compass+'向','向'+compass,'往'+compass+'行','朝'+compass,compass+'行','由'+{'东':'西','西':'东','南':'北','北':'南'}[compass]+'往'+compass)):
        return True
    end=road['direction'].partition('往')[2]
    if end and (end+'方向' in q or any(k+end in q for k in ('往','到','向','至','去'))):return True
    return any(norm(d) in q for d in road.get('aliases',()) if d.startswith('从'))

