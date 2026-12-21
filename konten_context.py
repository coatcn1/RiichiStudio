"""用名册中未进入续打的半庄核对各类实际选择。只输出分组统计，模型不读取这份文件。"""
import argparse
from collections import Counter,defaultdict
import hashlib
import json
from pathlib import Path
from statistics import quantiles

from konten_exam import positions
from konten_history import candidate_tables,roster,ROSTER_SHA
from konten_home import KINDS
from konten_records import DIGEST,inventory

MINIMUM=20


def signature(tables):
    items=sorted((m['game'],m['seat']) for m in tables)
    if len(items)!=len({uid for uid,seat in items}):
        raise ValueError('名册续打有重复桌次')
    return hashlib.sha256(json.dumps(items,separators=(',',':')).encode()).hexdigest()


def summary(counts):
    n=sum(c['n'] for c in counts.values())
    chosen=sum(c['yes'] for c in counts.values())
    if any(not 0<=c['yes']<=c['n'] for c in counts.values()):
        raise ValueError('实际选择数超过机会数')
    values=[c['yes']/c['n'] for c in counts.values() if c['n']>=MINIMUM]
    spread=quantiles(values,n=4,method='inclusive') if len(values)>=4 else None
    return dict(n=n,chosen=chosen,players=len(values),spread=spread)


def extract(root,selected):
    entries=roster(root/'konten-index-2021.txt')
    groups={(k,i):defaultdict(Counter) for k in KINDS for i in range(2)}
    archive,stats=Counter(),Counter()
    seen=set()
    used=set()
    actors=set()
    for year in (2020,2021):
        for meta,events in candidate_tables(root/f'konten-study-{year}.tar',year,entries,archive):
            if meta['before']:
                continue
            uid=meta['game']
            if uid in seen:
                raise ValueError('名册对局重复')
            seen.add(uid)
            if uid in selected:
                if selected[uid]['seat']!=meta['seat'] or selected[uid]['name']!=meta['name']:
                    raise ValueError('续打座位与原档案不符')
                used.add(uid)
                continue
            if reason:=inventory(events):
                stats['excludedInventory']+=1
                stats[reason]+=1
                continue
            actors.add(meta['name'])
            stats['games']+=1
            for rec,_,_ in positions(meta,events,stats,all_choices=True):
                if rec['k'] not in KINDS:
                    continue
                counts=groups[rec['k'],rec['context']][meta['name']]
                counts['n']+=1
                counts['yes']+=int(rec['action'] in rec['yes'])
            if stats['games']%500==0:
                print(stats['games'],stats['hands'],flush=True)
    if used!=selected.keys() or stats['drawn']!=stats['options']:
        raise ValueError('续打排除清单或实战机会数异常')
    return dict(excluded=signature(selected.values()),roster=ROSTER_SHA,
                archives=[DIGEST[year] for year in (2020,2021)],players=len(actors),
                minimum=MINIMUM,audit=stats,counts={
                    k:[summary(groups[k,i]) for i in range(2)] for k in KINDS})


def verify(data,history):
    if (data['excluded']!=signature(history['index']) or data['roster']!=ROSTER_SHA or
            data['archives']!=[DIGEST[year] for year in (2020,2021)] or
            data['audit']['games']+data['audit'].get('excludedInventory',0)+len(history['index'])
                !=history['runs'][0]['candidates'] or
            data['audit']['options']!=data['audit']['drawn']):
        raise ValueError('实战参照组没有与名册续打互斥，或档案发生变化')
    for k in KINDS:
        contexts=history['activity']['contexts'][k]
        total=history['activity']['counts'][k]
        if any(sum(c.get(name,0) for c in contexts)!=total.get(name,0)
               for name in ('n','base','planned','style','human')):
            raise ValueError('实战条件分层与主表不符')
        if total['changed']!=total.get('added',0)+total.get('removed',0):
            raise ValueError('改选方向与总数不符')
        for c in data['counts'][k]:
            if not 0<=c['chosen']<=c['n'] or not 0<=c['players']<=data['players']:
                raise ValueError('实战参照计数不正确')
            if c['spread'] is not None and not 0<=c['spread'][0]<=c['spread'][1]<=c['spread'][2]<=1:
                raise ValueError('实战四分位数不正确')
    return data


def main():
    from konten_evidence import read
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path)
    root=p.parse_args().folder
    meta,_=read(root/'konten-exam-history-S42.jsonl','history','S42')
    data=extract(root,meta['tables'])
    print(data['audit'],data['players'])
    with (root/'konten-context.json').open('x',encoding='utf8') as f:
        json.dump(data,f,ensure_ascii=False,allow_nan=False,separators=(',',':'))


if __name__=='__main__':
    main()
