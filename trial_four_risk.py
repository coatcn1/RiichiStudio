"""固定牌山、轮换四席，自家旧版与副露风险候选逐桌配对。"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import time
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent/'dev'))
import arena_local as arena
from konten_practice import reordered

NAMES = ('legacy4','home4')


class CompareBoard(arena.Board):
    def decide(self,i,o,actions,mask,q):
        if self.seats[i]!='legacy4':
            return super().decide(i,o,actions,mask,q)
        # 与旧版共用整场攻守排序，旧版只复现原来的偏好投票。
        ranking = [(a,float(q[k])) for a in actions if mask[k:=arena.action_id(a)]]
        ranking.sort(key=lambda p:(p[1],p[0].tile==o.drawn_tile,
                     sum(t in (16,52,88) for t in p[0].consume_tiles)),reverse=True)
        if i not in self.style_base:
            self.style_base[i] = arena.order(o,self.env.kita_tiles,self.events[i],8,ranking,'lead')
        stats = self.stats[i]
        stats['moves'] += 1
        chosen = self.style_base[i][0]
        if chosen[0][0]==ranking[0][0]:
            chosen = reordered(self.states[i],self.events[i],ranking,None,stats)
        stats['change'] += int(chosen[0][0]!=ranking[0][0])
        self.moves[i] = chosen[0][0]

    def result(self):
        row = super().result()
        for e in self.env.mjai_log:
            if e['type']=='hora' and e['actor']!=e['target']:
                payer = e['target']
                assert e['deltas'][payer]<0
                row['seats'][payer].setdefault('loss',0)
                row['seats'][payer]['loss'] -= e['deltas'][payer]
        return row


if __name__ in ('__main__','__mp_main__'):
    arena.Board = CompareBoard


def layouts(seed):
    return [(seed,4,['raw']*i+[name]+['raw']*(3-i)) for i in range(4) for name in NAMES]


def totals(rows):
    assert len(rows)==8 and len({r['seed'] for r in rows})==1
    lookup = {tuple(s['name'] for s in r['seats']):r for r in rows}
    data = np.zeros((2,10),dtype=np.int64)
    for j,(_,_,names) in enumerate(layouts(rows[0]['seed'])):
        i = j//2
        r = lookup[tuple(names)]
        s = Counter(r['seats'][i])
        assert sum(x['net'] for x in r['seats'])==0
        assert sorted(x['rank'] for x in r['seats'])==[1,2,3,4]
        assert bool(s['deal'])==bool(s['loss'])
        v = [r['hands'],s['win'],s['deal'],s['loss'],s['net'],s['rank'],s['rank']==4,
             1,s['risk_changes'],int(s['risk_changes']>0)]
        data[j%2] += v
        if j%2==0:
            ref = v
        elif not s['risk_changes']:
            assert ref==v, (ref,v)
    return data


def report(data):
    def rates(t):
        h,w,d,l,n,r,f,g,_,_ = np.moveaxis(t,-1,0)
        return np.stack((100*w/h,100*d/h,l/np.maximum(d,1),l/h,n/h,r/g,100*f/g),axis=-1)
    a = np.array(data)
    print('小局 和牌 放铳 支付 净点 顺位和 四位 半庄 避险改选次数 涉及半庄数')
    print('旧版、新版',a.sum(0).tolist())
    print('和牌率 放铳率 次均放铳支付 局均放铳支付 局均净点 平均顺位 四位率')
    print(rates(a.sum(0)))
    rng = np.random.default_rng(291)
    draws = rng.multinomial(len(a),np.full(len(a),1/len(a)),size=10000)
    b = rates((draws@a.reshape(len(a),-1)).reshape(-1,2,a.shape[-1]))
    print('差值',np.diff(rates(a.sum(0)),axis=0))
    print('牌山配对95%区间',np.quantile(b[:,1]-b[:,0],[.025,.975],axis=0))


def run(path,start,count,check):
    seen = {}
    if check:
        for line in path.open(encoding='utf8'):
            rows = json.loads(line)
            seed = rows[0]['seed']
            assert seed not in seen
            seen[seed] = totals(rows)
    else:
        from arena_gpu import GPU
        groups = [[t for s in range(j,min(j+6,start+count)) for t in layouts(s)]
                  for j in range(start,start+count,6)]
        begin = time.monotonic()
        with path.open('x',encoding='utf8') as f:
            for rows in arena.parallel_gpu(groups,6,GPU(32),merge=True):
                seed = rows[0]['seed']
                assert seed not in seen
                seen[seed] = totals(rows)
                f.write(json.dumps(rows,ensure_ascii=False,separators=(',',':'))+'\n')
                f.flush()
                if len(seen)%16==0 or len(seen)==1:
                    print(len(seen),round(time.monotonic()-begin,1),flush=True)
    assert set(seen)==set(range(start,start+count))
    report([seen[k] for k in sorted(seen)])


if __name__=='__main__':
    p = argparse.ArgumentParser()
    p.add_argument('path',type=Path)
    p.add_argument('--start',type=int,default=3010000)
    p.add_argument('--count',type=int,default=512)
    p.add_argument('--check',action='store_true')
    args = p.parse_args()
    run(args.path,args.start,args.count,args.check)
