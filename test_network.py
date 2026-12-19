"""网络状态重建、模型、回退及跨局隔离。所有输入均为本地构造的牌例。"""
from dataclasses import replace
from time import monotonic
import json

import pytest

from engine import RiichiEnv,from_mjai,TILES
from live_logic import Reading
from network_round import positions,timeline,mortal,move_text
from network_session import NetworkSession,align
from table_feed import Feed


def opening(seed=123):
    game=RiichiEnv(game_mode=0)
    game.reset(seed=seed)
    start,draw=game.mjai_log[1:3]
    hands=[list(map(from_mjai,x)) for x in start['tehais']]
    hands[0].append(from_mjai(draw['pai']))
    return dict(name='NewRound',wind=0,dealer=0,honba=0,sticks=0,scores=[25000]*4,
                doras=[from_mjai(start['dora_marker'])],hands=hands,ops=[dict(seat=0,types=[1])])


def hand_reading(pos):
    cards=[dict(name=t,drawn=bool(pos.drawn and i==len(pos.names)-1),low=False)
           for i,t in enumerate(pos.names)]
    return Reading((0,0,1920,1080),(1920,1080),cards,0,'视觉建议','',None,4,
                   indicators=pos.doras,river=pos.marks(()))


def test_actual_mortal_and_midgame():
    first=opening()
    first['hands']=first['hands'][:1]
    actions=[first,dict(name='DiscardTile',actor=0,tile=first['hands'][0][-1],drawn=True)]
    for i in (1,2,3):
        actions.extend([dict(name='DealTile',actor=i,tile='?'),
                        dict(name='DiscardTile',actor=i,tile=f'{i}z',drawn=True)])
    actions.append(dict(name='DealTile',actor=0,tile='3p',ops=[dict(seat=0,types=[1])]))
    record=dict(mode='live',serial=9,actions=actions)
    feed=Feed()
    feed.accept(dict(tab=1,page='page',revision=11,round=record))
    session=NetworkSession(feed)
    session.refresh()
    p=session.states[0]
    assert len(p.events)==10 and p.step==8 and p.group[0]==9
    assert all(len(r)==1 for r in p.rivers)
    choice=mortal(p)
    assert choice in range(38)
    reading=session.apply(hand_reading(p))
    assert reading.source=='网络 · Mortal' and move_text(choice) in reading.advice
    assert len(reading.river)==4 and reading.netid
    session.refresh()
    assert len(session.states[0].events)==10
    if choice<37:
        assert reading.cards[reading.target]['name']==TILES[choice]
    feed.tabs[1]=(monotonic()-10,*feed.tabs[1][1:])
    session.refresh()
    fallback=session.apply(hand_reading(p))
    assert fallback.blocked and fallback.source.startswith('视觉') and not fallback.netid


def test_replay_seek_no_future_and_hidden_draw():
    a=opening()
    b=opening(22)
    b['honba']=1
    steps=[a,dict(name='DiscardTile',actor=0,tile=a['hands'][0][-1]),
           dict(name='DealTile',actor=1,tile='8s'),dict(name='End'),b]
    states=timeline(dict(mode='replay',serial=1,actions=steps))
    player=[p for p in states if p.seat==0]
    assert player[0].events[0]['tehais'][1]==['?']*13
    assert player[2].events[-1]['pai']=='?' and len(player[0].events)==2
    assert player[-1].group==(2,0,0,1) and not any(player[-1].rivers)
    assert align(states,hand_reading(player[-1]))==player[-1]
    assert align(states,hand_reading(player[0]))==player[0]
    assert align(states,hand_reading(player[2]))==player[1]
    assert len(player[1].events)==3


def test_call_consumed_once_and_riichi():
    f=opening()
    f['hands'][0][-1]='1z'
    f['hands'][1][:2]=['1z','1z']
    actions=[f,dict(name='DiscardTile',actor=0,tile='1z',reach=True),
             dict(name='ChiPengGang',actor=1,kind=1,tiles=['1z']*3,**{'from':[0,1,1]})]
    p=list(positions(actions,1,replay=True))[-1]
    assert p.riichi==(0,) and not p.rivers[0] and len(p.hand)==11
    assert p.melds[1]==(('1z','1z','1z'),)
    assert [e['type'] for e in p.events[-4:]]==['reach','dahai','reach_accepted','pon']
    assert p.events[-1]['target']==0


def test_reject_incomplete_and_cross_page():
    with pytest.raises((KeyError,ValueError)):
        timeline(dict(mode='live',serial=1,actions=[dict(name='DiscardTile',actor=2)]))
    feed=Feed()
    r=dict(mode='live',serial=1,actions=[opening()])
    feed.accept(dict(tab=1,page='page',revision=3,round=r))
    feed.accept(dict(tab=1,page='page',revision=2,round=None))
    assert feed.latest()[0][1]==3
    feed.accept(dict(tab=2,page='other',revision=1,round=r))
    assert feed.latest()[0] is None


def test_replay_never_clicks():
    f=opening()
    feed=Feed()
    feed.accept(dict(tab=1,page='page',revision=1,round=dict(mode='replay',serial=1,actions=[f])))
    session=NetworkSession(feed)
    session.refresh()
    obs=hand_reading(session.states[0])
    result=session.apply(obs)
    assert result.blocked=='牌谱仅供复盘' and 'Mortal' in result.source
    bad=replace(obs,cards=obs.cards[:-1])
    assert session.apply(bad).source.startswith('视觉')


def test_sanma_kita():
    f=opening()
    f.update(scores=[35000]*3,hands=[['1m','9m','2p','3p','4p','6p','7p','8p','4s','6s','4s','3z','3z','4z']])
    p=list(positions([f,dict(name='BaBei',actor=0)],0))[-1]
    assert len(p.hand)==13 and p.melds[0]==(('4z',),)
    with pytest.raises(ValueError):
        mortal(p)


def test_riichi_preview_never_changes_history(monkeypatch):
    import network_session
    first=opening()
    first['hands']=first['hands'][:1]
    first['ops'][0]['types']=[1,7]
    feed=Feed()
    feed.accept(dict(tab=1,page='page',revision=1,round=dict(mode='live',serial=2,actions=[first])))
    session=NetworkSession(feed)
    session.refresh()
    p=session.states[0]
    calls=[]
    def predict(state):
        calls.append(state.events[-1]['type'])
        return 37 if len(calls)==1 else TILES.index(p.drawn)
    monkeypatch.setattr(network_session,'mortal',predict)
    r=session.apply(hand_reading(p))
    assert r.target==13 and '立直' in r.advice and r.blocked
    assert calls==['tsumo','reach'] and p.events[-1]['type']=='tsumo'
    assert not p.riichi and session.apply(hand_reading(p)).advice==r.advice
    assert len(calls)==2

