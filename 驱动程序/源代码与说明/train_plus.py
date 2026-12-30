"""Compare like-for-like forecasts at one global temporal split, then fit deployment artifacts."""
from datetime import datetime,timezone
import json
import numpy as np
from advanced import inputs,boost,build,enrich,combine,ALERT
from road_model import road_key

def full_days(data):
    days,counts=np.unique((np.array(sorted(data),dtype=int)+96)//288,return_counts=True)
    return set(days[counts>=260])

def dates(days):
    return [datetime.fromtimestamp(int(day)*86400,timezone.utc).date().isoformat() for day in days]

def frame(data,end):
    pairs=[(t,j) for t in sorted(data) if t<end for j in range(1,7) if t+j<end and t+j in data]
    a,h=np.asarray(pairs).T
    y=np.array([data[t][1] for t in a+h])
    return a,h,y

def design(data,a,h,cut):
    ref=float(np.percentile([v[1] for t,v in data.items() if t<cut],85))
    if ref<=0:raise ValueError('方向参考速度无效')
    prior,table=build(data,ref,cut)
    x,r=inputs(data,a,h,ref)
    x,r=enrich(x,r,a,h,ref,table,prior)
    return ref,table,x,r

def blend_weights(x,y,h,train,val):
    pred=boost(x[train,:11],y[train],'old').inplace_predict(x[val,:11])
    base=x[val,4].astype(float)
    weights=[]
    for j in range(1,7):
        mask=h[val]==j
        err=y[val][mask]-base[mask]
        delta=pred[mask]-base[mask]
        weights.append(float(min(np.arange(0,1.01,.1),key=lambda w:np.abs(w*delta-err).mean())))
    return weights

def evaluate(datasets,days):
    test=int(days[-7])*288-96
    valid=int(days[-11])*288-96
    end=int(days[-1]+1)*288-96
    results={};scores=[];rows=[];labels=[]
    for key,data in datasets.items():
        a,h,y=frame(data,end)
        ref,_,x,r=design(data,a,h,test)
        weights=blend_weights(x,y,h,a+h<valid,(a>=valid)&(a+h<test))
        train=a+h<test
        held=(a>=test)&np.isin((a+96)//288,days[-7:])&np.isin((a+h+96)//288,days[-7:])
        old=boost(x[train,:11],y[train],'old').inplace_predict(x[held,:11])
        median=boost(x[train],y[train],'median').inplace_predict(x[held])
        base=x[held,4].astype(float)
        original=base+np.array(weights)[h[held]-1]*(old-base)
        new=combine(original,median,h[held],base,ref)
        results[key]=dict(a=a[held],h=h[held],truth=y[held],ref=ref,base=base,
                          old=original,new=new,weights=weights)
        rows.append(r[train]);labels.append(y[train]<ref*.75);scores.append(r[held])
    risk=boost(np.vstack(rows),np.concatenate(labels),'risk')
    for result,features in zip(results.values(),scores):
        result['risk']=risk.inplace_predict(features)
    return results

def summarize(results):
    y=np.concatenate([r['truth'] for r in results])
    ref=np.concatenate([np.full(len(r['truth']),r['ref']) for r in results])
    base,old,new,score,h=[np.concatenate([r[k] for r in results]) for k in ('base','old','new','risk','h')]
    slow=y<.75*ref
    onset=slow&(base>=.75*ref)
    metrics=[]
    for j in range(1,7):
        k=h==j
        row=dict(minutes=j*5,n=int(k.sum()),slow=int(sum(k&slow)),onset=int(sum(k&onset)))
        for label,pred in [('baseline',base),('previous',old),('mae',new)]:
            row[label]=float(np.abs(y[k]-pred[k]).mean())
        for label,alert in [('previous',old<ref*.75),('speed',new<ref*.75),('risk',score>=ALERT)]:
            row[label+'_hits']=int(sum(k&slow&alert))
            row[label+'_onset_hits']=int(sum(k&onset&alert))
            row[label+'_false']=int(sum(k&~slow&alert))
        metrics.append(row)
    return metrics

def train_all(datasets,folder,run,cutoff,scope):
    data={key:d for key,d in datasets.items() if len(d)>=1000 and len(full_days(d))>=16}
    if not data:raise RuntimeError('无有效训练集')
    days=sorted(set.intersection(*(full_days(d) for d in data.values())))
    if len(days)<16:raise RuntimeError('共同有效日期不足，保留旧版')
    results=evaluate(data,days)
    metrics=summarize(list(results.values()))
    print('验证集',dates(days[-7:]),flush=True)
    print('原版 / 新版',[(round(m['previous'],3),round(m['mae'],3)) for m in metrics],flush=True)
    if sum(m['mae'] for m in metrics)>=sum(m['previous'] for m in metrics):
        raise RuntimeError('整体误差未降低，保留旧版')
    models=[];rows=[];labels=[]
    for (name,direction),dataset in data.items():
        end=max(dataset)+1
        a,h,y=frame(dataset,end)
        ref,table,x,r=design(dataset,a,h,end)
        rid=road_key(name,direction)
        model_file=rid+'.ubj'
        median_file=rid+'-median.ubj'
        boost(x[:,:11],y,'old').save_model(folder/model_file)
        boost(x,y,'median').save_model(folder/median_file)
        rows.append(r);labels.append(y<.75*ref)
        result=results[name,direction]
        models.append(dict(road_id=rid,road_name=name,direction=direction,status='ready',window=1,
                           model_quality='held_out_evaluated',model_file=model_file,median_file=median_file,
                           profile=table.tolist(),v_free_kmh=ref,weights=result['weights'],risk_file='slowdown.ubj',
                           alert_threshold=ALERT,metrics=summarize([result]),observations=len(dataset),
                           test_days=dates(days[-7:])))
    boost(np.vstack(rows),np.concatenate(labels),'risk').save_model(folder/'slowdown.ubj')
    # A growing database must not silently displace established directions.
    active=folder.parents[1]/'active.json'
    if active.exists():
        previous=folder.parent/json.loads(active.read_text(encoding='utf8'))['run_id']/'registry.json'
        last=json.loads(previous.read_text(encoding='utf8'))
        if last.get('scope')=='direction' and not {m['road_id'] for m in last['roads']} <= {m['road_id'] for m in models}:
            raise RuntimeError('有已上线方向缺失，保留旧版')
    registry=dict(run_id=run,scope=scope,roads=models,cutoff=cutoff,metrics=metrics,version=2)
    (folder/'registry.json').write_text(json.dumps(registry,ensure_ascii=False,allow_nan=False),encoding='utf8')
    return results
