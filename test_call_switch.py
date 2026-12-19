"""禁鸣兜底仅用内存信号和模拟鼠标，不向真实网页发送事件。"""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from call_switch import cycle,needed,point,switch_state
from live_logic import Reading
from network_auto import NetworkGate,Plan
from overlay_hints import PASS


@pytest.mark.parametrize('options,allowed',[
    ((2,),True),((3,),True),((5,),True),((3,5),True),((2,3),True),
    ((1,7),False),((1,11),False),((9,),False),((2,9),False),((8,),False), ((),False)])
def test_only_pass_after_retry_for_same_call(options,allowed):
    gate=NetworkGate()
    obs=Reading((6,310,1321,1050),(1326,1265),[],None,'','',None,netid=(1,2,3,4),
                plan=Plan(0,options),button=PASS,offered_at=0,budget_ms=5000)
    gate.clicked(obs,1.6)
    if options in ((2,),(3,)):
        assert not needed(gate,obs,3.7)
        gate.clicked(replace(obs,plan=replace(obs.plan,phase='retry')),2.7)
    assert needed(gate,obs,3.7)==allowed
    assert not needed(gate,obs,3.1)
    assert not needed(gate,obs,4.2)
    assert not needed(gate,replace(obs,netid=(1,2,4,4)),3.7)
    assert not needed(gate,replace(obs,blocked='等待定位'),3.7)
    assert not needed(gate,replace(obs,plan=Plan(3,options)),3.7)
    gate.call_switch_tried=True
    assert not needed(gate,obs,3.7)


@pytest.mark.parametrize('initial,valid,expected',[
    (True,True,[]),(None,True,[]),(False,False,[]),(False,True,[False,True])])
def test_switch_preserves_old_state_and_recovers_after_next_step(initial,valid,expected):
    state=NS(value=initial,current=valid)
    calls=[]
    def press(restore):
        assert state.value==restore
        calls.append(restore)
        state.value=not restore
        state.current=False
        return True
    _,alert=cycle(lambda:state.value,press,lambda:state.current,lambda _:None)
    assert not alert and state.value==initial and calls==expected


@pytest.mark.parametrize('failure',['lost','unchanged','close','no_ack'])
def test_never_blindly_flip_again(failure):
    calls=[]
    def press(restore):
        calls.append(restore)
        return not restore or failure!='close'
    def read():
        if not calls or failure=='unchanged':
            return False
        return None if failure=='lost' else True
    message,alert=cycle(read,press,lambda:True,lambda _:None)
    assert alert and '请检查' in message
    assert calls==([False] if failure in ('lost','unchanged') else [False,True])


def test_sidebar_state_and_scale():
    assert point((6,310,1321,1050),39,674)==(33,772)
    assert point((142,0,2409,1275),39,674)==(188,796)
    grey=[(120,147,179),(100,122,150),(90,110,137)]*3
    green=[(56,214,72)]*10
    assert switch_state(grey) is False
    assert switch_state(green) is True
    assert switch_state(grey+green) is None
    assert switch_state([(0,0,0)]*10) is None
