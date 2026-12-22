"""使用本地四麻模拟生成训练样本，反事实荣和标签只在离线训练时可用。"""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'dev'))
import arena_local as arena
from engine import Act, action_id


class TrainingBoard(arena.Board):
    def __init__(self, *args):
        super().__init__(*args)
        self.samples = []

    def decide(self, i, o, actions, mask, q):
        super().decide(i, o, actions, mask, q)
        if self.events[i][-1]['type'] != 'tsumo' or o.riichi_declared[i]:
            return
        rivals = [j for j in range(4) if j != i and len(o.melds[j]) >= 2 and not o.riichi_declared[j]]
        if not rivals:
            return
        labels = {}
        for a in actions:
            if a.action_type != Act.Discard:
                continue
            k = action_id(a)
            if k in labels:
                continue
            seen = self.env.clone().step({i:a})
            labels[k] = [j for j in rivals if j in seen and
                         any(t.action_type == Act.Ron for t in seen[j].legal_actions())]
        if labels:
            events = [{k:v for k,v in e.items() if k not in ('tehais','scores')}
                      for e in self.events[i] if e['type'] != 'tsumo']
            self.samples.append((i, events, rivals, labels))

    def result(self):
        return dict(seed=self.seed, samples=self.samples)


if __name__ in ('__main__', '__mp_main__'):
    arena.Board = TrainingBoard


def generate(path, start, count):
    from arena_gpu import GPU
    groups = [[(s,4,['raw']*4) for s in range(j,min(j+16,start+count))]
              for j in range(start,start+count,16)]
    begin = time.monotonic()
    done = set()
    with path.open('x',encoding='utf8') as out:
        for rows in arena.parallel_gpu(groups,6,GPU(64),merge=True):
            row, = rows
            assert row['seed'] not in done
            done.add(row['seed'])
            out.write(json.dumps(row,separators=(',',':'))+'\n')
            if len(done)%64 == 0 or len(done)==1:
                out.flush()
                print(len(done), round(time.monotonic()-begin,1),len(row['samples']),flush=True)
    assert done == set(range(start,start+count))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('path',type=Path)
    p.add_argument('--start',type=int,default=2910000)
    p.add_argument('--count',type=int,default=1024)
    args = p.parse_args()
    generate(args.path,args.start,args.count)
