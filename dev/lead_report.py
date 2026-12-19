"""按整组种子重采样，保留轮座和同牌山分支之间的相关性。"""
from pathlib import Path
from html import escape
from collections import Counter
import json,sys
import numpy as np

ROOT=Path(__file__).resolve().parent
VERSIONS=('raw','adapt','lead')
NAMES=('全原生桌（四席）','上一版','末局保一')
METRICS=('一位率','四位率','平均顺位','末局守一率')


def read(path):
    data={}
    for line in path.read_text('utf8').splitlines(keepends=True):
        if not line.endswith('\n'):
            continue
        rows=json.loads(line)
        seed=rows[0]['seed']
        assert seed not in data and len(rows)==9
        by={}
        for row in rows:
            s=row['seats']
            assert seed==row['seed'] and row['hands']>0
            assert sorted(x['rank'] for x in s)==[1,2,3,4]
            changed=[(i,x['name']) for i,x in enumerate(s) if x['name']!='raw']
            assert len(changed)<=1
            key=changed[0] if changed else None
            assert key not in by
            by[key]=row
        paired=[]
        for i in range(4):
            old,new=by[i,'adapt'],by[i,'lead']
            assert old['leader']==new['leader']
            if not new['seats'][i].get('leaderChanges',0):
                assert [s['net'] for s in old['seats']]==[s['net'] for s in new['seats']]
                assert old['hands']==new['hands']
            paired.append([(g['seats'][i],g['leader']==i) for g in (by[None],old,new)])
        data[seed]=paired
    return dict(sorted(data.items()))


def summarize(data):
    grouped=[]
    for seats in data.values():
        def measures(s,led):
            r=s['rank']
            return (r==1,r==4,r,led and r==1,led,s['net'],s.get('leaderChanges',0))
        grouped.append([[measures(s,led) for s,led in row] for row in seats])
    return np.array(grouped,dtype=float)


def metrics(x):
    size=x.shape[-3]*4
    totals=x.sum(axis=-3)
    return np.concatenate((totals[...,:3]/size,totals[...,3:4]/np.maximum(1,totals[...,4:5])),axis=-1)


def intervals(a):
    rng=np.random.default_rng(86171)
    samples=[]
    for _ in range(100):
        ids=rng.integers(0,len(a),size=(100,len(a)))
        scores=metrics(a[ids])
        samples.append(scores[:,2:3]-scores[:,:2])
    return np.quantile(np.concatenate(samples),[.025,.975],axis=0)


def table(headers,body):
    head=''.join('<th>'+escape(h)+'</th>' for h in headers)
    rows=''.join('<tr>'+''.join('<td>'+escape(str(x))+'</td>' for x in r)+'</tr>' for r in body)
    return '<div><table><thead><tr>'+head+'</tr></thead><tbody>'+rows+'</tbody></table></div>'


def delta(i,d):
    return f'{d:+.5f}' if i==2 else f'{100*d:+.3f} pp'


def paired_check(differences):
    # 每次把一个种子的四个座位整体交换版本。仅对新旧版分母一致的四个指标计算。
    counts=Counter({0:1})
    for value in differences:
        if value:
            new=Counter()
            for k,n in counts.items():
                new[k+value]+=n
                new[k-value]+=n
            counts=new
    bound=abs(sum(differences))
    return sum(n for k,n in counts.items() if abs(k)>=bound)/sum(counts.values())


def report(data):
    games=summarize(data)
    a=games.sum(axis=1)
    totals=a.sum(axis=0)
    values=metrics(a)
    ci=intervals(a)
    lines=[]
    for name,x,v in zip(NAMES,totals,values):
        lines.append([name,f'{v[0]:.3%} ({int(x[0])})',f'{v[1]:.3%} ({int(x[1])})',
                      f'{v[2]:.5f}',f'{v[3]:.2%} ({int(x[3])}/{int(x[4])})',f'{x[5]/(len(a)*4):+.0f}'])
    print(*lines,sep='\n')
    html=table(['同一目标座位',*METRICS,'场均净点'],lines)
    changes=[]
    for j in (1,0):
        for i,key in enumerate(METRICS):
            lo,hi=ci[:,j,i]
            if j==0 and i==3:
                continue
            diff=values[2,i]-values[j,i]
            prob=paired_check(a[:,2,i]-a[:,1,i]) if j==1 else None
            result='未分出高低' if lo<=0<=hi or prob is not None and prob>=.05 else '改善' if (diff>0)==(i in (0,3)) else '下降'
            span=delta(i,lo)+' 至 '+delta(i,hi)
            if lo==hi==0:
                span='未观察到组间差值波动'
                result='样本内持平'
            changes.append(['相对'+NAMES[j],key,delta(i,diff),span,'—' if prob is None else f'{prob:.4f}',result])
    print(*changes,sep='\n')
    html+='<h2>差值与不确定性</h2>'+table(['新版对照','指标','变化','95% 区间','双侧 p 值','判断'],changes)
    html+='<p>pp 表示百分点。一位率和守一率越高越好，四位率和平均顺位越低越好。按整组种子做 10,000 次配对自助抽样，同一组的四个座次与不同版本始终一起抽取。区间包含 0 时，样本不足以确认稳定改善或退步。</p>'
    old,new=games[:,:,1,2],games[:,:,2,2]
    gains=int(np.sum((old!=1)&(new==1)))
    losses=int(np.sum((old==1)&(new!=1)))
    html+=f'<p>只有 {gains+losses} 场第一名归属发生变化，新版多赢 {gains} 场、少赢 {losses} 场。样本稀疏，另按整组种子交换新旧标签，精确计算双侧 p 值。区间与配对检验任一未通过时，保留不确定结论。各指标均为单项比较，未做多重校正。</p>'
    changed=games[:,:,2,6]
    led=games[:,:,2,4].astype(bool)
    saved=np.sum(led & (old>1) & (new==1))
    lost=np.sum(led & (old==1) & (new>1))
    text=(f'在 {np.count_nonzero(changed)} 场里实际改打了 {int(changed.sum())} 次。'
          f'较上一版顺位提升 {(old>new).sum()} 场，下降 {(old<new).sum()} 场，持平 {(old==new).sum()} 场。'
          f'首次进入南四局时领先的配对中，新版额外守住 {saved} 场，也丢掉 {lost} 场原本守住的第一。')
    print(text)
    html+='<h2>实际改选与最终顺位</h2><p>'+text+'</p>'
    html+=table(['旧版 → 新版','第一','第二','第三','第四'],
                [[str(i)+' 位']+[np.sum((old==i)&(new==j)) for j in range(1,5)] for i in range(1,5)])
    blocks=[]
    for i in range(0,len(a),256):
        chunk=a[i:i+256]
        m=metrics(chunk)
        blocks.append([str(list(data)[i])+' – '+str(list(data)[i+len(chunk)-1]),len(chunk)*4,
                       *[delta(k,v) for k,v in enumerate(m[2]-m[1])]])
    print(*blocks,sep='\n')
    html+='<h2>分批复核 · 新版减上一版</h2>'+table(['种子','每版场数',*METRICS],blocks)
    html+='<h2>试验口径</h2><p>每个种子由原生 Mortal-S42 对打一次，再轮换四个起始座位，分别让上一版和新版对阵三个原生对手。行动一致时共用模拟，出现分歧后复制引擎继续打完。全原生桌取四席均值，25%、25%、2.5 是赛制定义的参考线。不同版本的多场结算并非相互独立。</p>'
    html+='<p>守一率只统计首次进入南四局时排名第一的座位，按初始座次处理同点，后续连庄、延长计入终局结算。提前结束的半庄仍计入前三项指标。全原生桌与改版可能在南四局前已有不同走势，守一率只对比新旧两版。单个种子在不同座次的分支中可能有不同领先者。</p>'
    return html


def three(path):
    paired=[]
    for seed,line in enumerate(path.read_text('utf8').splitlines(),173000):
        rows=json.loads(line)
        assert len(rows)==6 and all(r['seed']==seed for r in rows)
        for i in range(3):
            old,new=(next(g for g in rows if g['seats'][i]['name']==name) for name in ('final','lead'))
            assert old['leader']==new['leader']
            paired.append((old['leader']==i,old['seats'][i],new['seats'][i]))
    size=len(paired)
    assert size==192
    body=[]
    for j,name in enumerate(('上一版','末局保一'),1):
        ranks=[p[j]['rank'] for p in paired]
        led=[p[j]['rank'] for p in paired if p[0]]
        body.append([name,size,f'{ranks.count(1)/size:.2%}',f'{ranks.count(3)/size:.2%}',
                     f'{sum(ranks)/size:.4f}',f'{led.count(1)}/{len(led)}'])
    changed=sum(bool(p[2].get('leaderChanges')) for p in paired)
    better=sum(p[1]['rank']>p[2]['rank'] for p in paired)
    worse=sum(p[1]['rank']<p[2]['rank'] for p in paired)
    print('三麻',body,changed,better,worse)
    return ('<h2>附录 · 三麻半庄</h2>'+table(['策略','场数','一位率','三位率','平均顺位','末局守一'],body)
            +f'<p>64 组独立种子轮换三席，每版各 192 场，均对阵两家原生三麻模型。{changed} 场发生改选，'
            +f'{better} 场顺位提高，{worse} 场顺位降低。三麻仅作小样本复核，不并入四麻统计。</p>')


if __name__=='__main__':
    data=read(ROOT/'lead-161.jsonl')
    body=report(data)
    if '--partial' not in sys.argv:
        assert list(data)==list(range(161000,161768))
        doc="""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>雀研室 · 末局保一对照</title><style>
body{margin:40px auto;padding:0 22px;max-width:1030px;background:#111c27;color:#e2e9f4;font:16px/1.7 "Microsoft YaHei",sans-serif}
h1,h2{color:#72ddbc;margin-bottom:10px}h2{font-size:20px;margin-top:34px}
div{overflow-x:auto}table{width:100%;border-collapse:collapse;white-space:nowrap;background:#192936;font-variant-numeric:tabular-nums}
td,th{padding:11px;text-align:right;border-bottom:1px solid #334755}td:first-child,th:first-child{text-align:left}
th{color:#9ec1db}p{color:#bbcddd}tr:hover{background:#223e49}
</style><h1>末局保一 · 四麻半庄</h1><p>768 组新种子　每版 3,072 场　全原生参考桌 768 场　仅离线</p>"""
        body+=three(ROOT/'lead-three-173.jsonl')
        (ROOT/'lead-report.html').write_text(doc+body+'</html>',encoding='utf8')
