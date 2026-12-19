"""窗口助手的离线测试，输入接口全部替换为记录器。"""
import ctypes
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from PIL import Image
import live_logic
from live_logic import (Analyzer,Reading,TurnGate,fingerprint,matches,viewport,
                        basic_room,has_timer)
from demo import fixture,SAMPLE
import window_input as win


def observation():
    card=dict(quad=(240,910,330,1060),name='2s',drawn=True)
    return Reading((202,223,2358,1436),(2560,1440),[card]*14,0,'出牌','',None,4)


def test_single_click_until_next_draw():
    a=observation()
    gate=TurnGate(500,500)
    assert not gate.advance(a,0)
    assert not gate.advance(a,.4)
    assert gate.advance(a,.51)
    gate.reset()
    assert not gate.advance(a,5)
    different=replace(a,target=5)
    assert not gate.advance(different,6)
    idle=replace(a,cards=[dict(a.cards[0],drawn=False)]*13,blocked='等待摸牌',target=None)
    assert not gate.advance(idle,7)
    assert not gate.advance(idle,8)
    assert not gate.advance(a,9)
    assert gate.advance(a,10)


def test_blocked_or_changing():
    a=observation()
    gate=TurnGate(0,0)
    assert not gate.advance(a,1)
    assert not gate.advance(replace(a,blocked='待核对'),2)
    assert not gate.advance(a,3)
    assert not gate.advance(replace(a,target=1),4)
    assert not gate.advance(a,5)
    assert not gate.advance(replace(a,size=(1000,760)),6)
    assert not gate.advance(a,7)
    assert gate.advance(a,8)


def pending_turn(count=14,kita=False):
    a=observation()
    faces=['4z' if kita else '0p','5p','3p','9m','8s','7p','8p','2s',
           '5z','3s','4p','3p','2p','1s'][:count]
    cards=[dict(a.cards[0],name=name,drawn=i==count-1) for i,name in enumerate(faces)]
    a=replace(a,cards=cards,players=3 if kita else 4,
              target=None if kita else 0,button=(1,2,3,4) if kita else None)
    gate=TurnGate(0,0)
    assert not gate.advance(a,0)
    assert gate.advance(a,1)
    return gate,a


def idle_hand(a,index):
    return replace(a,cards=[dict(c,drawn=False) for i,c in enumerate(a.cards) if i!=index],
                   button=None,target=None,blocked='等待摸牌')


@pytest.mark.parametrize('count',[14,11,8,5])
def test_receipt_after_reorder(count):
    gate,a=pending_turn(count)
    idle=idle_hand(a,0)
    idle.cards.reverse()
    assert not gate.advance(idle,2)
    assert gate.sent
    assert not gate.advance(idle,3)
    assert not gate.sent and gate.confirmed=='已核对打赤五筒'


def test_red_mismatch_and_sticky_stop():
    gate,a=pending_turn()
    wrong=idle_hand(a,1)
    assert not gate.advance(wrong,2)
    assert not gate.failure
    assert not gate.advance(wrong,3)
    assert '赤五筒' in gate.failure and '实际少了5筒' in gate.failure
    gate.reset()
    for now in range(4,9):
        assert not gate.advance(idle_hand(a,0),now)
    assert gate.sent and gate.failure


def test_uncertain_receipts_do_not_release():
    gate,a=pending_turn()
    idle=idle_hand(a,0)
    unclear=replace(idle,cards=[dict(c,low=True) for c in idle.cards])
    for now,frame in enumerate((idle,unclear,idle,replace(idle,players=None),idle,
                                replace(idle,dialog=True),idle,a),2):
        assert not gate.advance(frame,now)
        assert gate.sent and not gate.failure
    assert gate.check(11) and not gate.advance(idle,12)


def test_kita_needs_replacement_even_if_north_gone():
    gate,a=pending_turn(kita=True)
    idle=idle_hand(a,0)
    for frame in (idle,a):
        assert not gate.advance(frame,2)
        assert not gate.advance(frame,3)
        assert gate.sent and not gate.failure
    bad=replace(a,cards=a.cards[2:]+[a.cards[-1]]*2)
    assert not gate.advance(bad,4)
    assert not gate.advance(bad,5)
    assert '手牌不符' in gate.failure


def test_kita_timeout_discard():
    gate,a=pending_turn(kita=True)
    wrong=idle_hand(a,13)
    assert not gate.advance(wrong,2)
    assert not gate.advance(wrong,3)
    assert '实际少了1索' in gate.failure


def test_mode_change_stops_before_second_click():
    gate,a=pending_turn()
    assert not gate.advance(replace(a,players=3),2)
    assert '人数发生变化' in gate.failure


def test_tile_cache_checks_color_template_and_original(monkeypatch):
    calls=[]
    def classify(crops):
        calls.append(len(crops))
        for c in crops:
            yield ('0p' if c.getpixel((40,50))[0]>200 else '5p'),.98
    monkeypatch.setattr(live_logic,'classify',classify)
    cache=live_logic.TileCache()
    raw=np.full((150,90,3),100,np.uint8)
    def read(p,name='5p'):
        return cache.predict([Image.fromarray(p)],[name])[0][0]
    assert read(raw)=='5p'
    noisy=raw.copy()
    noisy[:5]=40
    noisy[50,40,0]+=4
    assert read(noisy)=='5p' and calls==[1]
    noisy[50,40,0]+=4
    assert read(noisy)=='5p' and calls==[1,1]
    noisy[50,40,0]=210
    assert read(noisy)=='0p' and len(calls)==3
    noisy[:3]=60
    assert read(noisy,'0p')=='0p' and len(calls)==4
    noisy[:3]=70
    assert read(noisy,'5p')=='0p' and len(calls)==5
    assert len(cache.items)==1


def test_low_confidence_and_uniform_change_require_inference(monkeypatch):
    scores=iter((.55,.95,.96))
    monkeypatch.setattr(live_logic,'classify',lambda crops:[('5z',next(scores)) for _ in crops])
    cache=live_logic.TileCache()
    raw=np.full((150,90,3),210,np.uint8)
    def read():
        return cache.predict([Image.fromarray(raw)]*2,['5z']*2)
    assert read()==[('5z',.55)]*2
    raw[0]=0
    assert read()==[('5z',.95)]*2
    raw[10:80]+=1
    assert read()==[('5z',.96)]*2


@pytest.mark.parametrize('rel,sat',[(.8,30),(.55,25),(.8,60)])
def test_paper_mask_matches_reference(rel,sat):
    # 带非连续内存的窗口裁剪，直接比较每个像素和原算法是否完全一致。
    rgb=np.random.default_rng(607).integers(0,256,(451,814,3),dtype=np.uint8)[:,7:-7]
    gray=cv2.cvtColor(rgb,cv2.COLOR_BGR2GRAY).astype(np.float32)
    expected=(gray>rel*float(np.percentile(gray,97))) & (np.ptp(rgb,axis=2)<sat)
    live_logic.split._FRAME_CACHE.clear()
    assert np.array_equal(live_logic.split.paper_mask(rgb,rel,sat),expected)


def test_browser_chrome_and_coordinates():
    full=np.zeros((1440,2560,4),np.uint8)
    full[:220]=220
    full[223:1436,202:2358,:3]=(100,48,12)
    obs=observation()
    assert viewport(full)==obs.view
    assert obs.center()==(522,1329)
    a=fingerprint(full,obs.view)
    full[1340:1397,600:635,:]=255
    assert not matches(a,fingerprint(full,obs.view))
    with pytest.raises(ValueError):
        viewport(full[:300,:500])


def test_no_room_or_turn():
    blank=np.zeros((1080,1920,3),np.uint8)
    assert not basic_room(blank)
    assert not has_timer(blank)


def test_room_checks_every_seat_and_suffix():
    table=np.zeros((1080,1920,3),np.uint8)
    name=np.zeros((26,100,3),np.uint8)
    for x in range(4):
        cv2.rectangle(name,(x*25+4,4),(x*25+17,21),(230,230,230),2)
        cv2.line(name,(x*25+4,8),(x*25+16,15),(190,190,190),1)
    for x,y in ((58,388),(1710,392)):
        table[y:y+26,x:x+100]=name
    assert basic_room(table,3) and not basic_room(table,4)
    table[150:176,1369:1469]=name
    assert basic_room(table,4)
    table[150:176,1444:1469]=0
    assert not basic_room(table,4)
    table[392:418,1710:1810]=170
    assert not basic_room(table,3)

def test_tall_window_with_bright_border():
    frame=np.full((1528,1580,4),13,np.uint8)
    frame[:120]=74
    frame[-7:]=51
    frame[381:1260,8:-8]=93
    assert viewport(frame)==(8,381,1572,1260)


def test_saved_frame_and_cache(tmp_path):
    path=tmp_path/'sample.png'
    fixture(path,1280)
    image=cv2.cvtColor(cv2.imread(str(path)),cv2.COLOR_BGR2BGRA)
    # 合成手牌不含风位与点数，自动模式必须先等用户选择。
    unknown=Analyzer().read(image)
    assert unknown.players is None and unknown.target is None and unknown.blocked
    analyzer=Analyzer(4)
    a=analyzer.read(image)
    assert [t['name'] for t in a.cards]==SAMPLE
    assert a.players==4 and a.target is not None and a.blocked
    assert analyzer.read(image.copy()).cards is a.cards
    with pytest.raises(ValueError):
        analyzer.read(np.zeros_like(image))


@pytest.mark.parametrize('active,hit,hotkey,expected',[(True,7,0,True),(False,7,0,False),
                                                     (True,8,0,False),(True,7,32768,False)])
def test_mouse_guard(monkeypatch,active,hit,hotkey,expected):
    calls=[]
    def cursor(p):
        p._obj.x,p._obj.y=90,300
        return True
    target=SimpleNamespace(hwnd=7,active=lambda:active,rect=lambda size:(-10,100,*size))
    def record(n,events,size):
        calls.append((events[0].mi.dwFlags,events[1].mi.dwFlags))
        return n
    fake=SimpleNamespace(WindowFromPoint=lambda point:hit,GetAncestor=lambda child,flag:child,
                         GetAsyncKeyState=lambda key:hotkey,SetCursorPos=lambda x,y:True,
                         GetCursorPos=cursor,SendInput=record)
    monkeypatch.setattr(win,'u',fake)
    assert ctypes.sizeof(win.Input)==40
    assert win.click(target,(-10,100,1600,900),(100,200))==expected
    assert calls==([(2,4)] if expected else [])
