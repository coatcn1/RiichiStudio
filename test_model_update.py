"""网络房型、三麻弃牌模型和离线偏好的回归。"""
from dataclasses import replace
import json

import pytest

from engine import Act,Game,code
from network_session import NetworkSession
from practice_style import Profile,example
import sanma_model
from table_feed import Feed
from test_network import hand_reading
from test_network_auto import table


def result(record):
    feed=Feed()
    feed.accept(dict(tab=1,page='local',revision=1,round=record))
    session=NetworkSession(feed)
    session.refresh()
    p=session.states[0]
    return session.apply(replace(hand_reading(p),players=p.players))


@pytest.mark.parametrize('flags,title',[
    (dict(friend=True),'友人场'),(dict(ranked=True),'匹配场'),
    (dict(contest=True),'比赛场'),({},'房型未知')])
def test_live_suggestion_independent_of_room(flags,title):
    _,r=table([1])
    r['room']=dict(players=4,category=1,bots=[False]*4,**flags) if flags else None
    obs=result(r)
    assert obs.source=='网络 · Mortal' and obs.netid
    assert title in obs.river_note
    assert obs.plan.op==1 and obs.plan.tile==obs.cards[obs.target]['name']


def three():
    _,r=table([1])
    g=Game(28,3)
    first=r['actions'][0]
    first.update(hands=[list(map(code,g.obs[0].hand))],scores=[35000]*3,
                 doras=list(map(code,g.obs[0].dora_indicators)))
    r['room'].update(players=3,bots=[False,True,True])
    return r


def test_sanma_network_and_missing_weights(tmp_path,monkeypatch):
    assert sanma_model.weights() is not None
    record=three()
    obs=result(record)
    assert obs.source=='网络 · 三麻弃牌模型'
    assert obs.plan.op==1 and obs.cards[obs.target]['name']==obs.plan.tile
    record['room']['ai']=False
    manual=result(record)
    assert manual.target==obs.target and manual.plan==obs.plan
    file=tmp_path/'bad.json'
    file.write_text('{"version":1,"w":null}',encoding='utf8')
    monkeypatch.setattr(sanma_model,'FILE',file)
    sanma_model.weights.cache_clear()
    try:
        assert '牌效回退' in result(record).source
        assert Game(28,3).choices[0]
    finally:
        sanma_model.weights.cache_clear()


@pytest.mark.parametrize('mode',[0,3])
def test_style_is_local_optional_and_persistent(tmp_path,mode):
    g=Game(28,mode)
    original=g.choices[0]
    target=original[1][0]
    p=Profile(tmp_path/'prefs.json')
    assert p.rate()==0
    sample=example(g.obs[0],target,original)
    assert sample and sample[2]
    assert example(g.obs[0],None,original) is None
    assert not p.learn(sample) and not p.path.exists()
    for i in range(4):
        p.learn(sample,source='independent')
    g.personalize(p)
    assert g.choices[0]==original
    for i in range(8):
        p.learn(sample,source='independent')
    p=Profile(p.path)
    assert p.count==12 and p.rate()==1
    saved=json.loads(p.path.read_text())
    assert saved['version']==3 and saved['independent']['samples']==12
    assert saved['replay']['samples']==saved['assisted']['samples']==0 and not saved['legacy']
    g.personalize(p)
    assert g.choices[0][0][0].tile==target.tile
    g.personalize()
    assert g.choices[0]==original
    assert original[0][0].action_type==Act.Discard
    g.play(own_casual=p.rate())
    assert g.history[-1]['0']['tile']!=original[0][0].tile
    assert Profile(p.path).count==12
    p.clear()
    assert Profile(p.path).count==0


def test_invalid_preference_file_is_preserved(tmp_path):
    path=tmp_path/'prefs.json'
    path.write_text('incomplete')
    p=Profile(path)
    assert p.error and not p.count
    p.learn(None)
    assert path.read_text()=='incomplete'
