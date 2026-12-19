"""模拟牌桌时钟，测试一次操作只安排一次等待。"""
from dataclasses import replace
from types import SimpleNamespace

import pytest

import action_timing
from action_timing import action_budget,practice_delay
from engine import Act
from network_auto import Plan,NetworkGate
from network_layout import slots
from test_network import hand_reading
from test_network_auto import table


def example(op,drawn=False):
    pos,_=table([op])
    index=13 if drawn else 0
    return replace(hand_reading(pos),netid=((('test',1),1),pos.group,0,0),
                   target=index,cards=list(slots(pos)),offered_at=20.,budget_ms=25000,
                   plan=Plan(op,(op,),pos.names[index] if op in (1,7) else ''))


@pytest.mark.parametrize('op,drawn,interval',
    [(1,True,(1000,1700)),(1,False,(2000,4000))]+
    [(0,False,(1150,1750)),(7,False,(1400,2150))]+
    [(op,False,(1450,2250)) for op in (2,3,4,5,6,11)]+
    [(op,False,(2500,5000)) for op in (8,9,10)])
def test_single_schedule_across_resize(op,drawn,interval,monkeypatch):
    calls=[]
    def sample(low,high):
        calls.append((low,high))
        return high
    monkeypatch.setattr(action_timing.random,'randint',sample)
    gate=NetworkGate()
    obs=example(op,drawn)
    assert not gate.advance(obs,20.5)
    due=21 if op in (8,9) else 20+interval[1]/1000
    assert gate.until==pytest.approx(due)
    gate.reset()
    resized=replace(obs,view=(0,90,1280,810),size=(1280,810))
    assert not gate.advance(resized,20.7)
    assert not gate.advance(resized,due-.01)
    assert gate.advance(resized,due)
    assert calls==[interval]


def test_short_turn_and_followup(monkeypatch):
    monkeypatch.setattr(action_timing.random,'randint',lambda a,b:b)
    budget=action_budget(dict(ops=[dict(seat=0,fixed=3000,extra=0)]),0)
    assert budget==3000 and action_budget({},0)==5000
    obs=replace(example(7),budget_ms=budget)
    gate=NetworkGate()
    assert not gate.advance(obs,21)
    assert gate.until==pytest.approx(20.7)
    assert gate.advance(obs,21.56)
    gate.clicked(obs,21.6)
    next_click=replace(obs,plan=replace(obs.plan,phase='second'))
    assert not gate.advance(next_click,22.1)
    assert gate.advance(next_click,22.2)


@pytest.mark.parametrize('op',[0,2,3,5,7])
def test_short_prompt_never_clicks_during_early_animation(op,monkeypatch):
    monkeypatch.setattr(action_timing.random,'randint',lambda a,b:a)
    gate=NetworkGate()
    obs=replace(example(op),budget_ms=1900)
    assert not gate.advance(obs,20.01)
    assert not gate.advance(obs,20.67)
    assert gate.advance(obs,21.1)
    assert not gate.advance(obs,21.5)


def test_practice_clock(monkeypatch):
    monkeypatch.setattr(action_timing.random,'randint',lambda a,b:b)
    move=SimpleNamespace(action_type=Act.Discard,tile=22)
    game=SimpleNamespace(choices={1:[(move,1)]},obs={1:SimpleNamespace(drawn_tile=22)})
    assert practice_delay(game)==1700
    move.tile=12
    assert practice_delay(game)==4000
    move.action_type=Act.Pon
    assert practice_delay(game)==5000
    move.action_type=Act.Pass
    assert practice_delay(game)==1
