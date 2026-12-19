"""仅用当前公开信息比较整场顺位、进张和放铳代价。场景分不代表放铳概率。"""
from collections import Counter
from dataclasses import replace
from functools import lru_cache

from mahjong.hand_calculating.scores import ScoresCalculator

from analysis_board import efficiency,dora_of
from defense import SIDE
from engine import label,normal
from network_auto import combinations
from placement import forecast
from sanma_policy import public_tiles


@lru_cache(maxsize=64)
def ron_points(dealer,han):
    from mahjong.hand_calculating.hand_config import HandConfig
    config=HandConfig(player_wind=27 if dealer else 28)
    return ScoresCalculator.calculate_scores(min(han,13),30,config)['main']


def loss_rank(table,who,amount):
    scores=list(table.scores)
    scores[table.seat]-=amount
    scores[who]+=amount+1000*table.sticks
    return table.order(scores).index(table.seat)+1


def meld_profile(groups,flush,yakuhai):
    details=[]
    sequences=[]
    simple=True
    sets=0
    for group in groups:
        if len(group)<3:
            continue
        tiles=sorted(map(normal,group))
        suit=tiles[0][1]
        digits=''.join(t[0] for t in tiles)
        run=(len(tiles)==3 and suit!='z' and all(t[1]==suit for t in tiles)
             and int(digits[0])+1==int(digits[1])==int(digits[2])-1)
        if run:
            sequences.append((suit,digits))
        elif len(set(tiles))==1:
            sets+=1
        else:
            simple=False
        simple &= suit!='z' and '1' not in digits and '9' not in digits
        name=digits+label(tiles[0])[-1] if run else ('杠' if len(tiles)==4 else '刻')+label(tiles[0])
        details.append(name+('含赤' if any(t.startswith('0') for t in group) else ''))
    traits=[]
    if yakuhai:
        traits.append('役牌')
    if flush:
        traits.append('疑似染手')
    if sets>=3 and not sequences:
        traits.append('疑似对对和')
    if simple and len(details)>=2:
        traits.append('疑似断幺')
    if len({d for _,d in set(sequences)})<len(set(sequences)):
        traits.append('可能三色同顺')
    # 三组中张顺子跨花色，且没有同顺线索时才稍降代价。不能据此断定暗手没有宝牌。
    modest=(len(sequences)==len(details)==3 and len({s for s,_ in sequences})>=2
            and traits==['疑似断幺'])
    return details,'、'.join(traits),modest


def rival(table,pos,who,entry):
    n=pos.players
    groups=pos.melds[who]
    bonus=Counter(dora_of(t,n) for t in pos.doras)
    roles=Counter(('5z','6z','7z',str(table.wind+1)+'z',str((who-table.dealer)%n+1)+'z'))
    visible=sum(roles[g[0]] for g in groups if len(g)>=3)
    yakuhai=visible
    visible+=int(who in pos.riichi)
    extra=sum(bonus[normal(t)]+int(t.startswith('0')) for g in groups for t in g)
    extra+=sum(len(g)==1 and g[0]=='4z' for g in groups) if n==3 else 0
    # 暗手未知。假设有役且按三十符比较，另算多两番的情景，不能将宝牌本身当作役。
    flush='疑似' in entry['威胁'] and ('染' in entry['威胁'] or '混一色' in entry['威胁'])
    details,traits,modest=meld_profile(groups,flush,yakuhai)
    discount=(modest and not visible and not extra and table.left is not None and table.left>=2
              and entry['威胁']=='多副露' and not entry.get('挂机'))
    factor=(.95 if who==table.dealer else .90) if discount else 1.
    han=max(1,visible+2*int(flush))+extra
    def scenario(k):
        points=ron_points(who==table.dealer,k)+300*table.honba
        return dict(支付=points,放铳后名次=loss_rank(table,who,points))
    return dict(**entry,庄家=who==table.dealer,明示役番=visible,公开宝牌=extra,
                副露明细=details,役种倾向=traits,代价系数=factor,
                按染手假设=flush,参考情景=scenario(han),再多两番=scenario(han+2),
                满贯情景=scenario(5))


def outlook(table,pos,defense):
    goal=forecast(table)
    rank=goal['名次']
    left=table.left
    order=table.order(table.scores)
    lead=table.scores[table.seat]-table.scores[order[rank]] if rank<pos.players else None
    protect=rank==1 and lead>=8000
    chase=rank==pos.players and (left in (0,1) or goal['分差']>=3900)
    if left is None:
        aim='局长未知'
    elif left<=1:
        aim=goal['目标']
        if rank>1 and (goal['任意荣和升位档'] or 99999)<=3900:
            aim='争升位'
    elif protect:
        aim='守先争和'
    elif chase:
        aim='追分留打点'
    elif table.seat==table.dealer:
        aim='争和连庄'
    elif table.wind>=1 and rank>1:
        aim='争和追位'
    else:
        aim='争取和牌'
    seats={SIDE[pos.side(i)]:rival(table,pos,i,v) for i,v in defense.seats.items()}
    return dict(目标=aim,名次=rank,距上位=goal['分差'] if rank>1 else None,领先下位=lead,
                剩余常规局=left,任意荣和升位档=goal['任意荣和升位档'],对手=seats,
                追分=chase,守先=protect,判定='延续模型',点数=table.scores[table.seat])


def exposure(view,tile):
    # 加权只用于比较弃牌。在同一分数下，直击后会掉位的对手权重更高。
    values=[]
    for other in view['对手'].values():
        risk=other['危险度'][tile]
        small,big=other['参考情景'],other['再多两番']
        weight=.68+min(12000,small['支付'])*.00004
        weight+=.16*int(other['庄家'])+.12*int(other['威胁']=='立直')
        drop=max(0,small['放铳后名次']-view['名次'])
        if view['剩余常规局'] in (0,1):
            weight+=.35*drop+.15*int(big['放铳后名次']>view['名次'])
            weight+=.08*int(other['满贯情景']['放铳后名次']>view['名次'])
        values.append(risk*weight*other.get('代价系数',1.))
    peak=max(values,default=0)
    return round(peak+.16*(sum(values)-peak),1)


def advise(pos,action,defense,base,view,moves=None,*,scores=None,protect_safe=True):
    if not base or not pos.options:
        return base
    if set(pos.options)&{8,9}:
        view['判定']='和牌优先'
        return base
    if defense.locked or defense.depth<0:
        view['判定']='已锁定'
        return base
    # 遇到威胁不批量拒绝吃碰，不替换立直、拔北、杠等复合选择。
    if base.op!=1 or 1 not in pos.options or base.tile not in pos.names or pos.last=='ChiPengGang':
        return base
    opponents=view['对手'].values()
    serious=[o for o in opponents if o['威胁'] not in ('','终盘')]
    close=view['剩余常规局'] in (0,1) and view['领先下位'] is not None and view['领先下位']<=3900
    if not serious and not (close and any(len([g for g in m if len(g)>1])>=2
                                          for i,m in enumerate(pos.melds) if i!=pos.seat)):
        return base
    forbidden={normal(t) for group in combinations(action,pos.seat,1) for t in group}
    if moves is None:
        moves=efficiency(pos.names,public_tiles(pos),pos.players)
    choices={t:(d,k,exposure(view,t)) for t,d,k,_ in moves if t and normal(t) not in forbidden}
    if base.tile not in choices:
        return base
    depth,draws,risk=choices[base.tile]
    view.update(原选=base.title,原向听=depth,原进张=draws,原代价分=risk)
    # 仅对立直家安全时仍显示旁家的风险，但不为减轻旁家的弱线索改推立直家的危险牌。
    if protect_safe and depth==defense.depth and depth>0 and serious and all(
            o['危险度'][base.tile]==0 for o in serious):
        view['判定']='全力防守' if view['守先'] and defense.depth>=2 else '保留对威胁家的现物'
        return base
    # 即使采纳模型弃和，也让复盘能看到继续听牌需要承担的危险。
    options=[dict(打=label(t),向听=d,进张=k,代价分=s)
             for t,(d,k,s) in choices.items() if d<=depth and t!=base.tile and k]
    if options:
        view['备选比较']=sorted(options,key=lambda x:(x['向听'],-x['进张'],x['代价分']))
    if depth==0 or depth>defense.depth:
        # 单靠进张无法区分有役听、振听、改良听，保留模型对待牌及主动拆听的选择。
        view['判定']='保留听牌' if depth==0 else '模型退向听'
        return base
    heavy=any(o['参考情景']['支付']>=7700 for o in serious)
    strong=heavy or len(serious)>=2 or view['守先']
    bonus=Counter(dora_of(t,pos.players) for t in pos.doras)
    def worth(t):
        return bonus[normal(t)]+int(t.startswith('0'))
    held=sum(map(worth,pos.names))+sum(worth(t) for g in pos.melds[pos.seat] for t in g)
    push=view['追分'] or (depth==1 and (held-worth(base.tile)>=2 or draws>=12))
    # 非强威胁只比较同向听、相近进张。保留模型首选，除非风险差足以抵消速度与宝牌损失。
    allow_back=bool(serious) and not push and (depth>=2 or strong and draws<=4)
    margin=22+12*int(push)-9*int(strong)-8*int(depth>=3 and not push)
    best=base.tile
    gain=margin
    for tile,(d,k,loss) in choices.items():
        if tile==base.tile or d<depth or d>depth+int(allow_back):
            continue
        if d==depth and (not k or k<draws*(.65 if strong else .8)):
            continue
        penalty=32 if d>depth else 40*max(0,draws-k)/max(1,draws)
        penalty+=22*max(0,worth(tile)-worth(base.tile))
        benefit=risk-loss-penalty
        if benefit>gain:
            gain=benefit
            best=tile
    if best!=base.tile and scores and base.tile in scores and best in scores:
        # 这里只比较同一次推理的相对分数。三麻、四麻的动作分数尺度不同。
        gap=scores[base.tile]-scores[best]
        view['模型弃牌分差']=round(gap,4)
        if gap>.75:
            view['判定']='保留模型强首选'
            return base
    d,k,loss=choices[best]
    if best==base.tile:
        cheaper=[v for v in options if v['向听']==depth and v['进张']>=draws*.8
                 and v['代价分']<risk-10]
        if cheaper:
            view['折中']=min(cheaper,key=lambda v:(v['代价分'],-v['进张']))
    why='退向听止损' if d>depth else '保向听避险' if best!=base.tile else '保进张'
    view.update(判定=why,建议='打'+label(best),向听=d,进张=k,代价分=loss)
    return replace(base,tile=best)


def summary(view,plan):
    rank=view['名次']
    lead=view['领先下位']
    gap=f"追{view['距上位']}" if rank>1 else f"领先{lead}"
    left=view['剩余常规局']
    when='' if left is None else f'余{left}局' if left else '末局'
    target=view['任意荣和升位档']
    aim=view['目标']
    if aim=='末局保一':
        when=''
    if left in (0,1) and rank>1 and target and aim in ('争升位','做大牌'):
        aim+=f' · 荣和{target}可升位'
    risk=''
    if plan and plan.tile and view['判定'] not in ('和牌优先','已锁定'):
        tile=plan.tile
        safe=[s for s,v in view['对手'].items() if not v['危险度'].get(tile,1)]
        if 0<len(safe)<len(view['对手']):
            risk='仅对'+'、'.join(safe)+'现物'
    decision=view['判定'] if view['判定']!='延续模型' else ''
    if not risk:
        warnings=[]
        for s,v in view['对手'].items():
            threat=v['威胁']
            if threat=='多副露' and v.get('役种倾向'):
                threat=v['役种倾向']+f"·明宝{v['公开宝牌']}"
            if threat and threat!='终盘':
                warnings.append(s+('庄' if v['庄家'] else '')+threat)
        risk='、'.join(warnings)
    return ' · '.join(filter(None,(f"{view['点数']}点 第{rank} {gap}",when,aim,decision,risk)))
