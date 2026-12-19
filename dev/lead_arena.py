"""四麻同种子、同座位、同三家原生对手的配对实验。"""
from arena_local import parallel_gpu,play,fast_depth
from pathlib import Path
import argparse,json,time


def layouts(seed,dora=False):
    rows=[(seed,4,['raw']*4)]
    for seat in range(4):
        for name in (('lead','dora') if dora else ('adapt','lead')):
            rows.append((seed,4,['raw']*seat+[name]+['raw']*(3-seat)))
    return rows


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    parser.add_argument('--start',type=int,default=161000)
    parser.add_argument('--count',type=int,default=768)
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--dora',action='store_true')
    args=parser.parse_args()
    if args.check:
        from verify_quad import probe
        fast_depth()
        groups=[layouts(i,args.dora) for i in range(2)]
        expected=[r for g in groups for r in play(g,probe)]
        actual=[r for g in parallel_gpu(groups,2,probe,merge=True) for r in g]
        def digest(rows):
            return sorted(json.dumps(r,sort_keys=True) for r in rows)
        assert len(actual)==18 and digest(actual)==digest(expected)
        print('串行与分叉结果一致',len(actual))
        return
    from arena_gpu import GPU
    seeds=list(range(args.start,args.start+args.count))
    groups=[[t for seed in seeds[j:j+5] for t in layouts(seed,args.dora)] for j in range(0,len(seeds),5)]
    start=time.monotonic()
    with args.output.open('x',encoding='utf8') as f:
        for i,rows in enumerate(parallel_gpu(groups,6,GPU(24),merge=True),1):
            assert len(rows)==9 and len({r['seed'] for r in rows})==1
            f.write(json.dumps(rows,ensure_ascii=False,separators=(',',':'))+'\n')
            f.flush()
            if i%16==0 or i in (1,len(seeds)):
                print(i,round(time.monotonic()-start,1),flush=True)
        assert i==len(seeds)


if __name__=='__main__':
    main()
