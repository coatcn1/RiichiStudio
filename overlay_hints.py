"""纯展示标注。按钮位置和建议不能反向成为自动点击依据。"""
from dataclasses import dataclass

from engine import label,normal
from network_auto import Plan,TITLES,action_box
from hand import dora_of


@dataclass(frozen=True)
class Hint:
    box:tuple
    text:str
    best:bool=False
    banner:bool=False


PASS=(1173,768,1421,871)
MAIN=(894,768,1122,871)


def menu_banner(op):
    # 无法定位每个按钮时，在菜单上方给出明确建议，不用推测出的坐标框选或点击。
    return Hint((700,768,1122,871),'建议'+TITLES[op]+' · 手动选择',True,True)


def strategy_menu(pos,plan,choice,advice,target,names):
    ops=pos.options
    if not any(op>1 for op in ops):
        return ()
    # 手动标注也能收到策略。未生成点击计划的房间按模型选择独立显示。
    picked=plan.op if plan else None
    if picked is None and choice is not None:
        if choice<37:
            picked=1
        elif choice in (38,39,40):
            picked=2
        elif choice in (42,43):
            picked=next((op for op in ops if op in ((4,5,6) if choice==42 else (8,9))),None)
        else:
            picked={37:7,41:3,44:10,45:0}.get(choice)
    detail=''
    if picked in (1,7) and target is not None:
        detail='打'+label(names[target])
    elif picked==2 and advice.startswith('吃成'):
        detail=advice
    elif picked in (3,4,5,6):
        if plan and plan.consumed:
            detail=label(plan.consumed[0])
        elif pos.last=='DiscardTile':
            detail=label(pos.rivers[pos.events[-1]['actor']][-1])
    return ops,picked,detail


def menu_hints(obs,rgb,visible):
    if not visible or obs.dialog:
        return ()
    if obs.menu:
        ops,picked,detail=obs.menu
        hints=[]
        for op in dict.fromkeys(ops):
            if op<=1 or op not in TITLES:
                continue
            # 单选菜单的布局固定，识别成功与失败时使用同一矩形，免得边框来回跳动。
            box=MAIN if len(set(ops)-{1})==1 and op in (2,3) else action_box(rgb,Plan(op,ops))
            if not box and len(set(ops)-{1})==1:
                box=MAIN
            if not box or any(h.box==box for h in hints):
                continue
            title=TITLES[op]
            if op==7 and obs.reach_tile and picked!=7:
                title+=' · 打'+label(obs.reach_tile)
            if op==picked:
                if op==2 and detail:
                    title=detail
                elif op==7 and detail:
                    title+=' · '+detail
                else:
                    title='建议'+title+detail
            hints.append(Hint(box,title,op==picked))
        if picked in (8,9) and not any(h.best for h in hints):
            return (menu_banner(picked),)
        if picked!=1:
            hints.append(Hint(PASS,'建议跳过' if picked==0 else '跳过',picked==0))
        return tuple(hints)
    if obs.button and obs.players==3:
        return (Hint(obs.button,'建议拔北',True),Hint(PASS,'跳过'))
    return visual_hints(obs)


def visual_hints(obs):
    if not (obs.call or obs.check_reach):
        return ()
    if obs.check_reach:
        text='确认立直'
        if obs.target is not None:
            text+=' · 打'+label(obs.cards[obs.target]['name'])
        return (Hint(MAIN,text),Hint(PASS,'跳过'))
    known=not obs.skip and ('建议碰' in obs.advice or '可走断幺九' in obs.advice)
    return (Hint(MAIN,('建议' if known else '可')+obs.call,known),
            Hint(PASS,'建议跳过' if obs.skip else '跳过',obs.skip))


def tile_tag(obs,i):
    card=obs.cards[i]
    name=card['name']
    low=card['low'] and i not in obs.verified
    if low and card.get('uncertain_face'):
        return '待核',True,0
    bonus=sum(dora_of(d,obs.players)==normal(name) for d in obs.indicators)
    text=('打' if i==obs.target else '')+label(name)
    if (name==obs.reach_tile and not (obs.plan and obs.plan.op==1)
            and not any(c['name']==name for c in obs.cards[i+1:])):
        text=('立直候选' if '立直候选' in obs.advice else '立直打')+label(name)
    return text,low,bonus
