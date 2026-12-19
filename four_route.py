"""四麻练习半庄的和牌速度与打点取舍，只比较本家可打的牌。"""
from collections import Counter
from dataclasses import dataclass
from analysis_board import efficiency,dora_of
from engine import normal,label
from placement import forecast,hand_cost
from sanma_policy import public_tiles


@dataclass(frozen=True)
class Route:
    mode:str
    reason:str
    target:int|None=None


def isolated_bonus(names,indicators):
    # 赤五和普通五合并检查搭子。连张、嵌张、对子和双宝都不视为可牺牲的孤张。
    bonus=Counter(dora_of(i,4) for i in indicators)
    hand=Counter(map(normal,names))
    for tile in hand:
        if hand[tile]!=1 or bonus[tile]+int('0'+tile[1] in names and tile[0]=='5')!=1:
            continue
        if tile[1]!='z' and any(hand[str(int(tile[0])+step)+tile[1]] for step in (-2,-1,1,2)):
            continue
        yield '0'+tile[1] if tile[0]=='5' and '0'+tile[1] in names else tile


def early_dora(t,p,d,route,scores,base,river,trace=None):
    """四麻半庄仅在平场普通摸打时比较孤张宝牌与原选，两者均须为合法弃牌。"""
    if (t.length!=8 or p.players!=4 or p.riichi or d.stage or d.locked or d.depth not in (1,2)
            or p.melds[t.seat] or p.last not in ('DealTile','NewRound') or base not in scores
            or route.mode=='打点' or not 3<=len(river)<=11):
        return base
    tiles=[x for x in isolated_bonus(p.names,p.doras) if x in scores]
    if not tiles or base in tiles:
        return base
    order=t.order(t.scores)
    rank=order.index(t.seat)+1
    gap=t.scores[order[rank-2]]-t.scores[t.seat] if rank>1 else 0
    lead=t.scores[t.seat]-t.scores[order[1]] if rank==1 else 0
    # 末局领先交给保一策略；落后且需要打点时，不能为少量进张丢掉翻盘机会。
    if (t.left==0 or rank>1 and (gap>=8000 or t.left<=2 and gap>=3900)
            or rank==4 and gap>=3900):
        return base
    fast=rank==1 or (route.mode=='速和' and gap<=3900)
    # 首位也不追求任意速度优势。领先较少时，要求多出一整种牌左右的进张。
    minimum=4 if fast and (rank!=1 or lead>=3900 or t.left<=2) else 5 if fast else 7
    threshold=.20 if fast else .35
    limit=2.35 if fast else 1.25
    public=public_tiles(p)
    counts=Counter(map(normal,p.names))
    if sum(x[1]=='z' or x[0] in '19' for x in counts)>=9:
        return base
    # 七对子和国士等特殊牌型不能单靠普通进张量改选。保留五对及以上的单骑选择。
    if sum(n>=2 for n in counts.values())>=5:
        return base
    candidates=[]
    for tile in tiles:
        risk=d.risks[tile]
        if (risk.level>=3 or risk.score>d.risks[base].score+15
                or max(scores.values())-scores[tile]>limit):
            continue
        if tile[1]=='z' and tile not in public and len(river)<5:
            continue
        candidates.append(tile)
    if not candidates:
        return base
    outs={x:n for x,s,n,_ in efficiency(p.names,public,4) if s==d.depth}
    if base not in outs:
        return base
    eligible=[x for x in candidates if outs.get(x,0)-outs[base]>=max(minimum,outs[base]*threshold)]
    if not eligible:
        return base
    best=max(eligible,key=lambda x:(outs[x],scores[x],-d.risks[x].score))
    if trace is not None:
        trace['提前切宝牌']=dict(原选=label(base),改选=label(best),原进张=outs[base],新进张=outs[best],
                               名次=rank,分差=lead if rank==1 else gap,剩余局=t.left,巡目=len(river)+1)
    return best


def goal(table,turn,depth):
    info=forecast(table)
    rank,left=info['名次'],table.left
    hit=info['直击上位档']
    target=info['任意荣和升位档']
    seat=table.seat
    if left is None:
        return Route('均衡','局长未知')
    if rank==1:
        if table.scores[seat]==sorted(table.scores,reverse=True)[1]:
            return Route('速和','同分按座次暂居第一')
        return Route('速和','领先争取结束本局')
    if left==0 and seat==table.dealer:
        return Route('速和','庄家可连庄')
    if target and target<=2000:
        return Route('速和',f'荣和{target}档可升位',target)
    if left==0:
        if target is None and hit is None:
            return Route('均衡','常规打点难以升位')
        return Route('打点',f'荣和{target}档可升位' if target else f'争取直击上位{hit}档',target or hit)
    if turn>=11 or (depth<=1 and turn>=8):
        return Route('速和','余巡有限，保留有效进张')
    if rank>=3 and left<=3 and info['分差']>=3900:
        return Route('打点',f"距上位{info['分差']}点，保留打点",target)
    if table.dealer==seat:
        return Route('速和','庄家争取连庄')
    return Route('均衡','兼顾进张与打点')


def adaptive_goal(t,p,river,depth):
    """用手牌已有的打点和最后两名的分差修正单看排名的目标。"""
    info=forecast(t)
    rank=info['名次']
    plan=goal(t,len(river),depth)
    if t.left is None or rank==1 or t.left==0 and t.seat==t.dealer:
        return plan
    if t.left==0 and rank==2 and info['分差']>8000:
        gap=t.scores[t.seat]-sorted(t.scores,reverse=True)[2]
        if gap<=3900:
            return Route('速和',f'仅领先第三{gap}点，先保二')
    if plan.mode!='打点':
        return plan
    melds=p.melds[t.seat]
    bonus=Counter(dora_of(x,4) for x in p.doras)
    roles=Counter(('5z','6z','7z',str(t.wind+1)+'z',str((t.seat-t.dealer)%4+1)+'z'))
    known=sum(roles[g[0]] for g in melds if len(g)>=3)
    known+=sum(roles[x] for x,n in Counter(p.names).items() if n>=3)
    # 役牌刻子提供已知役。宝牌自身不能作为和牌资格，不把可能的里宝牌算进去。
    if known and depth>0:
        from match_strategy import ron_points
        marks=[bonus[normal(x)]+int(x.startswith('0')) for x in p.names]
        stable=sum(marks)-max(marks,default=0)
        stable+=sum(bonus[normal(x)]+int(x.startswith('0')) for g in melds for x in g)
        estimate=ron_points(t.seat==t.dealer,known+stable)
        target=info['任意荣和升位档']
        if target and estimate>=target:
            return Route('速和','役牌与宝牌估值已够升位，保进张',target)
    return plan


def wait_value(t,p,discard,waits,river):
    # 不假设会立直。振听时所有荣和都不可用，无役也不能凭宝牌加分。
    rest=list(p.names)
    rest.remove(discard)
    rank=t.order(t.scores).index(t.seat)+1
    furiten=bool({normal(x) for x in (*river,discard)} & {w for w,_ in waits})
    wins=up=0
    for w,count in waits:
        for tsumo in (False,True):
            if not tsumo and furiten:
                continue
            cost=hand_cost(t,tuple(rest),p.melds[t.seat],p.doras,w,False,tsumo)
            if not cost:
                continue
            for payer in ([None] if tsumo else [i for i in range(4) if i!=t.seat]):
                now,_=t.outcome(cost,payer)
                wins+=count
                up+=count*(rank-now)
    return wins,up


def choose_route(t,p,d,route,scores,base,river,wide=False,adaptive=False):
    if (p.players!=4 or t.length!=8 or route.mode=='均衡' or d.locked or d.stage
            or d.depth<0 or base not in scores or len(scores)<2):
        return base
    # 未听牌只用相近的模型选项；延长局和末局另外检查换听后的实际顺位。
    chase=route.mode=='打点'
    cap=(.55 if chase else .32) if wide else (.30 if chase else .16)
    if adaptive:
        cap=(.90 if t.left==0 else .45) if chase else (.22 if t.left<=1 else .12)
    allowed={x for x,q in scores.items() if scores[base]-q<=cap}
    if len(allowed)<2 or d.depth==0 and (t.left!=0 or not chase):
        return base
    public=public_tiles(p)
    candidates={x:(k,w) for x,s,k,w in efficiency(p.names,public,4)
                if x in allowed and s==d.depth and k}
    if base not in candidates or len(candidates)<2:
        return base
    if d.depth==0:
        # 暗杠开闭信息在简化局面中不完整。保留既有模型选择。
        if any(len(g)==4 for g in p.melds[t.seat]):
            return base
        values={x:wait_value(t,p,x,w,river) for x,(_,w) in candidates.items()}
        wins,up=values[base]
        if up or not wins:
            return base
        valid=[x for x,(n,u) in values.items() if u and n*2>=wins]
        return max(valid,key=lambda x:(values[x][1],values[x][0],scores[x]),default=base)
    bonus=Counter(dora_of(x,4) for x in p.doras)
    roles=Counter(('5z','6z','7z',str(t.wind+1)+'z',str((t.seat-t.dealer)%4+1)+'z'))
    hand=Counter(map(normal,p.names))
    seen=hand+Counter(map(normal,public))
    def cost(tile):
        x=normal(tile)
        pair=roles[x] if hand[x]==2 and seen[x]<4 else 0
        return bonus[x]+int(tile.startswith('0'))+pair
    draws=candidates[base][0]
    best=base
    gain=0
    for x,(k,_) in candidates.items():
        if x==base or d.risks[x].score>d.risks[base].score+15:
            continue
        saved=cost(base)-cost(x)
        if chase:
            floor=(.70 if t.left==0 else .85) if adaptive else (.7 if wide else .85)
            if saved<=0 or k<draws*floor:
                continue
        elif saved<0 or k<draws+max(3,draws*(.15 if wide else .25)):
            continue
        improvement=(k-draws)/draws+saved*.45-(scores[base]-scores[x])*.35
        if improvement>gain:
            best,gain=x,improvement
    return best
