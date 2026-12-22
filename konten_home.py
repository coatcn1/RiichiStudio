"""四麻自家决策的离线对照。先核对同牌山与轮换，再按整组牌山估计区间。"""
from collections import Counter
import json
from pathlib import Path

import numpy as np


KINDS = ('call', 'reach', 'safe', 'honor')
CALL_KINDS = ('call', 'enter', 'skip')


def metrics(seat, hands):
    if hands <= 0 or not 0 <= seat.get('win', 0) <= hands or not 0 <= seat.get('deal', 0) <= hands:
        raise ValueError('小局计数异常')
    return np.array([seat['net'], seat.get('win', 0), seat.get('deal', 0), hands], dtype=np.int64)


def check_seed(games, activity):
    if len(games) != 9 or len({g['seed'] for g in games}) != 1:
        raise ValueError('同牌山的九桌对照不完整')
    rows = {tuple(s['name'] for s in g['seats']): g for g in games}
    raw = ('raw',)*4
    if len(rows) != len(games) or raw not in rows:
        raise ValueError('牌山内座位重复或缺少原生桌')
    values = np.zeros((3, 4), dtype=np.int64)
    for g in games:
        if sorted(s['rank'] for s in g['seats']) != [1, 2, 3, 4] or sum(s['net'] for s in g['seats']):
            raise ValueError('四家未正确结算')
    def result(g):
        return [metrics(s, g['hands']).tolist() for s in g['seats']]
    for seat in range(4):
        ref = rows[raw]
        values[0] += metrics(ref['seats'][seat], ref['hands'])
        for slot, name in enumerate(('lead', 'home4'), 1):
            layout = list(raw)
            layout[seat] = name
            game = rows.get(tuple(layout))
            if game is None:
                raise ValueError('缺少轮换座位')
            selected = game['seats'][seat]
            values[slot] += metrics(selected, game['hands'])
            if slot == 2:
                changes = selected.get('styleChanges', 0)
                risk = selected.get('risk_changes', 0)
                if (changes + selected.get('matchChanges', 0) != selected.get('change', 0)
                        or not 0 <= risk <= selected.get('moves',0)
                        or changes != risk + sum(selected.get(k+'_changes', 0) for k in KINDS)):
                    raise ValueError('基础牌风与攻守改选归因不一致')
                if risk:
                    activity['risk_changes'] += risk
                for k in KINDS:
                    n = selected.get(k+'_opportunity', 0)
                    m = selected.get(k+'_changes', 0)
                    if not 0 <= m <= n:
                        raise ValueError('改选次数超过可选机会')
                    activity[k] += n
                    activity[k+'_changes'] += m
                activity['style'] += changes
                activity['match'] += selected.get('matchChanges', 0)
                activity['moves'] += selected.get('moves', 0)
                activity['different'] += int(changes != 0)
            else:
                changes = selected.get('change', 0)
            # 未偏离对照时，同牌山、同座位、同一规则的终局应完全相同。
            if not changes and result(ref) != result(game):
                raise ValueError('没有改选却得到不同结算')
            ref = game
    return values


def home_stats(path: Path, first, count):
    return home_groups([(path,first,count)])


def home_groups(batches):
    groups = {}
    hands = 0
    activity = Counter()
    ranges = []
    for path,first,count in batches:
        batch = set()
        with path.open(encoding='utf8') as stream:
            for line in stream:
                rows = json.loads(line)
                values = check_seed(rows, activity)
                seed = rows[0]['seed']
                if seed in groups:
                    raise ValueError('牌山重复')
                groups[seed] = values
                batch.add(seed)
                hands += sum(r['hands'] for r in rows)
        if count < 1 or batch != set(range(first, first+count)):
            raise ValueError('未按预先约定的范围跑完')
        ranges.append([first,first+count-1])
    return _home_summary(groups,activity,hands,ranges)


def _home_summary(groups,activity,hands,ranges):
    count=len(groups)
    if not count:
        raise ValueError('缺少同牌山对照')
    x = np.stack([groups[i] for i in sorted(groups)])
    def rates(t):
        return t[..., :3] / t[..., 3:]
    def effect(t):
        r = rates(t)
        return r[..., 2:3, :] - r[..., :2, :]
    rng = np.random.default_rng(819650)
    # 比较原生与原有整场攻守，座位不拆成独立样本，同一组内保留所有共同的随机性。
    draws = [effect(x[rng.integers(count, size=(50, count))].sum(axis=1)) for _ in range(200)]
    interval = np.quantile(np.concatenate(draws), [.025, .975], axis=0)
    totals = x.sum(axis=0)
    return dict(seeds=count, first=min(groups), last=max(groups), ranges=ranges, games=count*9, hands=hands,
                totals=totals.tolist(), rates=rates(totals).tolist(), effect=effect(totals).tolist(),
                interval=interval.tolist(), activity=dict(activity))


def subset_seed(reference, games):
    """每次只取消一个类别。从没有改到过这一类的半庄，核对所有座位的得点和和牌、放铳次数。"""
    baseline = check_seed(reference,Counter())
    expected = {tuple(s['name'] for s in g['seats']):g for g in reference}
    rows = {tuple(s['name'] for s in g['seats']):g for g in games}
    if len(games)!=9+len(KINDS)*4 or len(rows)!=len(games):
        raise ValueError('分项对照桌数异常')
    if any(rows.pop(k,None)!=g for k,g in expected.items()):
        raise ValueError('分项实验没有复现原始九桌')
    def outcome(game):
        return [(s['rank'],*metrics(s,game['hands'])) for s in game['seats']]
    totals=[baseline[2]]
    counts=[]
    for kind in KINDS:
        net=np.zeros(4,dtype=np.int64)
        active=0
        for seat in range(4):
            def layout(name):
                return ('raw',)*seat+(name,)+('raw',)*(3-seat)
            full=expected[layout('home4')]
            alt=rows.pop(layout('omit4_'+kind),None)
            if (not alt or alt['seed']!=full['seed'] or sum(s['net'] for s in alt['seats']) or
                    sorted(s['rank'] for s in alt['seats'])!=[1,2,3,4]):
                raise ValueError('分项实验的种子、轮换或结算有误')
            source=full['seats'][seat]
            control=alt['seats'][seat]
            touched=control.get('withheld',0)>0
            if bool(source.get(kind+'_changes',0))!=touched or control.get(kind+'_changes',0):
                raise ValueError('没有正确撤掉指定改选')
            if not touched and outcome(alt)!=outcome(full):
                raise ValueError('没有撤掉改选却出现不同结果')
            active+=int(touched)
            net+=metrics(control,alt['hands'])
        counts.append(active)
        totals.append(net)
    return np.stack(totals),np.array(counts,dtype=np.int64)


def components(root,blocks):
    # 同牌山重复对照中的九桌只用于复核，绝不能作为新的独立样本。
    data={}
    counts=np.zeros(len(KINDS),dtype=np.int64)
    for first,n in blocks:
        def read(group):
            rows={}
            with (root/f'konten-{group}-{first}.jsonl').open(encoding='utf8') as file:
                for line in file:
                    games=json.loads(line)
                    seed=games[0]['seed']
                    if seed in rows or seed in data:
                        raise ValueError('分项实验重复使用牌山')
                    rows[seed]=games
            if n<1 or rows.keys()!=set(range(first,first+n)):
                raise ValueError('分项实验未按约定范围跑完')
            return rows
        normal=read('home')
        cases=read('components')
        for seed in normal:
            data[seed],active=subset_seed(normal[seed],cases[seed])
            counts+=active
    return _contrasts(data,KINDS,counts)


def _contrasts(data,kinds,counts):
    x=np.stack([data[k] for k in sorted(data)])
    def effect(total):
        r=total[...,:3]/total[...,3:]
        return r[...,:1,:]-r[...,1:,:]
    rng=np.random.default_rng(22993)
    n=len(x)
    # 对每项指标按实际比较的类别数校正区间。仅用于定位，不能把各项的差值相加。
    boot=[effect(x[rng.integers(n,size=(25,n))].sum(axis=1)) for _ in range(400)]
    a=.025/len(kinds)
    bands=np.quantile(np.concatenate(boot),[a,1-a],axis=0)
    return dict(seeds=n,extra=n*4*len(kinds),checked=n*9,coverage=1-2*a,
                active=dict(zip(kinds,counts.tolist(),strict=True)),
                effect=dict(zip(kinds,effect(x.sum(axis=0)).tolist(),strict=True)),
                bands=dict(zip(kinds,bands.swapaxes(0,1).tolist(),strict=True)))


def _call_seed(games,activity):
    # 同一半庄可以同时新增吃碰和放弃吃碰。撤掉任一方向之前，对照必须与完整牌风同步。
    normal=[g for g in games if all(s['name'] in ('raw','lead','home4') for s in g['seats'])]
    main=check_seed(normal,activity)
    seed=normal[0]['seed']
    rows={tuple(s['name'] for s in g['seats']):g for g in games}
    if len(rows)!=len(games) or len(games)!=9+4*len(CALL_KINDS):
        raise ValueError('独立吃碰实验缺桌或重复')
    counts=np.zeros(len(CALL_KINDS),dtype=np.int64)
    values=np.zeros((1+len(CALL_KINDS),4),dtype=np.int64)
    values[0]=main[2]
    def outcome(g):
        return [(s['rank'],*metrics(s,g['hands'])) for s in g['seats']]
    for seat in range(4):
        def at(name):
            return rows.get(('raw',)*seat+(name,)+('raw',)*(3-seat))
        full=at('home4')
        involved=bool(full['seats'][seat].get('call_changes',0))
        hit=[]
        for j,k in enumerate(CALL_KINDS):
            alt=at('omit4_'+k)
            if (not alt or alt['seed']!=seed or sum(s['net'] for s in alt['seats']) or
                    sorted(s['rank'] for s in alt['seats'])!=[1,2,3,4]):
                raise ValueError('独立吃碰实验牌山、座位或结算错误')
            ctrl=alt['seats'][seat]
            m=ctrl.get('withheld',0)
            if m<0 or (k=='call' and ctrl.get('call_changes',0)):
                raise ValueError('吃碰改选没有正确取消')
            if k!='call' and m!=ctrl.get('withheldChi',0)+ctrl.get('withheldPon',0):
                raise ValueError('撤回的吃碰计数不一致')
            if not m and outcome(alt)!=outcome(full):
                raise ValueError('没有撤回吃碰却出现不同结果')
            hit.append(bool(m))
            values[j+1]+=metrics(ctrl,alt['hands'])
        if hit[0]!=involved or any(hit[1:])!=involved:
            raise ValueError('两个吃碰方向未覆盖实际改选')
        counts+=hit
    return seed,main,sum(g['hands'] for g in normal),values,counts


def call_check(root,first,n,exclude=()):
    if n<1 or any(first<start+size and start<first+n for start,size in exclude):
        raise ValueError('吃碰复核必须使用独立的新牌山')
    main,data,activity={},{},Counter()
    hands=0
    counts=np.zeros(len(CALL_KINDS),dtype=np.int64)
    with (root/f'konten-calls-{first}.jsonl').open(encoding='utf8') as file:
        for line in file:
            seed,row,m,values,active=_call_seed(json.loads(line),activity)
            if seed in data or not first<=seed<first+n:
                raise ValueError('独立吃碰实验牌山重复或超出范围')
            main[seed],data[seed]=row,values
            hands+=m
            counts+=active
    if len(main)!=n:
        raise ValueError('独立吃碰实验没有跑完')
    result=_contrasts(data,CALL_KINDS,counts)
    result['main']=_home_summary(main,activity,hands,[[first,first+n-1]])
    return result
