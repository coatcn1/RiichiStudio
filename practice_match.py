"""离线练习和批量对战共用，只根据该座位的公开观察调整合法弃牌。"""
from engine import Act,code,from_mjai,normal
from defense import assess,practice_order
from network_round import Position
from network_auto import Plan
from placement import Table,choose
from match_strategy import outlook,advise,summary
from sanma_policy import public_tiles
from lead_policy import leading,preserve


def four_limit(table,defense):
    """四麻对照用的分差上限，仅比较同一帧内两种弃牌的模型分数。"""
    if len(table.scores)!=4 or defense.locked or defense.depth<0:
        return None
    rank=table.order(table.scores).index(table.seat)+1
    # 听牌时保留模型对振听、役种和待牌的判断。末局有具体升位需求时才允许近似等价的换听。
    if not defense.depth:
        return .25 if table.left==0 and rank>1 and not defense.stage else None
    if not defense.stage:
        return .75 if table.left==0 and rank>=3 else .35
    if defense.depth==1 and (rank==4 or table.wind>=1 and rank>1):
        return .35
    if rank<=2 and defense.depth>=2 and defense.stage>=2:
        return 1.25
    return .75


def situation(o,kita,events,length):
    n=len(o.scores)
    seat=o.player_id
    table=Table(tuple(o.scores),seat,o.oya,o.round_wind,o.honba,o.riichi_sticks,length)
    melds=[]
    taken=set()
    for i,groups in enumerate(o.melds):
        gs=[]
        for g in groups:
            taken.update(g.tiles)
            gs.append(tuple(map(code,g.tiles)))
        if n==3:
            gs.extend((code(t),) for t in kita[i])
        melds.append(tuple(gs))
    rivers=tuple(tuple(code(t) for t in pile if t not in taken) for pile in o.discards)
    reached=tuple(i for i,flag in enumerate(o.riichi_declared) if flag)
    pos=Position((1,table.wind,table.dealer,table.honba),0,seat,tuple(map(code,o.hand)),None,
                 rivers,tuple(melds),reached,tuple(map(code,o.dora_indicators)),(),(1,),'DealTile')
    history={i:set(map(normal,map(code,pile))) for i,pile in enumerate(o.discards)}
    accepted=set()
    for event in events:
        if event['type']=='reach_accepted':
            accepted.add(event['actor'])
        if event['type']=='dahai':
            for i in accepted:
                history[i].add(normal(from_mjai(event['pai'])))
    return pos,table,history


def order(o,kita,events,length,ranking,variant=None,show=False,*,use_scores=True,trace=None):
    if not ranking:
        return ranking,None,''
    p,t,h=situation(o,kita,events,length)
    try_dora=variant=='dora'
    protect=variant in (None,'lead','dora') and leading(t)
    if variant in (None,'lead','dora'):
        # 分差门槛只在四麻半庄验证过。其他局制与缺少模型分数的备用路径保留原策略。
        variant='adapt' if p.players==4 and length==8 and use_scores else 'final'
    seat=p.seat
    d=assess(p.names,dict(enumerate(p.rivers)),p.riichi,p.doras,p.players,
             melds=dict(enumerate(p.melds)),scores=t.scores,seat=seat,dealer=t.dealer,
             historical=h,locked=seat in p.riichi,all_seats=variant!='old')
    discards=[code(a.tile) for a,_ in ranking if a.action_type==Act.Discard]
    top=ranking[0][0].action_type
    initial=ranking
    def prefer(tile):
        return sorted(ranking,key=lambda a:not(a[0].action_type==Act.Discard and code(a[0].tile)==tile))
    def finish(result,plan=None):
        if (protect and use_scores and top==Act.Discard and result[0][0].action_type==Act.Discard
                and not (events and events[-1]['type'] in ('chi','pon','reach'))):
            values={code(a.tile):q for a,q in initial if a.action_type==Act.Discard and q is not None}
            base=code(result[0][0].tile)
            target=preserve(t,p,d,view,values,base)
            if trace is not None:
                trace.update(leader=True,override=target!=base)
                if show:
                    trace['outlook']=view
            if target!=base:
                result=prefer(target)
                plan=Plan(1,(1,),target)
        return result,d,summary(view,plan) if show and view else ''
    view=outlook(t,p,d) if protect or show and variant!='old' else None
    if variant in ('route','routewide','adapt'):
        from four_route import goal,choose_route,adaptive_goal
        river=tuple(map(code,o.discards[seat]))
        route=adaptive_goal(t,p,river,d.depth) if variant=='adapt' else goal(t,len(river),d.depth)
        if view:
            view['目标']=('兼顾防守 · ' if d.stage else '')+route.mode+' · '+route.reason
        if not d.stage:
            if (d.locked or top!=Act.Discard or len(set(discards))<2 or not use_scores
                    or events and events[-1]['type'] in ('chi','pon','reach')):
                return finish(ranking)
            scores={code(a.tile):q for a,q in ranking if a.action_type==Act.Discard and q is not None}
            tile=choose_route(t,p,d,route,scores,discards[0],river,variant=='routewide',variant=='adapt')
            if try_dora:
                from four_route import early_dora
                tile=early_dora(t,p,d,route,scores,tile,river,trace)
            if trace is not None:
                trace['mode']=route.mode
            return finish(prefer(tile) if tile!=discards[0] else ranking,Plan(1,(1,),tile))
        variant='pace'
    if d.locked or len(ranking)==1:
        return finish(ranking)
    original=ranking
    if variant=='pace':
        limit=four_limit(t,d)
        if (limit is None or top!=Act.Discard or not use_scores or
                events and events[-1]['type'] in ('chi','pon','reach')):
            return finish(original)
    # 引擎把立直声明与后续打牌分为两步，不能在第二步另选不合法的牌。
    if variant!='guard' and not d.stage and t.left in (0,1) and top==Act.Discard and len(set(discards))>1:
        tile=choose(t,p.names,p.melds[seat],p.doras,public_tiles(p),[code(x) for x in o.discards[seat]],
                    discards,discards[0])
        if tile!=discards[0]:
            ranking=prefer(tile)
    if variant=='old':
        return finish(practice_order(d,ranking,p.names))
    if variant=='goal' or top!=Act.Discard or len(set(discards))<2:
        return finish(ranking)
    if events and events[-1]['type'] in ('chi','pon','reach'):
        return finish(ranking)
    if not view:
        view=outlook(t,p,d)
    base=Plan(1,(1,),code(ranking[0][0].tile))
    forbidden=set(p.names)-set(discards)
    action={'ops':[dict(seat=seat,types=[1],combinations=[list(forbidden)])]} if forbidden else {}
    scores=None
    if use_scores and (variant=='tuned' or variant=='final' and p.players==3):
        scores={code(a.tile):q for a,q in ranking if a.action_type==Act.Discard and q is not None}
    selected=advise(p,action,d,base,view,scores=scores,protect_safe=variant in ('final','guard','pace'))
    if selected.tile!=base.tile and selected.tile in discards:
        ranking=prefer(selected.tile)
    # 两类修正都必须与最初模型动作比较，不能只约束第二次改选。
    if variant=='pace' and original[0][0]!=ranking[0][0]:
        first,other=original[0][1],ranking[0][1]
        if first is None or other is None or first-other>limit:
            view['判定']='保留四麻模型首选'
            return finish(original,Plan(1,(1,),discards[0]))
    return finish(ranking,selected)
