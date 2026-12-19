"""同一个决策只抽取一次等待时间，单位为毫秒。"""
import random

INTERVALS={'摸切':(1000,1700),'换牌':(2000,4000),'操作':(2500,5000),
           '跳过':(1150,1750),'鸣牌':(1450,2250),'立直':(1400,2150)}


def delay_ms(kind,budget=0,followup=False):
    low,high=INTERVALS[kind]
    if budget:
        # 人机桌的五秒回合实测有约 4.5 秒就被摸切的情况。二次选牌还需等菜单收起。
        reserve=2300 if followup else 2100
        high=min(high,max(0,budget-reserve))
        if kind in ('跳过','鸣牌','立直'):
            # 短时限也要等操作栏出现。余时不足的步骤由投递前的时限检查放弃。
            high=max(700,high)
    return random.randint(min(low,high),high)


def action_budget(action,seat):
    for item in action.get('ops',()):
        if item.get('seat')==seat:
            fixed=item.get('fixed')
            extra=item.get('extra',0)
            if type(fixed) is int and 0<fixed<=120000 and type(extra) is int and 0<=extra<=600000:
                return fixed+extra
    return 5000


def practice_delay(game):
    from engine import Act
    kinds=[]
    for seat,ranking in game.choices.items():
        if not ranking:
            continue
        move=ranking[0][0]
        if move.action_type==Act.Discard:
            kinds.append('摸切' if move.tile==game.obs[seat].drawn_tile else '换牌')
        elif move.action_type!=Act.Pass or len(ranking)>1:
            kinds.append('操作')
    # 只有强制跳过时直接推进，不给每家各加一次等待。
    return delay_ms('操作' if '操作' in kinds else kinds[0]) if kinds else 1
