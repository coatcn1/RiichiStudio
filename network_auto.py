"""依据实时本家合法选项生成本地鼠标动作。以服务器返回的下一条动作核对结果。"""
from dataclasses import dataclass,replace
from collections import Counter
import random
import re
import cv2
import numpy as np
from analysis_board import suggest_kita
from engine import normal,label,TILES
from table_read import option_pair,call_prompt
from table_mode import kita_button
from action_timing import delay_ms

TITLES={0:'跳过',1:'打',2:'吃',3:'碰',4:'暗杠',5:'明杠',6:'加杠',7:'立直',8:'自摸',9:'荣和',10:'九种九牌',11:'拔北'}

@dataclass(frozen=True)
class Plan:
    op:int
    options:tuple
    tile:str=''
    consumed:tuple=()
    multiple:bool=False
    phase:str='first'
    groups:tuple=()

    @property
    def title(self):
        return TITLES[self.op]+(' · 打' if self.op==7 else '')+label(self.tile) if self.tile else TITLES[self.op]


def combinations(action,seat,op):
    for menu in action.get('ops',()):
        if menu['seat']==seat and op in menu['types']:
            ix=menu['types'].index(op)
            groups=menu.get('combinations',[])
            if ix<len(groups):
                return [tuple(re.findall('[0-9][mps]|[1-7]z',line)) for line in groups[ix]]
    return []


def plan_for(pos,record,choice,names,target,moves=None,votes=None):
    """只有实时末步中属于本人的操作可以形成计划。"""
    if not record.get('actions'):
        return None
    last=record['actions'][-1]
    offered=tuple(op for group in last.get('ops',()) if group['seat']==pos.seat for op in group['types'])
    if offered!=tuple(pos.options):
        return None
    ops=pos.options
    if not ops or any(x not in TITLES or not x for x in ops):
        return None
    a=record['actions'][-1]
    if record.get('mode')!='live' or record.get('ended') or pos.step!=len(record['actions'])-1:
        return None
    if 8 in ops or 9 in ops:
        return Plan(8 if 8 in ops else 9,ops)
    if pos.players==3:
        if pos.seat in pos.riichi:
            if 1 in ops and pos.drawn in names:
                return Plan(1,ops,pos.drawn)
            return None
        from sanma_policy import public_tiles,pon_reason
        if 11 in ops and suggest_kita(names,moves,public_tiles(pos)):
            return Plan(11,ops)
        if not pos.riichi and (4 in ops or 6 in ops) and 7 not in ops:
            op=4 if 4 in ops else 6
            options=combinations(a,pos.seat,op)
            if len(options)==1:
                return Plan(op,ops,consumed=options[0])
        if 1 in ops and moves:
            forbidden=set(t for c in combinations(a,pos.seat,1) for t in c)
            tile=next((t for t,_,_,_ in moves if t and t not in forbidden),None)
            if tile:
                reach=7 in ops and tile in {t for c in combinations(a,pos.seat,7) for t in c}
                return Plan(7 if reach else 1,ops,tile)
        if 3 in ops and pon_reason(pos,a.get('tile'),votes):
            choice=41
        else:
            return Plan(0,ops) if 1 not in ops else None
    if choice is None:
        return None
    if choice==45:
        return Plan(0,ops) if 1 not in ops else None
    if choice<=37:
        if target is None or not 0<=target<len(names):
            return None
        op=7 if choice==37 else 1
        allowed=combinations(a,pos.seat,op)
        tile=names[target]
        if op not in ops or (op==1 and (TILES[choice]!=tile or any(tile in c for c in allowed))):
            return None
        if op==7 and allowed and not any(normal(tile) in map(normal,c) for c in allowed):
            return None
        return Plan(op,ops,tile)
    if choice==42:
        kans=[v for v in ops if v in (4,5,6)]
        if len(kans)!=1:
            return None
        op=kans[0]
    else:
        op={38:2,39:2,40:2,41:3,44:10}.get(choice)
    if op not in ops:
        return None
    options=combinations(a,pos.seat,op)
    groups=tuple(options) if op==2 and len(options)>1 else ()
    if op==2:
        called=normal(a['tile'])
        low=int(called[0])-(choice-38)
        needed=sorted(str(n)+called[1] for n in range(low,low+3) if n!=int(called[0]))
        if not options:
            # 旧版扩展只报告能否吃。根据上家来牌和本家所有牌枚举合法组合。
            from itertools import combinations as pairs
            options=list({tuple(sorted(c)) for c in pairs(names,2) if
                          all(t[1]==called[1] for t in c) and
                          sorted([int(normal(t)[0]) for t in (*c,called)]) in
                          [list(range(i,i+3)) for i in range(1,8)]})
        valid=[c for c in options if sorted(map(normal,c))==needed]
        if not valid:
            return None
        use=max(valid,key=lambda c:sum(t.startswith('0') for t in c))
    elif options:
        use=max(options,key=lambda c:sum(t.startswith('0') for t in c))
    else:
        use=()
    return Plan(op,ops,consumed=use,multiple=len(options)>1,groups=groups)


def action_box(rgb,plan):
    if not option_pair(rgb):
        return None
    if plan.op==0:
        return (1173,768,1421,871)
    if plan.op==11:
        return kita_button(rgb)
    # 跳过键固定靠右。优先用吃、碰的独有底色区分同时出现的选项。
    buttons=sorted(set(plan.options)-{1})
    if not buttons or len(buttons)>4:
        return None
    if plan.op in (2,3):
        for i in range(len(buttons)):
            x=1008-285*i
            patch=rgb[793:852,x-84:x+84].astype('int16')
            r,g,b=patch.transpose(2,0,1)
            fill=((g>r+25)&(g>b+6)&(g>68)) if plan.op==2 else ((b>r+50)&(b>g+18)&(g>65))
            if fill.mean()>(.43 if plan.op==2 else .22):
                return (x-110,768,x+110,871)
        return None
    if len(buttons)>1:
        # 和牌、立直等复合提示只在右侧已确认其他按钮的情况下选择剩下的位置。
        if len(buttons)!=2 or call_prompt(rgb) not in ('吃','碰'):
            return None
        return (613,768,833,871)
    return (894,768,1122,871)


def prepare(obs,rgb,table_visible,timer):
    plan=obs.plan
    reason=''
    target=button=None
    if not plan:
        reason='等待本家操作'
    elif not table_visible or obs.dialog:
        reason='等待牌桌显示'
    elif not timer:
        reason='未确认倒计时'
    else:
        if plan.tile:
            target=max((i for i,c in enumerate(obs.cards) if c['name']==plan.tile),default=None)
            # 整手含赤五的计数已经匹配到本局唯一网络状态。非目标牌的低分不应阻止点击跳过等按钮。
            if target is None or obs.cards[target]['low'] or not bright(rgb,obs.cards[target]['quad']):
                reason='待确认可打牌'
        if plan.op!=1:
            button=action_box(rgb,plan)
            if not button:
                reason='等待操作按钮'
        elif len(obs.cards)%3!=2:
            reason='等待完整手牌'
    return replace(obs,blocked=reason,target=target,button=button)


def bright(rgb,box):
    x,y,r,b=box
    return np.percentile(rgb[y:b,x:r],85)>=175


def combination_box(rgb,needed):
    """在手牌上方找牌面组，只有整组与所需消耗牌唯一匹配时才可点。"""
    import hand
    band=rgb[530:908,140:1690]
    mask=((band.min(2)>153)&(np.ptp(band,axis=2)<53)).astype('uint8')
    contours,_=cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    cards=[]
    for contour in contours:
        x,y,w,h=cv2.boundingRect(contour)
        if not (35<=w<=118 and 68<=h<=174 and 1.25<h/w<1.95):
            continue
        name,score=hand.recognize_tile(cv2.cvtColor(band[y:y+h,x:x+w],cv2.COLOR_RGB2BGR))
        if name and score>.48:
            cards.append((x+140,y+530,w,h,name))
    matches=[]
    for x,y,w,h,name in cards:
        row=sorted(c for c in cards if abs(c[1]-y)<9 and abs(c[2]-w)<10)
        ix=next(i for i,c in enumerate(row) if c[0]==x)
        group=row[ix:ix+len(needed)]
        if any(abs(c[0]-x-w*i)>12 for i,c in enumerate(group)):
            continue
        if (ix and x-row[ix-1][0]<w+13) or (ix+len(group)<len(row) and row[ix+len(group)][0]-group[-1][0]<w+13):
            continue
        if Counter(c[-1] for c in group)==Counter(needed):
            matches.append((x,y,x+w,y+h))
    return matches[0] if len(matches)==1 else None


def followup_box(rgb,obs):
    import hand
    plan=obs.plan
    if plan.op==7:
        if option_pair(rgb) or obs.target is None:
            return None
        box=obs.cards[obs.target]['quad']
        if not bright(rgb,box):
            return None
        x,y,r,b=box
        tile,score=hand.recognize_tile(cv2.cvtColor(rgb[y:b,x:r],cv2.COLOR_RGB2BGR))
        return tuple(box) if tile==plan.tile and score>.45 else None
    if plan.multiple and plan.consumed:
        return combination_box(rgb,plan.consumed)
    return None


def valid_button(rgb,obs):
    if not obs.plan:
        return False
    if obs.plan.phase=='second':
        return bool(obs.button) and followup_box(rgb,obs)==obs.button
    if obs.plan.op==1:
        return (obs.target is not None and not obs.button and bright(rgb,obs.cards[obs.target]['quad'])
                and (not option_pair(rgb) or len(obs.plan.options)>1))
    return bool(obs.button) and action_box(rgb,obs.plan)==obs.button


def receipt(plan,seat,action):
    op=plan.op
    name=action['name']
    if op==0:
        return not (action.get('actor')==seat and name=='ChiPengGang')
    if op in (8,9):
        return name=='End' and any(w['seat']==seat and w['tsumo']==(op==8) for w in action.get('winners',()))
    if op==10:
        return name=='End' and action.get('reason')=='LiuJu'
    if action.get('actor')!=seat:
        return False
    if op in (1,7):
        return name=='DiscardTile' and action['tile']==plan.tile and bool(action.get('reach'))==(op==7)
    if op in (2,3,5):
        if name!='ChiPengGang' or action['kind']!={2:0,3:1,5:2}[op]:
            return False
        actual=[t for t,s in zip(action['tiles'],action['from']) if s==seat]
        return not plan.consumed or Counter(actual)==Counter(plan.consumed)
    if op in (4,6):
        return (name=='AnGangAddGang' and action['kind']==(3 if op==4 else 2)
                and (not plan.consumed or normal(action['tile'])==normal(plan.consumed[0])))
    return op==11 and name=='BaBei'


def chi_preempted(seat,discard,action):
    # 只有紧接上家弃牌、且副露中取走的确实是这一张时，才能排除点击异常。
    if (discard.get('name')!='DiscardTile' or discard.get('actor')!=(seat-1)%4
            or action.get('name')!='ChiPengGang' or action.get('kind') not in (1,2)):
        return False
    actor=action.get('actor')
    tiles=action.get('tiles',())
    sources=action.get('from',())
    if (actor not in range(4) or actor in (seat,discard['actor'])
            or len(tiles)!=2+action['kind'] or len(sources)!=len(tiles)):
        return False
    taken=[(s,t) for s,t in zip(sources,tiles) if s!=actor]
    tile=discard.get('tile')
    return (tile in TILES and taken==[(discard['actor'],tile)]
            and all(t in TILES and normal(t)==normal(tile) for t in tiles))


class NetworkGate:
    """单次点击必须等到对应步骤的回执。立直和多组合在同一网络步骤内多点一次。"""
    def __init__(self,lo=None,hi=None):
        self.lo,self.hi=lo,hi
        self.schedule=None
        self.timing=''
        self.failure=self.confirmed=self.action=''
        self.sent=False
        self.via_canvas=False
        self.reset()

    def reset(self):
        self.pending=None
        self.hover_page=None

    def check(self,now):
        if not self.failure and self.sent and not self.warned and now>self.deadline:
            self.failure='已尝试'+self.action+'，10 秒内没有收到服务器回执'
        return self.failure

    def take_warning(self,now):
        # 提醒已展示也不能忘记刚选过的立直或吃牌。继续核对原动作，避免回到第一层。
        reason=self.check(now)
        if reason and self.sent:
            self.warned=True
            self.failure=''
        return reason

    def observe(self,data):
        if not self.sent or not data:
            return
        key,rev,record=data
        version,group,step,seat=self.before.netid
        if key!=version[0] or record['mode']!='live':
            self.failure='牌局切换，无法核对上次操作'
            self.sent=False
            self.reset()
        elif len(record['actions'])>step+1:
            actual=record['actions'][step+1]
            if receipt(self.before.plan,seat,actual):
                # 跳过没有独立事件，其他玩家的操作或超时也会推动牌局，不能据此确认点击被接收。
                self.confirmed=('跳过后牌局已推进，未单独确认点击' if self.before.plan.op==0
                                else '牌局动作与建议一致 · '+self.action+' · 输入来源未确认')
            elif self.before.plan.op==2 and chi_preempted(seat,record['actions'][step],actual):
                call='碰' if actual['kind']==1 else '明杠'
                self.confirmed=f"他家优先{call}{label(record['actions'][step]['tile'])}，吃牌取消"
            elif actual.get('actor')==seat and actual.get('name')=='DiscardTile':
                result=('立直后' if actual.get('reach') else '')+('摸切' if actual.get('drawn') else '打出')
                self.failure='建议'+self.action+'，实际'+result+label(actual['tile'])
            else:
                self.failure='已尝试'+self.action+'，服务器返回了其他动作'
            self.sent=False
            self.reset()

    def advance(self,obs,now):
        if self.check(now) or obs.blocked or not obs.plan or not obs.netid:
            self.reset()
            return False
        if obs.offered_at is not None and now+.45>=obs.offered_at+obs.budget_ms/1000:
            self.reset()
            return False
        if self.sent:
            before=self.before
            if before.netid!=obs.netid:
                return False
            if obs.plan.phase=='retry':
                if (before.plan.phase not in ('first','second','retry') or obs.plan!=replace(before.plan,phase='retry')
                        or before.plan.phase=='retry' and now-self.clicked_at<1.4
                        or before.button!=obs.button or before.target!=obs.target):
                    return False
            elif before.plan.phase!='first':
                return False
            elif obs.plan.phase=='first':
                # 二次确认出牌会把选中的那张牌持续抬起。只有同一步、同一手牌、同一位置真的升起才确认。
                if (obs.plan!=before.plan or obs.plan.op!=1 or obs.target!=before.target
                        or obs.view!=before.view or obs.size!=before.size or now-self.clicked_at<.75
                        or [c['name'] for c in obs.cards]!=[c['name'] for c in before.cards]):
                    return False
                x,y,r,b=before.cards[before.target]['quad']
                x2,y2,r2,b2=obs.cards[obs.target]['quad']
                if max(abs(x-x2),abs(r-r2))>5 or not (24<=y-y2<=70 and 24<=b-b2<=70):
                    self.reset()
                    return False
                obs.plan=replace(obs.plan,phase='confirm')
            elif obs.plan.phase!='second':
                return False
        key=(obs.netid,obs.view,obs.size,obs.button,obs.target,obs.plan,
             tuple((c['name'],tuple(c['quad'])) for c in obs.cards))
        if self.pending!=key:
            self.pending=key
            self.hover_page=None
            if self.sent:
                self.until=now+.08
            elif self.lo is not None:
                self.until=now+random.randint(self.lo,self.hi)/1000
            else:
                # 同一步窗口缩放、短暂失焦或画面重定位不叠加随机延迟。
                task=obs.netid,obs.plan
                if self.schedule!=task:
                    self.schedule=task
                    kind='操作'
                    if obs.plan.op==1 and not obs.button:
                        kind='摸切' if obs.cards[obs.target].get('drawn') else '换牌'
                    elif obs.plan.op==0:
                        kind='跳过'
                    elif obs.plan.op in (2,3,4,5,6,11):
                        kind='鸣牌'
                    elif obs.plan.op==7:
                        kind='立直'
                    followup=obs.plan.op==7 or obs.plan.multiple
                    pause=delay_ms(kind,obs.budget_ms,followup)
                    if obs.plan.op in (8,9):
                        pause=min(pause,1000)
                    if obs.plan.op==0 and obs.plan.options and set(obs.plan.options)<={2,3,5}:
                        # 为限时吃碰的常规补点与最后的禁鸣恢复留出时间。
                        pause=min(pause,max(1000,obs.budget_ms-3350))
                    self.timing=f'{kind} · 目标 {pause/1000:.2f} 秒'
                    started=obs.offered_at if obs.offered_at is not None else now
                    self.until=started+pause/1000
            return False
        return now>=self.until

    def clicked(self,obs,now):
        if not self.sent:
            self.first_at=now
            self.call_switch_tried=False
            self.deadline=now+10
            self.attempts=0
            self.warned=False
        self.attempts+=1
        self.sent=True
        self.clicked_at=now
        self.before=obs
        self.action=obs.plan.title
        self.reset()
