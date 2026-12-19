"""根据本家和公开牌况估计相对危险度。分值只用于排序，不是放铳概率。"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from engine import normal,index,from_mjai,code,Act
from analysis_board import dora_of

LEVELS=('现物','较低','留意','高危','极危')
COLORS=('#64e8ad','#7ccaff','#ffdc72','#ff984c','#ff5062')
MODES=('正常进攻','谨慎进攻','弃和防守','全力防守')
SIDE={'right':'下家','left':'上家','across':'对家'}
SUITS={'m':'万','p':'筒','s':'索'}


@lru_cache(maxsize=10000)
def distance(tiles,players=4,exhausted=()):
    from analysis_board import depth
    counts=[0]*34
    for t in tiles:
        counts[index(t)]+=1
    return depth(tuple(counts),players,all(counts[i] for i in exhausted))


@dataclass(frozen=True)
class Risk:
    level:int
    score:int
    reason:str


@dataclass
class Defense:
    risks:dict
    stage:int
    reason:str
    standing:str
    depth:int
    locked:bool=False
    players:int=4
    exhausted:tuple=()
    flushes:tuple=()
    seats:dict|None=None

    def line(self,enabled):
        mode='本家已立直' if self.locked else MODES[self.stage]
        return ' · '.join(x for x in (mode if enabled or self.locked else '评估 '+mode,self.standing,self.reason) if x)

    def discard(self,names,legal,base):
        """谨慎模式只在同向听内避险。弃和允许退向听，全力防守首先最小化风险。"""
        if self.locked or self.stage==0 or self.depth<0 or base not in legal:
            return base
        value=self.risks[base]
        if not value.score or (self.stage==1 and value.level<3):
            return base
        candidates=[]
        for t in dict.fromkeys(legal):
            risk=self.risks[t]
            rest=list(names)
            rest.remove(t)
            d=distance(tuple(sorted(rest)),self.players,self.exhausted)
            candidates.append((t,risk,d))
        orig=next(d for t,_,d in candidates if t==base)
        if self.stage==1:
            # 不把模型原本的防守换成更冒险的打法。
            better=[v for v in candidates if v[2]<=orig and v[1].level<value.level]
            return min(better,key=lambda v:(v[1].score,v[2]))[0] if better else base
        def loss(v):
            t,r,d=v
            penalty=0 if self.stage==3 else 9*max(0,d-self.depth)
            return (r.score+penalty,t!=base,d,t.startswith('0'))
        return min(candidates,key=loss)[0]


def danger(t,genbutsu,seen,dora,players):
    if t in genbutsu:
        return 0,'现物'
    num,suit=int(t[0]),t[1]
    if suit=='z' or (players==3 and suit=='m'):
        # 字牌和三麻一九万没有顺子，仍可能单骑或国士。
        value=(65,65,43,18,8)[min(4,seen[t])]
        why='生张' if seen[t]<=1 else '可见多张'
    else:
        value=81 if 4<=num<=6 else 69 if 3<=num<=7 else 56 if num in (2,8) else 46
        why='无筋'
        ends=[str(n)+suit for n in (num-3,num+3) if 1<=n<=9]
        hits=sum(e in genbutsu for e in ends)
        if hits:
            value-=34 if hits==len(ends) else 15
            why='筋' if hits==len(ends) else '半筋'
        # 对每一种可能的顺子检查是否有组成牌已四张可见。
        runs=[[str(j)+suit for j in range(start,start+3) if j!=num]
              for start in range(max(1,num-2),min(num,7)+1)]
        walls=sum(any(seen[x]>=4 for x in run) for run in runs)
        if walls:
            value-=round(35*walls/len(runs))
            why='壁'
        if seen[t]>=3:
            value-=6
    if t in dora:
        value+=14
        why+='宝牌'
    return max(6,value),why


def flush_suit(exposed,river,history,players):
    """两三副露时只推断打点倾向。单组牌、纯字牌副露、混合花色都不足以定色。"""
    if len(exposed) not in (2,3):
        return None
    suits={t[1] for group in exposed for t in group if t[1]!='z'}
    if len(suits)!=1:
        return None
    suit=next(iter(suits))
    if players==3 and suit=='m':
        return None
    # 被鸣走的同色弃牌也是反证。三麻的一九万本就常被丢弃，不能仅据此认定染手。
    if any(t[1]==suit for t in (*river,*history)):
        return None
    off=[t for t in river if t[1]!='z' and not (players==3 and t[1]=='m')]
    suited=sum(any(t[1]==suit for t in g) for g in exposed)
    needed=3 if suited>=2 else 4
    if len(off)<needed or len(set(map(normal,off)))<3:
        return None
    return suit


def flush_risk(tile,value,why,suit,groups):
    # 筋、壁仍有参考价值，但不能把同色幺九排在普通外色之前。字牌可作雀头或刻子。
    # 异色仍有普通手的放铳风险，不能标成现物，更不能抵消另一家的立直危险。
    if tile[1]==suit:
        floor,extra=(77,26) if groups==3 else (59,18)
        return max(floor,value+extra),'疑似染'+SUITS[suit]+'，'+why
    if tile[1]=='z':
        return value+(14 if groups==3 else 8),'染手字牌，'+why
    return max(6,round(value*(.55 if groups==3 else .75))),'染手外色，'+why


def assess(names,rivers,declared,indicators,players,*,melds=None,scores=None,seat=0,
           dealer=None,locked=False,historical=None,timing=None,all_seats=False):
    melds=melds or {}
    counts=Counter(normal(t) for t in names)
    counts.update(normal(t) for river in rivers.values() for t in river)
    counts.update(normal(t) for t in indicators)
    counts.update(normal(t) for groups in melds.values() for group in groups for t in group)
    bonus=[dora_of(t,players) for t in indicators]
    # 挂机者实际弃出的牌仍占实体张数。仅剔除据其牌河推测的主动威胁和筋，不修改牌谱。
    idle=timing.idle.difference(declared) if timing else frozenset()
    turns=max((len(row) for who,row in rivers.items() if who not in idle),default=0)
    late=turns>=12
    threats={}
    single_wait={}
    flushes={}
    for who,river in rivers.items():
        if who==seat or who in idle:
            continue
        exposed=[g for g in melds.get(who,()) if len(g)>=3]
        visible_bonus=sum(bonus.count(normal(t))+int(t.startswith('0')) for g in exposed for t in g)
        if players==3:
            visible_bonus+=sum(len(g)==1 and g[0]=='4z' for g in melds.get(who,()))
        if len(exposed)==4:
            # 四组已定，只剩单骑。对方仍可单骑别的花色，但那样会失去染手的打点。
            suits={t[1] for g in exposed for t in g if t[1]!='z'}
            suit=next(iter(suits)) if len(suits)==1 else None
            single_wait[who]=suit
            threats[who]='单骑'+(' · 疑似染'+dict(m='万',p='筒',s='索')[suit] if suit else '')
        elif who in declared:
            threats[who]='立直'
        elif suit:=flush_suit(exposed,river,(historical or {}).get(who,()),players):
            flushes[who]=(suit,len(exposed))
            kind='混一色' if any(t[1]=='z' for g in exposed for t in g) else '染手'
            threats[who]=f'疑似{kind}（{SUITS[suit]}）'
        elif players==3 and exposed and visible_bonus>=3 and turns>=6:
            threats[who]='明牌高打点'
        elif len(exposed)>=3 or len(exposed)>=2 and (late or visible_bonus>=2):
            threats[who]='多副露'
        elif late and len(river)>=12:
            threats[who]='终盘'
    # 明确立直或副露威胁出现后，不让单纯的巡目提示淹没这些对手的现物。
    if any(v!='终盘' for v in threats.values()):
        threats={k:v for k,v in threats.items() if v!='终盘'}
    active=list(threats) or [who for who in rivers if who!=seat and who not in idle]
    # 整场评估中保留非立直家的风险。挂机席只保留弱底值，不用其弃牌推断筋。
    seats=None
    if all_seats:
        active=[i for i in rivers if i!=seat]
        seats={i:dict(威胁=threats.get(i,''),挂机=i in idle,危险度={}) for i in active}
    safe={who:set(map(normal,rivers[who])) | (historical or {}).get(who,set()) for who in active}
    risks={}
    for tile in dict.fromkeys(names):
        per=[]
        signal=0
        for who in active:
            t=normal(tile)
            if who in single_wait and t not in safe[who]:
                suit=single_wait[who]
                v=(80,80,70,42,0)[min(4,counts[t])]
                why='单骑' if v else '四张可见，无法单骑'
                if v and suit and t[1] not in (suit,'z'):
                    v-=20
                    why+='，异色降打点'
                elif v and suit:
                    why+='，可成染手'
                    v+=8
                if v and t in bonus:
                    v+=14
                    why+='宝牌'
            else:
                v,why=danger(t,safe[who],counts,bonus,players)
            if all_seats and who in idle and v:
                v,why=6,'挂机席仍可能和牌'
            elif v:
                if who not in threats:
                    v=round(v*.47)
                elif threats[who]=='终盘':
                    v=round(v*.72)
                elif threats[who] in ('多副露','明牌高打点'):
                    v=round(v*.87)
                elif who in flushes:
                    v,why=flush_risk(t,v,why,*flushes[who])
                if who==dealer and who in threats:
                    v+=6
                if timing and who not in single_wait:
                    signal=max(signal,timing.risk[who,t])
            per.append((v,why))
            if seats is not None:
                seats[who]['危险度'][tile]=v
        peak,why=max(per,default=(38,'信息不足'))
        if idle and not threats and not peak and any(t not in (historical or {}).get(who,()) for who in idle):
            # 自动摸切仍可能自动和牌，不能因为排除了一个座位就把未知牌标成现物。
            peak,why=6,'挂机席仍可能和牌'
        score=peak+min(12,(sum(v for v,_ in per)-peak)//8)
        level=0 if score==0 else 1 if score<=32 else 2 if score<=54 else 3 if score<=76 else 4
        if signal>=.2 and level:
            # 等待时长只在同一档内打破平局，不得把现物、低危牌推成高危。
            extra=min(2 if signal>=1.25 else 1,(0,32,54,76,999)[level]-score)
            if extra:
                score+=extra
                why+=f'，停顿弱线索+{extra}'
        risks[tile]=Risk(level,score,why)
    from analysis_board import ORPHANS,TILES
    exhausted=tuple(i for i in ORPHANS if counts[TILES[i]]>=4)
    depth=distance(tuple(sorted(names)),players,exhausted)
    standing='点数未知'
    protect=chase=False
    if scores:
        own=scores[seat]
        rank=1+sum(s>own for s in scores)
        tied=scores.count(own)>1
        standing=f'{own}点 '+('并列' if tied else '')+f'第{rank}'
        gap=own-max(s for i,s in enumerate(scores) if i!=seat)
        protect=(gap>=8000 or (late and gap>0) or (rank<players and own>=35000 and not tied))
        chase=(rank==players and own<sorted(scores)[1]-3900)
    reach=sum(v=='立直' for v in threats.values())
    strong=reach or bool(single_wait or flushes) or '多副露' in threats.values() or '明牌高打点' in threats.values()
    if not threats:
        reason=f'末位追分 · 距上一位{sorted(scores)[1]-own}点' if chase else '暂无明显威胁'
        return Defense(risks,0,reason,standing,depth,locked,players,exhausted,seats=seats)
    priority=next((k for k,v in threats.items() if v=='立直'),
                  next(iter(single_wait),next(iter(flushes),next(iter(threats)))))
    if isinstance(priority,int):
        who=('自己','下家','对家','上家')[(priority-seat)%players] if players==4 else ('自己','下家','上家')[(priority-seat)%players]
        if priority==dealer:
            who+='庄'
    else:
        who=SIDE[priority]
    reason=f'{reach}家立直' if reach>=2 else who+threats[priority]
    if len(threats)>max(1,reach):
        reason+=f'等{len(threats)}家'
    pressure=(2 if strong else 0)+int(late)+int(dealer in declared)+2*int(reach>=2)
    if single_wait:
        pressure+=1+int(dealer in single_wait)
    elif flushes:
        pressure+=int(dealer in flushes or any(count==3 for _,count in flushes.values()))
    pressure+=2*int(protect)-int(chase)
    pressure+=min(2,max(0,depth))-2*int(depth<=0)
    stage=3 if pressure>=6 else 2 if pressure>=4 else 1 if pressure>=1 else 0
    if not strong:
        stage=min(stage,2 if protect and depth>=2 else 1)
    if protect:
        reason+='，保排名'
    elif chase:
        reason+='，末位追分'
    elif depth>0:
        reason+=f'，{depth}向听'
    else:
        reason+='，已听牌'
    return Defense(risks,stage,reason,standing,depth,locked,players,exhausted,
                   tuple((i,suit,n) for i,(suit,n) in flushes.items()),seats)


def network_defense(pos,timing=None,*,all_seats=False):
    start=pos.events[0]
    scores=list(start['scores'])
    history={i:set() for i in range(pos.players)}
    accepted=set()
    for e in pos.events:
        if e['type']=='reach_accepted':
            accepted.add(e['actor'])
            scores[e['actor']]-=1000
        if e['type']=='dahai':
            t=normal(from_mjai(e['pai']))
            history[e['actor']].add(t)
            for i in accepted:
                history[i].add(t)
    return assess(pos.names,dict(enumerate(pos.rivers)),pos.riichi,pos.doras,pos.players,
                  melds=dict(enumerate(pos.melds)),scores=scores,seat=pos.seat,dealer=start['oya'],
                  locked=pos.seat in pos.riichi,historical=history,timing=timing,all_seats=all_seats)


def visual_defense(names,marks,threats,indicators,players):
    sides=('own','right','left') if players==3 else ('own','right','across','left')
    rivers={k:[m.name for m in marks if m.seat==k] for k in sides}
    return assess(names,rivers,threats,indicators,players,seat='own')


def practice_defense(g,*,all_seats=False):
    env=g.env
    seat=0
    # 练习引擎的弃牌区保留被鸣走的牌，按实体编号去重。
    groups={i:[m.tiles for m in row] for i,row in enumerate(env.melds)}
    taken={t for row in groups.values() for group in row for t in group}
    history={i:set(normal(code(t)) for t in row) for i,row in enumerate(env.discards)}
    reached=set()
    for event in reversed(g.log):
        if event['type']=='start_kyoku':
            break
        if event['type']=='reach_accepted':
            reached.add(event['actor'])
    for event in reversed(g.log):
        if not reached or event['type']=='start_kyoku':
            break
        if event['type']=='reach_accepted':
            reached.discard(event['actor'])
        elif event['type']=='dahai':
            for i in reached:
                history[i].add(normal(from_mjai(event['pai'])))
    rivers={i:[code(t) for t in row if t not in taken] for i,row in enumerate(env.discards)}
    melds={i:[list(map(code,m)) for m in row] for i,row in groups.items()}
    if g.players==3:
        for i,tiles in enumerate(env.kita_tiles):
            melds[i].extend([code(t)] for t in tiles)
    declared={i for i,r in enumerate(env.riichi_declared) if r}
    return assess([code(t) for t in env.hands[seat]],rivers,declared,list(map(code,env.dora_indicators)),
                  g.players,seat=seat,dealer=env.oya,scores=list(env.scores()),melds=melds,
                  locked=seat in declared,historical=history,all_seats=all_seats)


def practice_order(d,ranking,hand):
    if d.locked or not d.stage or not ranking:
        return ranking
    if any(a.action_type in (Act.Tsumo,Act.Ron) for a,_ in ranking):
        return ranking
    discards=[code(a.tile) for a,_ in ranking if a.action_type==Act.Discard]
    if d.stage>=2 and not discards:
        return sorted(ranking,key=lambda v:v[0].action_type!=Act.Pass)
    if not discards or ranking[0][0].action_type!=Act.Discard and d.stage<2:
        return ranking
    t=d.discard(hand,discards,discards[0])
    return sorted(ranking,key=lambda v:not(v[0].action_type==Act.Discard and code(v[0].tile)==t))
