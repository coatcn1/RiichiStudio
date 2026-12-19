"""用原始 ONNX 和独立牌桌复查首个分歧，区分当局放铳和半庄最终名次。"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import json
from pathlib import Path
import time

from arena_local import Board,CPU,action_id,order,code,Act
from engine import label
from practice_plan import explain


ROOT=Path(__file__).resolve().parent


def replay(model,seed,seat,name):
    board=Board(seed,4,['raw']*seat+[name]+['raw']*(3-seat))
    changes=[]
    while True:
        work,inputs=[],[]
        board.prepare(work,inputs)
        for (_,i,o,actions,mask),q in zip(work,model(inputs) if inputs else [],strict=True):
            before=board.stats[i]['earlyDora']
            board.decide(i,o,actions,mask,q)
            if board.stats[i]['earlyDora']==before:
                continue
            ranking=[(a,float(q[action_id(a)])) for a in actions if mask[action_id(a)]]
            ranking.sort(key=lambda r:(r[1],r[0].tile==o.drawn_tile,
                                        sum(t in (16,52,88) for t in r[0].consume_tiles)),reverse=True)
            context=(o,board.env.kita_tiles,board.events[i])
            trace={}
            updated,d,_=order(*context,8,ranking,'dora',True,trace=trace)
            previous,_,_=order(*context,8,ranking,'lead')
            assert updated[0][0]==board.moves[i] and updated[0][0].action_type==Act.Discard
            info=trace['提前切宝牌']
            assert info['原选']==label(code(previous[0][0].tile))
            assert info['改选']==label(code(board.moves[i].tile))
            plan=explain(*context,d,ranking,updated,trace)
            assert '先打孤张宝牌' in plan['说明']
            info.update(局序=sum(e['type']=='start_kyoku' for e in board.env.mjai_log),
                        局名='东南西北'[o.round_wind]+str(o.oya+1)+'局',本场=o.honba,
                        牌码=code(board.moves[i].tile),向听=d.depth)
            changes.append(info)
        if board.step():
            return board.result(),changes,board.env.mjai_log


def outcome(log,seat,index,turn):
    hand=discards=0
    result='流局'
    for e in log:
        if e['type']=='start_kyoku':
            hand+=1
        if hand!=index:
            continue
        if e['type']=='dahai' and e['actor']==seat:
            discards+=1
        if e['type']=='hora':
            if e['actor']==seat:
                result='和牌'
            elif e['target']==seat:
                result='当张放铳' if discards==turn else '后续放铳'
            elif result=='流局':
                result='他家和牌'
    return result


def audit(model,rows,seat):
    seed=rows[0]['seed']
    result=dict(seed=seed,seat=seat)
    logs={}
    for name in ('dora','lead'):
        ref=next(r for r in rows if r['seats'][seat]['name']==name)
        actual,changes,log=replay(model,seed,seat,name)
        def signature(r):
            return r['hands'],[(s['rank'],s['net'],s.get('earlyDora',0)) for s in r['seats']]
        if signature(ref)!=signature(actual):
            return dict(result,差异=name,批量=signature(ref),独立=signature(actual))
        if name=='dora':
            result['改选']=changes
        logs[name]=log
        first=result['改选'][0]
        result[name]=dict(顺位=actual['seats'][seat]['rank'],当局=outcome(log,seat,first['局序'],first['巡目']))
    for c in result['改选']:
        c['结果']=outcome(logs['dora'],seat,c['局序'],c['巡目'])
    return result


@lru_cache(maxsize=1)
def cpu():
    return CPU(4)


def run_case(case):
    return audit(cpu(),*case)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--follow',action='store_true')
    args=parser.parse_args()
    src=ROOT/'dora-181.jsonl'
    dest=ROOT/'dora-audit.jsonl'
    seen=set()
    if dest.exists():
        for item in map(json.loads,dest.read_text(encoding='utf8').splitlines()):
            seen.add((item['seed'],item['seat']))
    # 主进程独占结果文件，子进程只分配独立牌桌，恢复时跳过已经核对的种子和座位。
    with dest.open('a',encoding='utf8') as f,ProcessPoolExecutor(max_workers=6) as pool:
        while True:
            cases=[]
            lines=src.read_text(encoding='utf8').splitlines(keepends=True)
            for line in lines:
                if not line.endswith('\n'):
                    continue
                rows=json.loads(line)
                for row in rows:
                    for i,s in enumerate(row['seats']):
                        if s.get('earlyDora') and (row['seed'],i) not in seen:
                            cases.append((rows,i))
            for item in pool.map(run_case,cases):
                print(json.dumps(item,ensure_ascii=False),file=f,flush=True)
                seen.add((item['seed'],item['seat']))
                if len(seen)%10==0 or '差异' in item:
                    print(len(lines),len(seen),item.get('差异','一致'),flush=True)
            if not args.follow or len(lines)==768 and lines[-1].endswith('\n') or time.time()-src.stat().st_mtime>180:
                break
            if not cases:
                time.sleep(6)
    data=list(map(json.loads,dest.read_text(encoding='utf8').splitlines()))
    print(len(data),'差异',sum('差异' in x for x in data))
    print(Counter((x['lead']['当局'],x['dora']['当局']) for x in data if '差异' not in x))


if __name__=='__main__':
    main()
