"""离线检验的审计和区间。时间、座位、可选动作和两套续打必须完整对齐。"""
from collections import Counter, defaultdict
import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np

from konten_exam import INDEX, NAMES, sample_id
from konten_home import KINDS, home_groups, components, call_check
from konten_practice import SEATS
from konten_records import ROOT, FORMAT, sources

JUDGES = ('S42','582500')
TOPICS = KINDS + ('discard','meld')
YEARS = (2022,2023,2024)
BLOCKS = ((818000,1536),(845000,1536))
CALLS = (1764000,3072)


def score_row(r, repeats):
    plans = r['plans']
    ordered = NAMES + (('control',) if 'control' in plans else ())
    h, i = r['hand'],r['step']
    tag = sample_id(r['game'],h,i)
    if tuple(plans)!=ordered or tag>=64 or (tag<8)!=('control' in plans) or r['k'] not in TOPICS:
        raise ValueError('抽样规则或分支顺序异常')
    for move in plans.values():
        num = move[0]
        if (num not in (*range(42),45) or len(move)!=(5 if num==37 else 3)
                or num==37 and (not isinstance(move[4],bool) or not move[3])):
            raise ValueError('动作或宣言牌不完整')
    risk = r.get('risk_change') is True
    if risk and (r['k'] not in ('discard','honor') or plans['style']==plans['planned']
                 or any(plans[k][0]>=37 for k in ('style','planned'))):
        raise ValueError('副露避险只能改选普通弃牌')
    if plans['style']!=plans['planned'] and (plans['planned']!=plans['base'] or (r['k'] not in KINDS and not risk)):
        raise ValueError('自家牌风覆盖了整场攻守或普通动作')
    diff = np.asarray(r['diff'])
    if diff.shape!=(repeats,len(ordered)-1) or diff.dtype.kind!='i' or np.any(diff%100):
        raise ValueError('重排次数或点差异常')
    values = dict(zip((x for x in ordered if x!='human'),diff.T,strict=True))
    values['human'] = np.zeros(repeats, dtype=np.int64)
    for a in ordered:
        for b in ordered:
            if plans[a]==plans[b] and not np.array_equal(values[a],values[b]):
                raise ValueError('相同动作的同牌山续打出现不同结果')
    v = {name:float(x.mean()) for name,x in values.items()}
    return np.array([v['base'],v['planned'],v['style'],v['style']-v['planned'],
                     v.get('control',v['base'])-v['base']],dtype=float)


def read(path, year, judge):
    evidence = sources(INDEX)
    with path.open(encoding='utf8') as stream:
        lines = list(map(json.loads,stream))
    if not lines or 'audit' not in lines[-1]:
        raise ValueError('续打未完成')
    info = lines.pop()
    audit = info['audit']
    if (info['year']!=year or info['source']!='S42' or info['rollout']!=judge
            or info['count'] is not None or info['repeats']<1 or min(info['checked'])<96):
        raise ValueError('不接受试跑、截断或未经推理校验的对照')
    tables = info['tables']
    seen = Counter()
    for uid, meta in tables.items():
        date, name = meta['date'], meta['name']
        if (not FORMAT.fullmatch(uid.replace('-','_')+'.mjai.json.zst') or meta['game']!=uid or
                date!=uid[:6] or meta['seat'] not in range(4) or meta['hands']<=0):
            raise ValueError('场次与实况日期或座位不一致')
        if year=='jade':
            from konten_history import JADE_COUNT,control_seat
            seen[date]+=1
            if (len(tables)!=JADE_COUNT or not date.startswith('20') or seen[date]>1
                    or meta['seat']!=control_seat(uid) or name!='玉之间 '+date):
                raise ValueError('玉之间对照样本异常')
        elif year in ('history','earlier'):
            from konten_history import END,LIMIT
            day = datetime.strptime(date,'%y%m%d').date()
            promoted = datetime.strptime(meta['promoted'],'%y%m%d').date()
            seen[name,date]+=1
            seen[name]+=1
            gap = (day-promoted).days
            before = year=='earlier'
            if (not '200101'<=date<'210825' or day>=END or meta['before']!=before or
                    (gap>-31 if before else gap<2) or
                    meta['ordinal'] not in range(1,109) or name!=f"名册 {meta['ordinal']:03d}"
                    or seen[name,date]>1 or seen[name]>LIMIT):
                raise ValueError('旧规则样本的升段日期或抽样上限有误')
        elif (not date.startswith(str(year)[-2:]) or (name,date) not in evidence
              or any(meta[k]!=v for k,v in evidence[name,date].items())):
            raise ValueError('场次与实况日期或座位不一致')
    rows = {}
    continuations = 0
    for r in lines:
        game,hand,step = r['game'],r['hand'],r['step']
        key = game,hand,step
        if (key in rows or game not in tables or r['name']!=tables[game]['name']
                or hand not in range(tables[game]['hands']) or step<1):
            raise ValueError('重复局面或未知对局')
        n = len({json.dumps(m) for m in r['plans'].values()})
        if n>1:
            continuations += n*info['repeats']
        rows[key] = (r['k'],r['plans'],score_row(r,info['repeats']))
    rejected = sum(audit.get(k,0) for k in (
        'contested','unknown','prefix','long','events','observation','legal','human','absent','declaration'))
    if (not tables or audit['games']!=len(tables) or len(rows)!=audit['valid'] or
            sum(t['hands'] for t in tables.values())!=audit['hands'] or
            audit['drawn']!=len(rows)+rejected or continuations!=audit['continuations']):
        raise ValueError('取样、排除或续打账目未对齐')
    return info,rows


def paired(root,years=YEARS):
    runs,tables,records = [],{},[]
    repeats = set()
    for y in years:
        result = [read(root/f'konten-exam-{y}-{j}.jsonl',y,j) for j in JUDGES]
        (meta,a),(other,b) = result
        if (meta['tables']!=other['tables'] or meta['audit']!=other['audit']
                or a.keys()!=b.keys() or tables.keys() & meta['tables'].keys()):
            raise ValueError('两次续打的样本不一致或有重复对局')
        for m,_ in result:
            repeats.add(m['repeats'])
        runs.append(dict(year=y,**meta['audit']))
        tables.update(meta['tables'])
        for key in sorted(a):
            if a[key][:2]!=b[key][:2]:
                raise ValueError('更换续打权重改变了首步选择')
            uid,hand,step = key
            group,plans,_ = a[key]
            cluster = uid[:6] if y in YEARS else tables[uid]['name']
            records.append(dict(game=uid,hand=hand,step=step,name=tables[uid]['name'],cluster=cluster,
                                kind=group,change=plans['style']!=plans['planned'],
                                control='control' in plans,plans=plans,
                                net=np.stack([a[key][2],b[key][2]])))
    if len(repeats)!=1:
        raise ValueError('批次重复数不一致')
    return runs, tables, records, repeats.pop()


def outcome_band(rows):
    """先在同一步内平均重排。早期名册按牌手、近期实况按日期整组抽样。"""
    if not rows:
        return None
    days = defaultdict(list)
    for r in rows:
        days[r['cluster']].append(r['net'])
    total = np.stack([np.sum(v,axis=0) for v in days.values()])
    n = np.array([len(v) for v in days.values()])
    k = len(n)
    rng = np.random.default_rng(566073)
    avg = total.sum(axis=0)/n.sum()
    bands = None
    if k>=2:
        means = []
        for _ in range(40):
            ix = rng.integers(k,size=(250,k))
            means.append(total[ix].sum(axis=1)/n[ix].sum(axis=1)[:,None,None])
        bands = np.quantile(np.concatenate(means),[.025,.975],axis=0).round(4).tolist()
    return dict(n=len(rows),clusters=k,days=len({r['game'][:6] for r in rows}),
                games=len({r['game'] for r in rows}),
                means=avg.round(4).tolist(),bands=bands)


def evidence(root,years=YEARS,*,examples=False):
    runs,tables,rows,repeats = paired(root,years)
    historical = years in (('history',),('earlier',))
    matches = {r['game'] for r in rows}
    changed = [r for r in rows if r['change']]
    names = sorted({m['name'] for m in tables.values()})
    groups = dict(all=outcome_band(rows),
                  external=outcome_band([r for r in rows if r['name'] not in SEATS]),
                  changed=outcome_band(changed),
                  control=outcome_band([r for r in rows if r['control']]))
    players = []
    for name in names:
        played = [m for m in tables.values() if m['name']==name]
        counts = {k:sum(m[k] for m in played) for k in ('win','deal','open','reach','hands')}
        scores = outcome_band([r for r in rows if r['name']==name])
        rest = [r['net'] for r in rows if r['name']!=name]
        players.append(dict(name=name,trained=name in SEATS,games=len(played),
                            days=len({m['date'] for m in played}), **counts,
                            result=scores,without=np.mean(rest,axis=0).round(4).tolist() if rest else None))
    groups['topics'] = {k:dict(all=outcome_band([r for r in rows if r['kind']==k]),
                              changed=outcome_band([r for r in changed if r['kind']==k]))
                        for k in TOPICS}
    groups['years'] = {str(y):outcome_band([r for r in rows if r['game'].startswith(str(y)[-2:])])
                       for y in ((2020,2021) if historical else years)}
    sessions = Counter((m['name'],m['date'],m['source']) for m in tables.values() if 'source' in m)
    links = [dict(name=n,date=d,source=v,games=g) for (n,d,v),g in sorted(sessions.items())]
    index = [dict(game=m['game'],seat=m['seat'],name=m['name'],date=m['date'],
                  promoted=m.get('promoted')) for m in tables.values()]
    if examples:
        from konten_examples import review
        activity = review(root,years,rows)
    else:
        activity = None
    return dict(runs=runs,groups=groups,players=players,links=links,usedGames=len(matches),repeats=repeats,
                activity=activity,
                index=index,
                games=len(tables),hands=sum(s['hands'] for s in tables.values()),
                continuations=sum(s['continuations'] for s in runs)*len(JUDGES),
                indexed=runs[0]['roster'] if historical else sum(int(d[:2])+2000 in years for n,d in sources(INDEX)))


def simulation(root,blocks=BLOCKS):
    files = [(root/f'konten-home-{start}.jsonl',start,n) for start,n in blocks]
    return dict(combined=home_groups(files),batches=[home_groups([f]) for f in files])


def calibration(history,earlier):
    # 同一名册座位等权。升段前后的牌桌不同，这只检验量尺的区分能力。
    if {r['game'] for r in history['index']} & {r['game'] for r in earlier['index']}:
        raise ValueError('跨段位复用了同一场牌谱')
    def values(group):
        return {p['name']:np.array(p['result']['means'])[:,:3] for p in group['players'] if p['result']}
    current = values(history)
    prior = values(earlier)
    names = sorted(current.keys() & prior.keys())
    if len(names)<2:
        return None
    after = np.stack([current[n] for n in names])
    before = np.stack([prior[n] for n in names])
    # 每项都是程序相对实战的点差。若实际选择升段后更好，程序相对优势应缩小。
    diff = before-after
    rng = np.random.default_rng(77413)
    n = len(names)
    boot = [diff[rng.integers(n,size=(250,n))].mean(axis=1) for _ in range(40)]
    return dict(players=n,means=diff.mean(axis=0).round(4).tolist(),
                before=before.mean(axis=0).round(4).tolist(),after=after.mean(axis=0).round(4).tolist(),
                bands=np.quantile(np.concatenate(boot),[.025,.975],axis=0).round(4).tolist())


def cohort_gap(near,other):
    """以名册组的六种局面比例为基准，两组分别按人或日期重抽。"""
    if {r['game'] for r in near} & {r['game'] for r in other}:
        raise ValueError('对照与名册组复用了一张桌')
    def aggregate(rows):
        seen=defaultdict(lambda:np.zeros((len(TOPICS),3)))
        for r in rows:
            values=seen[r['cluster']][TOPICS.index(r['kind'])]
            values[:2]+=r['net'][:,2]
            values[2]+=1
        return np.stack(list(seen.values()))
    x,y=aggregate(near),aggregate(other)
    counts=x[:,:,2].sum(axis=0)
    ratios=counts/counts.sum()
    def mean(total):
        if np.any(total[...,2]<=0):
            raise ValueError('对照组缺少可比的决策类别')
        return ((total[...,:2]/total[...,2:])*ratios[:,None]).sum(axis=-2)
    a,b=mean(x.sum(axis=0)),mean(y.sum(axis=0))
    rng=np.random.default_rng(899618)
    def draw(sample):
        n=len(sample)
        return mean(sample[rng.integers(n,size=(250,n))].sum(axis=1))
    gaps=np.concatenate([draw(y)-draw(x) for _ in range(40)])
    return dict(post=a.round(4).tolist(),control=b.round(4).tolist(),gap=(b-a).round(4).tolist(),
                weights=dict(zip(TOPICS,ratios.tolist(),strict=True)),
                bands=np.quantile(gaps,[.025,.975],axis=0).round(4).tolist())


def room_check(root):
    _,_,post,n=paired(root,('history',))
    runs,tables,other,k=paired(root,('jade',))
    if n!=k or {r['game'] for r in other}!=set(tables):
        raise ValueError('玉之间对照次数或覆盖有误')
    return dict(games=len(tables),hands=sum(t['hands'] for t in tables.values()),
                choices=len(other),continuations=sum(s['continuations'] for s in runs)*len(JUDGES),
                runs=runs,raw=outcome_band(other),**cohort_gap(post,other))


def check_corpora(root,test):
    """见过的场次换座位仍是同一张桌，身份或日期不作为唯一凭证。"""
    old=set()
    counts={}
    for name in ('konten-2024.json','konten-cards.json','konten-external.json'):
        path=root/name
        if not path.is_file():
            continue
        entries=json.loads(path.read_text('utf8'))['games']
        ids={m['game'] for m in entries}
        if old&ids or len(entries)!=len(ids):
            raise ValueError('原有题库或拟合数据中对局重复')
        old.update(ids)
        counts[name]=len(ids)
    seen=set()
    for group in test:
        for m in group['index']:
            uid=m['game']
            if uid in seen or uid in old:
                raise ValueError('检验组重复或复用了原有牌谱')
            seen.add(uid)
    return dict(previous=counts,total=len(old),evaluated=len(seen),overlap=0)


def file_hashes(root):
    from konten_direct import DEST
    from konten_recheck import filename
    from konten_exam import WEIGHTS
    from konten_history import ROSTER_SHA,JADE_DIGEST
    from konten_records import DIGEST
    files = [root/f'konten-home-{start}.jsonl' for start,_ in BLOCKS]
    files.extend(root/f'konten-components-{start}.jsonl' for start,_ in BLOCKS)
    files.append(root/f'konten-calls-{CALLS[0]}.jsonl')
    files.append(root/DEST)
    files.extend(root/f'konten-exam-{y}-{j}.jsonl' for y in (*YEARS,'history','earlier','jade') for j in JUDGES)
    files.extend(root/filename(j) for j in JUDGES)
    files.extend([INDEX,ROOT/'konten_fit.json',ROOT/'assets'/'Mortal-S42-onnx'/'model.onnx',root/'konten-context.json'])
    hashes = {'konten-582500.pth':WEIGHTS,'konten-index-2021.txt':ROSTER_SHA}
    hashes['konten-study-jade-2020.tar']=JADE_DIGEST
    hashes.update({f'konten-study-{y}.tar':DIGEST[y] for y in (2020,2021,*YEARS)})
    for path in files:
        with path.open('rb') as f:
            hashes[path.name] = hashlib.file_digest(f,'sha256').hexdigest()
    return hashes


def documents(root):
    from konten_context import verify
    from konten_direct import report
    from konten_recheck import summary
    history = evidence(root,('history',),examples=True)
    context=verify(json.loads((root/'konten-context.json').read_text('utf8')),history)
    earlier = evidence(root,('earlier',),examples=True)
    modern = evidence(root,examples=True)
    hashes=file_hashes(root)
    return dict(simulation=simulation(root),components=components(root,BLOCKS),
                calls=call_check(root,*CALLS,exclude=BLOCKS),
                direct=report(root,history,context),recheck=summary(root),
                evidence=modern,history=history,earlier=earlier,corpora=check_corpora(root,[history,earlier,modern]),
                calibration=calibration(history,earlier),rooms=room_check(root),context=context,
                fit=hashes['konten_fit.json'],sha256=hashes)


def render(data):
    html = (ROOT/'konten_home.html').read_text('utf8')
    text = json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    if html.count('@@DATA@@')!=1:
        raise ValueError('报告模板没有唯一的数据位置')
    return html.replace('@@DATA@@',text.replace('<',r'\u003c'))


def check_saved(root,data):
    """从保留的小文件复算数值。真实手牌、即时荣和与示例的逐手重建仍需原档案。"""
    from konten_context import verify,signature
    from konten_direct import report
    from konten_recheck import summary
    import csv
    hashes=file_hashes(root)
    catalog=root/'konten-games.csv'
    with catalog.open('rb') as f:
        hashes[catalog.name]=hashlib.file_digest(f,'sha256').hexdigest()
    if data['sha256']!=hashes or hashes['konten_fit.json']!=data['fit']:
        raise ValueError('模型、结果文件或牌谱索引已变化')
    if (root/'konten-home.html').read_text('utf8')!=render(data):
        raise ValueError('网页与数据或模板不一致')
    def confirm(k,item):
        if data[k]!=item:
            raise ValueError('报告的复算结果不一致 '+k)
    for k,years in [('history',('history',)),('earlier',('earlier',)),('evidence',YEARS)]:
        observed=evidence(root,years)
        recorded=data[k]['activity']
        if recorded['risk']['checked']+recorded['counts']['call']['n']!=observed['groups']['all']['n']:
            raise ValueError('即时风险和实战续打的口径不一致')
        observed['activity']=recorded
        confirm(k,observed)
    history=data['history']
    context=verify(json.loads((root/'konten-context.json').read_text('utf8')),history)
    confirm('context',context)
    confirm('direct',report(root,history,context))
    confirm('recheck',summary(root))
    confirm('calibration',calibration(history,data['earlier']))
    confirm('rooms',room_check(root))
    confirm('corpora',check_corpora(root,[history,data['earlier'],data['evidence']]))
    confirm('simulation',simulation(root))
    confirm('components',components(root,BLOCKS))
    confirm('calls',call_check(root,*CALLS,exclude=BLOCKS))
    tested={m['game']:m['seat'] for g in ('history','evidence') for m in data[g]['index']}
    with catalog.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.reader(stream)
        next(reader)
        rows=list(reader)
    selected={r[11]:int(r[4])-1 for r in rows if r[5]=='是'}
    other=signature(dict(game=r[11],seat=int(r[4])-1) for r in rows if r[5]=='否')
    if (tested!=selected or other!=data['direct']['coverage'] or len(rows)!=data['catalog']['all'] or
            len(rows)!=len({r[11] for r in rows}) or sum(int(r[6]) for r in rows)!=data['catalog']['hands']):
        raise ValueError('索引、座位与两组实际使用的对局不符')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('folder',type=Path)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument('--render',action='store_true',help='只重绘已经通过校验的本地报告')
    mode.add_argument('--check',action='store_true',help='从保留的实验计数和续打记录重新核对报告')
    args = p.parse_args()
    manifest = args.folder/'konten-home.json'
    if args.check:
        check_saved(args.folder,json.loads(manifest.read_text('utf8')))
        print('续打点差、分项、全量弃牌、轮换模拟、索引与报告一致')
        return
    if args.render:
        data = json.loads(manifest.read_text('utf8'))
    else:
        data = documents(args.folder)
        from konten_catalog import catalog
        data['catalog']=catalog(args.folder,data)
        if (data['catalog']['old']!=data['context']['audit']['games']+data['history']['games'] or
                data['catalog']['excludedInventory']!=data['context']['audit'].get('excludedInventory',0)):
            raise ValueError('牌张核对的排除数和公开索引没有对齐')
        with (args.folder/'konten-games.csv').open('rb') as f:
            data['sha256']['konten-games.csv']=hashlib.file_digest(f,'sha256').hexdigest()
        manifest.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False),
                            encoding='utf8')
    dest = args.folder/'konten-home.html'
    dest.write_text(render(data),encoding='utf8')
    for group in ('history','earlier','evidence'):
        item = data[group]
        print(group,len(item['players']),item['games'],item['groups']['all']['n'],item['continuations'])
    print(dest.name,dest.stat().st_size)


if __name__=='__main__':
    main()
