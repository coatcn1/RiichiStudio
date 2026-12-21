"""复测自家基础牌风的全部实际改选。只增加每步的重排数，不增加真人局面数。"""
import argparse
from collections import Counter
from pathlib import Path
import json
import sys
import time

import numpy as np

from konten_evidence import JUDGES, YEARS, outcome_band, paired, score_row
from konten_exam import Alternate, evaluate, fresh, positions, wall_seed
from konten_history import sampled
from konten_home import KINDS
from konten_records import ROOT


START = 16
REPEATS = 256
COHORTS = {'history': ('history',), 'evidence': YEARS}


def filename(judge):
    return f'konten-recheck-{judge}.jsonl'


def key(row):
    return row['game'], row['hand'], row['step']


def selected(root):
    results = {}
    for cohort, years in COHORTS.items():
        _, _, rows, repeats = paired(root, years)
        if repeats != START:
            raise ValueError('原续打次数有变化，需重新划分重排区间')
        for row in rows:
            if not row['change']:
                continue
            if key(row) in results:
                raise ValueError('同一改选被重复计入')
            n = START + REPEATS
            if len({wall_seed(row, j) for j in range(n)}) != n:
                raise ValueError('同一步出现重复的牌山种子')
            results[key(row)] = dict(row, cohort=cohort)
    return results


def recover(root, expected):
    seen = set()
    wanted = {uid for uid, _, _ in expected}
    for year in ('history', *YEARS):
        games = (sampled(root, Counter(), before=False) if year == 'history' else
                 fresh(root / f'konten-study-{year}.tar', year, Counter()))
        for meta, events in games:
            if meta['game'] not in wanted:
                continue
            for rec, prefix, answer in positions(meta, events, Counter()):
                loc = key(rec)
                if loc not in expected:
                    continue
                if loc in seen or rec['action'] != expected[loc]['plans']['human'][0]:
                    raise ValueError('改选位置或实战动作与原样本不符')
                seen.add(loc)
                yield rec, prefix, answer
    if seen != set(expected):
        raise ValueError('存在未找到的改选')


def verify_run(path, judge, expected):
    with path.open(encoding='utf8') as stream:
        lines = list(map(json.loads, stream))
    if not lines or 'audit' not in lines[-1]:
        raise ValueError('改选复核未结束')
    info = lines.pop()
    if (info['offset'] != START or info['repeats'] != REPEATS or info['judge'] != judge
            or len(info['checked']) != 2 or min(info['checked']) < 96):
        raise ValueError('复核的权重、重排范围或推理校验不正确')
    result = {}
    count = 0
    for row in lines:
        loc = key(row)
        original = expected.get(loc)
        if (loc in result or original is None or row['k'] != original['kind']
                or row['name'] != original['name'] or row['plans'] != original['plans']):
            raise ValueError('复核样本重复，或首步与原样本不一致')
        result[loc] = score_row(row, REPEATS)
        count += len({json.dumps(m) for m in row['plans'].values()}) * REPEATS
    if (not result or expected.keys() != result.keys()
            or info['audit'] != dict(valid=len(result), continuations=count)):
        raise ValueError('改选复核覆盖不完整')
    return result, count


def summary(root):
    original = selected(root)
    runs = [verify_run(root / filename(j), j, original) for j in JUDGES]
    output = dict(n=len(original), repeats=REPEATS, offset=START, continuations=sum(n for _, n in runs))
    for cohort in COHORTS:
        rows = [dict(row, net=np.stack([run[loc] for run, _ in runs]))
                for loc, row in original.items() if row['cohort'] == cohort]
        output[cohort] = dict(all=outcome_band(rows), topics={
            k: outcome_band([r for r in rows if r['kind'] == k]) for k in KINDS})
    return output


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('root', type=Path)
    p.add_argument('judge', choices=JUDGES)
    args = p.parse_args()
    root = args.root
    dest = root / filename(args.judge)
    if dest.exists():
        p.error('复核记录已存在，拒绝覆盖')
    expected = selected(root)
    if not expected:
        p.error('没有需要重排的首步')
    start = time.monotonic()
    sys.path.insert(0, str(ROOT / 'dev'))
    from arena_gpu import GPU
    from arena_local import fast_depth
    fast_depth()
    first = GPU(32)
    rollout = Alternate(root / 'konten-582500.pth') if args.judge == '582500' else first
    audit = Counter()

    def progress(done):
        if done == 1 or done % 16 == 0:
            print(args.judge, audit['valid'], done, audit['continuations'],
                  round(time.monotonic() - start, 1), flush=True)

    # 按批写完一整步，首步沿用原实验的选择，不根据前一轮续打的输赢筛选。
    with dest.open('x', encoding='utf8') as out:
        for row in evaluate(recover(root, expected.copy()), first, rollout, REPEATS, 96, audit,
                            wall_start=START, progress=progress):
            old = expected.pop(key(row))
            if json.loads(json.dumps(row['plans'])) != old['plans']:
                raise ValueError('重建首步后选择发生变化')
            out.write(json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n')
            out.flush()
        if expected or min(first.checked, rollout.checked) < 96:
            raise ValueError('改选复核不完整')
        audit_row = dict(judge=args.judge, offset=START, repeats=REPEATS, audit=audit,
                         checked=[first.checked, rollout.checked])
        out.write(json.dumps(audit_row, ensure_ascii=False) + '\n')
    print(audit_row)


if __name__ == '__main__':
    main()
