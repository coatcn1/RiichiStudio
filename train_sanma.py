"""离线生成三麻训练集。使用实体牌无放回抽样，固定种子。只依赖 numpy 与 riichienv。"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
from concurrent.futures import ProcessPoolExecutor
import json
import random

import numpy as np
from riichienv import calculate_shanten_3p as shanten
from sanma_model import FILE,KINDS,features,predict


def distance(h):
    return shanten(h)


def drop(hand):
    # 模拟后续行动时先保向听，再打出缺少相邻牌的孤张。只看手牌。
    def key(i):
        t=hand[i]//4
        links=sum(4 if s//4==t else 3-abs(t-s//4) for s in hand
                  if s//4==t or (9<=t<27 and s//36==t//9 and abs(t-s//4)<=2))
        return distance(hand[:i]+hand[i+1:]),links
    i=min(range(len(hand)),key=key)
    return hand[:i]+hand[i+1:]


def sample(seed):
    rng=random.Random(seed)
    deck=[4*i+j for i in KINDS for j in range(4)]
    rng.shuffle(deck)
    h=[deck.pop() for _ in range(rng.choice((14,14,14,11,8)))]
    for _ in range(rng.randrange(12)):
        h=drop(h)+[deck.pop()]
        del deck[-2:]
    deck.pop()
    if distance(h)<0:
        return []
    piles=[[] for _ in range(34)]
    for t in deck:
        piles[t//4].append(t)
    remain=list(map(len,piles))
    choices={t//4:h[:i]+h[i+1:] for i,t in enumerate(h)}
    depth={t:distance(v) for t,v in choices.items()}
    best=min(depth.values())
    kinds=[t for t in choices if depth[t]==best]
    if len(kinds)<2:
        return []
    rows=[]
    for k in rng.sample(kinds,min(5,len(kinds))):
        held=choices[k]
        counts=[0]*34
        for t in held:
            counts[t//4]+=1
        total=ukeire=0
        for i in KINDS:
            if not piles[i]:
                continue
            drawn=piles[i].pop()
            first=held+[drawn]
            delta=best-distance(first)
            ukeire+=remain[i]*(delta>0)
            total+=remain[i]*delta*(len(deck)-1)
            if best-delta>=0:
                after=drop(first)
                total+=remain[i]*sum(len(p)*(best-delta-distance(after+[p[0]])) for p in piles if p)
            piles[i].append(drawn)
        rows.append((*features(counts,remain,best,ukeire),total/(len(deck)*(len(deck)-1))))
    return rows


def train(n=8000):
    with ProcessPoolExecutor(max_workers=4) as pool:
        data=[]
        for i,group in enumerate(pool.map(sample,range(n),chunksize=20)):
            if i%1000==0:
                print(i,'/',n,flush=True)
            data.append(group)
    cut=int(n*.9)
    train=np.asarray([r for g in data[:cut] for r in g])
    test=np.asarray([r for g in data[cut:] for r in g])
    x,y=train[:,:-1],train[:,[-1]]
    rng=np.random.default_rng(321)
    params=[rng.normal(0,.25,(14,32)),np.zeros(32),rng.normal(0,.25,(32,1)),np.zeros(1)]
    m=[np.zeros_like(p) for p in params]
    v=[np.zeros_like(p) for p in params]
    step=0
    for epoch in range(120):
        for batch in np.array_split(rng.permutation(len(x)),max(1,len(x)//128)):
            step+=1
            w,b,a,c=params
            z=np.tanh(x[batch]@w+b)
            err=(z@a+c-y[batch])/len(batch)
            grad=(err@a.T)*(1-z*z)
            for j,g in enumerate((x[batch].T@grad,grad.sum(0),z.T@err,err.sum(0))):
                m[j]=.9*m[j]+.1*g
                v[j]=.999*v[j]+.001*g*g
                params[j]-=(.004 if epoch<90 else .001)*m[j]/(1-.9**step)/(np.sqrt(v[j]/(1-.999**step))+1e-8)
    err=predict(test[:,:-1],params)-test[:,-1]
    meta=dict(version=1,seeds=n,training=len(train),validation=len(test),
              mae=float(np.mean(abs(err))),baseline_mae=float(np.mean(abs(test[:,-1]-y.mean()))))
    print(meta)
    FILE.write_text(json.dumps(dict(**meta,**{k:p.tolist() for k,p in zip('wbvc',params)})),encoding='utf8')


if __name__=='__main__':
    train()
