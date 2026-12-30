"""Speed regression and slowdown detection with strictly causal motion features."""
import numpy as np
import xgboost as xgb
from road_model import features

def inputs(data,slots,h,ref):
    x=features(data,slots,h)
    v=x[:,4]
    more=[v-x[:,5],v-x[:,6],v-x[:,7],v-x[:,8],v-2*x[:,5]+x[:,6]]
    ticks,back=np.unique(slots,return_inverse=True)
    hist=np.array([[data.get(int(t)-j,(0,np.nan))[1] for j in range(12)] for t in ticks],dtype=np.float32)
    for w in (3,6,12):
        window=hist[:,:w]
        more.extend([f(window,axis=1)[back] for f in (np.nanmean,np.nanstd,np.nanmin,np.nanmax)])
    more.extend([((slots+96)%288),np.isin(x[:,2],[0,4]),(x[:,2]==4)])
    full=np.column_stack([x,*more]).astype(np.float32)
    # Ratios let the same classifier handle city streets and expressways.
    risk=full.copy()
    risk[:,4:10]/=ref
    risk[:,11:-3]/=ref
    return full,np.column_stack((risk,np.full(len(slots),ref,dtype=np.float32)))

def boost(x,y,kind):
    params=dict(max_depth=5,eta=.075,seed=12,nthread=4,min_child_weight=12,
                objective='reg:squarederror',tree_method='hist')
    rounds=90
    if kind=='median':
        params.update(objective='reg:absoluteerror',max_depth=5,min_child_weight=25,eta=.1)
        rounds=65
    if kind=='risk':
        params.update(objective='binary:logistic',max_depth=6,min_child_weight=14,eta=.095)
        rounds=110
    return xgb.train(params,xgb.DMatrix(x,label=y,nthread=4),rounds)




def build(data,ref,cut):
    # Five neighbouring times of day from completed days strictly before origin.
    days={}
    for k,(_,v,_) in data.items():
        if k>=cut:continue
        day,minute=divmod(k+96,288)
        days.setdefault(day,[]).append((minute,v/ref))
    total=np.zeros((2,288,4))
    prior={}
    def freeze():
        den=np.maximum(total[:,:,0],1.)
        mean=total[:,:,1]/den
        std=np.sqrt(np.maximum(0,total[:,:,2]/den-mean**2))
        risk=total[:,:,3]/den
        return np.where((den>1)[:,:,None],np.stack([mean,std,risk],axis=-1),-1.).astype(np.float32)
    for day in sorted(days):
        prior[day]=freeze()
        part=total[int((day+3)%7>=5)]
        for minute,v in days[day]:
            part[max(0,minute-2):minute+3]+=[1,v,v*v,v<.75]
    return prior,freeze()

def lookup(table,t):
    local=t+96
    return table[(((local//288+3)%7)>=5).astype(int),local%288]

def enrich(x,r,a,h,ref,profile,prior=None):
    origin=lookup(profile,a)
    target=lookup(profile,a+h)
    if prior:
        dates=(a+96)//288
        for day,table in prior.items():
            i=dates==day
            origin[i]=lookup(table,a[i])
            target[i]=lookup(table,a[i]+h[i])
    extra=np.column_stack([origin,target,target-origin,r[:,4]-origin[:,0]])
    return np.column_stack([x,extra]),np.column_stack([r,extra])



# Use the separately trained risk flag for alerts, never as a fabricated speed.
ALERT=.475

def combine(original,median,h,current,ref):
    return np.clip(np.where((h==1)|(current<.75*ref),original,median),0,180)

def predict_v2(load,folder,meta,data,origin):
    steps=np.arange(1,7)
    slots=np.full(6,origin)
    ref=meta['v_free_kmh']
    x,r=inputs(data,slots,steps,ref)
    x,r=enrich(x,r,slots,steps,ref,np.asarray(meta['profile'],dtype=np.float32))
    old=load(folder/meta['model_file']).inplace_predict(x[:,:11])
    current=data[origin][1]
    orig=current+np.array(meta['weights'])*(old-current)
    median=load(folder/meta['median_file']).inplace_predict(x)
    scores=load(folder/meta['risk_file']).inplace_predict(r)
    return combine(orig,median,steps,current,ref),scores>=meta['alert_threshold']
