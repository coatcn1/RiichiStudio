"""新牌山离线验证，原生、单席替换及三位陪练同时上桌都轮换四座。"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parent
STYLES = ('study0', 'study1', 'study2')
CASES = ('case0','case1','case2')
MEASURES = ('net', 'win', 'deal', 'hands', 'styleChanges')


def layouts(seed,styles=STYLES):
    baseline = ['raw'] * 4
    plans = [baseline]
    for style in styles:
        for seat in range(4):
            plans.append(baseline[:seat] + [style] + baseline[seat+1:])
    # 混合桌聚焦未替换的原生一席。三位对手的相对位置和实际练习设置相同。
    for seat in range(4):
        plan = ['raw', *styles]
        plans.append(plan[-seat:] + plan[:-seat])
    return [(seed, 4, plan) for plan in plans]


def checked(rows,styles=STYLES):
    games = {tuple(s['name'] for s in r['seats']): r for r in rows}
    if (len(rows) != 17 or len(games) != 17 or len({r['seed'] for r in rows}) != 1 or
            games.keys() != {tuple(plan) for _, _, plan in layouts(rows[0]['seed'],styles)}):
        raise ValueError('牌山缺少对照、座位重复或组别错误')
    base = games[('raw',)*4]
    def result(r):
        return (r['hands'], [(s['net'], s.get('win', 0), s.get('deal', 0)) for s in r['seats']])
    out = np.zeros((5, len(MEASURES)))
    for names, g in games.items():
        if g['hands'] <= 0 or sorted(s['rank'] for s in g['seats']) != [1, 2, 3, 4]:
            raise ValueError('缺少完整结算')
        changes = sum(s.get('styleChanges', 0) for s in g['seats'])
        if not changes and result(g) != result(base):
            raise ValueError('无分歧的对照终局不一致')
        for s in g['seats']:
            if s.get('styleChanges', 0) != s.get('change', 0):
                raise ValueError('策略改选未对齐')
            if names.count('raw') == 3 and s['name'] == 'raw':
                continue
            if names.count('raw') == 1 and s['name'] != 'raw':
                continue
            idx = 4 if names.count('raw') == 1 else (0 if g is base else 1+styles.index(s['name']))
            out[idx] += [s['net'], s.get('win', 0), s.get('deal', 0), g['hands'], changes]
    return out


def fit_hash(styles=STYLES):
    digest = hashlib.sha256((ROOT / 'konten_fit.json').read_bytes())
    if styles==CASES:
        digest.update((ROOT / 'konten_cases.json').read_bytes())
    return digest.hexdigest()


def summary(paths,styles=STYLES):
    records = {}
    total = 0
    expected = fit_hash(styles)
    measures = {name:Counter() for name in styles}
    kinds = ('call','reach','safe','honor')
    for path in paths:
        with path.open(encoding='utf8') as f:
            for line in f:
                row = json.loads(line)
                games = row['games']
                seed = games[0]['seed']
                if seed in records or row['fit'] != expected:
                    raise ValueError('实验组参数不一致或重复使用牌山')
                records[seed] = checked(games,styles)
                total += sum(g['hands'] for g in games)
                for game in games:
                    # 每次只替换一席。混合桌的下家会受到其他陪练影响，单独看其得点对照。
                    if sum(s['name']=='raw' for s in game['seats']) != 3:
                        continue
                    seat = next(s for s in game['seats'] if s['name'] != 'raw')
                    m = measures[seat['name']]
                    m['games'] += 1
                    m['changes'] += seat.get('styleChanges',0)
                    for kind in kinds:
                        count, yes, changed = (seat.get(kind+'_'+key,0) for key in ('opportunity','yes','changes'))
                        if not 0 <= yes <= count or not 0 <= changed <= count:
                            raise ValueError('陪练偏好计数异常')
                        m[kind] += count
                        m[kind+'_yes'] += yes
                        m[kind+'_changes'] += changed
    if any(m['games'] != 4*len(records) or m['changes'] != sum(m[k+'_changes'] for k in kinds)
           for m in measures.values()):
        raise ValueError('陪练场次或分类改选数量不一致')
    x = np.stack([records[s] for s in sorted(records)])
    def rates(t):
        return t[..., :3] / t[..., 3:4]
    def single_effect(t):
        # 轮换四座后，每个种子的全原生席位只计一次。混合桌另列，不并入单席结果。
        single = rates(t[...,1:4,:].sum(axis=-2))
        return single - rates(t[...,0,:])
    rng = np.random.default_rng(241221)
    draws, pooled = [], []
    for _ in range(100):
        sampled = x[rng.integers(len(x), size=(50, len(x)))].sum(axis=1)
        z = rates(sampled)
        draws.append(z - z[:, :1, :])
        pooled.append(single_effect(sampled))
    bounds = np.quantile(np.concatenate(draws), [.025, .975], axis=0)
    totals = x.sum(axis=0)
    return dict(seeds=len(x), first=min(records), last=max(records),
                games=17*len(x), hands=total, fit=expected, totals=totals.tolist(),
                single=single_effect(totals).tolist(),singleHands=int(totals[1:4,3].sum()),
                singleBounds=np.quantile(np.concatenate(pooled),[.025,.975],axis=0).tolist(),
                rates=rates(totals).tolist(), bounds=bounds.tolist(), styles=list(measures.values()))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('output', type=Path)
    p.add_argument('--start', type=int, default=614000)
    p.add_argument('--count', type=int, default=800)
    p.add_argument('--check', action='store_true')
    p.add_argument('--cases', action='store_true')
    p.add_argument('--summary', action='store_true')
    args = p.parse_args()
    styles = CASES if args.cases else STYLES
    if args.summary:
        print(json.dumps(summary([args.output],styles), ensure_ascii=False))
        return
    sys.path.insert(0, str(ROOT / 'dev'))
    from arena_local import play, parallel_gpu
    if args.check:
        from verify_quad import probe
        tasks = layouts(610022,styles)
        full = play(tasks, probe)
        forked = next(iter(parallel_gpu([tasks], 1, probe, merge=True)))
        checked(forked,styles)
        def canonical(rows):
            return sorted(json.dumps(row, sort_keys=True) for row in rows)
        if canonical(full) != canonical(forked):
            raise ValueError('串行与并行结果不一致')
        print('17 种座次串行与并行结果相同')
        return
    from arena_gpu import GPU
    seeds = range(args.start, args.start+args.count)
    groups = [[t for s in seeds[j:j+3] for t in layouts(s,styles)] for j in range(0, len(seeds), 3)]
    digest = fit_hash(styles)
    begin = time.monotonic()
    done = set()
    with args.output.open('x', encoding='utf8') as f:
        for rows in parallel_gpu(groups, 6, GPU(32), merge=True):
            checked(rows,styles)
            seed = rows[0]['seed']
            if seed not in seeds or seed in done or fit_hash(styles) != digest:
                raise ValueError('重复实验或运行中途变更参数')
            done.add(seed)
            f.write(json.dumps(dict(fit=digest, games=rows), separators=(',', ':')) + '\n')
            f.flush()
            if len(done) % 32 == 0 or len(done) in (1, len(seeds)):
                print(len(done), round(time.monotonic()-begin, 1), flush=True)
    if len(done) != len(seeds):
        raise ValueError('未完成全部牌山')


if __name__ == '__main__':
    main()
