"""网络推理与定位解耦回归。全部使用内存事件，不连接浏览器和鼠标。"""
from dataclasses import replace
from threading import Event
from time import monotonic,sleep

import pytest
import numpy as np
from live_decision import Decisions
from network_auto import NetworkGate,prepare
from network_session import NetworkSession
from table_feed import Feed
from test_network import hand_reading
from test_network_auto import table
from test_steady import offer,start


def push(feed,r,i=1):
    feed.accept(dict(tab=1,page='local',revision=i,round=r))


@pytest.mark.parametrize('record',[offer(),start('19m1369p1145s257z8p','1p'),table([1])[1]])
def test_no_frame_or_second_inference(record,monkeypatch):
    feed=Feed()
    worker=Decisions(feed,dynamic=True,trace=True)
    push(feed,record)
    worker.update()
    snapshot=worker.current
    obs=snapshot.answer
    assert obs.advice and obs.netid and obs.evidence and obs.blocked
    assert not obs.size and not obs.view and obs.stamp is None
    assert obs.plan and 'quad' not in obs.cards[0]
    gate=NetworkGate(0,0)
    assert not gate.advance(obs,0) and not gate.advance(obs,1)
    assert gate.pending is None
    monkeypatch.setattr(NetworkSession,'recommend',lambda *args:pytest.fail('重复计算'))
    push(feed,record)
    worker.update()
    assert worker.current is snapshot
    vision=NetworkSession(feed,decisions=worker)
    vision.refresh()
    pos=snapshot.position
    raw=replace(hand_reading(pos),players=pos.players)
    raw.cards[0],raw.cards[2]=raw.cards[2],raw.cards[0]
    fixed=vision.apply(raw)
    assert fixed.advice==obs.advice and fixed.netid==obs.netid
    if obs.target is not None:
        assert fixed.cards[fixed.target]['name']==obs.cards[obs.target]['name']
    bad=vision.apply(replace(raw,cards=raw.cards[:-1]))
    assert bad.target is None and bad.plan is None and not bad.netid
    assert prepare(fixed,np.zeros((1080,1920,3),'uint8'),False,False).blocked
    assert worker.current.answer.stamp is None


def test_superseded_inference_does_not_publish(monkeypatch):
    feed=Feed()
    worker=Decisions(feed)
    before=offer()
    after=start('19m1369p1145s257z8p','1p',2)
    entered=Event()
    finish=Event()
    original=worker.session.decide
    def delayed():
        if not entered.is_set():
            entered.set()
            finish.wait(2)
        return original()
    monkeypatch.setattr(worker.session,'decide',delayed)
    worker.start()
    try:
        push(feed,before)
        assert entered.wait(2)
        push(feed,after,2)
        vision=NetworkSession(feed,decisions=worker)
        vision.refresh()
        assert vision.pending and not vision.states
        finish.set()
        end=monotonic()+3
        while not worker.current and monotonic()<end:
            sleep(.002)
        assert worker.current.version==(('local',2),2)
        assert not worker.current.answer.call
        assert not any(worker.current.position.rivers)
    finally:
        finish.set()
        worker.close()
    assert not worker.is_alive()


def test_end_disconnect_and_replay():
    feed=Feed()
    worker=Decisions(feed)
    r=offer()
    for i,record in enumerate([r,dict(r,ended=True),r,None,r,dict(r,mode='replay')]):
        push(feed,record,i)
        worker.update()
        assert bool(worker.current)==(i%2==0)


def test_decisions_forwards_base_style():
    assert Decisions(Feed(),base_style=True).session.base_style
