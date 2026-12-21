"""同种子四座轮换。每次只替换一席，另三席原生 Mortal。"""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent/'dev'))
from arena_local import parallel_gpu,play,fast_depth
from offline_four_styles import profile

STYLES=('lead','value4','cover4','personal4')
BLEND=('lead','personal4','rank4','blend4')
HOME=('lead','home4')
COMPONENTS=HOME+('omit4_call','omit4_reach','omit4_safe','omit4_honor')
CALLS=HOME+('omit4_call','omit4_enter','omit4_skip')


def layouts(seed,styles=STYLES):
    return [(seed,4,['raw']*4)]+[(seed,4,['raw']*seat+[name]+['raw']*(3-seat))
                             for seat in range(4) for name in styles]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    parser.add_argument('--start',type=int,default=201000)
    parser.add_argument('--count',type=int,default=192)
    parser.add_argument('--check',action='store_true')
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--placement',action='store_true')
    group.add_argument('--blend',action='store_true')
    group.add_argument('--retest',action='store_true')
    group.add_argument('--home',action='store_true',help='比较原生、整场攻守、自家四麻基础牌风')
    group.add_argument('--components',action='store_true',help='用相同牌山每次只撤掉一类牌风改选')
    group.add_argument('--calls',action='store_true',help='在另取的牌山上分开检查新增吃碰和改为跳过')
    args=parser.parse_args()
    styles=('lead','rank4') if args.placement else BLEND if args.blend else STYLES
    if args.calls:
        styles=CALLS
    elif args.components:
        styles=COMPONENTS
    elif args.home:
        styles=HOME
    elif args.retest:
        styles=('lead','rank4','place4')
    elif not args.placement:
        print('四麻档案样本',profile().count,flush=True)
    if args.check:
        from verify_quad import probe
        fast_depth()
        groups=[layouts(11,styles)]
        expected=play(groups[0],probe)
        actual=next(iter(parallel_gpu(groups,1,probe,merge=True)))
        def digest(rows):
            return sorted(json.dumps(r,sort_keys=True) for r in rows)
        assert digest(expected)==digest(actual)
        print('串行与分叉一致',len(actual))
        return
    from arena_gpu import GPU
    seeds=range(args.start,args.start+args.count)
    batch=2 if args.components or args.calls else 5 if args.placement or args.home else 4 if args.retest else 3
    groups=[[t for seed in seeds[j:j+batch] for t in layouts(seed,styles)] for j in range(0,len(seeds),batch)]
    start=time.monotonic()
    done=set()
    with args.output.open('x',encoding='utf8') as f:
        for rows in parallel_gpu(groups,6,GPU(32),merge=True):
            seed=rows[0]['seed']
            assert seed not in done and seed in seeds
            assert {r['seed'] for r in rows}=={seed} and len(rows)==len(layouts(seed,styles))
            done.add(seed)
            f.write(json.dumps(rows,ensure_ascii=False,separators=(',',':'))+'\n')
            f.flush()
            if len(done)%8==0 or len(done) in (1,len(seeds)):
                print(len(done),round(time.monotonic()-start,1),flush=True)
    assert len(done)==len(seeds)


if __name__=='__main__':
    main()
