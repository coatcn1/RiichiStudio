"""三麻在相同座位对阵两家原生三麻模型，独立重打新旧两版。"""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import json,sys
from arena_local import fast_depth,worker


def run(seed):
    tasks=[(seed,3,['raw']*i+[v]+['raw']*(2-i)) for i in range(3) for v in ('final','lead')]
    return worker(tasks)


def main():
    with Path(sys.argv[1]).open('x',encoding='utf8') as f:
        with ProcessPoolExecutor(max_workers=2,initializer=fast_depth) as pool:
            for idx,rows in enumerate(pool.map(run,range(173000,173064)),1):
                assert len(rows)==6
                for i in range(3):
                    old,new=(next(g for g in rows if g['seats'][i]['name']==name) for name in ('final','lead'))
                    assert old['leader']==new['leader']
                    if not new['seats'][i].get('leaderChanges'):
                        assert [s['net'] for s in new['seats']]==[s['net'] for s in old['seats']]
                f.write(json.dumps(rows,separators=(',',':'))+'\n')
                f.flush()
                if idx%8==0:
                    print(idx*3,flush=True)


if __name__=='__main__':
    main()
