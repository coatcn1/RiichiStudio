"""四麻半庄离线实验。只处理模拟器提供的普通弃牌，不接入实战或修改档案。"""
from collections import Counter
from functools import lru_cache
from pathlib import Path
import os

from analysis_board import dora_of
from defense import distance
from engine import Act,code,normal
from practice_style import Profile,score,traits
from style_events import context


@lru_cache(maxsize=1)
def profile():
    p=Profile(Path(os.environ['LOCALAPPDATA'])/'RiichiStudio'/'practice-4.json')
    if p.error or p.count<5:
        raise ValueError('四麻档案不可用或样本不足')
    return p


def sparring(game):
    """在本地练习提交前为三个电脑座位分别选牌，保留自家的手动选择。"""
    from engine import visible
    from practice_match import order
    if game.players!=4 or game.mode not in (0,1,2):
        return
    for seat,style in enumerate(('value4','cover4','lead'),1):
        ranking=game.choices.get(seat,())
        if len(ranking)<2 or ranking[0][0].action_type!=Act.Discard:
            continue
        obs=game.obs[seat]
        start=next(i for i in range(len(game.log)-1,-1,-1) if game.log[i]['type']=='start_kyoku')
        events=[visible(e,seat) for e in game.log[start:]]
        base,d,_=order(obs,None,events,(1,4,8)[game.mode],ranking,'lead')
        game.choices[seat]=(base if style=='lead' else
                            select(style,obs,events,base,d,ranking[0][0],Counter()))


def objective(table,depth,threat):
    from placement import forecast
    info=forecast(table)
    rank=info['名次']
    below=table.scores[table.seat]-sorted(table.scores,reverse=True)[rank] if rank<4 else None
    cheap=(info['任意荣和升位档'] or 99999)<=2000
    if rank==4:
        if cheap or table.seat==table.dealer or (table.left>=1 and info['分差']<3900):
            return '末位争和'
        return '末位追分'
    if rank==3:
        if depth>=2 and (threat or below<=3900):
            return '保三避四'
        return '争和避四'
    if rank==2:
        if below<=3900 or threat or info['分差']>8000:
            return '保二'
        return '争一速和' if cheap or table.seat==table.dealer else '争一打点'
    return '守一'


def placement_gain(view,d,moves,base,tile,cost,gap,mode):
    from match_strategy import exposure
    # 前二或末位边界接近时关注具体放铳对象，避免把每个对手都按额外两番处理。
    rank=view['名次']
    late=view['剩余常规局']<=1
    lead=view['领先下位']
    defend=rank<=3 and (lead<=3900 or rank==1) and (late or d.stage)
    need=rank==4 or (rank==3 and not defend)
    chase=mode in ('末位追分','争一打点') or (rank==3 and late and view['距上位']>3900 and not defend)
    speed=moves[tile]/moves[base]-1
    risk=d.risks[tile].score-d.risks[base].score
    # 只在确实需要追位时接受小幅风险上升。一向听时避免为保位丢掉大量进张。
    if risk>(8 if need and late and d.depth==1 else 2 if defend else 4):
        return 0
    if speed<(-.16 if defend and d.depth>=2 else -.06 if chase else 0):
        return 0
    safety=exposure(view,base)-exposure(view,tile)
    value=cost(base)-cost(tile)
    if value<0 and (chase or speed<.25):
        return 0
    return (min(.5,speed)*(1.6 if need or d.depth==1 else 1.1)
            +safety/(60 if defend else 240 if need else 135)
            +value*(.42 if chase else .12)-2*gap)


def rank_pick(o,events,ranking,d,candidates,metrics,*,retest=False):
    from analysis_board import efficiency
    from match_strategy import outlook
    from practice_match import situation
    from sanma_policy import public_tiles
    if not o.round_wind:
        return ranking
    p,t,_=situation(o,None,events,8)
    view=outlook(t,p,d)
    mode=objective(t,d.depth,bool(d.stage or any(o.riichi_declared)))
    moves={}
    for tile in candidates:
        rest=list(p.names)
        rest.remove(tile)
        row=efficiency(rest,public_tiles(p)+[tile],4)[0]
        if row[1]==d.depth and row[2]:
            moves[tile]=row[2]
    base=code(ranking[0][0].tile)
    if base not in moves or len(moves)<2:
        return ranking
    metrics['close']+=1
    # 按放铳后的顺位损失区分对手。末位时更看重和牌，避免仅因风险分高放弃追分。
    def danger(tile):
        values=[]
        for rival in view['对手'].values():
            rank=rival['再多两番']['放铳后名次']
            weight=1+1.5*(rank==4 and view['名次']<4)+.5*(rank>view['名次'])
            values.append(weight*rival['危险度'][tile])
        return max(values,default=d.risks[tile].score)
    bonus=Counter(dora_of(x,4) for x in p.doras)
    def cost(tile):
        return bonus[normal(tile)]+int(tile.startswith('0'))
    keep=mode in ('保二','保三避四','守一')
    chase=mode in ('末位追分','争一打点')
    last=mode.startswith('末位')
    best,gain=base,.22 if retest else .15
    for tile,n in moves.items():
        if retest:
            if tile!=base:
                delta=placement_gain(view,d,moves,base,tile,cost,ranking[0][1]-candidates[tile][1],mode)
                if delta>gain:
                    best,gain=tile,delta
            continue
        if tile==base or n<moves[base]*(.75 if keep or chase else .90):
            continue
        if d.risks[tile].score>d.risks[base].score+(15 if last else 5):
            continue
        speed=(n-moves[base])/moves[base]
        safety=(danger(base)-danger(tile))/(50 if keep else 240 if last else 120)
        value=(cost(base)-cost(tile))*(.8 if chase else .2)
        delta=speed*(.7 if keep else 1.6)+safety+value-1.5*(ranking[0][1]-candidates[tile][1])
        if delta>gain:
            best,gain=tile,delta
    if best==base:
        return ranking
    metrics['styleChanges']+=1
    metrics[mode]+=1
    return [candidates[best]]+[pair for pair in ranking if pair[0] is not candidates[best][0]]


def select(style,o,events,ranking,d,first,metrics):
    if style=='blend4':
        # 在同一原始候选集上做顺位优先的配对实验，不把两次改选叠加在一起。
        stats=Counter()
        picked=select('rank4',o,events,ranking,d,first,stats)
        if picked[0][0]!=ranking[0][0]:
            stats['byRank']+=1
        else:
            picked=select('personal4',o,events,ranking,d,first,stats)
            if picked[0][0]!=ranking[0][0]:
                stats['byProfile']+=1
        if stats['close']:
            stats['close']=1
        metrics.update(stats)
        return picked
    # 基线的顺位改选和紧急防守优先。立直、鸣后、听牌及非普通决策保持原样。
    if (len(o.scores)!=4 or ranking[0][0]!=first or d.locked or d.depth<=0
            or first.action_type!=Act.Discard or events[-1]['type'] in ('reach','chi','pon')
            or any(a.action_type!=Act.Discard for a,_ in ranking)):
        return ranking
    seat=o.player_id
    margin=o.scores[seat]-max(v for j,v in enumerate(o.scores) if j!=seat)
    cover=style=='cover4'
    if cover:
        if margin<4000 or not (o.round_wind or margin>=10000):
            return ranking
    elif style not in ('rank4','place4') and (d.stage or any(o.riichi_declared)):
        return ranking
    # 分差仅在同一个局面内有意义，保留同种牌中模型本来偏好的实体。
    candidates={}
    for a,q in ranking:
        if ranking[0][1]-q>.22:
            break
        candidates.setdefault(code(a.tile),(a,q))
    if len(candidates)<2:
        return ranking
    if style=='rank4':
        return rank_pick(o,events,ranking,d,candidates,metrics)
    if style=='place4':
        return rank_pick(o,events,ranking,d,candidates,metrics,retest=True)
    names=list(map(code,o.hand))
    base=code(first.tile)
    def after(t):
        rest=names.copy()
        rest.remove(t)
        return distance(tuple(sorted(rest)),4,d.exhausted)
    depth=after(base)
    if depth<=0:
        return ranking
    risk=d.risks[base].score
    if style=='personal4':
        p=profile()
        rules=context(names,[],bool(o.melds[seat]))
        def preference(t):
            # 小样本向中性收缩；只使用有足够可选机会的手形偏好。
            a=candidates[t][0]
            value=score(p.weights,traits(o,a.tile))*p.count/(p.count+100)
            for k,f in rules.items():
                yes,n=p.stats.get(k,(0,0))
                if n>=10 and f(t):
                    value+=(2*yes-n)/(n+12)
            return value
    elif cover:
        def preference(t):
            return -d.risks[t].score/16
    elif style=='value4':
        counts=Counter(map(normal,names))
        bonus=Counter(dora_of(code(x),4) for x in o.dora_indicators)
        roles={'5z','6z','7z',f'{o.round_wind+1}z',f'{(seat-o.oya)%4+1}z'}
        suits=Counter(t[1] for t in names if t[1]!='z')
        major=max(suits,key=suits.get,default=None)
        def preference(t):
            x=normal(t)
            cost=bonus[x]+int(t.startswith('0'))+int(x in roles and counts[x]>=2)
            if suits[major]>=7 and t[1] in (major,'z'):
                cost+=.65
            return -cost
    else:
        raise ValueError(style)
    best=base
    threshold=preference(base)+.20
    for t,(a,q) in candidates.items():
        if t==base or d.risks[t].score>risk+5:
            continue
        value=preference(t)-2*(ranking[0][1]-q)
        if value>threshold and after(t)==depth:
            best,threshold=t,value
    metrics['close']+=1
    if best==base:
        return ranking
    metrics['styleChanges']+=1
    return [candidates[best]]+[pair for pair in ranking if pair[0] is not candidates[best][0]]
