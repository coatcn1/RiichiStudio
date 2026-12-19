"""末局首位的合法弃牌比较。只使用本家观察，风险分不表示确定的打点或概率。"""
from analysis_board import efficiency
from engine import label
from sanma_policy import public_tiles


def leading(t):
    n=len(t.scores)
    return (n in (3,4) and t.length in (n,2*n) and t.left==0
            and t.order(t.scores)[0]==t.seat)


def priority(other):
    # 直击的两家分数同时变化，第三家也可能在本家失分后反超。
    drop=lambda key: other[key]['放铳后名次']>1
    weight=(2.2 if drop('参考情景') else 1.7 if drop('再多两番')
            else 1.25 if drop('满贯情景') else .7)
    return round(weight+.6*other['庄家']+.35*(other['威胁']=='立直'),2)


def preserve(t,p,d,view,scores,base,moves=None):
    if not leading(t):
        return base
    rivals=view['对手']
    weights={side:priority(v) for side,v in rivals.items()}
    view.update(目标='末局保一',保一权重=weights)
    if (d.locked or d.depth<=0 or 1 not in p.options or set(p.options)&{8,9}
            or p.last=='ChiPengGang' or not rivals or not scores or base not in scores):
        return base
    best=max(scores.values())
    # 只在原模型的相近候选中挑选。不拆听，不退向听，不干预吃碰、立直与和牌。
    cap=.75 if d.stage else .32
    allowed={x for x,q in scores.items() if best-q<=cap}
    if base not in allowed or len(allowed)<2:
        return base
    if moves is None:
        moves=efficiency(p.names,public_tiles(p),p.players)
    choices={x:k for x,s,k,_ in moves if x in allowed and s==d.depth and k>0}
    if base not in choices:
        return base
    def risk(x):
        values=[weights[side]*o['危险度'][x] for side,o in rivals.items()]
        peak=max(values)
        return peak+.20*(sum(values)-peak)
    initial=risk(base)
    draws=choices[base]
    chosen,gain=base,0
    for x,k in choices.items():
        if x==base or k<draws*(.75 if d.stage else .9):
            continue
        # 不为其他家的轻微风险放弃对已显露威胁者的现物。
        if any(o['威胁'] not in ('','终盘') and not o['危险度'][base] and o['危险度'][x]
               for o in rivals.values()):
            continue
        saved=initial-risk(x)
        speed=(k-draws)/max(5,draws)
        if saved<12 and (speed<.2 or saved<0 or k-draws<2):
            continue
        benefit=saved+min(.5,speed)*38-20*max(0,scores[base]-scores[x])
        if benefit>gain:
            chosen,gain=x,benefit
    if chosen!=base:
        why='同向听避险' if risk(chosen)<=initial-12 else '同向听抢和'
        # 既有整场攻守可能已改选一次，复盘时将两个阶段的建议与评分分开。
        if '建议' in view:
            view['保一前建议']={k:view.pop(k) for k in ('建议','向听','进张','代价分') if k in view}
        view.update(判定=why,建议='打'+label(chosen),向听=d.depth,进张=choices[chosen],
                    保一比较=dict(原牌=base,改打=chosen,原进张=draws,进张=choices[chosen],
                    原风险分=round(initial,1),风险分=round(risk(chosen),1)))
    return chosen
