"""供实战复核的轻量公开编号索引，不保存其他座位的昵称和手牌。"""
from collections import Counter
import csv
from datetime import datetime
import re
from statistics import quantiles

from konten_exam import fresh
from konten_history import ROSTER_URL, candidate_tables, roster, select
from konten_records import inventory,outcome


def iso(day):
    return datetime.strptime(day,'%y%m%d').date().isoformat() if day else ''


def distribution(rows, minimum=20):
    """只看升段后名册全量，先按牌手汇总，不让高频账号挤掉其他人的表现。"""
    scores = {}
    for m in rows:
        if m.get('before') is not False:
            continue
        player = scores.setdefault(m['ordinal'],Counter())
        player['games']+=1
        for k in ('hands','win','deal','reach','open'):
            player[k]+=m[k]
    eligible = [p for p in scores.values() if p['games']>=minimum and p['hands']>0]
    metrics = {}
    if len(eligible)>=4:
        for k in ('win','deal','reach','open'):
            values=[p[k]/p['hands'] for p in eligible]
            metrics[k]=quantiles(values,n=4,method='inclusive')
    return dict(minimum=minimum,players=len(eligible),games=sum(p['games'] for p in eligible),
                hands=sum(p['hands'] for p in eligible),metrics=metrics)


def catalog(folder, result):
    names = roster(folder/'konten-index-2021.txt')
    def archive(y):
        return folder/f'konten-study-{y}.tar'
    entries,old = {},[]
    audit = Counter()

    def add(meta,events):
        uid=meta['game']
        if uid in entries:
            raise ValueError('索引中同桌重复')
        if re.match(r'^[=+@\-\t\r\n]',meta['name']):
            raise ValueError('索引不写入公式')
        entries[uid]=dict(meta,**outcome(events,meta['seat']))

    for year in (2020,2021):
        for meta,events in candidate_tables(archive(year),year,names,audit):
            if not meta['before']:
                if inventory(events):
                    audit['excludedInventory']+=1
                    continue
                add(meta,events)
                old.append(meta)
    for year in (2022,2023,2024):
        for meta,events in fresh(archive(year),year,Counter()):
            add(meta,events)
    tested={m['game']:m for k in ('history','evidence') for m in result[k]['index']}
    modern={k for k,v in entries.items() if 'source' in v}
    if tested.keys()!=set(select(old))|modern:
        raise ValueError('实战续打和原始索引不一致')
    for uid,row in tested.items():
        if any(row[k]!=entries[uid][k] for k in ('name','seat','date')):
            raise ValueError('复核座位未对齐')
    if set(entries)&{m['game'] for m in result['earlier']['index']}:
        raise ValueError('升段前样本不能进入升段后目录')
    if 'direct' in result:
        from konten_context import signature
        if signature(m for m in old if m['game'] not in tested)!=result['direct']['coverage']:
            raise ValueError('全量弃牌复核未覆盖索引中剩余的每一桌与座位')
    dest=folder/'konten-games.csv'
    with dest.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['证据分组','名册序号或实况昵称','归档日期','名册升段日','座位（从1起）',
                         '纳入续打','小局','和牌局','放铳局','副露局','立直局','牌谱编号','雀魂链接','证据链接'])
        for uid,m in sorted(entries.items()):
            link='https://game.maj-soul.com/1/?paipu='+uid
            source='https://www.youtube.com/watch?v='+m['source'] if uid in modern else ROSTER_URL
            writer.writerow(['同日实况交叉匹配' if uid in modern else '旧制升段后名册匹配',
                             m['name'],iso(m['date']),iso(m.get('promoted')),m['seat']+1,
                             '是' if uid in tested else '否',m['hands'],m['win'],m['deal'],m['open'],
                             m['reach'],uid,link,source])
    # 从最终文件反查选入集合及每条链接，避免编码或列对齐错误。
    with dest.open('r',encoding='utf-8-sig',newline='') as f:
        reader=csv.reader(f)
        head=next(reader)
        checked=set()
        for row in reader:
            if (len(row)!=len(head) or row[11] in checked or row[11] not in entries or
                    not row[12].endswith('?paipu='+row[11]) or
                    (row[5]=='是')!=(row[11] in tested)):
                raise ValueError('CSV 读回不完整')
            checked.add(row[11])
    if checked!=entries.keys():
        raise ValueError('索引有缺失')
    return dict(all=len(entries),old=len(old),modern=len(modern),tested=len(tested),
                excludedInventory=audit['excludedInventory'],
                reference=distribution(entries.values()),
                hands=sum(v['hands'] for v in entries.values()),
                players=len({m['name'] for m in entries.values()}),
                byYear=Counter('20'+k[:2] for k in entries))
