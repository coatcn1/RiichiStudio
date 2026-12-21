"""只对已经冻结的离线选择核对荣和机会与听牌。结果仅用于本地报告，不传回选牌。"""
from collections import Counter, defaultdict
import json

import numpy as np

from engine import Act, PlayerState, visible
from konten_branches import find_action, restore, same_event
from konten_exam import key, NAMES


def _follow(seat, env, obs, plan):
    # 选择及宣言牌由先前的自家视角实验冻结。这里只向规则引擎提交锁定的那一手。
    table=env.clone()
    move=plan[0],plan[1],tuple(plan[2])
    o=obs[seat]
    act=next((a for a in o.legal_actions() if key(a)==move),None)
    if act is None or move[0] not in range(38):
        raise ValueError('首步无法还原为弃牌')
    start=len(env.mjai_log)
    seen=table.step({seat:act})
    if move[0]==37:
        event=dict(type='dahai',actor=seat,pai=plan[3],tsumogiri=plan[4])
        o=seen[seat]
        discard=find_action(event,o.legal_actions(),o.drawn_tile)
        if discard is None:
            raise ValueError('宣言牌在还原局面不合法')
        seen=table.step({seat:discard})
    after=table.mjai_log[start:start+1+int(move[0]==37)]
    if ([e['type'] for e in after]!=(['reach','dahai'] if move[0]==37 else ['dahai'])
            or any(e['actor']!=seat for e in after)):
        raise ValueError('弃牌序列错位')
    offered={i for i,o in seen.items() if any(a.action_type==Act.Ron for a in o.legal_actions())}
    return after,offered


def _independent(prefix,after,seat):
    # 独立地让每一席从自己的可见历史判断能否荣和，包括同巡振听和立直振听。
    winners=set()
    tenpai=None
    for i in range(4):
        state=PlayerState(i)
        for e in (*prefix,*after):
            reaction=state.update(json.dumps(visible(e,i),separators=(',',':')))
        if i==seat:
            tenpai=state.shanten==0
        elif reaction.can_ron_agari:
            winners.add(i)
    return winners,tenpai


def _actual(tail,seat,after):
    if len(tail)<len(after) or not all(same_event(e,f) for e,f in zip(tail,after)):
        raise ValueError('续打实战首步与归档不一致')
    won=set()
    for e in tail[len(after):]:
        if e['type']=='reach_accepted':
            continue
        if e['type']!='hora' or e['target']!=seat or e['actor']==seat:
            break
        won.add(e['actor'])
    return won


def check(rec,prefix,tail,row,*,restored=None):
    seat=rec['view']['seat']
    if (rec['k']=='call' or prefix[-1]['type'] not in ('chi','pon','tsumo')
            or prefix[-1]['actor']!=seat):
        raise ValueError('只复核本座弃牌与立直宣言牌')
    if (row['game'],row['hand'],row['step'])!=(rec['game'],rec['hand'],rec['step']):
        raise ValueError('首步和复核牌谱位置未对齐')
    if restored is None:
        env,obs,_=restore(prefix,seat,4711)
    else:
        env,obs=restored
    cache={}
    moves={}
    verified=True
    for name in NAMES:
        plan=row['plans'][name]
        code=json.dumps(plan)
        if code not in cache:
            after,winners=_follow(seat,env,obs,plan)
            independent,tenpai=_independent(prefix,after,seat)
            verified&=winners==independent
            cache[code]=(after,winners,independent,tenpai)
        after,winners,independent,tenpai=cache[code]
        moves[name]=(bool(winners),tenpai)
        if name=='human':
            actual=_actual(tail,seat,after)
            missed=not actual.issubset(winners & independent)
            verified&=not missed
    return dict(cluster=row['cluster'],moves=moves,verified=verified,missed=missed,actual=bool(actual),
                threat=any(e['type']=='reach_accepted' and e['actor']!=seat for e in prefix),
                change=row['change'])


def results(items):
    def block(rows):
        if not rows:
            return None
        delta=defaultdict(Counter)
        total={name:Counter() for name in NAMES}
        for r in rows:
            human,ready=r['moves']['human']
            unit=delta[r['cluster']]
            unit['n']+=1
            for name in NAMES:
                ron,tenpai=r['moves'][name]
                total[name].update(ron=int(ron),tenpai=int(tenpai),new=int(ron and not human),
                                   avoided=int(not ron and human))
                if name=='style':
                    unit['ron']+=int(ron)-int(human)
                    unit['tenpai']+=int(tenpai)-int(ready)
        x=np.array([[s['ron'],s['tenpai'],s['n']] for s in delta.values()])
        bands=None
        if len(x)>1:
            rng=np.random.default_rng(4521)
            sums=x[rng.integers(len(x),size=(10000,len(x)))].sum(axis=1)
            bands=np.quantile(sums[:,:2]/sums[:,2:],[.025,.975],axis=0).tolist()
        return dict(n=len(rows),clusters=len(x),total=total,bands=bands,actual=sum(r['actual'] for r in rows))
    available=[r for r in items if r['verified']]
    return dict(checked=len(items),excluded=len(items)-len(available),
                real=sum(i['actual'] for i in items),missed=sum(i['missed'] for i in items),
                all=block(available),threat=block([r for r in available if r['threat']]),
                changed=block([r for r in available if r['change']]))
