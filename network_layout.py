"""纯网络模式只以浏览器页面矩形和本家牌局事件投影标准牌槽。"""
from dataclasses import replace
from collections import Counter
from engine import index,normal,label
from network_auto import TITLES
from overlay_hints import MAIN,PASS,Hint,menu_banner


def table_area(page):
    x,y,r,b=page
    width,height=r-x,b-y
    if width<800 or height<450:
        return None
    scale=min(width/1920,height/1080)
    w,h=round(1920*scale),round(1080*scale)
    l,t=x+round((width-w)/2),y+round((height-h)/2)
    return l,t,l+w,t+h


def slot_order(pos):
    # 庄家开局的最后一张只代表发牌包顺序。客户端把十四张一起理牌，排序后末张单独放置。
    # 保留网络事件的原始手牌与摸牌，后续真实摸牌、拔北补牌、杠后补牌都不能一起排序。
    order=range(len(pos.names))
    if pos.step==0 and pos.last=='NewRound' and pos.drawn and len(pos.names)==14:
        return tuple(sorted(order,key=lambda i:index(pos.names[i])))
    return tuple(order)


def slots(pos,order=None):
    # 标准自动理牌布局中，副露缩短右端；摸牌另留间隙，吃碰后的弃牌没有这个间隙。
    for i,j in enumerate(slot_order(pos) if order is None else order):
        t=pos.names[j]
        drawn=bool(pos.drawn and i==len(pos.hand))
        x=round(222+94.8*i+(30 if drawn else 0))
        yield dict(name=t,quad=(x,922,x+93,1075),low=False,drawn=drawn)


def opening_delay(pos,budget_ms):
    # 庄家发牌和理牌共用一个网络步骤。非庄家只在第一次实际摸牌时稍慢，不能拖延抢和。
    if not pos.drawn or not (1 in pos.options and 8 not in pos.options):
        return .35
    if pos.step==0:
        delay=3.2
    elif not pos.rivers[pos.seat] and not pos.melds[pos.seat]:
        delay=2.2
    else:
        return .35
    return max(.35,min(delay,budget_ms/1000-1.2))


def chi_pair(plan,pos):
    # 只投影已知的两组吃牌布局。赤五同型、多组、缺少协议组合时不猜槽位。
    if (not plan or plan.op!=2 or plan.options!=(2,) or not plan.multiple
            or len(plan.groups)!=2 or pos.last!='DiscardTile' or not pos.events):
        return None
    event=pos.events[-1]
    if event.get('type')!='dahai' or event.get('actor')!=(pos.seat-1)%4:
        return None
    called=pos.rivers[event['actor']][-1] if pos.rivers[event['actor']] else ''
    if not called or called[-1] not in 'mps':
        return None
    by_low={}
    for pair in plan.groups:
        if len(pair)!=2 or Counter(pair)-Counter(pos.names) or any(t[-1]!=called[-1] for t in pair):
            return None
        a,b,c=sorted(int(normal(t)[0]) for t in (*pair,called))
        if a+1!=b or b+1!=c or a in by_low:
            return None
        by_low[a]=pair
    for i,low in enumerate(sorted(by_low)):
        if Counter(by_low[low])==Counter(plan.consumed):
            return i


def chi_choice(obs,side):
    # 点在牌面上半部，与第一层吃和跳过的区域错开。整组边框仅用于提示。
    x=(841,1040)[side]
    text=('左组' if side==0 else '右组')+' · '+''.join(map(label,obs.plan.consumed))
    return replace(obs,button=(x-68,724,x+68,764),menu=(),call='',
                   hints=(Hint((x-79,709,x+79,828),text,True),),
                   plan=replace(obs.plan,phase='second'),target=None)


def project(obs,pos,size,view,show_river,elapsed=None):
    order=slot_order(pos)
    cards=list(slots(pos,order))
    risks=tuple(obs.risks[j] for j in order) if len(obs.risks)==len(cards) else ()
    if elapsed is not None and pos.step==0 and pos.drawn and elapsed<1.0:
        # 纯网络看不到理牌动画。首秒仅展示文字，不发出任何牌槽坐标或可执行动作。
        return replace(obs,view=view,size=size,cards=[],target=None,button=None,plan=None,
                       hints=(),menu=(),verified=(),risks=(),blocked='开局理牌中',
                       check_reach=False,skip=False,call='',source=obs.source+' · 纯网络')
    plan=obs.plan
    target=order.index(obs.target) if obs.target in order else None
    reason=''
    button=None
    hints=[]
    offered=set(pos.options)-{1}
    direct=bool(plan and plan.op==1 and 1 in pos.options)
    if len(offered)==1:
        op=next(iter(offered))
        if op in TITLES:
            hints.append(Hint(MAIN,TITLES[op],bool(plan and plan.op==op)))
    if len(offered)>1 and plan and plan.op in offered and plan.op in TITLES:
        hints.append(menu_banner(plan.op))
    elif offered and not direct:
        skip=bool(plan and plan.op==0)
        hints.append(Hint(PASS,'建议跳过' if skip else '跳过',skip))
    if not plan:
        reason='等待本家操作' if not pos.options else '没有可执行建议'
    elif (tuple(c['name'] for c in obs.cards)!=pos.names or plan.options!=pos.options
          or obs.netid[1:]!=(pos.group,pos.step,pos.seat)):
        reason='等待网络同步'
    elif plan.op==1 and (not direct or not plan.tile or offered-{4,6,7,10,11}):
        reason='等待确认本家弃牌选项'
    elif plan.multiple and chi_pair(plan,pos) is not None:
        button=MAIN
    elif plan.multiple or (len(offered)>1 and plan.op not in (0,1)):
        reason='多选菜单 · 请手动选择'+TITLES.get(plan.op,'')
    elif plan.op==0:
        button=PASS
    elif plan.op!=1:
        button=MAIN
    if plan and plan.tile:
        target=max((i for i,c in enumerate(cards) if c['name']==plan.tile),default=None)
        if target is None or len(cards)%3!=2:
            reason='等待完整手牌'
        elif (not reason and (pos.step==0 or not cards[target]['drawn']) and
              any(normal(t)==normal(plan.tile) and t!=plan.tile
                  for t in (pos.names if pos.step==0 else pos.hand))):
            reason='赤五与普通五顺序待核对'
    # 自摸回合的弃牌会直接收起杠、立直和拔北。不能先点跳过，也不能把立直备选标成首选。
    if direct:
        obs=replace(obs,skip=False,check_reach=False,reach_tile='')
    return replace(obs,view=view,size=size,cards=cards,button=button,target=target,risks=risks,
                   hints=tuple(hints),verified=tuple(range(len(cards))),blocked=reason,
                   show_river=show_river,source=obs.source+' · 纯网络')


def use_five_backup(obs,pos):
    tile=obs.five_backup
    if (obs.blocked!='赤五与普通五顺序待核对' or not tile or not obs.plan
            or obs.plan.op!=1 or obs.plan.options!=(1,) or pos.options!=(1,)
            or obs.plan.phase!='first' or tile not in pos.names):
        return obs
    target=max((i for i,c in enumerate(obs.cards) if c['name']==tile),default=None)
    if target is None or ((not pos.step or not obs.cards[target]['drawn']) and
            any(t!=tile and normal(t)==normal(tile) for t in (pos.hand if pos.step else pos.names))):
        return obs
    plan=replace(obs.plan,tile=tile)
    from network_session import draw_note
    evidence=obs.evidence.copy() if obs.evidence is not None else None
    draw=draw_note(pos,tile,evidence)
    advice=obs.advice.split(' · 打')[0]+' · 赤五位置不明，改'+plan.title
    return replace(obs,plan=plan,target=target,blocked='',button=None,
                   advice=advice+(' · '+draw if draw else ''),evidence=evidence,
                   strategy='原选'+obs.plan.title+' · 备选不退向听，危险分未升')


def followup(obs,gate,now,fresh=False,position=None,canvas=None):
    if not gate.sent or gate.before.netid!=obs.netid or obs.blocked:
        return obs
    before=gate.before
    plan=before.plan
    if (plan.phase not in ('first','second','retry') or replace(plan,phase='first')!=obs.plan
            or (obs.view,obs.size,obs.cards)!=(before.view,before.size,before.cards)):
        return obs
    elapsed=now-gate.clicked_at
    remaining=obs.offered_at+obs.budget_ms/1000-now if obs.offered_at is not None else 0
    if canvas and canvas[0]=='pending':
        return replace(obs,blocked='等待画布派发')
    if before.button and plan.phase=='first' and (plan.op==7 or plan.multiple):
        # 画布指令入队时按钮还未按下。未收到派发反馈，不能把普通弃牌误当成立直选牌。
        if canvas and canvas[0]!='sent':
            return replace(obs,blocked='首步未确认，请核对操作栏')
        if canvas:
            elapsed=min(elapsed,now-canvas[1])
    if plan.multiple:
        side=chi_pair(plan,position) if position is not None else None
        if side is None or not fresh or remaining<.8 or elapsed<.6 and plan.phase=='first':
            return replace(obs,blocked='等待吃牌组合',hints=(),button=None,menu=())
        grouped=chi_choice(obs,side)
        if plan.phase=='first':
            return grouped
        if elapsed<1.4 or before.button!=grouped.button:
            return replace(grouped,blocked='等待吃牌回执')
        return replace(grouped,plan=replace(plan,phase='retry'))
    if before.button and plan.op==7 and plan.phase=='first':
        # 只有明确选择立直才需要先声明再选牌。
        if (not fresh or elapsed<.5 or obs.button!=before.button or obs.target!=before.target
                or obs.offered_at is not None and remaining<.8):
            return replace(obs,blocked='等待选牌')
        return replace(obs,plan=replace(plan,phase='second'),button=None,hints=(),menu=(),
                       check_reach=False)
    if not before.button and plan.phase in ('second','retry') and plan.op==7:
        obs=replace(obs,button=None,hints=(),menu=(),check_reach=False)
    # 首次补点后降频。每次重新检查牌局、页面心跳和剩余时间。
    if not fresh or remaining<.8 or elapsed<(.8 if plan.phase!='retry' else 1.4):
        return obs
    if before.button:
        if ((plan.op==0 and plan.options and set(plan.options)<={2,3,5}
             or plan.op in (2,3,8,9) and plan.options==(plan.op,))
                and obs.button==before.button==(PASS if plan.op==0 else MAIN)):
            return replace(obs,plan=replace(plan,phase='retry'))
    elif (obs.target is not None and obs.target==before.target and
          ((plan.op==1 and 1 in plan.options and not obs.button)
           or (plan.phase in ('second','retry') and plan.op==7))):
        return replace(obs,plan=replace(plan,phase='retry'))
    return obs
