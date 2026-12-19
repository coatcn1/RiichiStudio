"""固定分差和已知手牌，比较顺位模拟、候选重排与实际点数。"""
from dataclasses import replace

import pytest

from analysis_board import parse
from engine import Game,Act
from placement import Table,choose,forecast,hand_cost,network_table,practice_table,practice_choice
from test_network_auto import table


@pytest.mark.parametrize('n,mode,wind,dealer,left',[
    (4,1,0,2,1),(4,2,0,3,4),(4,2,1,3,0),(4,3,0,0,0),
    (3,11,0,2,0),(3,12,0,1,4),(3,12,1,1,1),(3,13,0,0,0),(4,None,0,3,None)])
def test_regulation_rounds(n,mode,wind,dealer,left):
    p,r=table([1])
    start=dict(p.events[0],scores=[30000]*n,kyotaku=1)
    p=replace(p,events=(start,dict(type='reach_accepted',actor=1)),rivers=p.rivers[:n],
              group=(1,wind,dealer,3))
    r['room']['mode']=mode
    t=network_table(p,r)
    assert t.left==left and t.sticks==2 and t.scores[1]==29000


def test_white_and_last_hand():
    t=Table((25000,13400,36600,25000),1,2,0,1,0,4)
    assert forecast(t)['分差']==11600 and forecast(t)['任意荣和升位档']==12000
    cost=hand_cost(t,tuple(parse('234p33678s33z')),(('5z',)*3,),('1p',),'3s',False,False)
    assert t.outcome(cost,3)==(4,2300)
    t=Table((25000,15700,36600,22700),1,3,0,0,0,4)
    info=forecast(t)
    assert info['直击上位档']==3900 and info['任意荣和升位档']==7700
    cost=hand_cost(t,tuple(parse('340m67p50567s')),(('2p','4p','3p'),),('3s',),'0p',False,False)
    assert t.outcome(cost,0)==(2,7700)
    assert t.outcome(cost,2)==(3,7700)


@pytest.mark.parametrize('scores,leading,hand,base,high',[
    ((34000,20000,51000),(28000,48000,29000),'55667788p234689s','6s','9s'),
    ((25000,15000,36000,24000),(20000,40000,19000,21000),'1256688p5678899s','5p','1p')])
def test_speed_or_value(scores,leading,hand,base,high):
    n=len(scores)
    h=parse(hand,n)
    t=Table(scores,1,n-1,0,0,0,n)
    def pick(t,legal):
        return choose(t,h,(),('4p',),['4p'],[],legal,base)
    assert forecast(t)['目标']=='做大牌'
    assert pick(t,h)==high
    assert pick(t,[base])==base
    assert pick(replace(t,scores=leading),h)==base
    assert pick(replace(t,length=2*n),h)==base
    assert forecast(replace(t,seat=n-1,scores=tuple(sorted(scores,reverse=True))))['目标']=='速和连庄'


def test_sanma_tsumo_and_tie():
    t=Table((34000,20000,51000),1,2,1,1,1,6)
    assert forecast(t)['模拟'][1]['自摸得点']==2700
    assert t.order([35000]*3)==[0,1,2]


@pytest.mark.parametrize('mode',[0,1,2,3,4,5])
def test_practice_modes(mode):
    g=Game(4,mode)
    p=practice_table(g)
    assert p.left==(1,g.players,2*g.players)[mode%3]-1
    if 0 in g.choices:
        ranking=g.choices[0]
        result=practice_choice(g,p,ranking)
        assert result[0] in ranking
        if ranking[0][0].action_type in (Act.Ron,Act.Tsumo):
            assert result[0]==ranking[0]
