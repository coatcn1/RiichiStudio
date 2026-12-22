"""验证网络单局操作。所有点击只在模拟状态机中记录。"""
from dataclasses import replace
import numpy as np
import pytest
from network_auto import Plan, NetworkGate, plan_for, receipt, action_box, prepare
from network_round import bot_seat,room_label,timeline
from test_network import opening,hand_reading


def table(ops,menu=None):
    first=opening()
    first['hands']=first['hands'][:1]
    first['ops']=[dict(seat=0,types=ops,combinations=menu or [])]
    room=dict(players=4,bots=[False,True,True,True],category=1,ai=True,friend=True)
    record=dict(mode='live',serial=1,actions=[first],room=room)
    return timeline(record)[0],record


def test_network_room_and_restore():
    pos,r=table([])
    room=r['room']
    assert room_label(room,4)=='纯人机'
    assert bot_seat(room,4)==0
    assert bot_seat(room,3) is None
    assert not timeline(dict(r,ended=True))
    for invalid in (dict(room,ranked=True),dict(room,contest=True),dict(room,bots=[True]*4),
                    dict(room,bots=[False]*2+[True]*2),dict(room,bots=[0,1,1,1])):
        assert bot_seat(invalid,4) is None
        assert plan_for(replace(pos,options=(8,)),dict(r,room=dict(invalid,ai=False)),43,pos.names,None) is None
    # 非庄家还没摸过牌时，由唯一真人座位恢复视角。
    room['bots']=[True,True,False,True]
    r['actions'][0]['ops']=[]
    r['actions'][0]['hands'][0].pop()
    assert timeline(r)[0].seat==2
    r['actions'][0]['ops']=[dict(seat=1,types=[1])]
    with pytest.raises(ValueError):
        timeline(r)


@pytest.mark.parametrize('op,choice,action',[
    (3,41,dict(name='ChiPengGang',kind=1,actor=0,tiles=['1z']*3,**{'from':[3,0,0]})),
    (4,42,dict(name='AnGangAddGang',kind=3,actor=0,tile='7s')),
    (5,42,dict(name='ChiPengGang',kind=2,actor=0,tiles=['1z']*4,**{'from':[3,0,0,0]})),
    (6,42,dict(name='AnGangAddGang',kind=2,actor=0,tile='8p')),
    (8,43,dict(name='End',reason='Hule',winners=[dict(seat=0,tsumo=True)])),
    (9,43,dict(name='End',reason='Hule',winners=[dict(seat=0,tsumo=False)])),
    (10,44,dict(name='End',reason='LiuJu'))])
def test_network_action_receipts(op,choice,action):
    pos,r=table([op])
    plan=plan_for(pos,r,choice,pos.names,None)
    assert plan.op==op and receipt(plan,0,action)
    assert not receipt(plan,0,dict(name='DiscardTile',actor=0,tile='4s'))


def test_combo_exact_red_and_order():
    pos,r=table([2],[['3p|4p','4p|6p']])
    r['actions'][0]['tile']='0p'
    plan=plan_for(pos,r,39,pos.names,None)
    assert plan.multiple and plan.consumed==('4p','6p')
    action=dict(name='ChiPengGang',actor=0,kind=0,tiles=['4p','0p','6p'],**{'from':[0,3,0]})
    assert receipt(plan,0,action)
    assert not receipt(plan,0,dict(action,tiles=['4p','0p','7p']))
    assert plan_for(pos,r,38,pos.names,None) is None


@pytest.mark.parametrize('kind,tiles,phase',[
    (1,['3p']*3,'first'),(1,['0p','5p','5p'],'second'),(2,['3p']*4,'retry')])
def test_chi_loses_priority_without_click_warning(kind,tiles,phase):
    pos,r=table([2])
    gate=NetworkGate()
    key=('tab',1)
    plan=Plan(2,(2,),phase=phase,multiple=phase!='first')
    obs=replace(hand_reading(pos),plan=plan,netid=((key,1),pos.group,1,3))
    r['actions'].append(dict(name='DiscardTile',actor=2,tile=tiles[0]))
    gate.clicked(obs,1)
    gate.observe((key,2,r))
    assert gate.sent
    r['actions'].extend([dict(name='ChiPengGang',actor=1,kind=kind,tiles=tiles,
                             **{'from':[2]+[1]*(len(tiles)-1)}),dict(name='DealTile',actor=1)])
    gate.observe((key,3,r))
    assert not gate.sent and not gate.take_warning(20) and gate.pending is None
    assert ('优先碰' if kind==1 else '优先明杠') in gate.confirmed and '吃牌取消' in gate.confirmed


@pytest.mark.parametrize('change',[{'actor':3},{'tiles':['2p']*3},{'from':[0,1,1]},
                                   {'kind':0},{'name':'DealTile'},{'from':[]}])
def test_unrelated_actions_still_warn_after_chi(change):
    pos,r=table([2])
    key=('tab',1)
    gate=NetworkGate()
    gate.clicked(replace(hand_reading(pos),plan=Plan(2,(2,)),netid=((key,1),pos.group,1,3)),1)
    actual=dict(name='ChiPengGang',actor=1,kind=1,tiles=['3p']*3,**{'from':[2,1,1]})
    r['actions'].extend([dict(name='DiscardTile',actor=2,tile='3p'),dict(actual,**change)])
    gate.observe((key,2,r))
    assert '其他动作' in gate.take_warning(2) and not gate.confirmed


def test_reach_two_steps_then_server_receipt():
    pos,r=table([1,7])
    gate=NetworkGate(0,0)
    plan=plan_for(pos,r,37,pos.names,13)
    obs=replace(hand_reading(pos),plan=plan,netid=((('tab',1),1),pos.group,0,0))
    for i,c in enumerate(obs.cards):
        c['quad']=(100*i,900,100*i+80,1070)
    assert not gate.advance(obs,1) and gate.advance(obs,2)
    gate.clicked(obs,2)
    assert not gate.advance(obs,3)
    second=replace(obs,plan=replace(plan,phase='second'))
    assert not gate.advance(second,4) and gate.advance(second,5)
    gate.clicked(second,5)
    assert not gate.advance(second,6)
    r['actions'].append(dict(name='DiscardTile',actor=0,tile=plan.tile,reach=True))
    gate.observe((('tab',1),2,r))
    assert gate.confirmed and not gate.sent
    gate.clicked(second,7)
    r['actions'][1]['reach']=False
    gate.observe((('tab',1),3,r))
    assert gate.failure


def test_missing_buttons_and_timeout():
    pos,r=table([9])
    plan=Plan(9,(9,))
    obs=replace(hand_reading(pos),plan=plan,netid=((('tab',1),1),pos.group,0,0))
    rgb=np.zeros((1080,1920,3),'uint8')
    assert not action_box(rgb,plan)
    assert prepare(obs,rgb,True,True).blocked
    gate=NetworkGate(0,0)
    gate.clicked(obs,0)
    gate.observe(None)
    assert gate.check(11)


def test_human_room_ai_flag_and_numbered_computers():
    pos,r=table([1])
    r['room']['bots']=[False]*4
    assert room_label(r['room'],4)=='纯人机'
    assert plan_for(pos,r,0,['1m'],0).op==1
    r['room']['ai']=False
    assert plan_for(pos,r,0,['1m'],0).op==1
    assert plan_for(pos,dict(r,mode='replay'),0,['1m'],0) is None
    assert room_label(r['room'],4)=='友人场'


def test_opening_order_and_draw_mismatch():
    from network_session import align
    pos,r=table([1])
    obs=hand_reading(pos)
    j=next(i for i,c in enumerate(obs.cards) if c['name']!=pos.drawn)
    draw=obs.cards[j]['name']
    obs.cards[j]['name'],obs.cards[-1]['name']=pos.drawn,draw
    assert align([pos],obs).drawn==draw
    assert align([replace(pos,step=8)],obs) is None


def test_only_confirm_matching_raised_tile_once():
    pos,r=table([1])
    gate=NetworkGate(0,0)
    base=replace(hand_reading(pos),target=0,plan=Plan(1,(1,),pos.names[0]),netid=((('tab',1),1),pos.group,0,0))
    for i,c in enumerate(base.cards):
        c['quad']=(100*i,920,100*i+80,1070)
    gate.clicked(base,1)
    assert not gate.advance(base,2)
    def raised():
        return replace(base,cards=[dict(base.cards[0],quad=(0,870,80,1020)),*base.cards[1:]])
    assert not gate.advance(raised(),1.4)
    assert not gate.advance(raised(),2)
    obs=raised()
    assert gate.advance(obs,2.2)
    gate.clicked(obs,2.3)
    assert not gate.advance(raised(),3.3)


@pytest.mark.parametrize('op',[4,5,6,7,8,9,10])
def test_single_option_position_and_pass(op):
    rgb=np.zeros((1080,1920,3),'uint8')
    rgb[780:855,1180:1290]=245
    rgb[792:851,940:1060]=212
    assert action_box(rgb,Plan(op,(op,)))==(894,768,1122,871)
    assert action_box(rgb,Plan(0,(op,)))==(1173,768,1421,871)
    assert not action_box(rgb,Plan(op,(op,2)))


def test_network_call_from_protocol_then_discard_without_draw():
    pos,r=table([1])
    first=r['actions'][0]
    first['dealer']=3
    first['hands']=[['1m','2m','4m','6m','6m','7m','1s','2s','3s','4s','5s','9s','1z']]
    first['ops']=[]
    r['actions'].append(dict(name='DiscardTile',actor=3,tile='3m',
                             ops=[dict(seat=0,types=[2],combinations=[['1m|2m','2m|4m']])]))
    pos=timeline(r)[0]
    plan=plan_for(pos,r,40,pos.names,None)
    assert plan.multiple and plan.consumed==('1m','2m')
    action=dict(name='ChiPengGang',actor=0,kind=0,tiles=['1m','2m','3m'],
                ops=[dict(seat=0,types=[1],combinations=[['3m']])],**{'from':[0,0,3]})
    assert receipt(plan,0,action)
    r['actions'].append(action)
    pos=timeline(r)[0]
    assert not pos.drawn and len(pos.names)==11
    assert plan_for(pos,r,27,pos.names,pos.names.index('1z')).tile=='1z'


def test_settlement_counts_deposit_and_ignores_legacy_rounding():
    from network_round import settlement
    pos,r=table([1])
    r['actions'].extend([dict(name='DiscardTile',actor=0,tile='7s',drawn=True),
                         dict(name='End',reason='Hule',scores=[18800,25000,25000,31200],
                              winners=[dict(seat=3,tsumo=False)],delta=[-4096,0,0,7200])])
    assert settlement(r)=='放铳 · 18800 点（-6200）'
