"""标注仅影响显示，不改变点击目标和识别置信度。"""
from dataclasses import replace
import numpy as np
import pytest

from live_logic import Reading
from network_auto import Plan
from network_session import NetworkSession
from network_round import positions
from overlay_hints import tile_tag,menu_hints,visual_hints,strategy_menu,MAIN,PASS
from overlay_panel import panel_rect,clamp,DEFAULT
from table_mode import top_side
from test_network import opening


def sample():
    return Reading((0,0,1920,1080),(1920,1080),[dict(name='2z',low=True,drawn=False)],None,'','',None,3,
                   indicators=('1z',))


def test_bonus_and_low_are_independent():
    obs=sample()
    assert tile_tag(obs,0)==('南',True,1)
    assert tile_tag(replace(obs,verified=(0,)),0)==('南',False,1)
    assert obs.cards[0]['low']
    assert tile_tag(replace(obs,indicators=()),0)==('南',True,0)
    obs.cards[0]['name']='0p'
    assert tile_tag(replace(obs,indicators=('4p','4p')),0)==('赤五筒',True,2)


def test_sanma_network_overlay_resolves_pair_and_top():
    first=opening()
    first.update(scores=[35000]*3,hands=[['1p','2p','3p','7p','7p','7p','1s','3s','4s','5s','6s','2z','2z']],
                 doras=['1z'],dealer=2,ops=[])
    steps=[first,dict(name='DiscardTile',actor=2,tile='3s',drawn=True)]
    pos=list(positions(steps,0))[-1]
    obs=replace(sample(),upper='left',cards=[dict(name=t,drawn=False,low=t=='2z') for t in pos.names])
    session=NetworkSession(None)
    session.record=dict(mode='live',serial=1,actions=steps)
    session.mode='live'
    result=session.recommend(obs,pos)
    assert tile_tag(result,11)==tile_tag(result,12)==('南',False,1)
    assert result.river[0].seat=='left' and result.river[0].box[3]<290
    assert pos.marks(())[0].box[1]>=290
    assert pos.marks((),upper='left')[0].box==result.river[0].box


def test_layout_and_point_bounds():
    rgb=np.zeros((1080,1920,3),'uint8')
    for x,y in ((910,470),(1030,390),(920,352)):
        rgb[y:y+20,x:x+24]=[255,172,35]
    assert top_side(rgb,3)=='left' and top_side(rgb,4) is None
    rgb[390:410,860:884]=[255,172,35]
    assert top_side(rgb,3) is None
    assert clamp((-2,5000))==(0,964)
    assert panel_rect((-1280,0,1280,800),(0,40,1280,760),DEFAULT,116)==(-1267,204,404,77)


@pytest.mark.parametrize('op,choice,text',[(2,38,'吃成123索'),(3,41,'建议碰南'),(4,42,'建议暗杠南'),
    (5,42,'建议明杠南'),(6,42,'建议加杠南'),(7,37,'立直 · 打南'),(8,43,'建议自摸'),(9,43,'建议荣和')])
def test_hint_above_selected_box(op,choice,text):
    pos=replace(next(positions([opening()],0)),options=(1,op) if op==7 else (op,))
    plan=Plan(op,pos.options,consumed=('2z',))
    obs=sample()
    obs.menu=strategy_menu(pos,plan,choice,'吃成123索',0,['2z'])
    hints=menu_hints(obs,np.zeros((1080,1920,3),'uint8'),True)
    assert hints[0].best and hints[0].text==text and hints[0].box==MAIN
    assert not hints[1].best and hints[1].box==PASS
    assert not menu_hints(obs,None,False)
    assert not obs.button and not obs.plan


def test_manual_skip_and_vision_preview():
    obs=replace(sample(),call='碰',menu=((3,),0,''))
    hints=menu_hints(obs,np.zeros((1080,1920,3),'uint8'),True)
    assert hints[1].best and hints[1].text=='建议跳过' and not hints[0].best
    assert not any(h.best for h in visual_hints(obs))
    assert visual_hints(replace(obs,skip=True))[1].best


def test_panel_reopen_replaces_all_lines(monkeypatch,tmp_path):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication
    import overlay_panel
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(overlay_panel.win,'place',lambda *args:True)
    panel=overlay_panel.InfoPanel(QSettings(str(tmp_path/'panel.ini'),QSettings.IniFormat))
    rect=(0,0,1920,1080)
    old=('荣和','手动','东1局','25000点 · 预计 +2300点')
    new=('打中','开局理牌中','东2局','27300点 第2')
    paint=[]
    draw=overlay_panel.draw_panel
    def record(p,lines,live):
        paint.append(lines)
        draw(p,lines,live)
    monkeypatch.setattr(overlay_panel,'draw_panel',record)
    panel.sync(rect,rect,old,True)
    app.processEvents()
    assert paint[-1]==old
    panel.hide()
    paint.clear()
    assert not any(panel.lines)
    panel.sync(rect,rect,new,True)
    app.processEvents()
    assert paint and all(lines==new for lines in paint)
    panel.close()
