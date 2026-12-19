"""手动标注中断恢复和跨步骤显示的离线回归，不打开窗口或连接扩展。"""
from dataclasses import replace
from types import SimpleNamespace
import json

import pytest
import numpy as np

import live_window
from live_window import Stream
from live_decision import Decisions
from overlay_hints import menu_hints,tile_tag
from presentation import HandLayout
from round_log import RoundLog
from engine import index
from table_feed import Feed
from test_decisions import push
from test_steady import start


def test_visual_risk_hold_is_bounded_and_resets_on_changes():
    from presentation import PromptStability
    from live_logic import Reading
    ui=PromptStability()
    obs=Reading((0,0,1920,1080),(1920,1080),[dict(name='1m')],None,'等待','',None,
                players=3,round_id=1,source='视觉',risks=(1,))
    gap=replace(obs,risks=())
    ui.show(obs,1)
    assert ui.show(gap,1.4).risks
    assert not ui.show(gap,1.8).risks
    for new in [replace(gap,round_id=2),replace(gap,threats=('left',)),
                replace(gap,cards=[dict(name='2p')]),replace(gap,indicators=('2s',))]:
        ui.show(obs,2)
        assert not ui.show(new,2.1).risks


def test_unverified_left_white_cannot_be_a_discard(monkeypatch):
    import live_logic
    frame=np.full((1080,1920,3),255,dtype=np.uint8)
    def split_hand(image):
        assert not image[800:,:190].any() and image[925:,222:300].all()
        return dict(tiles=[dict(name='5z',low=True,drawn=False,quad=(222,926,313,1079))])
    monkeypatch.setattr(live_logic,'viewport',lambda frame:(0,0,1920,1080))
    monkeypatch.setattr(live_logic,'detect_mode',lambda rgb:(4,True))
    monkeypatch.setattr(live_logic.hand,'read_hand',split_hand)
    monkeypatch.setattr(live_logic,'read_faces',lambda *args:None)
    reading=live_logic.Analyzer().read(frame)
    assert reading.target is None and reading.plan is None and '打白' not in reading.advice
    assert tile_tag(reading,0)==('待核',True,0)
    assert tile_tag(replace(reading,verified=(0,)),0)[0]=='白'


def test_view_change_resets_only_the_observed_river():
    from live_logic import Analyzer
    reader=Analyzer()
    old_memory,old_river=reader.memory,reader.river
    names='1s 2s 3s 4s 4s 5p 6p 7p 8p 9p 2z 2z 3z 3z'.split()
    for hand in (names,names[::-1],names[:-1],names[:-4]):
        reader.observe_hand(hand)
        assert reader.memory is old_memory and reader.river is old_river
    reader.observe_hand('1m 2m 3m 4m 4m 5s 6s 7s 8s 9s 2z 2z 3z'.split())
    assert reader.log_epoch==1 and reader.memory is not old_memory and reader.river is not old_river


def test_fallback_releases_capture_on_network_recovery(monkeypatch):
    from threading import Event
    target=SimpleNamespace(hwnd=123,valid=lambda:True,exists=lambda:True)
    stream=Stream(target,network=True,fallback=True,reconnect=True)
    started,capturing,released=Event(),Event(),Event()
    monkeypatch.setattr(Feed,'start',lambda self:started.set())
    def capture():
        stream.capture_id=object()
        capturing.set()
        return SimpleNamespace(is_finished=lambda:False,stop=released.set)
    monkeypatch.setattr(stream,'open_capture',capture)
    stream.start()
    try:
        assert started.wait(2) and not capturing.wait(.25)
        stream.visual_since=1
        stream.wake.set()
        assert capturing.wait(2)
        stream.visual_since=None
        stream.wake.set()
        assert released.wait(2) and not stream.capture_id
    finally:
        stream.stop()
        assert stream.wait(3000)


@pytest.mark.parametrize('choices,expected',[([], '5s'),(['7s'],'7s'),(['5s','7s'],'5s')])
def test_reach_alternative_and_layout(choices,expected):
    record=start('11m24067p506777s3p','5z')
    record['actions'][0]['ops']=[dict(seat=0,types=[1,7],combinations=[[],choices])]
    feed=Feed()
    push(feed,record)
    worker=Decisions(feed,trace=True)
    worker.update()
    p,obs=worker.current.position,worker.current.answer
    assert obs.reach_tile==expected and '立直' in obs.advice
    assert obs.evidence['立直可打']==tuple(choices)
    assert obs.plan.op==(7 if '5s' in choices else 1)
    assert any('立直' in h.text and expected[0]+'索' in h.text
               for h in menu_hints(obs,np.zeros((1080,1920,3),'uint8'),True))
    obs=replace(obs,size=(1920,1080),view=(0,0,1920,1080))
    layout=HandLayout()
    cards=[dict(c,quad=(i*90,900,i*90+88,1040)) for i,c in enumerate(obs.cards[:-1])]
    ix=next(i for i,c in enumerate(cards) if c['name']=='5s')
    cards[ix],cards[ix+1]=dict(cards[ix],name='0s'),dict(cards[ix+1],name='5s')
    old=replace(obs,cards=cards)
    layout.observe(old)
    view=layout.preview(obs,p,old,True)
    assert view.plan is None and view.blocked and view.stamp is None
    assert view.cards[view.target]['name']=='5s'
    assert sum('立直' in tile_tag(view,i)[0] for i in range(len(cards)))==int(obs.plan.op==7)
    if obs.plan.op==1:
        assert '不立直' in obs.advice and tile_tag(view,view.target)[0]=='打5索'
    assert not layout.preview(replace(obs,size=(1280,720)),p,old,True).cards
    assert not layout.preview(obs,replace(p,hand=p.hand[1:]),old,True).cards
    assert not layout.preview(replace(obs,netid=(obs.netid[0],(2,0,1,0),0,0)),p,old,True).cards

    # 摸切后更换一张底牌，按已经核对的牌槽重排，不能把普通五与赤五颠倒。
    held=('9m',)+p.hand[1:]
    after=replace(p,hand=tuple(sorted(held,key=index)),drawn=None)
    updated=replace(obs,cards=[dict(name=t) for t in after.names],risks=(),target=None)
    updated=replace(updated,risks=tuple(SimpleNamespace(level=1) for _ in after.names))
    preview=layout.preview(updated,after,old,False)
    assert [c['name'] for c in preview.cards]==['1m','9m','2p','4p','0p','6p','7p','0s','5s','6s','7s','7s','7s']
    assert not preview.plan
    assert not layout.preview(updated,replace(after,hand=('9m','9m')+after.hand[2:]),old,False).cards


def test_capture_recovery_and_privacy(monkeypatch,tmp_path):
    target=SimpleNamespace(hwnd=123,valid=lambda:True,exists=lambda:True)
    journal=RoundLog(tmp_path)
    calls=[]
    monkeypatch.setattr(Feed,'start',lambda self:calls.append('接收'))
    class Capture:
        def __init__(self,**kw):
            assert kw==dict(window_hwnd=123,cursor_capture=False)
        def event(self,fn):
            setattr(self,fn.__name__,fn)
            return fn
        def start_free_threaded(self):
            calls.append('采集')
            if calls.count('采集')==1:
                self.on_closed()
            else:
                assert stream.decisions.is_alive()
                stream.stop()
            return SimpleNamespace(is_finished=lambda:True)
    monkeypatch.setattr(live_window,'WindowsCapture',Capture)
    try:
        stream=Stream(target,network=True,journal=journal,reconnect=True,pure=False)
        stream.run()
        assert calls==['接收','采集','采集'] and not stream.error
        assert Stream(target,network=True,auto=True,reconnect=True).recoverable()
        assert not Stream(target,network=True).recoverable()
        target.exists=lambda:False
        assert stream.recoverable()
    finally:
        journal.close()
    events=[json.loads(s) for s in next(tmp_path.glob('*运行*.jsonl')).read_text('utf8').splitlines()]
    assert any(e['原因']=='采集关闭' for e in events)
    assert all('窗口标题' not in e for e in events)
