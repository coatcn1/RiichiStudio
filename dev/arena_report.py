"""按整组配对种子核验结果。汇总各轮离线对局，不跨阵容混算平均顺位。"""
from collections import Counter,defaultdict
from pathlib import Path
from html import escape
import json
import numpy as np

ROOT=Path(__file__).resolve().parent
NAMES={'raw':'原生 Mortal','old':'原生＋旧攻守','classic':'旧练习牌效模型',
       'match':'整场策略初版','tuned':'限制改选','limited':'仅强威胁改选',
       'final':'上轮练习桌','hybrid':'窗口混合策略','native3':'窗口优先原生弃牌',
       'goal':'只调末两局打点','guard':'只调防守','pace':'按局势限制改选'}
BATCHES=[
    ('quad-pace','四麻 · 限制改选的独立验证','pace'),
    ('quad-split','四麻 · 拆开防守与末局打点','goal'),
    ('quad-final','四麻 · 上轮修正现物判断','final'),
    ('quad-holdout','四麻 · 上轮独立验证','match'),
    ('quad-dev01','四麻 · 首轮探索','match'),
    ('tri-dev01','三麻 · 第一轮','match'),
    ('tri-dev02','三麻 · 调整改选门槛','tuned'),
    ('tri-holdout','三麻 · 独立验证','tuned'),
    ('tri-classic','三麻 · 旧练习模型对照','final'),
    ('tri-final','三麻 · 两种决策路径','final'),
    ('tri-native','三麻 · 窗口弃牌对照','native3'),
    ('tri-confirm','三麻 · 修正版独立验证','final'),
]


def check_batch(stem,rows):
    fixed={'quad-split':(81100,100,{'raw','guard','final','goal'}),
           'quad-pace':(92100,300,{'raw','guard','final','pace'})}
    if stem not in fixed:
        return
    start,count,names=fixed[stem]
    if len(rows)!=4*count or {r['seed'] for r in rows}!=set(range(start,start+count)):
        raise ValueError(f'{stem} 种子组未收齐，保留上次报告')
    for row in rows:
        assert {c['name'] for c in row['seats']}==names
        assert row['hands']>0
        if stem=='quad-pace':
            assert len({c.get('south_hands',0) for c in row['seats']})==1
            for c in row['seats']:
                assert 0<=c.get('south_hands',0)<=row['hands']
                for k in ('win','deal'):
                    assert c.get('south_'+k,0)<=min(c.get(k,0),c.get('south_hands',0))


def stats(rows,ref,baseline='raw'):
    assert rows
    groups=defaultdict(list)
    seats=defaultdict(Counter)
    for row in rows:
        names=[s['name'] for s in row['seats']]
        n=len(names)
        assert len(set(names))==n and sorted(x['rank'] for x in row['seats'])==list(range(1,n+1))
        assert sum(s['net'] for s in row['seats'])==0
        groups[row['seed']].append(row)
        for x in row['seats']:
            c=seats[x['name']]
            c.update({k:v for k,v in x.items() if k!='name'})
            c['games']+=1
            c['first']+=x['rank']==1
            c['last']+=x['rank']==n
            c['hands']+=row['hands']
    deltas=[]
    for seed,items in sorted(groups.items()):
        assert len(items)==n
        for i in range(n):
            assert set(x['seats'][i]['name'] for x in items)==set(seats)
        pair=[]
        for item in items:
            ranks={x['name']:x['rank'] for x in item['seats']}
            pair.append(ranks[ref]-ranks[baseline])
        deltas.append(np.mean(pair))
    rng=np.random.default_rng(931)
    # 相同种子下的轮换结果有关联。每次重抽整个种子组，不单独抽座位。
    bs=rng.choice(deltas,size=(10000,len(deltas))).mean(axis=1)
    interval=np.quantile(bs,[.025,.975])
    return seats,np.mean(deltas),interval


def hand_intervals(rows,ref,baseline,south=False):
    # 每组半庄长度不同。对小局指标重采样时同步重算分子与分母。
    sums=defaultdict(lambda:[0,0,0])
    for r in rows:
        group=sums[r['seed']]
        group[0]+=r['seats'][0].get('south_hands',0) if south else r['hands']
        prefix='south_' if south else ''
        for x in r['seats']:
            sign=int(x['name']==ref)-int(x['name']==baseline)
            group[1]+=sign*x.get(prefix+'win',0)
            group[2]+=sign*x.get(prefix+'deal',0)
    data=np.array([sums[k] for k in sorted(sums)])
    rng=np.random.default_rng(931)
    trials=[]
    for _ in range(20):
        sampled=data[rng.integers(len(data),size=(500,len(data)))].sum(axis=1)
        trials.append(100*sampled[:,1:]/sampled[:,:1])
    gaps=100*data[:,1:].sum(axis=0)/data[:,0].sum()
    low,high=np.quantile(np.concatenate(trials),[.025,.975],axis=0)
    return '，'.join(f'{label} {gap:+.2f} [{a:+.2f}, {b:+.2f}]'
                    for label,gap,a,b in zip(('和牌率','放铳率'),gaps,low,high))


def details(seats,ref,rows):
    south=seats[ref]['south_hands']
    if ref not in ('goal','pace'):
        return ''
    intro=('检验目标是减少不必要的改选。模型本身不变，南场追分且一向听时要求两张弃牌的分差不超过 0.35，'
           '已听牌时仅末局有升位需求且无防守压力才允许接近等价的换听。'
           if ref=='pace' else
           '探索阶段分别关掉整场防守改选、末两局打点改选。原生关闭这两项，修正版练习桌保留两项。')
    body=[]
    for name,c in seats.items():
        rate=lambda k:f"{100*c[k]/south:.2f}%" if south else '—'
        fields=[NAMES[name],str(c['change']),str(c['one_change']),str(c['south_change']),
                str(c['gap_large']),rate('south_win'),rate('south_deal')]
        highlight='focus' if name==ref else ''
        body.append(f'<tr class="{highlight}">'+''.join(f'<td>{v}</td>' for v in fields)+'</tr>')
    extra=''
    if south:
        delta=hand_intervals(rows,ref,'final',True)
        print('南场',south,delta)
        extra=f'<p>南场 {south:,} 小局，候选相对上轮练习桌的差值与 95% 区间（百分点）　{delta}</p>'
    return f"""<p>{intro}</p><div class="scroll"><table><tr>
    <th>策略</th><th>总改选</th><th>一向听改选</th><th>南场改选</th><th>分差超 0.75</th><th>南场和牌率</th><th>南场放铳率</th>
    </tr>{''.join(body)}</table></div>
    <p>改选按动作计数，各列可重叠。分差是同一步中原生与改选动作的模型评分差。南场按场风统计，不含西入。未单独记录的指标以「—」显示。</p>{extra}"""


def fork_summary(data):
    import sys
    sys.path.insert(0,str(ROOT.parent))
    from engine import label,from_mjai
    hands=sum(d['hands'] for d in data)
    examples=[]
    for d in data:
        assert len({r['hand'] for r in d['changes']})==len(d['changes'])
        for r in d['changes']:
            assert 1<=r['hand']<=d['hands'] and r['before']!=r['after']
            examples.append((d['seed'],r))
    def row(title,condition):
        cases=[r for seed,r in examples if condition(r)]
        diff=sum(r['alt']['points']-r['base']['points'] for r in cases)
        # 以半庄为抽样单位，保持同一场中各次分歧的相关性。
        groups=[]
        for game in data:
            changes=[r for r in game['changes'] if condition(r)]
            groups.append((sum(r['alt']['points']-r['base']['points'] for r in changes),len(changes)))
        draws=np.random.default_rng(931).choice(np.array(groups),size=(10000,len(data))).sum(axis=1)
        valid=draws[draws[:,1]>0]
        interval='—'
        if cases and len(valid):
            low,high=np.quantile(valid[:,0]/valid[:,1],[.025,.975])
            interval=f'{diff/len(cases):+,.0f} [{low:+,.0f}, {high:+,.0f}]'
        def flipped(key,before):
            return sum(r['base'][key]==before and r['alt'][key]!=before for r in cases)
        values=[title,len(cases),flipped('win',False),flipped('win',True),
                flipped('deal',True),flipped('deal',False),f'{diff:+,}',interval]
        print(*values)
        return '<tr>'+''.join(f'<td>{v}</td>' for v in values)+'</tr>'
    body=[row('上轮全部改选',lambda r:True),
          row('候选保留',lambda r:r['keep']),row('候选挡下',lambda r:not r['keep']),
          row('打点改选',lambda r:r['source']=='goal'),row('防守改选',lambda r:r['source']=='guard')]
    def outcome(r):
        kind='和牌' if r['win'] else '放铳' if r['deal'] else '其他'
        return f"{kind} {r['points']:+,}"
    review=[]
    checked=[json.loads(line) for line in (ROOT/'quad-review.jsonl').read_text('utf8').splitlines()]
    assert {(c['seed'],c['step']) for c in checked}=={(95148,431),(95131,600),(95152,654)}
    for c in checked:
        r=next(r for seed,r in examples if seed==c['seed'] and r['step']==c['step'])
        wind,kyoku,honba=r['round']
        name='东南西北'[wind]+str(kyoku%4+1)+'局 '+str(honba)+'本场'
        points=c['scores'][r['seat']]
        def describe(key,tile):
            count=c[key]['count']
            note=''
            if r[key]['deal']:
                last=label(from_mjai(c[key]['last']))
                note=f'，从分歧起第 {count} 张弃牌 {last} 放铳' if count>1 else '，当场放铳'
            return f"打{label(r[tile])} → {outcome(r[key])}{note}"
        kept='采纳改选' if r['keep'] else '保留原生'
        review.append(f"""<p><b>{name} · {points:,} 点 · 候选{kept}</b>　种子 {c['seed']} / 第 {r['step']} 步
        <br>手牌　{' '.join(map(label,c['hand']))}
        <br>原生　{describe('base','before')}　｜　上轮　{describe('alt','after')}</p>""")
    lines=[]
    for seed,r in examples:
        action='打点' if r['source']=='goal' else '防守'
        keep='保留' if r['keep'] else '挡下'
        wind,kyoku,honba=r['round']
        name='东南西北'[wind]+str(kyoku%4+1)+'局 '+str(honba)+'本场'
        values=[f"{seed} / {r['step']}",name,action,keep,label(r['before']),outcome(r['base']),
                label(r['after']),outcome(r['alt'])]
        lines.append('<tr>'+''.join(f'<td>{escape(v)}</td>' for v in values)+'</tr>')
    print('单步对照',len(data),hands,len(examples))
    return f"""<article><h2>同一局面只换一张弃牌</h2>
    <p>另取 {len(data)} 场原生四麻半庄、{hands} 小局，找到 {len(examples)} 个首次分歧。每小局至多一例，未计入上方轮换对战。
    在出牌前复制引擎，分别打原生首选和修正版练习桌建议，后续都让四家按原生策略打到本局结束。前四场还检查了不换牌时两边的对局记录与点数完全一致。</p>
    <p>下表从原生改打上轮建议，正数表示改选后多得分或少失分。保留与挡下是候选策略的分组，打点与防守是按改选来源重分，不能重复相加。</p>
    <div class="scroll"><table><tr><th>分组</th><th>分歧数</th><th>新增和牌</th><th>丢失和牌</th><th>避免放铳</th><th>新增放铳</th><th>净点差合计</th><th>每次点差与 95% 区间</th></tr>
    {''.join(body)}</table></div>
    <p>仅衡量一次改选对当局的影响，不外推整场名次。后续的吃碰与摸牌顺序可能随弃牌变化。</p>
    <h3>复查三例</h3>
    <p>按种子重跑后核对当场全部分歧与点数。弃牌序号从该步开始，包含四家出牌。</p>
    {''.join(review)}
    <details><summary>展开全部分歧，按种子和步骤查看</summary><div class="scroll"><table>
    <tr><th>种子 / 步</th><th>局面</th><th>来源</th><th>候选</th><th>原生</th><th>结果</th><th>改选</th><th>结果</th></tr>
    {''.join(lines)}</table></div></details></article>"""


def section(path,title,ref):
    rows=[json.loads(s) for s in path.read_text('utf8').splitlines()]
    check_batch(path.stem,rows)
    seats,diff,(lo,hi)=stats(rows,ref)
    seeds={r['seed'] for r in rows}
    hands=sum(r['hands'] for r in rows)
    print(path.stem,len(rows),hands,round(diff,4),round(lo,4),round(hi,4))
    body=[]
    for name,c in sorted(seats.items(),key=lambda x:x[1]['rank']):
        n,h=c['games'],c['hands']
        fields=[NAMES[name],f"{c['rank']/n:.3f}",f"{100*c['first']/n:.2f}%",f"{100*c['last']/n:.2f}%",
                f"{100*c['win']/h:.2f}%",f"{100*c['deal']/h:.2f}%",f"{c['net']/n:+,.0f}",
                f"{100*c['change']/c['moves']:.2f}%" if c['moves'] else '—']
        kind='focus' if name==ref else ''
        body.append(f'<tr class="{kind}">'+''.join('<td>'+escape(v)+'</td>' for v in fields)+'</tr>')
        print(' '.join(fields),'回退',c['fallback'])
    def comparison(name,delta,lower,upper):
        note='仍不能区分强弱' if lower<=0<=upper else '本批顺位占优' if upper<0 else '本批顺位落后'
        detail=hand_intervals(rows,ref,name)
        print('相对',name,detail)
        return (f'<p>{NAMES[ref]} 相对{NAMES[name]}的平均顺位差 <b>{delta:+.3f}</b>，'
                f'95% 区间 [{lower:+.3f}, {upper:+.3f}]。{note}。<br>'
                f'同桌差值与 95% 区间（百分点）　{detail}</p>')
    comparisons=comparison('raw',diff,lo,hi)
    if ref in ('native3','final','pace','goal'):
        other=next(s for s in ('hybrid','classic','final','old') if s in seats and s!=ref)
        _,gap,(lower,upper)=stats(rows,ref,other)
        comparisons+=comparison(other,gap,lower,upper)
        print('对比',other,round(gap,4),round(lower,4),round(upper,4))
    fallbacks=sum(c['fallback'] for c in seats.values())
    caption=f'三麻模型回退 {fallbacks} 次。' if fallbacks else ''
    return (f"""<article><h2>{title}</h2>
    <p>{len(rows):,} 场半庄　·　{hands:,} 小局　·　{len(seeds)} 组种子　{min(seeds)}–{max(seeds)}</p>
    <div class="scroll"><table><tr><th>策略</th><th>平均顺位 ↓</th><th>首位率</th><th>末位率</th><th>和牌率</th><th>放铳率</th><th>场均净点</th><th>改选率</th></tr>
    {''.join(body)}</table></div>
    {comparisons}{caption}{details(seats,ref,rows)}</article>""",
            len(rows),hands,seeds)


def main():
    parts=[]
    games=hands=0
    used=set()
    quad_games=quad_hands=0
    for file,title,ref in BATCHES:
        page,g,h,seeds=section(ROOT/(file+'.jsonl'),title,ref)
        assert not used.intersection(seeds)
        used.update(seeds)
        games+=g
        hands+=h
        if file.startswith('quad-'):
            quad_games+=g
            quad_hands+=h
        parts.append(page)
    forks=[json.loads(s) for s in (ROOT/'quad-forks.jsonl').read_text('utf8').splitlines()]
    assert [d['seed'] for d in forks]==list(range(95100,95164))
    assert not used.intersection(d['seed'] for d in forks)
    parts.insert(1,fork_summary(forks))
    css="""
    body{background:#101923;color:#e4eef2;margin:45px auto;width:min(1060px,94%);font:16px/1.65 "Microsoft YaHei",sans-serif}
    h1,b{color:#7ce2bd}h1{font-size:32px;margin:0}h2{font-size:19px;margin:0}
    p{color:#b2c2d3;margin:8px 0;font-size:14px}article{padding:18px 24px;margin:16px 0;background:#192633;border:1px solid #2b4356;border-radius:14px}
    .scroll{overflow:auto}table{border-collapse:collapse;width:100%;min-width:740px;text-align:right;font-variant-numeric:tabular-nums}
    th,td{padding:8px 6px;border-bottom:1px solid #2c4053}th{color:#9cb9d0;font-size:14px}th:first-child,td:first-child{text-align:left}
    .focus{background:#19383b;color:#91efd3}nav{display:flex;gap:1em;margin:18px 0;flex-wrap:wrap}
    nav span{background:#233342;padding:10px 18px;border-radius:10px}nav b{font-size:21px}a{color:#87ccf0}
    """
    out=ROOT/'arena-report.html'
    out.write_text(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>雀研室 · 离线半庄对照</title><style>{css}</style><body>
    <h1>四麻策略验证与历史对照</h1>
    <nav><span><b>{quad_games:,}</b> 场四麻半庄</span><span><b>{quad_hands:,}</b> 四麻小局</span><span><b>1,200</b> 场本轮独立验证</span></nav>
    <p>含历史三麻和四麻共 {games:,} 场半庄、{hands:,} 小局、{len(used):,} 组种子。本次新增四麻 400 场探索和 1,200 场独立验证。验证主要看平均顺位，同时检查末位率、和牌与放铳。</p>
    <p>「按局势限制改选」已用于离线四麻半庄的普通练习与 AI 对战。独立验证中，平均顺位与原生及上轮策略的差值区间都包含零，尚无法确认排名提升。</p>
    <p>绿色行是当批重点观察策略。每组固定初始种子，三个或四个策略轮流坐各个座位。不同操作会改变后续摸牌、连庄和局数。各批对手不同，只在同一表内比较。</p>
    <p>每场的顺位和净点按终局结算，首位率和末位率按半庄计算。和牌、放铳按小局计算，一炮多响只记一次放铳。负的顺位差意味着排名更好。以完整种子组做 10,000 次配对自助重采样估算区间，未对多轮试验做多重比较校正。</p>
    <p>改选率统计引擎给出多个合法动作时，规则层改变本家模型首选的比例。旧牌效模型、窗口模拟没有记录对应计数，显示为「—」。每个策略经历的局面会随出牌变化。</p>
    <p>三麻原生使用 Mortal 3P，四麻原生使用 Mortal-S42。旧攻守和新攻守是同一模型上不同的决策规则。旧练习牌效模型为独立的三麻基准。窗口路径在内存中重建合法操作，未启动浏览器或采集。实验不含随机失误、个人偏好和网络延迟。</p>
    <p>原生基准取本地模型在引擎合法动作中的首选。修正版在主要威胁家已有现物可打时减少改选，三麻还保留分差大的模型首选。「窗口优先原生弃牌」只用于离线对照，和练习桌是不同路径。四麻使用本机显卡批量推理，启动时抽查与 CPU 的一致性。</p>
    {''.join(parts)}
    <p>首轮四麻探索因控制显卡负载提前收尾，仅统计已经写完的整组。结果用于比较本机的离线策略，无法直接推断真人段位表现。</p>
    </body></html>""",encoding='utf8')
    print(games,hands,len(used))


if __name__=='__main__':
    main()
