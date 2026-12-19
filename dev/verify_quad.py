"""用观察值生成固定测试分数，对照串行与并行调度，不计入模型成绩。"""
import json
from zlib import crc32
import numpy as np
from arena_local import Board,parallel_gpu,play,fast_depth


def probe(inputs):
    return np.stack([np.random.default_rng(crc32(x)).standard_normal(len(m)) for x,m in inputs])


def main():
    fast_depth()
    names=['raw','pace','routewide','adapt']
    groups=[[(seed,4,names[i:]+names[:i]) for i in range(4)] for seed in range(4)]
    Board.skip_inert=False
    expected=[row for g in groups for row in play(g,probe)]
    Board.skip_inert=True
    actual=[row for g in parallel_gpu(groups,2,probe,merge=True) for row in g]
    def digest(rows):
        return sorted(json.dumps(r,sort_keys=True) for r in rows)
    assert len(actual)==16 and digest(expected)==digest(actual)
    assert any(row['seats'][0].get('south_hands') for row in actual)
    print('串行全量与并行调度一致',len(actual),'场',sum(r['hands'] for r in actual),'局')


if __name__=='__main__':
    main()
