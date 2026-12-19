"""回放理牌、吃牌二选一、超时重试与听牌等待。不连接浏览器或移动鼠标。"""
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest
from analysis_board import parse
from live_window import send_action,prepare_pass_hover
from network_auto import NetworkGate,Plan,plan_for,receipt
from network_layout import project,followup,opening_delay,table_area
from network_session import waiting_tiles
from overlay_hints import MAIN,PASS
from test_network import hand_reading
from test_network_auto import table


@pytest.mark.parametrize('players,options',[
    (4,(1,6)),(4,(1,4)),(4,(1,7)),(4,(1,4,7)),(3,(1,11)),(3,(1,7,11)),(3,(1,6))])
def test_discard_is_single_step_even_with_optional_buttons(players,options):
    from overlay_hints import tile_tag
    p,_=table([1])
    suit='m' if players==4 else 'p'
    drawn='3'+suit
    p=replace(p,hand=tuple(parse('1230677'+suit)),drawn=drawn,step=108,last='DealTile',
              options=options,rivers=p.rivers[:players])
    plan=Plan(1,options,drawn)
    obs=projected(p,plan)
    assert not obs.blocked and not obs.button and obs.target==7
    assert not any(h.best or h.box==PASS for h in obs.hints)
    assert tile_tag(replace(obs,reach_tile=drawn),7)[0]=='打3'+('万' if players==4 else '筒')
    assert obs.center()[1]>800
    gate=NetworkGate()
    gate.clicked(obs,1)
    assert followup(obs,gate,1.6,True)==obs
    retry=followup(obs,gate,2,True)
    assert retry.plan.phase=='retry' and retry.center()==obs.center() and not retry.button
    assert not gate.advance(retry,2) and gate.advance(retry,2.1)
    assert receipt(retry.plan,0,dict(name='DiscardTile',actor=0,tile=drawn))
    assert not receipt(retry.plan,0,dict(name='DiscardTile',actor=0,tile=drawn,reach=True))


@pytest.mark.parametrize('split,active',[(True,True),(True,False),(False,False),(False,True)])
def test_hover_only_on_the_bound_pass_button(monkeypatch,split,active):
    import window_input as win
    from table_feed import Viewport
    pos=response('888m23488p33556s','4s',(2,))
    obs=projected(pos,Plan(0,(2,)))
    view=Viewport('tab',1910,948,1)
    rect=(-50,80,1910,948)
    page=(rect,(0,0,1910,948),72)
    binding=NS(child=72,split=split,view=view)
    target=NS(binding=binding,active=lambda:active,renderer=lambda:page,process=17,hwnd=12)
    stream=NS(target=target,report=lambda *a:None,feed=NS(viewport=lambda:view))
    gate=NetworkGate(0,0)
    moves=[]
    def convert(child,point):
        point._obj.x-=rect[0]
        point._obj.y-=rect[1]
        return True
    monkeypatch.setattr(win,'pid',lambda child:17)
    monkeypatch.setattr(win,'u',NS(GetAncestor=lambda *a:12,IsWindowEnabled=lambda h:True,
        GetAsyncKeyState=lambda k:0,ScreenToClient=convert,
        PostMessageW=lambda c,e,k,xy:moves.append((c,e,xy&65535,xy>>16)) or True))
    assert not prepare_pass_hover(stream,gate,replace(obs,button=MAIN),rect,1)
    assert not gate.advance(obs,1) and gate.advance(obs,1.1)
    if active and not split:
        assert not prepare_pass_hover(stream,gate,obs,rect,1.1) and not moves
        return
    assert prepare_pass_hover(stream,gate,obs,rect,1.1)
    assert not gate.advance(obs,1.24) and gate.advance(obs,1.27)
    assert not prepare_pass_hover(stream,gate,obs,rect,1.27)
    binding.child=73
    assert prepare_pass_hover(stream,gate,obs,rect,1.28)
    assert gate.pending is None and gate.hover_page is None
    assert moves==[(72,0x200,*obs.center())]


def response(hand,tile,options):
    pos,_=table([1])
    return replace(pos,step=95,hand=tuple(parse(hand)),drawn=None,options=options,
                   rivers=((),(),(),(tile,)),last='DiscardTile',doras=('7s',),
                   events=pos.events+(dict(type='dahai',actor=3,pai=tile),))


def projected(pos,plan):
    obs=replace(hand_reading(pos),netid=((('tab',1),96),pos.group,pos.step,0),
                target=None,plan=plan,offered_at=0,budget_ms=25000)
    return project(obs,pos,(1910,948),table_area((0,0,1910,948)),False)


@pytest.mark.parametrize('choice,group,x',[(39,('3s','5s'),850),(38,('5s','6s'),1025)])
def test_two_chi_groups_and_receipt(choice,group,x):
    pos=response('888m23488p33556s','4s',(2,))
    menu=dict(seat=0,types=[2],combinations=[['5s|6s','3s|5s']])
    record=dict(mode='live',actions=[{}]*95+[dict(tile='4s',ops=[menu])])
    plan=plan_for(pos,record,choice,pos.names,None)
    obs=projected(pos,plan)
    assert plan.consumed==group and not obs.blocked and obs.button==MAIN
    gate=NetworkGate()
    gate.clicked(obs,3)
    assert followup(obs,gate,3.2,True,pos).blocked
    assert followup(obs,gate,4,False,pos).blocked
    pick=followup(obs,gate,4,True,pos)
    px,py=pick.center()
    assert abs(px-x)<=2 and 634<py<670 and len(pick.hints)==1
    assert pick.plan.phase=='second' and not gate.advance(pick,4) and gate.advance(pick,4.1)
    gate.clicked(pick,4.2)
    assert followup(obs,gate,5,True,pos).blocked
    retry=followup(obs,gate,6,True,pos)
    assert retry.center()==pick.center() and retry.plan.phase=='retry'
    assert followup(obs,gate,24.5,True,pos).blocked
    action=dict(name='ChiPengGang',actor=0,kind=0,tiles=['4s',*group],**{'from':[3,0,0]})
    assert receipt(retry.plan,0,action)
    assert not receipt(retry.plan,0,dict(action,tiles=['4s','2s','3s']))
    for groups in [(),(group,group),(group,('2s','3s'))]:
        assert projected(pos,replace(plan,groups=groups)).blocked


def test_opening_reserves_time_for_short_clocks():
    pos,_=table([1])
    assert opening_delay(pos,25000)==3.2
    assert opening_delay(pos,3000)==1.8
    assert opening_delay(replace(pos,step=4),25000)==2.2
    assert opening_delay(replace(pos,options=(8,)),25000)==.35
    assert opening_delay(replace(pos,drawn=None,options=(9,)),25000)==.35


def test_pass_after_warning_requires_same_step_and_time():
    pos=response('888m23488p33556s','4s',(2,))
    obs=projected(pos,Plan(0,(2,)))
    gate=NetworkGate()
    gate.clicked(obs,3)
    for t in (4,6,8,10,12,14,16):
        assert bool(gate.take_warning(t))==(t==14)
        retry=followup(obs,gate,t,True,pos)
        assert retry.button==PASS and retry.plan.phase=='retry'
        assert not gate.advance(retry,t) and gate.advance(retry,t+.1)
        gate.clicked(retry,t+.2)
    assert gate.attempts==8 and gate.first_at==3
    assert not gate.advance(replace(obs,netid=('changed',)),18)
    assert not gate.advance(retry,24.6)
    gate.observe((('tab',1),98,dict(mode='replay')))
    assert not gate.sent and '牌局切换' in gate.take_warning(25)


def test_front_buttons_prefer_checked_mouse(monkeypatch):
    import window_input
    calls=[]
    monkeypatch.setattr(window_input,'dispatch',lambda *args,mouse_only:calls.append(mouse_only) or True)
    stream=NS(target=NS(active=lambda:True),feed=object(),report=lambda *a:None)
    for op in (0,9,8,3):
        opts=(3,) if not op else (op,)
        obs=projected(response('888m23488p33556s','4s',opts),Plan(op,opts))
        assert send_action(stream,obs,(),lambda:True,lambda:False)
    assert calls==[True,True,True,True]


@pytest.mark.parametrize('players',[3,4])
def test_last_copy_and_red_wait_are_still_identified(players):
    pos=response('123456789p46s11z','0s',())
    pos=replace(pos,rivers=((),('5s','5s','5s'),('0s',)) if players==3 else
                ((),('5s','5s','5s'),(),('0s',)),events=(dict(type='dahai',actor=players-1),))
    assert waiting_tiles(pos)==(('5s',),0,True)
    assert waiting_tiles(replace(pos,last='DealTile'))==(('5s',),0,False)
