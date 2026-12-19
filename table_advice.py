"""只利用当前可见牌张的牌效和防守建议。"""
from collections import Counter
from engine import normal,label
from analysis_board import efficiency,dora_of
from table_read import SEATS


def rank_discards(moves,names,river,indicators,players,threats,future=None,trace=None,scores=None):
    if not moves or not moves[0][0]:
        return moves,''
    visible=Counter(normal(m.name) for m in river)
    visible.update(map(normal,indicators))
    hand=Counter(map(normal,names))
    dora=[dora_of(n,players) for n in indicators]
    if players==3:
        from sanma_model import sanma_values,opening_reason
        if future is None:
            future=sanma_values(names,[m.name for m in river]+list(indicators),moves,dora,threats,trace=trace)
    safe={s:{normal(m.name) for m in river if m.seat==s} for s in threats}
    def score(move):
        tile,depth,n,_=move
        t=normal(tile)
        # 保持向听优先，落后时对立直者的现物优先于小幅进张优势。
        protection=sum(t in tiles for tiles in safe.values())
        value=(dora.count(t)+int(tile.startswith('0')))*4
        dead=visible[t]>=3 and t.endswith('z')
        isolated=t.endswith('z') and hand[t]==1
        return (n==0,depth,-protection*(9 if depth>=2 else 3)-n+value-3*dead-(future or {}).get(tile,0),
                not isolated,-visible[t] if isolated else 0,tile.startswith('0'))
    ordered=sorted(moves,key=score)
    if scores is not None:
        scores.update((move[0],-score(move)[2]) for move in moves)
    if trace is not None:
        trace['弃牌比较']=[dict(打=t,向听=s,进张上限=n,进张=draws,
                             改良与起手修正=round((future or {}).get(t,0),4),
                             排序代价=round(score(move)[2],4))
                         for move in ordered for t,s,n,draws in [move]]
        trace['排序规则']='优先仍有进张、向听更低，再比较代价（越低越优），含进张、改良、宝牌与现物修正'
    t=normal(ordered[0][0])
    reason=''
    for seat,tiles in safe.items():
        if t in tiles:
            reason=SEATS[seat]+'立直现物'
            break
    if not reason and visible[t]>=3 and t.endswith('z'):
        reason='已见另三张'+label(t)
    if not reason and players==3:
        reason=opening_reason(names,ordered[0])
    if not reason and any(hand[d] and d!=t for d in dora):
        reason='保留宝牌'+label(next(d for d in dora if hand[d] and d!=t))
    if trace is not None:
        trace['牌效首选']=ordered[0][0]
        trace['牌效理由']=reason or '按向听和综合代价排序'
    return ordered,reason


def offered_tile(rgb,call,names,river):
    # 只接受对方最后一张、带高亮且能与自己的手牌组合的牌。
    last={m.seat:m for m in river if m.seat!='own'}
    counts=Counter(map(normal,names))
    candidates=[]
    for seat,m in last.items():
        t=normal(m.name)
        if call=='碰' and counts[t]<2:
            continue
        if call=='吃':
            if seat!='left' or t.endswith('z'):
                continue
            if not any(all(counts[str(int(t[0])+d)+t[1]] for d in pair)
                       for pair in [(-2,-1),(-1,1),(1,2)]):
                continue
        l,y,r,b=m.box
        red,g,blue=rgb[y-5:b+5,l-5:r+5].astype('int16').transpose(2,0,1)
        glow=((blue>200)&(red>g+26)&(blue>g+35)).mean()
        if glow>.035:
            candidates.append((glow,m.name))
    return max(candidates)[1] if candidates else None


def call_advice(call,offer,names,moves,players,threats):
    if not offer:
        return '可'+call+' · 请确认来牌',False
    text='可'+call+label(offer)+' · '
    if threats:
        return text+SEATS[threats[0]]+'立直，建议跳过',True
    if len(names)%3!=1 or not moves:
        return text+'请手动确认',False
    # 三元牌可确定役种。其他牌只在手牌全部为中张且能加速时推荐副露。
    t=normal(offer)
    options=[]
    if call=='碰':
        options=[(t,t)]
    elif t[1]!='z':
        options=[tuple(str(int(t[0])+d)+t[1] for d in pair)
                 for pair in [(-2,-1),(-1,1),(1,2)]]
    hand=list(map(normal,names))
    for pair in options:
        rest=hand.copy()
        for tile in pair:
            if tile not in rest:
                break
            rest.remove(tile)
        else:
            if len(rest)<2:
                continue
            next_moves=efficiency(rest,players=players)
            for out,depth,n,_ in next_moves:
                if out==t or depth>=moves[0][1] or not n:
                    continue
                if call=='吃' and sorted([*pair,out]) in [[str(k)+t[1] for k in range(i,i+3)] for i in range(1,8)]:
                    continue
                if t in ('5z','6z','7z'):
                    return text+'建议碰，役牌降向听',False
                after=rest.copy()
                after.remove(out)
                if len(names)==13 and all(z[1]!='z' and z[0] not in '19' for z in [*after,*pair,t]):
                    return text+'可走断幺九，降向听',False
    return text+('建议跳过，保留门清' if len(names)==13 else '建议跳过，未确认收益'),True

