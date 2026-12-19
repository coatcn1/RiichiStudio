"""四人半庄速度和打点的决策边界。"""
from dataclasses import replace
from types import SimpleNamespace
from analysis_board import parse
from four_route import adaptive_goal,choose_route,goal,wait_value
from placement import Table


def table(scores=(15000,24000,36000,25000),dealer=3):
    return Table(scores,0,dealer,1,0,0,8)


def position(hand='1256688p5678899s',indicator='4p'):
    return SimpleNamespace(players=4,names=tuple(parse(hand)),rivers=((),)*4,
                           doras=(indicator,),melds=((),)*4)


def test_last_dealer_and_score_thresholds():
    t=table()
    assert goal(t,12,1).mode=='打点'
    assert goal(replace(t,seat=3,scores=(25000,24000,36000,15000)),12,1).mode=='速和'
    assert goal(table((23000,24000,28000,25000)),1,2).mode=='速和'
    assert goal(table((33000,24000,18000,25000)),2,1).mode=='速和'
    assert goal(table(dealer=2),3,2).mode=='打点'
    assert goal(table(dealer=2),12,1).mode=='速和'
    assert goal(replace(t,length=0),0,1).mode=='均衡'


def test_protect_second_and_known_value():
    second=table((24000,22000,40000,14000))
    assert adaptive_goal(second,position(),(),2).mode=='速和'
    t=table((18000,21500,35500,25000))
    assert adaptive_goal(t,position(),(),2).mode=='打点'
    assert adaptive_goal(t,position('555p124m3689s5556z'),(),2).mode=='速和'
    assert adaptive_goal(table((18000,23000,34000,25000)),position('555p124m3689s5556z'),(),2).mode=='打点'
    assert adaptive_goal(t,position('555p123m3678s2356z'),(),2).mode=='打点'


def test_protect_dora_and_prefer_ukeire():
    p=position()
    d=SimpleNamespace(depth=2,locked=False,stage=0,
                      risks={x:SimpleNamespace(score=20) for x in p.names})
    t=table()
    def choose(base,scores,defense=d):
        return choose_route(t,p,defense,goal(t,3,2),scores,base,(),adaptive=True)
    assert choose('5p',{'5p':1.,'1p':.9})=='1p'
    assert choose('5p',{'5p':1.,'1p':-.2})=='5p'
    assert choose('5p',{'5p':1.,'1p':.9},SimpleNamespace(**{**vars(d),'stage':2}))=='5p'
    t=table((33000,24000,18000,25000))
    assert choose('8s',{'8s':1.,'1p':.9})=='1p'
    assert choose('5p',{'5p':1.,'1p':.9})=='5p'


def test_furiten_blocks_all_ron_but_keeps_tsumo():
    p=position('123m123p123s4567p7z','8m')
    # 去掉中后的待牌为一、四、七筒，任一张曾打过就不能荣和其余待牌。
    clear=wait_value(table(),p,'7z',[('7p',2)],())
    passed=wait_value(table(),p,'7z',[('1p',1),('7p',2)],('1p',))
    assert clear[0]==8 and passed[0]==3


def test_practice_explanation_records_discard_not_assumed_goal():
    from engine import Game,Act,code
    from practice_match import order
    from practice_plan import explain
    game=Game(28,2)
    o=game.obs[0]
    ranking=game.choices[0]
    chosen,d,_=order(o,game.env.kita_tiles,game.log,8,ranking,'adapt',True)
    plan=explain(o,game.env.kita_tiles,game.log,d,ranking,chosen)
    assert plan['剩余常规局']==7 and plan['名次']==1
    assert plan['改选']==(ranking[0][0]!=chosen[0][0])
    assert '与下一位同分' in plan['详情'] and '同分按座次' in plan['说明']
    different=next(pair for pair in ranking if pair[0].action_type==Act.Discard and
                   code(pair[0].tile)!=code(ranking[0][0].tile))
    plan=explain(o,game.env.kita_tiles,game.log,d,ranking,[different])
    assert plan['改选'] and '原生首选' in plan['详情']
