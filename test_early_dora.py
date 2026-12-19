"""孤张宝牌只影响四麻普通摸打，不改变立直、鸣牌、和牌及保一边界。"""
from dataclasses import replace

import pytest

from analysis_board import parse
from defense import network_defense
from four_route import Route,adaptive_goal,early_dora,isolated_bonus
from network_round import Position
from placement import Table


def east_two():
    table=Table((23500,23500,25500,26500),3,1,0,1,1,8)
    rivers=tuple(tuple(row.split()) for row in (
        '9s 9m 1z 4z 3m 7m 7s','2z 1s 9s 2p 3m 6s 3s 9m 2p',
        '2z 2z 1m 1z 5z 1m 6m 4z 3p','2z 5z 3z 3z 4s 6m 4m 2m'))
    p=Position((1,0,1,1),68,3,tuple(parse('99m115677p7789s6z')),'1p',rivers,
               ((),(('6p','7p','8p'),),(),()),(),('5z',),
               (dict(type='start_kyoku',scores=table.scores,oya=1),),(1,),'DealTile')
    return table,p,network_defense(p,all_seats=True)


def test_honor_dora_before_riichi():
    t,p,d=east_two()
    river=p.rivers[3]
    trace={}
    route=adaptive_goal(t,p,river,d.depth)
    assert d.depth==1 and not d.stage
    assert early_dora(t,p,d,route,{'7s':.365,'7p':-.763,'6z':-1.558},'7s',river,trace)=='6z'
    info=trace['提前切宝牌']
    assert (info['名次'],info['分差'],info['原进张'],info['新进张'])==(1,1000,20,29)


@pytest.mark.parametrize('hand,indicators,expected',[
    (('5m','0m'),('4m',),[]),(('0m',),('4m',),[]),
    (('0m','7m'),('5z',),[]),(('0m','8m'),('5z',),['0m']),
    (('1p','2p'),('9p',),[]),(('1p','3p'),('9p',),[]),
    (('1p','4p'),('9p',),['1p']),(('6z','6z'),('5z',),[]),
    (('6z',),('5z','5z'),[]),(('6z',),('5z',),['6z'])])
def test_isolation_and_red_fives(hand,indicators,expected):
    assert list(isolated_bonus(hand,indicators))==expected


def test_keep_value_and_respect_safety_limits():
    t,p,d=east_two()
    def pick(table=t,pos=p,defense=d,mode='速和',scores=None,turn=9):
        return early_dora(table,pos,defense,Route(mode,''),scores or {'7s':0.,'6z':-1.},
                          '7s',('1s',)*(turn-1))
    assert pick()=='6z'
    assert pick(mode='打点')=='7s'
    for turn in (1,3,5,13):
        assert pick(turn=turn)=='7s'
    for scores in ({'7s':0},{'7s':0,'6z':-3},{'6z':1}):
        assert pick(scores=scores)=='7s'
    for other in (replace(p,riichi=(0,)),replace(p,last='ChiPengGang'),
                  replace(p,melds=p.melds[:3]+((('2z',)*3,),)),replace(p,rivers=p.rivers[:3])):
        assert pick(pos=other)=='7s'
    for other in (replace(d,locked=True),replace(d,stage=1),replace(d,depth=0),
                  replace(d,depth=3),replace(d,risks={**d.risks,'6z':replace(d.risks['6z'],score=75,level=3)})):
        assert pick(defense=other)=='7s'
    assert pick(replace(t,length=4))=='7s'
    assert pick(replace(t,wind=1,dealer=3))=='7s'
    assert pick(replace(t,scores=(37000,27000,21000,15000)))=='7s'
    close=replace(t,scores=(31000,22000,21000,26000))
    assert pick(close)=='6z' and pick(replace(close,wind=1))=='7s'


def test_lead_margin_and_available_draws(monkeypatch):
    t,p,d=east_two()
    def pick(table,depth,gain):
        monkeypatch.setattr('four_route.efficiency',lambda *args:[('7s',1,16,[]),('6z',depth,16+gain,[])])
        return early_dora(table,p,d,Route('速和',''),{'7s':0,'6z':-1},'7s',p.rivers[3])
    assert pick(t,1,4)=='7s' and pick(t,1,5)=='6z'
    assert pick(replace(t,scores=(21000,23000,24000,32000)),1,4)=='6z'
    assert pick(t,2,18)=='7s'


@pytest.mark.parametrize('scores',[(26000,25000,23000,25000),(26000,26000,23000,24000),
                                   (26000,26000,24000,23000)])
def test_explanation_keeps_placement_thresholds(monkeypatch,scores):
    from types import SimpleNamespace
    from engine import Act
    import practice_plan
    t,p,d=east_two()
    monkeypatch.setattr(practice_plan,'situation',lambda *args:(p,replace(t,scores=scores),None))
    monkeypatch.setattr(practice_plan,'describe',lambda move:move.title)
    def ranked(title):
        return [(SimpleNamespace(action_type=Act.Discard,title=title),0.)]
    trace={'提前切宝牌':dict(改选='发',原进张=20,新进张=29)}
    plan=practice_plan.explain(SimpleNamespace(discards=[[]]*4),None,[],d,ranked('打7索'),ranked('打发'),trace)
    assert '20 → 29' in plan['说明'] and '直击上一位需' in plan['详情'] and plan['改选']


def test_practice_dora_is_opt_in_and_scoped(monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    monkeypatch.delenv('RIICHI_MATCH_STRATEGY',raising=False)
    from studio import QApplication,Practice
    import practice_match
    app=QApplication.instance() or QApplication([])
    original=practice_match.order
    seen=[]
    def record(*args,**kwargs):
        seen.append(kwargs['variant'])
        return original(*args,**kwargs)
    monkeypatch.setattr(practice_match,'order',record)
    ui=Practice()
    try:
        option=ui.mode.model().item(3)
        assert ui.mode.currentIndex()==0 and not option.isEnabled()
        ui.length.setCurrentIndex(2)
        ui.new()
        assert option.isEnabled() and seen[-1] is None
        ui.mode.setCurrentIndex(3)
        assert seen[-1]=='dora'
        ui.dynamic.setChecked(False)
        assert ui.mode.currentIndex()==1 and not option.isEnabled()
        ui.dynamic.setChecked(True)
        assert seen[-1] is None
        ui.mode.setCurrentIndex(3)
        ui.length.setCurrentIndex(1)
        ui.new()
        assert ui.mode.currentIndex()==1 and not option.isEnabled() and seen[-1] is None
    finally:
        ui.timer.stop()
        ui.close()
