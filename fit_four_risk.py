"""按整副牌山划分拟合与校验样本，训练四麻基础牌风的副露荣和风险。"""
import argparse
import json
from pathlib import Path

import numpy as np
from engine import TILES
from four_risk import FEATURES, Public


def samples(path, start, count):
    seeds = set()
    groups = [[],[]]
    for line in path.open(encoding='utf8'):
        row = json.loads(line)
        s = row['seed']
        if s in seeds or not start<=s<start+count:
            raise ValueError('训练牌山重复或超出范围')
        seeds.add(s)
        group = groups[int(s>=start+count*7//8)]
        for seat,events,rivals,labels in row['samples']:
            if any(e['type']=='reach' for e in events):
                continue
            table = Public(events)
            for j in rivals:
                assert j!=seat and len(table.calls[j])>=2
                _,fn = table.opponent(j)
                for k,winners in labels.items():
                    x = fn(TILES[int(k)])
                    if x is None:
                        assert j not in winners
                    else:
                        group.append((*x,int(j in winners)))
    if len(seeds)!=count:
        raise ValueError('训练数据不完整')
    return [np.array(g,dtype=float) for g in groups]


def fit(train,test):
    x,y = train[:,:-1],train[:,-1]
    reg = np.eye(len(FEATURES))*8
    reg[0,0] = .1
    w = np.zeros(len(FEATURES))
    for _ in range(30):
        p = 1/(1+np.exp(-(x@w)))
        step = np.linalg.solve(x.T@((p*(1-p))[:,None]*x)+reg, x.T@(p-y)+reg@w)
        w -= step
        if np.max(np.abs(step))<1e-8:
            break
    else:
        raise ValueError('风险拟合未收敛')
    actual = test[:,-1]
    pred = 1/(1+np.exp(-(test[:,:-1]@w)))
    loss = np.mean((actual-pred)**2)
    null = np.mean((actual-y.mean())**2)
    if not loss < null:
        raise ValueError('留出误差未优于常数预测')
    return dict(features=FEATURES,weights=w.round(9).tolist(),train=len(y),positive=int(y.sum()),
                validation=len(actual),hits=int(actual.sum()),brier=round(float(loss),8),
                constant=round(float(null),8))


if __name__=='__main__':
    p = argparse.ArgumentParser()
    p.add_argument('path',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--start',type=int,default=2910000)
    p.add_argument('--count',type=int,default=1024)
    args = p.parse_args()
    model = fit(*samples(args.path,args.start,args.count))
    model.update(start=args.start,count=args.count)
    print(model)
    with args.out.open('x',encoding='utf8') as out:
        json.dump(model,out,indent=2,ensure_ascii=False)
        out.write('\n')
