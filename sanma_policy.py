"""三麻独立编码器，合法动作由牌桌记录与模型掩码共同确定。"""
import json
from collections import Counter
import numpy as np
from engine import TILES,session,visible,normal,label

ACTIONS=('立直','碰','杠','拔北','和牌','九种九牌','跳过')


def winds(pos):
    _,wind,dealer,_=pos.group
    return str((pos.seat-dealer)%3+1)+'z',str(wind+1)+'z'


def yakuhai(seat=None,round_wind=None):
    return Counter(t for t in ('5z','6z','7z',seat,round_wind) if t)


def public_tiles(pos):
    return [t for row in pos.rivers for t in row]+list(pos.doras)+[
        t for row in pos.melds for group in row for t in group]


def action_name(i):
    return '打'+label(TILES[i]) if i<37 else ACTIONS[i-37]


def chasing(scores,seat):
    return bool(scores and scores[seat]==min(scores) and sorted(scores)[1]-scores[seat]>=8000)


def adjust(names,visible,moves,values,roles,behind,threats,votes,trace=None,*,dora=(),melds=()):
    """只在同向听比较代价。役牌按还能摸到、碰到的张数计价，死对不加分。"""
    have=Counter(map(normal,names))
    seen=have+Counter(map(normal,visible))
    pair_cost={}
    policy={}
    value_cost={}
    exposed=[t for group in melds if len(group)>=3 for t in group]
    suits=Counter(t[1] for t in [*names,*exposed] if not t.endswith('z'))
    main=suits.most_common(1)[0][0] if suits else ''
    flush=(main in ('p','s') and suits[main]>=7 and sum(suits.values())-suits[main]<=2
           and all(t.endswith('z') or t[1]==main for t in exposed))
    # 国士需要保留全部幺九，役牌对子本身不再有鸣牌价值。
    from analysis_board import ORPHANS,exhausted_orphans
    unique=sum(have[TILES[i]]>0 for i in ORPHANS)
    orphans=(unique>=10 and all(have[TILES[i]] for i in exhausted_orphans(names,visible)))
    for t,d,_,_ in moves:
        if not t:
            continue
        remaining=max(0,4-seen[t])
        if not orphans and roles[t] and have[t]==2 and remaining:
            scale=1+.5*(roles[t]-1)+.5*behind
            pair_cost[t]=remaining*scale*(1 if threats or d<=0 else 2)
        elif not orphans and roles[t] and have[t]==1 and remaining>=2 and d>=2 and not threats:
            pair_cost[t]=.5*(remaining-1)*roles[t]
        if not threats and not orphans:
            protected=(dora.count(normal(t))+int(t.startswith('0')))*(2 if behind else 0)
            if flush and d>0 and t[1] in (main,'z') and (not t.endswith('z') or have[t]>=2 or remaining>=2):
                protected+=2 if behind else 1
            if protected:
                value_cost[t]=protected
        i=TILES.index(t)
        if i in votes:
            policy[t]=max(-1.5,min(1.5,votes[i]))
        values[t]=values.get(t,0)+policy.get(t,0)-pair_cost.get(t,0)-value_cost.get(t,0)
    if trace is not None:
        trace.update(役牌保留代价=pair_cost,三麻策略修正=policy,末位追分=behind,
                     打点保留代价=value_cost,染手倾向=main if flush and not orphans else '')
    return values


def pon_reason(pos,called,votes=None):
    """比较碰牌后必须再弃一张的牌形。保留门清听牌、近听国士和七对子的选择。"""
    from analysis_board import efficiency
    if not called or pos.riichi or pos.names.count(called)<2:
        return ''
    seat,wind=winds(pos)
    role=yakuhai(seat,wind)[called]
    if not role:
        return ''
    before=efficiency(pos.names,public_tiles(pos),3)
    rest=list(pos.names)
    rest.remove(called)
    rest.remove(called)
    after=efficiency(rest,public_tiles(pos)+[called,called],3)
    if not before or not after:
        return ''
    prior=before[0][1]
    best=next((s for t,s,n,_ in after if t!=called and n),None)
    if best is None or best>prior or prior<=0:
        return ''
    if best==prior and (prior<=1 or (votes and votes.get(43,0)>votes.get(38,0)+.6)):
        return ''
    reason='连风' if role==2 else '自风' if called==seat else '场风' if called==wind else '三元牌'
    return reason+label(called)+(' · 降向听' if best<prior else ' · 确保有役')


def predict(pos,trace=None):
    if not pos.options or pos.players!=3:
        return {}
    try:
        from libriichi3p.state import PlayerState
        state=PlayerState(pos.seat)
        # 复盘记录可能有其他家的手牌，送入编码器前一律按本家视角过滤。
        for event in pos.events:
            state.update(json.dumps(visible(event,pos.seat),separators=(',',':')))
        obs,mask=state.encode_obs(4,False)
        if obs.shape!=(775,34) or mask.shape!=(44,) or not mask.any():
            raise ValueError('三麻编码不匹配')
        q=session('Mortal-3p').run(None,{'obs':obs[None]})[0][0]
        if q.shape!=(44,) or not np.isfinite(q[mask]).all():
            raise ValueError('三麻分数异常')
        ops=pos.options
        allowed={37:7 in ops,38:3 in ops,39:any(x in ops for x in (4,5,6)),
                 40:11 in ops,41:8 in ops or 9 in ops,42:10 in ops,43:1 not in ops}
        legal=[int(i) for i in np.flatnonzero(mask) if
               (1 in ops and TILES[i] in pos.names if i<37 else allowed[i])]
        scores={i:float(q[i]) for i in sorted(legal,key=lambda k:-q[k])}
        if not scores:
            raise ValueError('合法选项不匹配')
        if trace is not None:
            trace['三麻Mortal']=[(action_name(i),round(v,5)) for i,v in scores.items()]
        return scores
    except BaseException as exc:
        if not isinstance(exc,Exception) and type(exc).__name__!='PanicException':
            raise
        if trace is not None:
            trace['三麻模型回退']=type(exc).__name__
        return {}
