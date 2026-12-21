"""对实战续打以外的名册牌谱逐次核对自家弃牌。只保存每桌计数，不输出暗牌。"""
import argparse
from collections import Counter,deque,defaultdict
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import time
import numpy as np

from konten_context import signature
from konten_exam import NAMES,Probe,policy,positions
from konten_history import roster, candidate_tables
from konten_records import ROOT,inventory,rounds
from konten_risk import check,results

DEST='konten-direct.jsonl'
EXCLUDED={'prefix','long','events','observation','legal','human','absent','declaration'}
MODEL=None


def init():
    from dev.arena_local import CPU,fast_depth
    global MODEL
    fast_depth()
    MODEL=CPU(4)


def frozen_config(root,selected):
    references=[root/'konten-context.json',ROOT/'konten_fit.json',
                ROOT/'assets'/'Mortal-S42-onnx'/'model.onnx']
    metadata={}
    for p in references:
        with p.open('rb') as f:
            metadata[p.name]=hashlib.file_digest(f,'sha256').hexdigest()
    return dict(selected=signature(selected.values()),model=metadata)


def one_table(meta,events,compare=None):
    if MODEL is None:
        raise RuntimeError('需要先加载本地自家模型')
    totals=Counter()
    reports=[]
    hands=list(rounds(events))
    for rec,prefix,answer in positions(meta,events,totals,all_choices=True):
        if rec['k']=='call':
            totals['response']+=1
            continue
        loc=rec['hand'],rec['step']
        if compare is not None and loc not in compare:
            continue
        try:
            probe=Probe(rec,prefix,answer,4711)
            policy([probe],MODEL)
            probe.check_view()
            plans=probe.plans()
        except ValueError as e:
            if str(e) not in EXCLUDED or compare is not None:
                raise
            totals[str(e)]+=1
            continue
        if compare is not None:
            # 主实验多做一个强制摸切对照。这里只核对自家、原生、整场攻守与实战首步。
            expected=compare.pop(loc)
            if any(json.loads(json.dumps(v))!=expected[k] for k,v in plans.items()):
                raise ValueError('主实验和单独复核的首步不同')
        row=dict(rec,plans=plans,cluster=meta['name'],change=plans['style']!=plans['planned'])
        tail=hands[rec['hand']][rec['step']+1:]
        reports.append(check(rec,prefix,tail,row,restored=(probe.env,probe.obs)))
    if compare:
        raise ValueError('主实验有首步未复现')
    detail=results(reports)
    if compare is None:
        totals['rejected']=sum(totals[k] for k in EXCLUDED)
        if totals['options']!=totals['drawn'] or totals['options']!=(
                totals['response']+totals['contested']+totals['unknown']+totals['rejected']+len(reports)):
            raise ValueError('弃牌与吃碰机会账目不符')
    return dict(game=meta['game'],name=meta['name'],seat=meta['seat'],counts=totals,risk=detail)


def stream(root,selected,stats,verify=False):
    entries=roster(root/'konten-index-2021.txt')
    seen=set()
    for y in (2020,2021):
        for meta,events in candidate_tables(root/f'konten-study-{y}.tar',y,entries,Counter()):
            if meta['before']:
                continue
            uid=meta['game']
            if uid in seen:
                raise ValueError('名册记录重复')
            seen.add(uid)
            if (uid in selected)!=verify:
                continue
            if inventory(events):
                stats['excludedInventory']+=1
                continue
            if verify and any(selected[uid][k]!=meta[k] for k in ('name','seat')):
                raise ValueError('续打人员和座位不符')
            stats['games']+=1
            yield meta,events
    if not seen.issuperset(selected):
        raise ValueError('主实验包含无法还原的牌谱')


def paired_test(root,selected,data,count):
    init()
    n=0
    for i,(meta,events) in enumerate(stream(root,selected,Counter(),True),1):
        lookup={(h,s):v[1] for (uid,h,s),v in data.items() if uid==meta['game'] and v[0]!='call'}
        n+=one_table(meta,events,lookup)['risk']['checked']
        if i==count:
            print(i,'桌的',n,'个首步与主实验一致',flush=True)
            return
    raise ValueError('可核对的场次不足')


def _group(rows,label,minimum):
    # 先按名册牌手汇总，再对整位牌手重抽。每张桌里的多次弃牌不能当作独立观测。
    samples=defaultdict(lambda:np.zeros((len(NAMES),3),dtype=np.int64))
    games=Counter()
    for row in rows:
        who=row['name']
        games[who]+=1
        group=row['risk'][label]
        if not group:
            continue
        n=group['n']
        if n<=0 or n>row['risk']['checked']-row['risk']['excluded']:
            raise ValueError('复核弃牌数量异常')
        reference=group['total']['human']['ron']
        if reference<group['actual']:
            raise ValueError('原局实际荣和未复现')
        for i,k in enumerate(NAMES):
            counts=group['total'][k]
            if (counts['ron']-reference!=counts['new']-counts['avoided'] or
                    not 0<=counts['new']<=counts['ron']<=n or not 0<=counts['tenpai']<=n
                    or not 0<=counts['avoided']<=reference):
                raise ValueError('原局和复核的计数无法配对')
            samples[who][i]+=[counts['ron'],counts['tenpai'],n]
    def measure(equal):
        people=sorted(name for name,v in samples.items() if not equal or
                      (games[name]>=minimum and v[0,2]>=minimum))
        if not people:
            return None
        x=np.stack([samples[name] for name in people])
        def ratio(data):
            return data[...,:2]/data[...,2:]
        def compute(items):
            return ratio(items).mean(axis=-3) if equal else ratio(items.sum(axis=-3))
        rng=np.random.default_rng(83027)
        n=len(x)
        bands=None
        if n>=2:
            replicas=np.concatenate([compute(x[rng.integers(n,size=(250,n))]) for _ in range(40)])
            delta=replicas[:,NAMES.index('style')]-replicas[:,NAMES.index('human')]
            bands=np.quantile(delta,[.025,.975],axis=0).tolist()
        return dict(people=n,games=sum(games[w] for w in people),n=int(x[:,0,2].sum()),
                    rates=dict(zip(NAMES,compute(x).tolist(),strict=True)),bands=bands)
    return dict(weighted=measure(False),equal=measure(True))


def aggregate(rows,minimum=20):
    stats=Counter()
    for row in rows:
        r=row['risk']
        n=r['all']['n'] if r['all'] else 0
        if (n+r['excluded']!=r['checked'] or not 0<=r['missed']<=r['excluded'] or
                r['real']>r['checked'] or r['real']<r['missed']):
            raise ValueError('全量复核账目有误')
        stats.update({k:r[k] for k in ('checked','excluded','real','missed')})
        stats['verified']+=n
    return dict(summary=stats,minimum=minimum,
                **{k:_group(rows,k,minimum) for k in ('all','threat','changed')})


def report(root,history,context):
    selected={t['game']:t for t in history['index']}
    with (root/DEST).open(encoding='utf8') as f:
        if json.loads(next(f))!=frozen_config(root,selected):
            raise ValueError('完整弃牌评测的模型或排除清单已变化')
        rows=list(map(json.loads,f))
    if not rows or 'audit' not in rows[-1]:
        raise ValueError('全量弃牌复核尚未完成')
    end=rows.pop()['audit']
    observed=Counter(games=len(rows))
    for row in rows:
        observed.update(row['counts'])
    tested={r['game'] for r in rows}
    if (len(tested)!=len(rows) or tested & selected.keys() or observed!=Counter(end) or
            len({r['name'] for r in rows})!=context['players'] or
            any(observed[key]!=context['audit'].get(key,0) for key in (
                'games','hands','options','drawn','kanCut','contested','unknown'))):
        raise ValueError('全量复核样本重复或未对齐')
    out=aggregate(rows)
    if out['summary']['checked']+sum(observed[k] for k in (
            'response','contested','unknown','rejected'))!=observed['options']:
        raise ValueError('复核弃牌与响应数量异常')
    return dict(audit=end,coverage=signature(rows),**out)


def evaluate(root,selected,workers,resume):
    path=root/DEST
    stamp=frozen_config(root,selected)
    context=json.loads((root/'konten-context.json').read_text('utf8'))
    if context['excluded']!=stamp['selected']:
        raise ValueError('主实验和参照集不对应')
    done={}
    if resume:
        # 只从同一模型的完整记录继续，截断的行交给人工检查，不覆盖历史。
        with path.open(encoding='utf8') as file:
            if json.loads(next(file))!=stamp:
                raise ValueError('参照数据或模型变化')
            for line in file:
                item=json.loads(line)
                if 'game' not in item or item['game'] in done or not line.endswith('\n'):
                    raise ValueError('已经完成、对局重复或末行损坏')
                done[item['game']]=item
    start=time.monotonic()
    stats=Counter()
    pending=deque()
    totals=Counter()
    with path.open('a' if resume else 'x',encoding='utf8') as log:
        def put(record):
            log.write(json.dumps(record,ensure_ascii=False,separators=(',',':'))+'\n')
            log.flush()
        def consume():
            item=pending.popleft().result()
            put(item)
            totals.update(item['counts'])
            totals['games']+=1
            if totals['games']%100==0 or totals['games'] in (1,5,10,25):
                print(totals['games'],totals['options'],round(time.monotonic()-start,1),flush=True)
        if not resume:
            put(stamp)
        with ProcessPoolExecutor(max_workers=workers,initializer=init) as executor:
            for meta,events in stream(root,selected,stats):
                if row:=done.pop(meta['game'],None):
                    if any(row[k]!=meta[k] for k in ('name','seat')):
                        raise ValueError('恢复的座位与记录不符')
                    totals.update(row['counts'])
                    totals['games']+=1
                    continue
                pending.append(executor.submit(one_table,meta,events))
                if len(pending)>=workers*2:
                    consume()
            while pending:
                consume()
        if (done or any(stats[k]!=context['audit'].get(k,0) for k in ('games','excludedInventory'))
                or any(totals[k]!=context['audit'].get(k,0) for k in (
                    'games','hands','options','drawn','contested','unknown','kanCut'))):
            raise ValueError('全量弃牌复核没有覆盖原先计入的每场')
        put(dict(audit=totals))
        print(totals,round(time.monotonic()-start,1))


def main():
    from konten_evidence import read
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path)
    p.add_argument('--workers',type=int,default=4)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--verify',type=int)
    mode.add_argument('--resume',action='store_true')
    args=p.parse_args()
    meta,data=read(args.folder/'konten-exam-history-S42.jsonl','history','S42')
    if args.verify is not None:
        paired_test(args.folder,meta['tables'],data,args.verify)
    else:
        evaluate(args.folder,meta['tables'],args.workers,args.resume)


if __name__=='__main__':
    main()
