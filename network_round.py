"""将本家可见的网络事件重建为单局状态。牌谱与实时消息共用同一套转换。"""
from collections import Counter
from dataclasses import dataclass,replace
import json

import numpy as np
from engine import TILES,PlayerState,session,normal,index,label
from river import RiverTile
from table_read import grid

SEATS={4:('own','right','across','left'),3:('own','right','left')}
MOVES=('立直','吃（低）','吃（中）','吃（高）','碰','杠','和牌','九种九牌','跳过')


def require(ok):
    if not ok:
        raise ValueError('牌桌动作不完整')


def tile(t):
    require(t in TILES)
    if t.endswith('z'):
        return 'ESWNPFC'[int(t[0])-1]
    return '5'+t[1]+'r' if t[0]=='0' else t


class SeatPending(ValueError):
    """非庄家发牌时还没有能唯一确认自风的信息。"""


def live_seat(actions):
    first=actions[0]
    seats=set()
    if len(first['hands'][0])==14:
        seats.add(first['dealer'])
    for a in actions:
        seats.update(op['seat'] for op in a.get('ops',()))
        if a['name']=='DealTile' and a['tile']!='?':
            seats.add(a['actor'])
    if not seats:
        raise SeatPending('等待本家座位')
    require(len(seats)==1)
    return seats.pop()


def bot_seat(room,n):
    if not isinstance(room,dict) or room.get('players')!=n:
        return None
    bots=room.get('bots')
    if (not isinstance(bots,list) or len(bots)!=n or not all(type(x) is bool for x in bots)
            or bots.count(False)!=1 or room.get('ranked') or room.get('contest')):
        return None
    return bots.index(False)


def ai_room(room,n):
    # 人机一局战会给每位电脑分配非零座位编号。使用友人场的人机标志，不用编号推断真人视角。
    return bool(isinstance(room,dict) and room.get('players')==n and room.get('category')==1
                and room.get('friend') is True and room.get('ai') is True
                and not room.get('ranked') and not room.get('contest'))


def room_label(room,n):
    if not room:
        return '房型未知'
    if room.get('contest'):
        return '比赛场'
    if room.get('ranked'):
        return '匹配场'
    if ai_room(room,n):
        return '纯人机'
    if room.get('friend') or room.get('category')==1:
        return '友人场'
    return '房型'+str(room.get('category','未知'))


def settlement(record):
    """以起止分数计算整局得失，含立直供托。旧扩展的单次负分字段可能已被舍入。"""
    actions=record['actions']
    last=actions[-1]
    reason=last.get('reason')
    if reason!='Hule':
        return {'LiuJu':'途中流局','NoTile':'荒牌流局'}.get(reason,'结算')
    try:
        seat=live_seat(actions)
        winners=last['winners']
        win=next((w for w in winners if w['seat']==seat),None)
        if win:
            outcome='自摸' if win['tsumo'] else '荣和'
        elif any(w['tsumo'] for w in winners):
            outcome='对手自摸'
        else:
            outcome='放铳' if actions[-2].get('actor')==seat else '对手荣和'
        final=last['scores'][seat]
        net=final-actions[0]['scores'][seat]
        return f'{outcome} · {final} 点（{net:+d}）'
    except (KeyError,ValueError,TypeError,IndexError,AttributeError):
        return '和牌结算'


@dataclass(frozen=True)
class Position:
    group: tuple
    step: int
    seat: int
    hand: tuple
    drawn: str | None
    rivers: tuple
    melds: tuple
    riichi: tuple
    doras: tuple
    events: tuple
    options: tuple
    last: str
    timing: object=None
    cuts: tuple=()

    @property
    def players(self):
        return len(self.rivers)

    @property
    def names(self):
        return self.hand+((self.drawn,) if self.drawn else ())

    @property
    def title(self):
        _,wind,dealer,honba=self.group
        return '东南西北'[wind]+str(dealer+1)+'局'+(f' {honba}本场' if honba else '')

    def side(self,actor):
        return SEATS[self.players][(actor-self.seat)%self.players]

    def public_events(self,start=0):
        # 摸切标签与原始事件分开，不把显示字段传给模型。被鸣走的牌在动作日志中仍然保留。
        cuts=dict(self.cuts)
        for i in range(start,len(self.events)):
            yield self.events[i],cuts.get(i,'')

    def marks(self,observed,upper=None):
        marks=[]
        styles=[[] for _ in self.rivers]
        for event,style in self.public_events():
            if event['type']=='dahai':
                styles[event['actor']].append(style)
            elif event['type'] in ('chi','pon','daiminkan') and styles[event['target']]:
                styles[event['target']].pop()
        for actor,river in enumerate(self.rivers):
            seat=self.side(actor)
            known=[m for m in observed if m.seat==seat]
            for i,name in enumerate(river):
                # 优先使用画面实测框，漏读时用标准牌桌投影。横牌的实际宽度可能不同。
                if len(known)==len(river):
                    box=known[i].box
                elif i<18:
                    pts=grid('across' if seat==upper else seat,*divmod(i,6))
                    x,y=np.min(pts,axis=0)
                    r,b=np.max(pts,axis=0)
                    box=tuple(map(round,(x,y,r,b)))
                else:
                    box=(0,0,0,0)
                style=styles[actor][i] if len(styles[actor])==len(river) else ''
                marks.append(RiverTile(seat,name,box,style))
        return tuple(marks)


def positions(actions,seat,number=1,replay=False):
    """从本局起点向前重放。只向模型提供本家的起手、摸牌和公共信息。"""
    first=actions[0]
    scores=first['scores']
    n=len(scores)
    require(first['name']=='NewRound' and n in (3,4) and 0<=seat<n and len(actions)<=512)
    dealer=first['dealer']
    wind=first['wind']
    honba=first['honba']
    require(0<=dealer<n and 0<=wind<=3 and 0<=honba<=255 and 0<=first['sticks']<=255)
    require(all(isinstance(v,int) and -1000000<v<1000000 for v in scores))
    initial=first['hands'][seat if replay else 0]
    require(len(initial)==13+(dealer==seat))
    held=list(initial[:13])
    draw=initial[-1] if seat==dealer else None
    hands=[['?']*13 for _ in scores]
    hands[seat]=list(map(tile,held))
    doras=list(first['doras'])
    require(len(doras)==1)
    events=[dict(type='start_kyoku',bakaze='ESWN'[wind],kyoku=dealer+1,oya=dealer,honba=honba,
                 kyotaku=first['sticks'],scores=scores,tehais=hands,dora_marker=tile(doras[0])),
            dict(type='tsumo',actor=dealer,pai=tile(draw) if draw else '?')]
    rivers=[[] for _ in scores]
    cuts=[]
    melds=[[] for _ in scores]
    declared=[]
    pending=None
    for step,a in enumerate(actions):
        name=a['name']
        if name=='End':
            break
        if step:
            actor=a['actor']
            require(0<=actor<n)
            if pending is not None:
                events.append(dict(type='reach_accepted',actor=pending))
                pending=None
            new=a.get('doras',[])
            if new:
                require(new[:len(doras)]==doras and len(new)<=5)
                for d in new[len(doras):]:
                    events.append(dict(type='dora',dora_marker=tile(d)))
                doras=list(new)
            if name=='DealTile':
                if actor==seat:
                    require(draw is None)
                    draw=a['tile']
                events.append(dict(type='tsumo',actor=actor,pai=tile(draw) if actor==seat else '?'))
            elif name=='DiscardTile':
                t=a['tile']
                if actor==seat:
                    if draw:
                        held.append(draw)
                        draw=None
                    held.remove(t)
                if a.get('reach'):
                    declared.append(actor)
                    pending=actor
                    events.append(dict(type='reach',actor=actor))
                rivers[actor].append(t)
                # 庄家的十四张一起发，首打没有单独的摸牌。其余按协议标志区分，同牌换打也不猜。
                style=('首打' if step==1 else '摸切' if a.get('drawn') is True else
                       '手切' if a.get('drawn') is False or actions[step-1]['name']=='ChiPengGang' else '')
                cuts.append((len(events),style))
                events.append(dict(type='dahai',actor=actor,pai=tile(t),tsumogiri=bool(a.get('drawn'))))
            elif name=='ChiPengGang':
                kind=a['kind']
                require(kind in (0,1,2) and not (n==3 and kind==0))
                tiles=a['tiles']
                require(len(tiles)==len(a['from'])==3+(kind==2))
                taken=[i for i,x in enumerate(a['from']) if x!=actor]
                require(len(taken)==1)
                i=taken[0]
                target=a['from'][i]
                require(0<=target<n and rivers[target] and rivers[target][-1]==tiles[i])
                rivers[target].pop()
                consumed=tiles[:i]+tiles[i+1:]
                if actor==seat:
                    for t in consumed:
                        held.remove(t)
                melds[actor].append(tuple(tiles))
                events.append(dict(type=('chi','pon','daiminkan')[kind],actor=actor,target=target,
                                   pai=tile(tiles[i]),consumed=list(map(tile,consumed))))
            elif name in ('AnGangAddGang','BaBei'):
                if actor==seat and draw:
                    held.append(draw)
                    draw=None
                if name=='BaBei':
                    require(n==3)
                    if actor==seat:
                        held.remove('4z')
                    melds[actor].append(('4z',))
                    events.append(dict(type='nukidora',actor=actor,pai='N'))
                elif a['kind']==3:
                    t=normal(a['tile'])
                    tiles=[t]*4
                    if actor==seat:
                        tiles=[x for x in held if normal(x)==t]
                        require(len(tiles)==4)
                        for x in tiles:
                            held.remove(x)
                    elif t[0]=='5' and t[1]!='z':
                        tiles[0]='0'+t[1]
                    melds[actor].append(tuple(tiles))
                    events.append(dict(type='ankan',actor=actor,consumed=list(map(tile,tiles))))
                else:
                    require(a['kind']==2)
                    t=a['tile']
                    old=next(m for m in melds[actor] if len(m)==3 and all(normal(x)==normal(t) for x in m))
                    if actor==seat:
                        held.remove(t)
                    melds[actor][melds[actor].index(old)]=old+(t,)
                    events.append(dict(type='kakan',actor=actor,pai=tile(t),consumed=list(map(tile,old))))
            else:
                raise ValueError('不支持的牌桌动作')
        options=tuple(v for op in a.get('ops',()) if op['seat']==seat for v in op['types'])
        yield Position((number,wind,dealer,honba),step,seat,tuple(sorted(held,key=index)),draw,
                       tuple(map(tuple,rivers)),tuple(map(tuple,melds)),tuple(declared),tuple(doras),
                       tuple(events),options,name,cuts=tuple(cuts))


def timeline(record):
    actions=record['actions']
    if record['mode']=='live':
        if record.get('ended') or actions[-1]['name']=='End':
            return []
        seat=bot_seat(record.get('room'),len(actions[0]['scores']))
        if seat is None:
            seat=live_seat(actions)
        elif (len(actions[0]['hands'][0])==14 or any(a.get('ops') or
                (a['name']=='DealTile' and a['tile']!='?') for a in actions)):
            require(live_seat(actions)==seat)
        states=list(positions(actions,seat,record['serial']))
        pos=states[-1]
        activity=record.get('_activity')
        if record.get('_gaps') or record.get('_draw_ms') or (activity and activity.idle):
            from reaction import analyze
            pos=replace(pos,timing=analyze(states,actions,record.get('_gaps',{}),
                                           record.get('_draw_ms'),record.get('room'),activity))
        return [pos]
    groups=[]
    for a in actions:
        if a['name']=='NewRound':
            groups.append([])
        if groups:
            groups[-1].append(a)
    require(0<len(groups)<=64)
    result=[]
    for i,group in enumerate(groups,1):
        for seat in range(len(group[0]['scores'])):
            result.extend(positions(group,seat,i,True))
    return result


def mortal(pos,scores=None,ids=None):
    require(pos.players==4)
    state=PlayerState(pos.seat)
    for event in pos.events:
        state.update(json.dumps(event,separators=(',',':')))
    if not state.last_cans.can_act:
        return None
    obs,mask=state.encode_obs(4,False)
    legal=np.flatnonzero(mask)
    if not len(legal):
        return None
    # 若允许吃碰等响应，使用模型的合法动作掩码，绝不对非法动作参与排序。
    q=session('Mortal-S42-onnx').run(None,{'obs':obs[None],'mask':mask[None]})[0][0]
    require(len(q)==46 and np.isfinite(q[legal]).all())
    order=sorted(legal,key=lambda i:-q[i])
    if scores is not None:
        # 留下这一次推理的合法动作分数，不重新推理，也不把分数解释为概率。
        scores.extend((move_text(int(i)),float(q[i])) for i in order)
    if ids is not None:
        # 同一排序同时提供给需要动作编号的调用方，例如自家基础牌风。
        ids.extend(int(i) for i in order)
    choice=int(legal[q[legal].argmax()])
    if choice<37:
        require(TILES[choice] in pos.names)
    return choice


def move_text(choice):
    if choice is None:
        return '等待操作'
    return '打'+label(TILES[choice]) if choice<37 else MOVES[choice-37]
