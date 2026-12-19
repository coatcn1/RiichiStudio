"""末局保一的触发范围、可选动作及离线网络回归。"""
from dataclasses import replace

import pytest

from lead_policy import leading,preserve,priority
from match_strategy import outlook
from network_session import NetworkSession
from table_feed import Feed
from test_match_strategy import situation
from test_network_auto import table


def fixture(n):
    t,p,d,_=situation(n)
    t=replace(t,length=n*2,dealer=n-1,scores=(40000,38400,21600) if n==3 else (40000,38400,11600,10000))
    p=replace(p,last='DealTile')
    d=replace(d,depth=1,stage=1)
    return t,p,d,outlook(t,p,d)


@pytest.mark.parametrize('n',[3,4])
def test_only_final_leader(n):
    t,p,d,v=fixture(n)
    assert leading(t) and leading(replace(t,wind=0,length=n)) and leading(replace(t,wind=2))
    for other in (replace(t,seat=1),replace(t,dealer=n-2),replace(t,length=0),replace(t,length=1)):
        assert not leading(other)
    tie=replace(t,scores=(39200,39200)+t.scores[2:])
    assert leading(tie) and not leading(replace(tie,seat=1))
    near=v['对手']['下家']
    assert near['参考情景']['放铳后名次']==2
    assert priority(dict(near,庄家=True))>priority(near)
    far=replace(t,scores=(62000,23000,15000) if n==3 else (55000,22000,13000,10000))
    low=outlook(far,p,d)['对手']['下家']
    assert 0<priority(low)<priority(near)


@pytest.mark.parametrize('n',[3,4])
def test_no_lost_tenpai_or_forced_discard(n):
    t,p,d,v=fixture(n)
    for o in v['对手'].values():
        o['危险度'].update({'5p':80,'2p':10})
    v.update(建议='打5筒',代价分=73)
    def pick(pos=p,defense=d,gap=.2,step=1,count=11):
        return preserve(t,pos,defense,v,{'5p':1.,'2p':1.-gap},'5p',
                        [('5p',1,12,[]),('2p',step,count,[])])
    assert pick()=='2p' and v['判定']=='同向听避险'
    assert v['建议']=='打2筒' and v['保一前建议']['建议']=='打5筒' and '代价分' not in v
    assert pick(step=2)==pick(count=4)==pick(gap=1.)=='5p'
    for state in (replace(d,locked=True),replace(d,depth=0),replace(d,depth=-1)):
        assert pick(defense=state)=='5p'
    for opts in ((1,8),(1,9),(3,),(),(7,)):
        assert pick(pos=replace(p,options=opts))=='5p'
    assert pick(pos=replace(p,last='ChiPengGang'))=='5p'
    v['对手']['下家']['危险度']['5p']=0
    assert pick()=='5p'
    for o in v['对手'].values():
        o['危险度'].update({'5p':15,'2p':15})
    assert pick(count=18)=='2p' and v['判定']=='同向听抢和'
    assert pick(count=12)=='5p'


@pytest.mark.parametrize('n',[3,4])
def test_supply_and_honba_change_direct_hit(n):
    t,p,d,v=fixture(n)
    t=replace(t,scores=(40500,37900)+t.scores[2:])
    def risk(t):
        return priority(outlook(t,p,d)['对手']['下家'])
    assert risk(replace(t,honba=2))>risk(t)
    assert risk(replace(t,sticks=1))>risk(t)


@pytest.mark.parametrize('mode',[1,2,4,5])
def test_practice_leading_and_reach_boundary(monkeypatch,mode):
    import practice_match as pm
    from engine import Game
    from practice_plan import explain
    g=Game(28,mode)
    o=g.obs[0]
    size=g.players
    length=size*(mode%3)
    p,t,h=pm.situation(o,g.env.kita_tiles,[],length)
    t=replace(t,dealer=size-1,wind=mode%3-1)
    monkeypatch.setattr(pm,'situation',lambda *args:(p,t,h))
    trace={}
    ranked,d,line=pm.order(o,g.env.kita_tiles,[dict(type='tsumo')],length,g.choices[0],show=True,trace=trace)
    assert trace['leader'] and line.count('末局')==1 and '末局保一' in line
    assert sorted(id(a) for a,_ in ranked)==sorted(id(a) for a,_ in g.choices[0])
    if mode==2:
        monkeypatch.setattr('practice_plan.situation',lambda *args:(p,t,h))
        plan=explain(o,g.env.kita_tiles,[],d,g.choices[0],ranked,trace)
        assert plan['目标']=='末局保一' and '假设直击' in plan['详情']
    for event in ('reach','chi','pon'):
        trace={}
        pm.order(o,g.env.kita_tiles,[dict(type=event)],length,g.choices[0],trace=trace)
        assert 'leader' not in trace


@pytest.mark.parametrize('enabled,trace',[(True,False),(True,True),(False,True)])
def test_network_scores_available_without_logging(monkeypatch,enabled,trace):
    from engine import TILES
    from network_round import move_text
    p,r=table([1])
    p=replace(p,group=(1,1,3,0),last='DealTile',
              events=(dict(p.events[0],scores=(46000,26000,17000,11000),oya=3),)+p.events[1:])
    r['room']['mode']=2
    agent=NetworkSession(Feed(),dynamic=True,trace=trace)
    agent.mode='live'
    agent.record=r
    agent.states=[p]
    agent.version=(('offline',0),1)
    choices=list(dict.fromkeys(TILES.index(x) for x in p.names))
    def scores(pos,values=None):
        if values is not None:
            values.extend((move_text(j),1.-i*.01) for i,j in enumerate(choices))
        return choices[0]
    monkeypatch.setattr('network_session.mortal',scores)
    monkeypatch.setenv('RIICHI_LEAD_POLICY','1' if enabled else '0')
    answer=agent.decide()
    assert answer.plan.op==1 and answer.cards[answer.target]['name']==answer.plan.tile
    assert ('末局保一' in answer.strategy)==enabled
    if enabled:
        assert len(agent.scores)==len(choices)
        if trace:
            assert len(answer.evidence['整场攻守']['保一权重'])==3
