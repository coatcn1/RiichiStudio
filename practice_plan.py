"""离线练习的局面说明。目标和实际出牌分开显示，不能用局面推测替代行动记录。"""
from engine import Act,code,describe
from four_route import adaptive_goal
from placement import forecast
from practice_match import situation


def explain(o,kita,events,defense,original,chosen,trace=None):
    p,t,_=situation(o,kita,events,8)
    info=forecast(t)
    rank=info['名次']
    river=tuple(map(code,o.discards[t.seat]))
    plan=adaptive_goal(t,p,river,defense.depth)
    base,final=original[0][0],chosen[0][0]
    changed=base!=final
    title={'速和':'优先速和','打点':'争取大牌','均衡':'兼顾速度和打点'}[plan.mode]
    reason=plan.reason
    lead=(trace or {}).get('outlook')
    if final.action_type in (Act.Tsumo,Act.Ron):
        title,reason='和牌优先','已有和牌机会'
    elif defense.locked:
        title,reason='已立直','按当前合法动作处理'
    elif (trace or {}).get('基础牌风'):
        title,reason='基础牌风',trace['基础牌风']+'取舍'
    elif lead:
        title='末局保一'
        reason=lead['判定'] if trace['override'] else '优先防反超，兼顾和牌速度'
    elif (trace or {}).get('提前切宝牌'):
        change=trace['提前切宝牌']
        title='优先进张'
        reason=f"先打孤张宝牌{change['改选']}，进张上限 {change['原进张']} → {change['新进张']} 张"
    elif defense.stage and changed:
        title,reason='优先避险',defense.reason
    elif defense.stage:
        title='留意风险'
        reason=f'{plan.mode} · {defense.reason}'
    when='末局' if t.left==0 else f'余{t.left}局'
    step='改选' if changed else '沿用原生模型'
    line=f'第{rank} · {title if lead else when} · {reason}'
    detail=[f'当前目标　{title}　{reason}',f'{t.scores[t.seat]} 点　第{rank}　{when}']
    if lead:
        for seat,other in lead['对手'].items():
            cost=other['参考情景']
            who=seat+('（庄家）' if other['庄家'] else '')
            detail.append(f"{who}　假设直击 {cost['支付']} 点，本家第 {cost['放铳后名次']} 位")
        alt=lead.get('保一比较')
        if alt:
            detail.append(f"有效进张 {alt['原进张']} → {alt['进张']}，加权风险分 {alt['原风险分']} → {alt['风险分']}")
    if rank>1:
        def threshold(key):
            x=info[key]
            return f'{x} 点档' if x else '超出估算范围'
        detail.extend([f"距上一位 {info['分差']} 点",
                       f"直击上一位需 {threshold('直击上位档')}",
                       f"不挑放铳家需 {threshold('任意荣和升位档')}",
                       f"自摸升位对应荣和 {threshold('自摸升位对应荣和档')}"])
    if rank<4:
        below=t.order(t.scores)[rank]
        gap=t.scores[t.seat]-t.scores[below]
        detail.append(f'领先下一位 {gap} 点' if gap else '与下一位同分')
    if changed:
        detail.append(f'原生首选　{describe(base)}　改选　{describe(final)}')
    else:
        detail.append(f'{step}　{describe(final)}')
    detail.append('点数档计入本场与供托对顺位的影响，未预测里宝牌、连庄或延长赛。')
    return dict(目标=title,说明=line,详情='\n'.join(detail),改选=changed,名次=rank,
                剩余常规局=t.left,直击上位档=info['直击上位档'],任意荣和升位档=info['任意荣和升位档'],
                自摸升位对应荣和档=info['自摸升位对应荣和档'])
