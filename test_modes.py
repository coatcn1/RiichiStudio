"""三麻、四麻切换和合法动作回归。只使用内置牌桌和合成画面。"""
from dataclasses import replace

import numpy as np
import pytest

from analysis_board import parse,efficiency,suggest_kita
from engine import Game,Act,code,describe
from hand import dora_of
from live_logic import Analyzer,ModeCheck,ModeMismatch,Reading,TurnGate
from table_mode import detect_mode,kita_button,has_dialog


def test_unknown_never_defaults_to_four():
    check=ModeCheck()
    assert [check.feed(x) for x in (None,3,4,None,3,4)]==[None]*5+[0]
    for players in (3,4):
        check=ModeCheck()
        assert check.feed(players) is None and check.feed(players)==players
    blank=np.zeros((1080,1920,3),np.uint8)
    assert detect_mode(blank)==(None,False)
    assert kita_button(blank) is None
    assert not has_dialog(blank)
    blank[345:690,570:1350]=(27,37,62)
    assert has_dialog(blank)
    with pytest.raises(ValueError):
        Analyzer(2)


def test_mode_change_and_conflict(monkeypatch):
    import live_logic
    frame=np.full((1080,1920,3),70,np.uint8)
    monkeypatch.setattr(live_logic,'detect_mode',lambda rgb:(4,True))
    with pytest.raises(ModeMismatch):
        Analyzer(3).read(frame)
    monkeypatch.setattr(live_logic,'detect_mode',lambda rgb:(3,True))
    with pytest.raises(ModeMismatch):
        Analyzer(4).read(frame)


def test_three_tile_set_and_kita():
    for n in '02345678':
        with pytest.raises(ValueError):
            parse(n+'m',3)
        assert parse(n+'m',4)==[n+'m']
    assert dora_of('1m',3)=='9m' and dora_of('9m',3)=='1m'
    assert dora_of('1m',4)=='2m'
    assert dora_of('0p',3)=='6p'
    tiles=parse('99m23478p1305s47z1m',3)
    choices=efficiency(tiles,players=3)
    assert suggest_kita(tiles,choices)
    assert all(t not in {str(i)+'m' for i in range(2,9)}
               for _,_,_,draws in choices for t,n in draws)
    assert not suggest_kita(tiles[:-1],efficiency(tiles[:-1],players=3))
    orphans=parse('19m19p19s1234567z2p',3)
    assert not suggest_kita(orphans,efficiency(orphans,players=3))
    with pytest.raises(ValueError):
        efficiency(tiles,['0m'],3)


def test_kita_then_replacement():
    gate=TurnGate(0,0)
    cards=[dict(name='1p',quad=(100,800,200,1000),drawn=True)]*13
    north=dict(cards[-1],name='4z')
    reading=Reading((0,0,1920,1080),(1920,1080),cards+[north],None,'拔北','',None,3,(900,778,1115,862))
    assert reading.center()==(1008,820)
    assert not gate.advance(reading,1)
    assert gate.advance(reading,2)
    assert not gate.advance(reading,3)
    after=replace(reading,cards=cards+[dict(north,name='9p')],button=None,target=13)
    assert not gate.advance(after,4)
    assert not gate.advance(after,5)
    assert gate.confirmed=='已核对拔北'
    assert gate.advance(after,6)
    assert not gate.advance(after,7)


@pytest.mark.parametrize('mode,seed',[(3,1),(4,3),(5,17)])
def test_three_full_game_and_restore(mode,seed,tmp_path):
    g=Game(seed,mode)
    assert g.players==3 and len(g.names)==3 and g.states==[]
    assert g.env.scores()==[35000]*3
    assert all(code(t) in ('1m','9m') or not code(t).endswith('m') for h in g.env.hands for t in h)
    if seed==1:
        assert g.choices[0][0][0].action_type==Act.Kita
        assert describe(g.choices[0][0][0])=='拔北'
    while not g.env.done():
        assert len(g.history)<3000
        for seat,options in g.choices.items():
            assert options and all(a.action_type!=Act.Chi for a,q in options)
        if len(g.history)==12:
            path=tmp_path/'三麻.riichi'
            g.save(path)
            restored=Game.load(path)
            assert restored.mode==g.mode and restored.log==g.log
            assert restored.env.kita_tiles==g.env.kita_tiles
            assert [o[0][0].to_dict() for o in restored.choices.values()]==[o[0][0].to_dict() for o in g.choices.values()]
        g.play()
    assert g.log[-1]['type']=='end_game' and any(e['type']=='kita' for e in g.log)

