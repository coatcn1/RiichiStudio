"""按当前公开分数模拟各家支付后的顺位，不读取未来摸牌或对手暗牌。"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from mahjong.hand_calculating.hand import HandCalculator
from mahjong.hand_calculating.hand_config import HandConfig,OptionalRules
from mahjong.hand_calculating.scores import ScoresCalculator
from mahjong.meld import Meld
from analysis_board import efficiency
from engine import Act,code,index,normal
from hand import dora_of


@dataclass(frozen=True)
class Table:
    scores:tuple
    seat:int
    dealer:int
    wind:int
    honba:int
    sticks:int
    length:int

    @property
    def left(self):
        if not self.length:
            return None
        return max(0,self.length-self.wind*len(self.scores)-self.dealer-1)

    def order(self,scores):
        # 原始座位越靠前，同点时顺位越高。
        return sorted(range(len(scores)),key=lambda s:(-scores[s],s))

    def config(self,tsumo,reach=False,nuki=0):
        n=len(self.scores)
        return HandConfig(player_wind=27+(self.seat-self.dealer)%n,round_wind=27+self.wind,
                          is_tsumo=tsumo,is_riichi=reach,tsumi_number=self.honba,
                          kyoutaku_number=self.sticks,num_nuki_dora=nuki,
                          options=OptionalRules(has_open_tanyao=True,has_aka_dora=True,is_three_player=n==3))

    def outcome(self,cost,payer):
        scores=list(self.scores)
        scores[self.seat]+=1000*self.sticks
        for i in range(len(scores)):
            if i==self.seat or payer is not None and i!=payer:
                continue
            key='main' if payer is not None or i==self.dealer or self.seat==self.dealer else 'additional'
            pay=cost[key]+cost[key+'_bonus']
            scores[i]-=pay
            scores[self.seat]+=pay
        return self.order(scores).index(self.seat)+1,scores[self.seat]-self.scores[self.seat]


def network_table(pos,record):
    start=pos.events[0]
    scores=list(start['scores'])
    sticks=start.get('kyotaku',0)
    for e in pos.events:
        if e['type']=='reach_accepted':
            scores[e['actor']]-=1000
            sticks+=1
    mode=(record.get('room') or {}).get('mode')
    n=pos.players
    if n==3 and mode in (11,12,13):
        mode-=10
    length={1:n,2:2*n,3:1}.get(mode,0) if type(mode) is int else 0
    _,wind,dealer,honba=pos.group
    return Table(tuple(scores),pos.seat,dealer,wind,honba,sticks,length)


@lru_cache(maxsize=512)
def forecast(table):
    n=len(table.scores)
    order=table.order(table.scores)
    rank=order.index(table.seat)+1
    rival=order[rank-2] if rank>1 else order[1]
    gap=abs(table.scores[rival]-table.scores[table.seat])
    rows=[]
    for han,fu in ((1,30),(2,30),(3,30),(3,40),(4,30),(5,30),(6,30),(8,30),(11,30),(13,30)):
        ron=ScoresCalculator.calculate_scores(han,fu,table.config(False))
        tsumo=ScoresCalculator.calculate_scores(han,fu,table.config(True))
        ranks=[table.outcome(ron,i)[0] if i!=table.seat else None for i in range(n)]
        tr,gain=table.outcome(tsumo,None)
        rows.append(dict(荣和基本点=ron['main'],各家放铳后名次=ranks,自摸得点=gain,自摸后名次=tr))
    def threshold(test):
        return next((r['荣和基本点'] for r in rows if test(r)),None)
    direct=threshold(lambda r:r['各家放铳后名次'][rival]<rank)
    any_ron=threshold(lambda r:max(v for v in r['各家放铳后名次'] if v)<rank)
    tsumo=threshold(lambda r:r['自摸后名次']<rank)
    left=table.left
    if left is None:
        goal='局长未知'
    elif left>1:
        goal='均衡'
    elif rank==1 or (any_ron and any_ron<=2000):
        goal='速和'
    elif table.seat==table.dealer and left==0:
        goal='速和连庄'
    elif (rank==n and gap>3900) or (left==0 and (rank>=n-1 or gap<=8000)):
        goal='做大牌'
    else:
        goal='保位速和'
    return dict(目标=goal,剩余常规局=left,名次=rank,分差=gap,直击上位档=direct,
                任意荣和升位档=any_ron,自摸升位对应荣和档=tsumo,模拟=rows)


def brief(info):
    left=info['剩余常规局']
    if left is None:
        return ''
    when=f'余{left}局' if left else '末局'
    target=info['任意荣和升位档']
    goal='兼顾速度和打点' if info['目标']=='均衡' else info['目标']
    return when+' · '+goal+(f' · {target}点可升位' if target and goal=='做大牌' else '')


@lru_cache(maxsize=2048)
def hand_cost(table,tiles,melds,indicators,win,reach,tsumo):
    # 同种牌分配不同实体编号，普通五和赤五不可互换。未指定的和牌张按非赤牌估价。
    used=Counter()
    def entity(t):
        i=index(t)
        if t.startswith('0'):
            return i*4
        k=(used[i]+int(i in (4,13,22)))%4
        used[i]+=1
        return i*4+k
    full=[entity(t) for t in tiles]
    groups=[]
    nuki=0
    for group in melds:
        if len(group)==1:
            nuki+=1
            continue
        kind=Meld.KAN if len(group)==4 else Meld.PON if normal(group[0])==normal(group[1]) else Meld.CHI
        ids=[entity(t) for t in group]
        groups.append(Meld(kind,ids,opened=True))
        full.extend(ids)
    win_id=entity(win)
    result=HandCalculator.estimate_hand_value(full+[win_id],win_id,groups,[index(t)*4 for t in indicators],
                                             table.config(tsumo,reach,nuki))
    return result.cost if not result.error else None


def win_preview(table,pos):
    if not set(pos.options).intersection((8,9)):
        return None
    event=pos.events[-1]
    tsumo=8 in pos.options
    if not tsumo and event['type']!='dahai':
        return None
    from engine import from_mjai
    win=pos.drawn if tsumo else from_mjai(event['pai'])
    if not win:
        return None
    cost=hand_cost(table,pos.hand,pos.melds[pos.seat],pos.doras,win,pos.seat in pos.riichi,tsumo)
    if cost:
        rank,gain=table.outcome(cost,None if tsumo else event['actor'])
        return dict(得点=gain,和后名次=rank)


def choose(table,tiles,melds,indicators,public,own_river,legal,base,reach=False,trace=None):
    """只重排同向听的合法弃牌。听牌时算役种和顺位，未听时比较进张与可保留的打点。"""
    info=forecast(table)
    if table.left is None or table.left>1 or base not in legal or len(set(legal))<2:
        return base
    n=len(table.scores)
    big=info['目标']=='做大牌'
    moves=efficiency(tiles,public,n)
    depth=next((d for t,d,_,_ in moves if t==base),None)
    if depth is None:
        return base
    candidates=[m for m in moves if m[0] in legal and m[1]==depth]
    if len(candidates)<2:
        return base
    best=max(k for _,_,k,_ in candidates)
    bonus=Counter(dora_of(t,n) for t in indicators)
    seatwind=str((table.seat-table.dealer)%n+1)+'z'
    roles=Counter(('5z','6z','7z',seatwind,str(table.wind+1)+'z'))
    fixed=[t for g in melds if len(g)>1 for t in g]
    rows=[]
    for t,_,k,waits in candidates:
        rest=list(tiles)
        rest.remove(t)
        value=0
        ceiling=0
        best_rank=info['名次']
        if depth==0:
            # 任一待牌振听时整手不得荣和。各家放铳和自摸等权比较，不把分数当成和率。
            furiten=bool({w for w,_ in waits}&{normal(x) for x in (*own_river,t)})
            for w,count in waits:
                for tsumo in (False,True):
                    if not tsumo and furiten:
                        continue
                    cost=hand_cost(table,tuple(rest),melds,indicators,w,reach,tsumo)
                    if not cost:
                        continue
                    payers=[None] if tsumo else [i for i in range(n) if i!=table.seat]
                    for payer in payers:
                        rank,gain=table.outcome(cost,payer)
                        best_rank=min(rank,best_rank)
                        ceiling=max(ceiling,gain)
                        up=info['名次']-rank
                        weight=(1 if not big else .35)+up*(3 if big else .2)+min(16000,gain)/(12000 if big else 80000)
                        value+=count*weight/n
        else:
            kept=Counter(map(normal,rest))
            points=sum(bonus[normal(x)]+int(x.startswith('0')) for x in rest)
            points+=sum(v for x,v in roles.items() if kept[x]>=2 and public.count(x)<2)
            suits=Counter(x[1] for x in rest+fixed if x[1]!='z')
            if suits:
                suit,size=suits.most_common(1)[0]
                if size>=7 and sum(suits.values())-size<=2 and all(x[1] in ('z',suit) for x in fixed):
                    points+=2
            value=k/max(1,best)+points*(.26 if big else .035)
        row=dict(打=t,向听=depth,进张=k,收益分=round(value,4))
        if not depth:
            row.update(估算最高得点=ceiling,最好名次=best_rank)
        rows.append(row)
    if trace is not None:
        trace['顺位候选']=rows
    old=next(r for r in rows if r['打']==base)
    if depth and old['进张']<best*.5 and big:
        return base
    allowed=[r for r in rows if not depth or r['进张']>=best*(.6 if big else .85)]
    top=max(allowed,key=lambda r:r['收益分'],default=old)
    if big and not depth and old['估算最高得点'] and top['最好名次']>=old['最好名次'] and top['估算最高得点']<=old['估算最高得点']:
        # 同一得点档、顺位没有改善时保留模型对待牌质量的判断，不能只按未见张数强拆待牌。
        return base
    # 非听牌只用方向性估计，需要足够的优势才偏离原模型。
    margin=.15 if depth else max(.18,old['收益分']*.12)
    return top['打'] if top['收益分']>old['收益分']+margin else base


def network_choice(table,pos,action,plan,trace):
    from network_auto import combinations
    from sanma_policy import public_tiles
    from dataclasses import replace
    if not plan or plan.op not in (1,7) or pos.seat in pos.riichi:
        return plan
    forbidden={normal(t) for g in combinations(action,pos.seat,1) for t in g}
    if pos.last=='ChiPengGang' and not forbidden:
        # 牌谱可能省略食替限制，不能凭空增加一手可选弃牌。
        return plan
    allowed={t for g in combinations(action,pos.seat,7) for t in g}
    legal=[t for t in pos.names if normal(t) not in forbidden and (plan.op!=7 or t in allowed)]
    history=[e['pai'] for e in pos.events if e['type']=='dahai' and e['actor']==pos.seat]
    from engine import from_mjai
    tile=choose(table,pos.names,pos.melds[pos.seat],pos.doras,public_tiles(pos),
                [from_mjai(t) for t in history],legal,plan.tile,plan.op==7,trace)
    return replace(plan,tile=tile)


def practice_table(game):
    env=game.env
    n=game.players
    return Table(tuple(env.scores()),0,env.oya,env.round_wind,env.honba,env.riichi_sticks,
                 (1,n,n*2)[game.mode%3])


def practice_choice(game,table,ranking):
    env=game.env
    if not ranking or ranking[0][0].action_type!=Act.Discard or env.riichi_declared[0]:
        return ranking
    legal=[code(a.tile) for a,_ in ranking if a.action_type==Act.Discard]
    own=tuple(code(t) for t in env.hands[0])
    melds=tuple(tuple(map(code,m.tiles)) for m in env.melds[0])
    visible=set(env.dora_indicators)
    for i in range(game.players):
        visible.update(env.discards[i])
        for m in env.melds[i]:
            visible.update(m.tiles)
        if game.players==3:
            visible.update(env.kita_tiles[i])
    if game.players==3:
        melds+=tuple((code(t),) for t in env.kita_tiles[0])
    pick=choose(table,own,melds,tuple(map(code,env.dora_indicators)),list(map(code,visible)),
                list(map(code,env.discards[0])),legal,legal[0])
    return sorted(ranking,key=lambda pair:not (pair[0].action_type==Act.Discard and code(pair[0].tile)==pick))
