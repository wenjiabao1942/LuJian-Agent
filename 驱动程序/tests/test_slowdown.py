import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'源代码与说明'))
from advanced import build, inputs, enrich, combine
from driver import Driver, PROJECT_ROOT, stamp
from agent_service import adapter_for

class SlowdownChecks(unittest.TestCase):
    def test_day_profiles_have_no_lookahead(self):
        # Tuesday to Thursday, 08:00 local, all weekdays
        data={i*288:('',v,1) for i,v in [(5,30),(6,20),(7,90)]}
        data.update({k+1:v for k,v in list(data.items())})
        prior,table=build(data,40,7*288)
        self.assertAlmostEqual(float(prior[6][0,96,0]),.75)
        self.assertAlmostEqual(float(table[0,96,0]),.625)
        _,table2=build({k:v for k,v in data.items() if k<7*288},40,7*288)
        np.testing.assert_array_equal(table,table2)

    def test_short_horizon_and_slow_keep_previous_speed_model(self):
        y=combine(np.array([12,17,19]),np.array([30,25,40]),np.array([1,2,6]),np.array([40,21,30]),40)
        np.testing.assert_array_equal(y,[12,17,40])

    def test_realtime_and_batch_features_match(self):
        data={t:('',float(20+t%8),1) for t in range(320)}
        _,table=build(data,40,290)
        a=np.array([301,302,303])
        h=np.array([2,3,5])
        batch=enrich(*inputs(data,a,h,40),a,h,40,table)
        for i,t in enumerate(a):
            recent={k:v for k,v in data.items() if t-12<=k<=t}
            times=np.full(6,t)
            steps=np.arange(1,7)
            one=enrich(*inputs(recent,times,steps,40),times,steps,40,table)
            for full,live in zip(batch,one):
                np.testing.assert_allclose(full[i],live[h[i]-1])

    def test_agent_sees_same_warnings(self):
        d=Driver(PROJECT_ROOT)
        self.addCleanup(d.close)
        when='2026-12-02T00:01:00+00:00'
        rid=next(r['road_id'] for r in d.roads if r['name']=='虹梅南路' and r['direction'].startswith('南'))
        detail=d.detail(rid,'replay',when)
        self.assertTrue(any(p['slowdown_alert'] for p in detail['forecast']))
        result=adapter_for(d,'replay',stamp(when),detail,True).execute(
            'traffic_get_segment_context',dict(segment_id=rid,view='forecast'))
        self.assertEqual(result['data']['forecast']['model_warnings'],detail['warnings'])
        missing=d.detail(rid,'replay','2026-12-10T00:01:00+00:00')
        self.assertFalse(missing['forecast'])
        self.assertNotIn('缓行风险',''.join(missing['warnings']))

