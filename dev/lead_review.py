"""离线逐场回查第一次保一改选，并核对与批量对战的最终结算。"""
import json,sys
from pathlib import Path
from arena_local import CPU,Board,fast_depth,order,code,Act,action_id


def replay(model,seed,seat,name):
    b=Board(seed,4,['raw']*seat+[name]+['raw']*(3-seat))
    first=None
    while True:
        work,inputs=[],[]
        b.prepare(work,inputs)
        if inputs:
            for (_,i,o,actions,mask),q in zip(work,model(inputs),strict=True):
                before=b.stats[i]['leaderChanges']
                b.decide(i,o,actions,mask,q)
                if b.stats[i]['leaderChanges']>before and first is None:
                    ranking=[(a,float(q[action_id(a)])) for a in actions if mask[action_id(a)]]
                    ranking.sort(key=lambda pair:(pair[1],pair[0].tile==o.drawn_tile,
                            sum(t in (16,52,88) for t in pair[0].consume_tiles)),reverse=True)
                    trace={}
                    chosen,d,line=order(o,b.env.kita_tiles,b.events[i],8,ranking,'lead',True,trace=trace)
                    assert chosen[0][0].action_type==Act.Discard and chosen[0][0]==b.moves[i]
                    v=trace['outlook']
                    alt=v['保一比较']
                    seats={s:(v['保一权重'][s],r['威胁'],r['危险度'][alt['原牌']],r['危险度'][alt['改打']])
                           for s,r in v['对手'].items()}
                    first=dict(本场=o.honba,巡=len(o.discards[i])+1,点数=list(o.scores),手牌=list(map(code,o.hand)),
                               说明=line,比较=alt,各家=seats)
        if b.step():
            break
    result=b.result()
    end=[]
    inside=False
    discard=None
    turn=0
    for event in b.env.mjai_log:
        if event['type']=='start_kyoku':
            inside=inside or event['bakaze']=='S' and event['kyoku']==4
            turn=0
        if event['type']=='dahai':
            discard=event['pai']
            turn+=event['actor']==seat
        if inside and event['type'] in ('hora','ryukyoku'):
            end.append({k:event[k] for k in ('type','actor','target','deltas') if k in event})
            if event.get('target')==seat and event['actor']!=seat:
                end[-1].update(放铳牌=discard,巡=turn)
    return result,first,end


def main():
    fast_depth()
    model=CPU(4)
    cases={int(k):int(i) for k,i in (x.split('/') for x in sys.argv[2:])}
    for line in Path(sys.argv[1]).read_text('utf8').splitlines(keepends=True):
        if not line.endswith('\n'):
            continue
        rows=json.loads(line)
        seed=rows[0]['seed']
        if seed not in cases:
            continue
        i=cases.pop(seed)
        for name in ('adapt','lead'):
            ref=next(r for r in rows if r['seats'][i]['name']==name)
            result,first,end=replay(model,seed,i,name)
            assert [(s['net'],s['rank']) for s in result['seats']]==[(s['net'],s['rank']) for s in ref['seats']]
            print(seed,i,name,result['seats'][i]['rank'],first or '',end,flush=True)
    assert not cases


if __name__=='__main__':
    main()
