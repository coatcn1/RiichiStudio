"""按座位判断摸切节奏。只有持续挂机标记跨局，上一局牌河和短时异常不继承。"""
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import json
import time


@dataclass(frozen=True)
class Activity:
    history:tuple
    pending:frozenset
    carried:frozenset

    @property
    def idle(self):
        return self.history[-1]


def observe(actions,n,seat,draw_ms,room=None,*,start=0,carry=(),states=None):
    room=room or {}
    bots=room.get('bots') or ()
    skip={seat}
    if room.get('ai'):
        skip.update(range(n))
    elif isinstance(bots,(tuple,list)) and len(bots)==n:
        skip.update(i for i,v in enumerate(bots) if v is True)
    played=set()
    manual=set()
    declared=set()
    slow=Counter()
    uneven=Counter()
    runs={}
    idle=set()
    waiting=set()
    carried=set(carry)-skip
    history=[]
    for i,a in enumerate(actions):
        who=a.get('actor')
        kind=a['name']
        if a.get('reach') or (states is not None and who in states[i].riichi):
            declared.add(who)
        if i==start:
            idle.update(carried-declared)
        if ((i<=start and carry) or who is None or who in skip or kind in ('DealTile','NewRound','End')
                or (i==1 and kind=='DiscardTile' and actions[0]['name']=='NewRound' and not a.get('reach'))):
            # 庄家首打没有独立摸牌，协议的非摸切标记不能证明已经恢复。
            history.append(frozenset(idle))
            continue
        ms=draw_ms.get(i)
        if kind=='DiscardTile' and ms and 1250<ms<6500:
            manual.add(who)
        if kind!='DiscardTile' or not a.get('drawn') or who in declared:
            played.add(who)
            slow[who]=uneven[who]=0
            runs.pop(who,None)
            waiting.discard(who)
            idle.discard(who)
            carried.discard(who)
        elif who in idle:
            # 断流、补录或从一秒切换为半秒都不是回归。连续两次有明显思考时间的摸切才解除。
            if ms is not None and ms>0:
                uneven[who]=uneven[who]+1 if 1250<ms<6500 else 0
                if uneven[who]>=2:
                    idle.remove(who)
                    carried.discard(who)
                    played.add(who)
                    runs.pop(who,None)
                    slow[who]=uneven[who]=0
        else:
            band=next((x for x in (500,1000) if ms and abs(ms-x)<=125),None)
            if not band:
                runs.pop(who,None)
                slow[who]=slow[who]+1 if ms and ms>=6500 else 0
                if not slow[who]:
                    waiting.discard(who)
                elif ms>=15000 or slow[who]>=2:
                    waiting.add(who)
            else:
                old,series=runs.get(who,(None,[]))
                if old and old!=band:
                    slow[who]=0
                    waiting.discard(who)
                series=(series if old==band else [])+[ms]
                runs[who]=band,series[-8:]
                # 短时掉线或长考只观察。中途直接开始托管时，要求更长且稳定的定时序列。
                if ((slow[who]>=2 and len(series)>=3) or (who not in played and len(series)>=7)
                        or (who in manual and len(series)>=8 and max(series[-8:])-min(series[-8:])<=120)):
                    idle.add(who)
                    waiting.discard(who)
        history.append(frozenset(idle))
    return Activity(tuple(history),frozenset(waiting),frozenset(carried))


def digest(value):
    return sha256(json.dumps(value,separators=(',',':'),sort_keys=True).encode()).hexdigest()[:32]


def continued(last,source,serial,first,seat,stamp):
    """核对同页、座位、局序和结算。绝不根据同一名次或局名找回另一场的席位。"""
    if not last or last.get('source')!=source or last.get('seat')!=seat:
        return False
    n=len(first['scores'])
    if serial!=last['serial']+1 or not 0<=stamp-last['at']<=1800:
        return False
    hand=first['wind']*n+first['dealer']
    honba=first['honba']
    if not hand and not honba:
        return False
    if last.get('final') and last['final']!=first['scores']:
        return False
    return (hand==last['hand'] and honba==last['honba']+1 or
            hand==last['hand']+1 and honba in (0,last['honba']+1))


class SeatMemory:
    """以扩展已给出的页面随机标识隔离对局。快照只在本机保留，不记录账号或原始牌面。"""
    def __init__(self,last=None,save=None):
        self.last=last
        self.save=save
        self.current=None
        self.start=0
        self.carry=()
        self.timed=False

    def update(self,page,record,seat,stamp=None):
        stamp=int(time.time()) if stamp is None else stamp
        actions=record['actions']
        first=actions[0]
        serial=record['serial']
        n=len(first['scores'])
        room=record.get('room') or {}
        source=digest([page,n]+[room.get(k) for k in ('category','mode','ranked','friend','contest','ai','bots')])
        identity=digest([source,seat,first])
        key=(serial,identity)
        last=self.last
        if key!=self.current:
            self.start=0
            self.carry=()
            if last:
                try:
                    same=(identity==last['identity'] and 0<=stamp-last['at']<=1800 and
                          (serial==last['serial'] or (record.get('restored') and serial==last['serial']+1))
                          and 0<=last['step']<len(actions))
                    if same or continued(last,source,serial,first,seat,stamp):
                        self.start=last['step'] if same else 0
                        self.carry=tuple(i for i in last['idle'] if type(i) is int and 0<=i<n)
                except (KeyError,TypeError,ValueError):
                    self.start=0
                    self.carry=()
            self.current=key
        elif last and self.timed and not record.get('_draw_ms') and last['step']<len(actions):
            # 心跳中断会丢弃本局时差。保留已经确认的席位，并检查断流期间补回的主动动作。
            self.start=last['step']
            self.carry=last['idle']
        self.timed=bool(record.get('_draw_ms'))
        result=observe(actions,n,seat,record.get('_draw_ms',{}),room,start=self.start,carry=self.carry)
        end=actions[-1]
        final=end.get('scores') if end['name']=='End' else None
        if result.idle:
            current=dict(source=source,identity=identity,seat=seat,serial=serial,hand=n*first['wind']+first['dealer'],
                         honba=first['honba'],step=len(actions)-1,idle=sorted(result.idle),final=final,at=stamp)
        else:
            current=None
        if self.save and (not current or not last or key!=(last.get('serial'),last.get('identity'))
                          or current['idle']!=last['idle'] or end['name']=='End') and (last or current):
            self.save(current)
        self.last=current
        return result
