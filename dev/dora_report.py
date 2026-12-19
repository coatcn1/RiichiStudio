"""按完整四座和种子核对孤张宝牌实验。原生参考桌只跑一次，复用其四座结果。"""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np

from lead_report import intervals,metrics,paired_check,table

ROOT=Path(__file__).resolve().parent
NAMES=('原生 Mortal','当前策略','孤张宝牌')


def read(path):
    data={}
    for line in path.read_text(encoding='utf8').splitlines(keepends=True):
        if not line.endswith('\n'):
            continue
        rows=json.loads(line)
        seed=rows[0]['seed']
        assert len(rows)==9 and seed not in data
        by={}
        for row in rows:
            seats=row['seats']
            assert row['seed']==seed and row['hands']>0
            assert sorted(s['rank'] for s in seats)==[1,2,3,4]
            switched=[(i,s['name']) for i,s in enumerate(seats) if s['name']!='raw']
            assert len(switched)<=1
            key=switched[0] if switched else None
            assert key not in by
            by[key]=row
        data[seed]=[]
        for i in range(4):
            old,new=by[i,'lead'],by[i,'dora']
            if not new['seats'][i].get('earlyDora'):
                # 前缀没有分歧时，两个版本连各座手数、点数与所有计数也必须相同。
                assert old['hands']==new['hands'] and old['leader']==new['leader']
                for x,y in zip(old['seats'],new['seats'],strict=True):
                    assert dict(x,name='x')==dict(y,name='x'),(seed,i,x,y)
            data[seed].append([dict(r['seats'][i],hands=r['hands']) for r in (by[None],old,new)])
    return dict(sorted(data.items()))


def matrix(data):
    def measure(s):
        r=s['rank']
        return (r==1,r==4,r,s.get('win',0),s['hands'],s['net'],s.get('deal',0),s.get('earlyDora',0))
    return np.array([[[measure(s) for s in group] for group in seats] for seats in data.values()],dtype=float)


def independent_check(data):
    records=[json.loads(line) for line in (ROOT/'dora-audit.jsonl').read_text(encoding='utf8').splitlines()]
    expected={(seed,i) for seed,rows in data.items() for i,(_,_,s) in enumerate(rows) if s.get('earlyDora')}
    assert len(records)==len(expected) and {(x['seed'],x['seat']) for x in records}==expected
    by_key={}
    rows=[]
    for item in records:
        if '差异' in item:
            continue
        key=item['seed'],item['seat']
        _,old,new=data[key[0]][key[1]]
        assert old['rank']==item['lead']['顺位'] and new['rank']==item['dora']['顺位']
        assert new['earlyDora']==len(item['改选'])
        assert new['outsGain']==sum(c['新进张']-c['原进张'] for c in item['改选'])
        by_key[key]=item
    first=[x['改选'][0] for x in by_key.values()]
    for version,name in (('lead','当前策略'),('dora','孤张宝牌')):
        stats=Counter(x[version]['当局'] for x in by_key.values())
        rows.append([name,*(stats[k] for k in ('和牌','当张放铳','后续放铳','他家和牌','流局'))])
    print('独立回放',len(by_key),'未对齐',len(records)-len(by_key),rows)
    head=f"""<h2>首次改牌所在小局</h2>
<p>对每个触发座次从开局单独运行两版原始 ONNX 推理。四家最终顺位、净点、小局数与改选次数全部对齐的有 {len(by_key)} 对，未对齐的 {len(records)-len(by_key)} 对不计入本节。
首次改选涉及字牌 {sum(c['牌码'].endswith('z') for c in first)} 次，数牌 {sum(not c['牌码'].endswith('z') for c in first)} 次。每个半庄座次仅取首次分歧所在小局，后续牌序与对手动作可能随之改变。</p>"""
    head+=table(['策略','本家和牌','当张放铳','后续放铳','他家和牌且未放铳','流局'],rows)
    # 每个触发座次只按首次分歧分类，避免把同一个最终顺位计入多次。
    breakdown=[]
    for name,check in [
            ('第一位',lambda c:c['名次']==1),
            ('第二位',lambda c:c['名次']==2),
            ('第三位',lambda c:c['名次']==3),
            ('第四位',lambda c:c['名次']==4),
            ('字牌',lambda c:c['牌码'].endswith('z')),
            ('数牌',lambda c:not c['牌码'].endswith('z')),
            ('余 1–2 局',lambda c:c['剩余局']<=2),
            ('余 3 局及以上',lambda c:c['剩余局']>=3)]:
        selected=[x for x in by_key.values() if check(x['改选'][0])]
        diff=[x['dora']['顺位']-x['lead']['顺位'] for x in selected]
        outs=[x['改选'][0]['新进张']-x['改选'][0]['原进张'] for x in selected]
        breakdown.append([name,len(diff),f'{sum(outs)/len(outs):+.1f}' if outs else '—',
                          sum(x<0 for x in diff),diff.count(0),sum(x>0 for x in diff),
                          sum(x['dora']['当局']=='当张放铳' for x in selected)])
    head+='<h2>首次改牌时的处境</h2><p>排名、牌种和剩余局数是对同一批触发座次的三种分组，不能跨组相加。顺位变化按半庄结束时与现版对比，仅供排查，不代表该场景下的长期胜率。</p>'
    head+=table(['首次改牌','座次','平均多出进张','顺位改善','不变','顺位变差','当张放铳'],breakdown)
    print('按首次改牌分类',breakdown)
    changes=[]
    for (seed,seat),x in sorted(by_key.items()):
        c=x['改选'][0]
        changes.append([seed,'东南西北'[seat],f"{c['局名']} {c['本场']}本场",c['巡目'],
                        f"第{c['名次']}位",('领先' if c['名次']==1 else '落后')+str(c['分差']),
                        f"{c['原选']} → {c['改选']}",f"{c['原进张']} → {c['新进张']}",
                        x['lead']['当局'],x['dora']['当局'],f"{x['lead']['顺位']} → {x['dora']['顺位']}"])
    columns=['种子','座位','小局','巡目','当时排名','相邻分差','弃牌','进张上限','原路线','提前切宝','最终顺位']
    lost=[r for r in changes if r[-2]=='当张放铳']
    if lost:
        head+='<h2>首次改牌直接放铳的案例</h2>'+table(columns,lost)
    return head+'<details><summary>展开首次改牌的逐局记录</summary>'+table(columns,changes)+'</details>'


def report(data):
    games=matrix(data)
    a=games.sum(axis=1)
    total=a.sum(axis=0)
    v=metrics(a)
    size=len(data)*4
    assert np.allclose(v[0,:3],[.25,.25,2.5])
    ci=intervals(a)
    ranks=games[:,:,:,2].astype(int)
    old,new=ranks[:,:,1],ranks[:,:,2]
    changed=games[:,:,2,7]>0
    gain=int((old>new).sum())
    loss=int((old<new).sum())
    touched=int(changed.sum())
    assert not np.any((old!=new)&~changed)
    groups=Counter()
    for seats in data.values():
        for _,_,s in seats:
            groups.update({k:s.get(k,0) for k in ('rank1','rank2','rank3','rank4','earlyDora','outsGain')})
    assert sum(groups['rank'+str(i)] for i in range(1,5))==groups['earlyDora']
    rows=[]
    for name,x,m in zip(NAMES,total,v):
        rows.append([name,f'{m[2]:.5f}',f'{m[0]:.3%} · {int(x[0]):,}',f'{m[1]:.3%} · {int(x[1]):,}',
                     f'{m[3]:.2%}',f'{x[6]/x[4]:.2%}',f'{x[5]/size:+.1f}'])
    def fmt(i,x):
        return f'{x:+.5f}' if i==2 else f'{x*100:+.3f} 个百分点'
    diffs=[]
    for j in (1,0):
        for i,label in [(2,'平均顺位'),(0,'一位率'),(1,'四位率')]:
            diff=v[2,i]-v[j,i]
            lo,hi=ci[:,j,i]
            pv=paired_check(a[:,2,i]-a[:,j,i]) if j==1 else None
            result='未分出高低' if lo<=0<=hi or pv is not None and pv>=.05 else (
                '改善' if (diff>0)==(i==0) else '下降')
            diffs.append([NAMES[j],label,fmt(i,diff),f'{fmt(i,lo)} 至 {fmt(i,hi)}',
                          f'{pv:.4f}' if pv is not None else '—',result])
    print('种子',len(data),'每版座次',size,'触发座次',touched,'顺位升平降',gain,touched-gain-loss,loss,groups)
    print(*rows,*diffs,sep='\n')
    body=f"""<header>雀研室　/　离线四麻半庄　·　Mortal-S42</header>
<h1>孤张宝牌，何时值得提前打？</h1>
<p>{len(data):,} 个种子，逐一轮换四个起始座位。三家对手都使用原生 Mortal。每种策略比较 {size:,} 个座次，主测试共 {9*len(data):,} 场半庄。</p>
<p>每个种子跑 1 桌全原生、4 桌现版、4 桌新版。全原生桌的四席都计入对照，平均顺位必为 2.5，一位率和四位率必为 25%。衡量新增规则时优先看新版与现版的配对差值。</p>
<h2>全样本结果</h2>"""
    body+=table(['策略','平均顺位 ↓','一位率 ↑ · 场数','四位率 ↓ · 场数','和牌率','放铳率','场均净点'],rows)
    body+='<p>原生参考桌每个种子只跑一次，四家都用原生模型，四座合计的平均顺位固定为 2.5，一位率和四位率固定为 25%。和牌率、放铳率按小局数计算。</p>'
    body+='<h2>新策略相对两条基线的变化</h2>'
    body+=table(['对照','指标','差值','配对 95% 区间','双侧 p 值','结论'],diffs)
    body+='<p>差值为新策略减去对照。按种子整体重抽 10,000 次，四个座位和三版始终配对。新版与现版另做整组交换的双侧检验。区间包含零或检验未通过时，不能确认稳定改善。各指标单独比较，未做多重校正。</p>'
    body+=f"""<h2>真正改了多少手</h2>
<p>共 {groups['earlyDora']} 次提前切宝牌，涉及 {touched} 个座次。改牌时第一至第四名分别占 {groups['rank1']}、{groups['rank2']}、{groups['rank3']}、{groups['rank4']} 次。每次平均多出 {groups['outsGain']/max(1,groups['earlyDora']):.1f} 张未见进张，可能包含其他人的手牌和王牌。</p>
<p>在触发的座次里，最终顺位改善 {gain} 场、相同 {touched-gain-loss} 场、下降 {loss} 场。以下只列触发组，用于定位变化，不能用它替代上方全样本结果。</p>"""
    body+=table(['现版 → 新版','第一','第二','第三','第四'],
                [[f'第{i}位']+[int((changed&(old==i)&(new==j)).sum()) for j in range(1,5)] for i in range(1,5)])
    blocks=[]
    seeds=list(data)
    for start in range(0,len(a),256):
        chunk=a[start:start+256]
        scores=metrics(chunk)
        blocks.append([f'{seeds[start]} – {seeds[start+len(chunk)-1]}',len(chunk)*4,
                       *(f'{x[2]:.5f}' for x in scores),fmt(2,scores[2,2]-scores[1,2]),
                       int(changed[start:start+256].sum())])
    print(*blocks,sep='\n')
    body+='<h2>按种子分组复核</h2>'+table(['种子范围','座次','原生均顺','现版均顺','新版均顺','相对现版','触发座次'],blocks)
    body+='<p>仅修改练习桌在平场、门清、一向听或两向听时的合法弃牌排序。其他情况沿用现版，末局仍执行原有保一策略。共享相同动作前缀，首次出现分歧后各自推进至结算。不同路线会改变后续摸牌与对手响应。</p>'
    body+='<details><summary>查看提前切宝牌的条件</summary><p>第 4 至 12 巡，未见过的字牌宝牌从第 6 巡开始考虑。宝牌只有一张、没有两格以内的搭子且不叠宝，切出后向听数不变，同时通过危险度和模型评分检查。</p><p>领先，或处于速和路线且距上一名不超过 3,900 点时，要求多出至少 4 张进张且提升至少 20%。领先不足 3,900 点且还剩超过两局时提高到 5 张。其他情况至少多出 7 张且提升至少 35%。</p><p>需要打点、落后上一位至少 8,000 点、末位落后上一位至少 3,900 点、余两局以内距上一位至少 3,900 点，以及已有立直、进入防守或到达末局时，都沿用现版。</p></details>'
    details=[]
    for seed,seats in data.items():
        for i,(base,x,y) in enumerate(seats):
            if y.get('earlyDora'):
                details.append([seed,'东南西北'[i],base['rank'],x['rank'],y['rank'],y['earlyDora'],
                                y['outsGain'],f"{y['net']-x['net']:+,}"])
    body+='<details><summary>展开所有触发座次</summary>'+table(
        ['种子','起始座位','原生顺位','现版顺位','新版顺位','触发次数','多出进张合计','相对现版净点差'],details)+'</details>'
    return body


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--partial',action='store_true')
    args=parser.parse_args()
    data=read(ROOT/'dora-181.jsonl')
    if not args.partial:
        assert list(data)==list(range(181000,181768))
    body=report(data)
    if not args.partial:
        body+=independent_check(data)
        page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>雀研室 · 孤张宝牌对照</title><style>
body{max-width:1080px;margin:50px auto;padding:0 24px 50px;background:#f5f7f6;color:#162f35;font:16px/1.75 "Microsoft YaHei",sans-serif}
header,summary{color:#086953;font-weight:700}summary{cursor:pointer;padding:12px 0}
h1{font-size:clamp(24px,4vw,38px);line-height:1.4;margin:14px 0}h2{font-size:21px;margin:32px 0 12px}
p{color:#40555b;max-width:92ch}div{overflow-x:auto;border-radius:10px;border:1px solid #d7e4e2}
table{width:100%;border-collapse:collapse;white-space:nowrap;background:white;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:10px 14px;border-bottom:1px solid #deebe7}td:first-child,th:first-child{text-align:left}
th{background:#193f44;color:white}tr:hover{background:#e2f5ee}body>div:first-of-type tr:last-child{background:#c7f4e2;font-weight:700}
</style><body>"""
        (ROOT/'dora-report.html').write_text(page+body+'</body></html>',encoding='utf8')
