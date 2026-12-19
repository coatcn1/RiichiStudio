"""四麻单步对照。每小局只取首次分歧，后续所有座位仍由原生模型决定。"""
from concurrent.futures import ProcessPoolExecutor
from copy import copy
from pathlib import Path
import argparse
import json
import time

from arena_local import Act,Board,CPU,PlayerState,code,fast_depth,order


def round_key(board):
    env=board.env
    return env.round_wind,env.kyoku_idx,env.honba


def duplicate(b):
    # 引擎提供独立的牌山与随机状态副本。编码器只重放各座位在分歧前已收到的事件。
    out=copy(b)
    out.env=b.env.clone()
    out.moves=b.moves.copy()
    out.events={i:events.copy() for i,events in b.events.items()}
    out.stats=[row.copy() for row in b.stats]
    out.states={}
    for i,events in out.events.items():
        state=PlayerState(i)
        for e in events:
            state.update(json.dumps(e))
        out.states[i]=state
    return out


def decide(b,probe):
    work,jobs=[],[]
    b.prepare(work,jobs)
    if not jobs:
        return None
    change=None
    for (_,i,o,actions,mask),q in zip(work,model(jobs),strict=True):
        b.decide(i,o,actions,mask,q)
        first=b.moves[i]
        if not probe or first.action_type!=Act.Discard:
            continue
        from engine import action_id
        ranking=[(a,float(q[action_id(a)])) for a in actions if mask[action_id(a)]]
        ranking.sort(key=lambda p:(p[1],p[0].tile==o.drawn_tile,
                     sum(t in (16,52,88) for t in p[0].consume_tiles)),reverse=True)
        assert first==ranking[0][0]
        def pick(name):
            return order(o,b.env.kita_tiles,b.events[i],8,ranking,name)
        revised,d,_=pick('final')
        second,value=revised[0]
        if second==first:
            continue
        candidate=pick('pace')[0][0][0]
        assert candidate in (first,second)
        change=(i,second,dict(keep=candidate==second,depth=d.depth,
                source='goal' if pick('goal')[0][0][0]!=first else 'guard',
                before=code(first.tile),after=code(second.tile),
                gap=round(ranking[0][1]-value,5),seat=i,step=b.steps))
    return change


def finish_hand(b,key):
    while not b.step() and round_key(b)==key:
        decide(b,False)


def result(b,cursor,i,start):
    wins=[e for e in b.env.mjai_log[cursor:] if e['type']=='hora']
    return dict(points=b.env.scores()[i]-start,win=any(e['actor']==i for e in wins),
                deal=any(e['actor']!=i and e['target']==i for e in wins))


def run(task,review=None):
    seed,check=task
    b=Board(seed,4,['raw']*4)
    rows=[]
    hands=0
    while not b.env.done():
        key=round_key(b)
        hands+=1
        while not b.env.done() and round_key(b)==key:
            fork=decide(b,True)
            if not fork:
                b.step()
                continue
            i,alternate,row=fork
            start=b.env.scores()[i]
            cursor=len(b.env.mjai_log)
            inspect=review is not None and row['step']==review['step']
            if inspect:
                o=b.obs[i]
                review.update(hand=[code(t) for t in o.hand],scores=list(o.scores),
                              indicators=[code(t) for t in o.dora_indicators],
                              oya=o.oya)
            branch=duplicate(b)
            branch.moves[i]=alternate
            if check:
                control=duplicate(b)
                finish_hand(control,key)
            finish_hand(b,key)
            if check:
                assert b.env.mjai_log==control.env.mjai_log and b.env.scores()==control.env.scores()
            finish_hand(branch,key)
            if inspect:
                for name,game in [('base',b),('alt',branch)]:
                    after=game.env.mjai_log[cursor:]
                    discards=[e for e in after if e['type']=='dahai']
                    assert discards[0]['actor']==i
                    review[name]=dict(count=len(discards),last=discards[-1]['pai'],
                                      winners=[e['actor'] for e in after if e['type']=='hora'])
            row.update(hand=hands,round=list(key),base=result(b,cursor,i,start),
                       alt=result(branch,cursor,i,start))
            rows.append(row)
    return dict(seed=seed,hands=hands,changes=rows)


def review_case(pair):
    seed,step=pair
    review=dict(seed=seed,step=step)
    replay=run((seed,True),review)
    path=Path(__file__).with_name('quad-forks.jsonl')
    rows=[json.loads(r) for r in path.read_text('utf8').splitlines()]
    expected=next(r for r in rows if r['seed']==seed)
    if replay!=expected:
        raise ValueError((seed,expected['hands'],replay['hands'],next(
            ((a,b) for a,b in zip(expected['changes'],replay['changes']) if a!=b),None)))
    assert 'base' in review
    return review


def init():
    global model
    fast_depth()
    model=CPU(4)


def main():
    p=argparse.ArgumentParser()
    p.add_argument('out',type=Path)
    p.add_argument('--start',type=int,default=95100)
    p.add_argument('--count',type=int,default=64)
    p.add_argument('--jobs',type=int,default=4)
    p.add_argument('--review',action='store_true')
    args=p.parse_args()
    start=time.perf_counter()
    tasks=[(args.start+i,i<4) for i in range(args.count)]
    with args.out.open('x',encoding='utf8') as f, ProcessPoolExecutor(
            max_workers=args.jobs,initializer=init) as pool:
        if args.review:
            for row in pool.map(review_case,[(95148,431),(95131,600),(95152,654)]):
                f.write(json.dumps(row,separators=(',',':'))+'\n')
            return
        for k,row in enumerate(pool.map(run,tasks),1):
            f.write(json.dumps(row,separators=(',',':'))+'\n')
            f.flush()
            if k==1 or k%4==0:
                print(k,round(time.perf_counter()-start,1),flush=True)


if __name__=='__main__':
    main()
