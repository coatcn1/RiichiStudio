"""按种子整组配对，检查未分歧的牌桌，并输出离线实验结果。"""
import argparse
from html import escape
import json
from pathlib import Path

import numpy as np

NAMES={'raw':'原生 Mortal','lead':'当前离线策略','value4':'打点优先',
       'cover4':'领先保位','personal4':'个人偏好'}
BLENDED={'raw':NAMES['raw'],'lead':NAMES['lead'],'personal4':'档案偏好',
         'rank4':'保二争一','blend4':'顺位优先＋档案偏好'}
RETEST={'raw':NAMES['raw'],'lead':NAMES['lead'],'rank4':'上一版保二争一','place4':'新版保二争一'}
GOALS=('守一','保二','争一速和','争一打点','争和避四','保三避四','末位争和','末位追分')


def checked(rows,names=NAMES):
    by={}
    for game in rows:
        seats=game['seats']
        assert game['seed']==rows[0]['seed'] and game['hands']>0
        assert sorted(s['rank'] for s in seats)==[1,2,3,4]
        edited=[(i,s['name']) for i,s in enumerate(seats) if s['name']!='raw']
        assert len(edited)<=1
        key=edited[0] if edited else None
        assert key not in by
        by[key]=game
    assert set(by)=={None}|{(i,k) for k in names if k!='raw' for i in range(4)}
    totals=[]
    def end(g):
        return g['hands'],[s['net'] for s in g['seats']]
    for name in names:
        stats=[]
        for i in range(4):
            game=by[None if name=='raw' else (i,name)]
            s=game['seats'][i]
            changed=s.get('styleChanges',0)
            if name=='blend4':
                assert changed==s.get('byRank',0)+s.get('byProfile',0)
                assert changed<=s.get('close',0)
                # 如果整个半庄没有利用档案偏好改选，终局必须和单独顺位策略一致。
                if not s.get('byProfile'):
                    assert end(game)==end(by[i,'rank4'])
                if not s.get('byRank'):
                    assert end(game)==end(by[i,'personal4'])
            if name not in ('raw','lead') and not changed:
                assert end(game)==end(by[i,'lead'])
            r=s['rank']
            before=by[i,'lead']['seats'][i]['rank']
            stats.append([r,r==1,r==4,s['net'],s.get('win',0),s.get('deal',0),
                          game['hands'],changed,changed>0,s.get('close',0),r<=2,
                          before==4 and r<4,before<4 and r==4,before>2 and r<=2,before<=2 and r>2,
                          s.get('byRank',0),s.get('byProfile',0)])
            if 'place4' in names:
                # 原生对照使用同一座位。不能把不同策略分叉后的两条动作序列逐步对齐。
                raw=by[None]['seats'][i]['rank']
                assert 0<=changed<=s.get('close',0)
                assert changed<=s.get('change',0)<=s['moves']
                reasons=[s.get(k,0) if name in ('rank4','place4') else 0 for k in GOALS]
                assert sum(reasons)==changed
                stats[-1].extend([raw==4 and r<4,raw<4 and r==4,raw>2 and r<=2,raw<=2 and r>2,*reasons])
        totals.append(np.sum(stats,axis=0))
    return totals


def read(path,names=NAMES,supplement=None):
    # 补测重复了两组基准，逐个座次对齐终局再去重，不能当作新的独立牌山。
    extra={}
    if supplement:
        for line in supplement.read_text('utf8').splitlines():
            more=json.loads(line)
            checked(more,('raw','lead','rank4'))
            assert more[0]['seed'] not in extra
            extra[more[0]['seed']]=more
    def outcomes(games):
        return {tuple(s['name'] for s in g['seats']):(g['hands'],tuple((s['rank'],s['net']) for s in g['seats']))
                for g in games if all(s['name'] in ('lead','raw') for s in g['seats'])}
    data={}
    for line in path.read_text('utf8').splitlines():
        rows=json.loads(line)
        seed=rows[0]['seed']
        assert seed not in data
        if supplement:
            more=extra.pop(seed)
            assert outcomes(rows)==outcomes(more)
            rows.extend(g for g in more if any(s['name']=='rank4' for s in g['seats']))
        data[seed]=checked(rows,names)
    assert not extra and data
    return np.asarray([data[k] for k in sorted(data)],dtype=float)


def intervals(x,references=2):
    # 同一牌山的四个座位和全部策略一起重采样，保留相同起手的相关性。
    rng=np.random.default_rng(201000)
    samples=[]
    primary=x[:,:,[0,1,2,10]]
    for _ in range(100):
        ids=rng.integers(0,len(x),size=(100,len(x)))
        means=primary[ids].mean(axis=1)/4
        samples.append(means[:,:,None,:]-means[:,None,:references,:])
    return np.quantile(np.concatenate(samples),[.025,.975],axis=0)


def table(head,rows):
    h=''.join('<th>'+escape(v)+'</th>' for v in head)
    b=''.join('<tr>'+''.join('<td>'+escape(str(v))+'</td>' for v in r)+'</tr>' for r in rows)
    return '<div><table><thead><tr>'+h+'</tr></thead><tbody>'+b+'</tbody></table></div>'


def report(x,names=NAMES):
    n=4*len(x)
    means=x.sum(axis=0)
    blend='blend4' in names
    retest='place4' in names
    bounds=intervals(x,len(names)-1 if blend or retest else 2)
    body=[]
    paired=[]
    changes=[]
    transitions=[]
    for i,(name,row) in enumerate(zip(names.values(),means,strict=True)):
        rank,one,last,net,win,deal,hands,num,ran,close,top2,*flow=row[:15]
        body.append([name,f'{rank/n:.4f}',f'{one/n:.2%}',f'{top2/n:.2%}',f'{last/n:.2%}',f'{net/n:+.0f}',
                     f'{win/hands:.2%}',f'{deal/hands:.2%}'])
        if i>=2:
            changes.append([name,int(close),int(num),f'{int(ran)} / {n}',f'{int(n-ran)} / {n}'])
            transitions.append([name,*map(int,flow)])
        for j in range(i if retest or (blend and name==names['blend4']) else min(i,2)):
            delta=(means[i,[0,1,2,10]]-means[j,[0,1,2,10]])/n
            lo,hi=bounds[:,i,j,:]
            cells=[]
            for k in (0,1,3,2):
                def fmt(v):
                    return f'{v:+.4f}' if k==0 else f'{100*v:+.2f}'
                cells.append(f'{fmt(delta[k])}  [{fmt(lo[k])}, {fmt(hi[k])}]')
            paired.append([name,list(names.values())[j],*cells])
    primary=table(['策略','平均顺位 ↓','一位率 ↑','前二率 ↑','四位率 ↓','场均净点','和牌率','放铳率'],body)
    diff=table(['策略','对照','平均顺位差','一位率差（百分点）','前二率差（百分点）','四位率差（百分点）'],paired)
    acts=table(['策略','分数接近的候选局面','改选次数','触发场次','未触发且结算一致'],changes)
    flow_table=table(['策略','摆脱第四','新增第四','进入前二','跌出前二'],transitions)
    title='保二争一与避四' if 'rank4' in names else '相近选择下的三种弃牌风格'
    explain=('南场先比较到上位的分差和对下位的领先。第二名能低成本升位时争一，第三名遇到威胁时优先避免掉四。第四名可小和升位时抢速度，否则偏留打点。考虑对不同对手放铳后可能掉到的顺位。'
             if 'rank4' in names else '')
    extra=highlights=''
    if retest or blend:
        idx=list(names).index('place4' if retest else 'blend4')
        cards=[]
        for column,stat,title_text in ((10,3,'前二率'),(2,2,'四位率')):
            count=int(means[idx,column])
            baseline=int(means[0,column])
            lo,hi=bounds[:,idx,0,stat]*100
            cards.append(f'<section>{title_text}<strong>{count/n:.2%}</strong>{count} / {n} 场，较原生 {count-baseline:+d} 场'
                         f'<br>差值 95% 区间 [{lo:+.2f}, {hi:+.2f}] 个百分点</section>')
        highlights='<aside>'+''.join(cards)+'</aside>'
    if retest:
        title='四麻新牌山复验 · 保二争一'
        explain+=' 新版按对手分别估计放铳后果，减少为防守损失的进张。一向听争位时放宽少量风险，接近末位且需要打点时尽量保留宝牌。'
        split=[]
        for block,part in enumerate(np.array_split(x,4),1):
            if not len(part):
                continue
            for k in ('lead','rank4','place4'):
                t=part[:,list(names).index(k)].mean(axis=0)/4
                split.append([f'第 {block} 批',names[k],len(part)*4,f'{t[10]:.2%}',f'{t[2]:.2%}',f'{t[0]:.4f}'])
        sections=table(['按种子排序','策略','半庄','前二率 ↑','四位率 ↓','平均顺位 ↓'],split)
        raw_flow=table(['策略','摆脱第四','新增第四','进入前二','跌出前二'],
                       [[name,*map(int,row[17:21])] for name,row in list(zip(names.values(),means))[1:]])
        reasons=table(['策略',*GOALS],[[names[k],*map(int,means[list(names).index(k),21:])]
                                      for k in ('rank4','place4')])
        extra=f"""<h2>相对同座原生 Mortal 的终局变化</h2>{raw_flow}
<h2>分批复核</h2>{sections}
<p>固定策略，按种子从小到大等分四批。全原生桌四座合计前二率 50%、四位率 25%，各批均相同。四个座位共享起始牌山，置信区间按整组计算。</p>
<h2>按顺位目标统计改选次数</h2>{reasons}
<p>同一半庄可能多次改选。计数仅反映实际触发次数，各目标出现机会不同，无法单凭次数判断哪项带来收益。</p>
<p>本次只检验顺位决策，未加载个人档案。改选次数指相对当前离线策略额外改动的普通弃牌，不能用来推断与 NAGA 的一致率。</p>"""
    elif blend:
        title='四麻新牌山复验 · 保二争一与个人偏好'
        explain+=' 组合策略先检查顺位目标。顺位策略没有改选时，再对同一批候选应用四麻档案偏好。遇到威胁时优先沿用已有攻守判断。'
        split=[]
        for block,part in enumerate(np.array_split(x,2),1):
            if not len(part):
                continue
            for k in ('personal4','rank4','blend4'):
                t=part[:,list(names).index(k)].mean(axis=0)/4
                split.append([f'第 {block} 组',names[k],len(part)*4,f'{t[10]:.2%}',f'{t[2]:.2%}',f'{t[0]:.4f}'])
        sections=table(['种子顺序','策略','半庄','前二率 ↑','四位率 ↓','平均顺位 ↓'],split)
        extra=f"""<h2>按种子顺序分成两半复核</h2>{sections}
<p>原生参照为前二率 50%、四位率 25%、平均顺位 2.5。两半均沿用完全相同的策略，未根据分组结果调参。</p>
<p>组合组有 {int(means[idx,15])} 次由顺位目标改选，{int(means[idx,16])} 次由档案偏好改选。每次只记一个来源。</p>
<p>档案取决于实验运行时的版本。旧版可能混合辅助选择与导入牌谱，新版只使用自主练习。历史实验无法追溯逐手操作来源。</p>"""
    elif 'personal4' in names:
        explain+=' 打点优先偏留宝牌、役牌对子和染手材料。领先保位在南场领先至少 4,000 点或东场领先至少 10,000 点时偏向低风险牌。个人偏好读取本机四麻练习档案，结合手形和已有弃牌选择。没有把模拟结果写回档案。'
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>雀研室 · 四麻风格对照</title>
<style>body{{background:#101b22;color:#e8efee;font:16px/1.7 "Microsoft YaHei UI",sans-serif}}
main{{max-width:1120px;margin:auto;padding:3vw}}p{{color:#b2cacb}}h2{{margin:32px 0 10px;font-size:20px}}
div{{overflow:auto;border-radius:12px;background:#182a33}}table{{border-collapse:collapse;width:100%;white-space:nowrap}}
th,td{{padding:12px;text-align:right;border-bottom:1px solid #2d4049;font-variant-numeric:tabular-nums}}
th,small{{color:#70e0c3}}td:first-child,th:first-child{{text-align:left}}tr:hover{{background:#23414b}}
aside{{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(330px,100%),1fr))}}
section{{padding:16px 24px;background:#182a33;border-radius:12px;color:#b2cacb}}
strong{{display:block;color:#ffdc96;font-size:30px}}b{{color:#ffdc96}}</style><main><small>雀研室　/　四麻半庄　/　离线配对实验</small>
<h1>{title}</h1>
<p>{len(x)} 组牌山 · {len(x)*(1+4*(len(names)-1)):,} 场模拟半庄 · 每种候选策略 {n} 场。每组含一桌全原生，其余策略各四桌，每桌只替换一席。原生桌统计全部座位，平均顺位固定为 2.5。</p>
{highlights}<h2>整场结果</h2>{primary}
<p>场均净点以 25,000 点为起点。和牌率与放铳率按小局计算。同一牌山首次分歧前复用模拟，分歧后独立打完。</p>
<h2>同一牌山、同一座位的终局变化</h2>{flow_table}
<p>以当前离线策略的最终名次为对照。例如“摆脱第四”指当前策略最终第四，而候选策略最终排到前三。各项可能重叠。</p>
<h2>配对差距</h2>{diff}
<p>差值为策略减去对照。方括号为按牌山整组重采样 10,000 次的 95% 区间，未作多重比较校正。平均顺位和四位率越低越好。跨过零的差距尚不能说明有稳定提升。</p>
{extra}<h2>风格改变了多少选择</h2>{acts}
<p>当前离线策略沿用四麻自适应攻守和末局保一。候选风格只比较分差不超过 0.22、打后向听相同的普通弃牌，保留已有策略改选。听牌、立直、鸣牌及和牌不变。</p>
<p>{explain}</p>
<p>本报告衡量对三个原生 Mortal 对手的模拟成绩。没有接入在线对局或使用 MAKA 评分。</p></main></html>"""


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('input',type=Path)
    parser.add_argument('output',type=Path)
    variants=parser.add_mutually_exclusive_group()
    variants.add_argument('--placement',action='store_true')
    variants.add_argument('--supplement',type=Path)
    variants.add_argument('--blend',action='store_true')
    variants.add_argument('--retest',action='store_true')
    args=parser.parse_args()
    names={'raw':NAMES['raw'],'lead':NAMES['lead'],'rank4':'保二争一 · 避四'} if args.placement else NAMES
    if args.supplement:
        names={**NAMES,'rank4':'保二争一 · 避四'}
    if args.blend:
        names=BLENDED
    if args.retest:
        names=RETEST
    data=read(args.input,names,args.supplement)
    args.output.write_text(report(data,names),encoding='utf8')
    print(len(data),'组',len(data)*(1+4*(len(names)-1)),'场')
