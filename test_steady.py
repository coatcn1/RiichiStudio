"""同一手的按钮抖动、跨局隔离与三麻起手回归。测试只使用本地牌例。"""
from dataclasses import replace

import numpy as np
import pytest

from analysis_board import parse,efficiency
from network_session import NetworkSession
from overlay_hints import menu_hints,visual_hints
from presentation import PromptStability
from table_advice import rank_discards
from table_feed import Feed
from test_network import hand_reading
from test_model_update import three,result


def start(name,indicator,serial=1):
    record=three()
    record['serial']=serial
    first=record['actions'][0]
    first.update(hands=[parse(name,3)],doras=[indicator])
    return record


@pytest.mark.parametrize('tiles,indicator',[
    ('19m1369p1145s257z8p','1p'),
    ('19m3679p1669s127z5s','6p'),
    ('9m3689p57899s246z1m','2p')])
def test_middle_tile_and_isolated_man(tiles,indicator):
    obs=result(start(tiles,indicator))
    assert obs.plan.tile in ('1m','9m') and '孤张万子' in obs.advice
    assert obs.cards[obs.target]['name']==obs.plan.tile
    assert '向听' in obs.advice


def test_kokushi_and_dora():
    obs=result(start('1m16p189s1123457z9m','8s'))
    assert obs.plan.tile=='6p' and '国士' in obs.advice
    tiles=parse('19m1369p1145s257z8p',3)
    for indicator in ['9m','1m']:
        moves=efficiency(tiles,[indicator],3)
        ranked,_=rank_discards(moves,tiles,[],[indicator],3,())
        assert ranked[0][0]==indicator
    assert result(start('119m1369p1145s27z8p','1p')).plan.tile!='1m'


def push(session,record,rev):
    session.feed.accept(dict(tab=1,page='local',revision=rev,round=record))
    session.refresh()
    return replace(hand_reading(session.states[0]),players=3)


def offer():
    record=start('19m1369p1145s557z8p','1p')
    record['actions']+=[dict(name='DiscardTile',actor=0,tile='8p',drawn=True),
                        dict(name='DealTile',actor=1,tile='?'),
                        dict(name='DiscardTile',actor=1,tile='5z',drawn=True,
                             ops=[dict(seat=0,types=[3],combinations=[['5z|5z']])])]
    return record


def test_network_pon_and_next_round():
    session=NetworkSession(Feed(),True)
    screen=push(session,offer(),1)
    ui=PromptStability()
    rgb=np.zeros((1080,1920,3),'uint8')
    labels=set()
    for i in range(20):
        obs=session.apply(replace(screen,call='碰' if i%2 else ''))
        obs.hints=menu_hints(obs,rgb,bool(obs.menu))
        shown=ui.show(obs,i*.1)
        assert shown.call=='碰' and shown.hints[0].best and '建议碰' in shown.hints[0].text
        labels.add((shown.advice,shown.hints))
    assert len(labels)==1
    new=start('19m1369p1145s257z8p','1p',2)
    new['actions'][0].update(dealer=1,ops=[dict(seat=1,types=[1])])
    new['room']['bots']=[True,False,True]
    current=push(session,new,2)
    stale=session.apply(screen)
    assert not stale.plan and stale.target is None and not stale.river and not stale.call
    second=ui.show(session.apply(current),1.95)
    assert second.river_note.startswith('东2局') and not second.river and not second.threats
    assert not second.hints and not second.call and second.plan.tile in ('1m','9m')
    assert second.netid[0][0][1]==2 and second.indicators==('1p',)


def test_visual_pon_drop_expires_and_changes():
    session=NetworkSession(Feed())
    screen=push(session,offer(),1)
    active=replace(screen,call='碰',advice='建议碰',target=None)
    active.hints=visual_hints(active)
    idle=replace(screen,advice='等待摸牌',target=None)
    ui=PromptStability()
    for i in range(40):
        shown=ui.show(idle if i%2 else active,i/10)
        assert shown.advice=='建议碰' and shown.hints==active.hints
    assert not ui.show(idle,4.31).call
    ui.show(active,5)
    assert not ui.show(replace(idle,round_id=1),5.01).call
    ui.show(active,6)
    assert not ui.show(replace(idle,cards=idle.cards[:-3]),6.01).call


def test_menu_loss_never_crosses_network_steps():
    session=NetworkSession(Feed())
    obs=session.apply(push(session,offer(),1))
    obs.hints=menu_hints(obs,np.zeros((1080,1920,3),'uint8'),True)
    ui=PromptStability()
    ui.show(obs,0)
    miss=replace(obs,hints=())
    assert ui.show(miss,.1).hints and not miss.hints
    assert not ui.show(miss,.6).hints
    ui.show(obs,1)
    version,group,step,seat=obs.netid
    next_step=replace(obs,netid=(version,group,step+1,seat),menu=(),hints=(),call='',plan=None)
    assert not ui.show(next_step,1.02).hints
