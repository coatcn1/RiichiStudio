"""当前画面的弃牌证据和自动操作边界，全部使用合成数据。"""
from dataclasses import replace

import numpy as np
import pytest

import river
from analysis_board import parse,efficiency,suggest_kita
from live_logic import Reading,TurnGate
from river import RiverTile,RiverReader,consistent,river_matches,river_stamp


def tile(name='5p',x=760,seat='own'):
    return RiverTile(seat,name,(x,540,x+56,602))


def test_visible_outs_and_red_five():
    names=parse('123m123p123s111z5p')
    assert efficiency(names)[0][2:]==(3,[('5p',3)])
    assert efficiency(names,['0p','5p','5p'])[0][2:]==(0,[])
    with pytest.raises(ValueError):
        efficiency(names,['0p','0p'])
    with pytest.raises(ValueError):
        efficiency(names,['5p']*4)


def test_discarded_tile_cannot_return_to_wall():
    names=parse('123m123p123s111z56p')
    after=next(draws for t,_,_,draws in efficiency(names) if t=='6p')
    assert all(n<=4-names.count(t) for t,n in after)


def test_bad_positions_and_duplicates():
    assert consistent([tile(),tile(x=766)],[],4)==()
    assert consistent([tile('5z'),tile('3m',840),tile('4z',920,'across')],[],3)==()
    assert consistent([tile('0p')],['0p'],3)==()
    assert consistent([tile('0p'),tile(x=822)],['5p']*3,4)==()
    assert consistent([tile(),tile(x=822)],['0p'],4)==(tile(),tile(x=822))


def test_five_pin_needs_red_center_and_four_dark_corners():
    face=np.full((125,74,3),230,np.uint8)
    assert not river.ordinary_five_pin(face)
    face[53:73,25:45]=[215,10,10]
    for x in (6,42):
        for y in (17,89):
            face[y:y+22,x:x+22]=30
    assert river.ordinary_five_pin(face)
    face[17:39,6:28]=[215,10,10]
    assert not river.ordinary_five_pin(face)


def test_dead_north_path():
    names=parse('19m234p234s567p114z',3)
    assert not suggest_kita(names,[('1m',1,4,[]),('4z',1,0,[])])
    assert suggest_kita(names,[('1m',1,4,[]),('4z',1,3,[])])


def test_new_river_invalidates_delay_and_pixels():
    frame=np.zeros((1080,1920,4),np.uint8)
    view=(0,0,1920,1080)
    card=dict(name='3p',quad=(200,900,290,1040),drawn=True)
    r=Reading(view,(1920,1080),[card],0,'打3筒','',None,4,river_stamp=river_stamp(frame,view))
    assert river_matches(frame,r)
    frame[540:600,760:815]=255
    assert not river_matches(frame,r)
    gate=TurnGate(200,200)
    assert not gate.advance(r,0)
    changed=replace(r,river=(tile(),))
    assert not gate.advance(changed,.3)
    assert not gate.advance(changed,.4)
    assert gate.advance(changed,.6)


def test_reader_does_not_reuse_stale_labels(monkeypatch):
    image=np.zeros((1080,1920,3),np.uint8)
    boxes={'own':[tile().box],'across':[tile(x=840).box]}
    monkeypatch.setattr(river.split,'split',lambda frame:(boxes,None))
    monkeypatch.setattr(river,'_templates',lambda:None)
    seen=[]
    def read(img,q,seat,*args,**kwargs):
        seen.append(seat)
        return ('5p' if img[550,765,0]==0 else '1z',.88,[],0,.78,.85,None)
    monkeypatch.setattr(river.reader,'read_quad',read)
    r=RiverReader()
    moves=[(None,1,4,[('5p',4)])]
    assert r.read(image,3,[],moves)==(tile(),)
    assert r.read(image,3,[],moves)==(tile(),) and seen==['own']
    image[550,765]=255
    assert r.read(image,3,[],moves)==(tile('1z'),) and seen==['own','own']
    boxes['own']=[]
    assert r.read(image,3,[],moves)==() and not r.cache


def test_recheck_candidates_in_batches(monkeypatch):
    image=np.zeros((1080,1920,3),np.uint8)
    boxes={'own':[tile(x=760+65*i).box for i in range(5)]}
    monkeypatch.setattr(river.split,'split',lambda frame:(boxes,None))
    monkeypatch.setattr(river,'_templates',lambda:None)
    monkeypatch.setattr(river.reader,'read_quad',lambda *a,**kw:('5p',.53,[],0,.45,.49,None))
    predicted=iter([('5p',.97),('0p',.95),('5p',.36),('3p',.93),('5p',.97)])
    batches=[]
    def classify(crops):
        batches.append(len(crops))
        return [next(predicted) for c in crops]
    monkeypatch.setattr(river,'classify',classify)
    r=RiverReader()
    moves=[(None,1,4,[('5p',4)])]
    assert r.read(image,4,[],moves)==(tile(),) and r.pending
    assert r.read(image,4,[],moves)==(tile(),tile(x=1020)) and not r.pending
    assert r.read(image,4,[],moves)==(tile(),tile(x=1020))
    assert batches==[4,1]

