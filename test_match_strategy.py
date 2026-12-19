"""整场顺位与进攻机会的离线回归。"""
from dataclasses import replace

import pytest

from analysis_board import parse
from defense import network_defense
from match_strategy import advise,exposure,loss_rank,outlook,summary
from network_auto import Plan
from network_session import NetworkSession
from placement import Table
from table_feed import Feed
from test_network_auto import table


def situation(n,hand='19m258p1469s12346z',ops=(1,)):
    base,_=table([1])
    scores=(20100,23300,18600,38000)[:n]
    context=Table(scores,0,1,1,0,0,n+2)
    start=dict(base.events[0],scores=scores,oya=1)
    pos=replace(base,hand=tuple(parse(hand,n)),drawn=None,
                rivers=((),('1m',))+tuple(() for _ in range(n-2)),
                melds=((),)*n,riichi=(1,),doras=('4s',),events=(start,),options=ops)
    defense=network_defense(pos,all_seats=True)
    return context,pos,defense,outlook(context,pos,defense)


@pytest.mark.parametrize('n',[3,4])
def test_only_genbutsu_for_one_player(n):
    t,p,d,v=situation(n)
    assert network_defense(p).risks['1m'].score==0
    assert d.risks['1m'].score>0 and v['对手']['下家']['危险度']['1m']==0
    assert '仅对下家现物' in summary(v,Plan(1,(1,),'1m'))
    all_safe=replace(p,rivers=((),)+(('1m',),)*(n-1))
    assert network_defense(all_safe,all_seats=True).risks['1m'].score==0
    assert v['领先下位']==1500
    assert loss_rank(t,2,1000)==v['名次']+1
    assert loss_rank(t,1,1000)==v['名次']
    assert v['对手']['下家']['参考情景']['支付']==1500


@pytest.mark.parametrize('n',[3,4])
def test_yakuhai_bonus_and_dealer_each_matter(n):
    t,p,d,v=situation(n)
    other=(('5z',)*3,('0s','5s','5s'))
    other+=((('4z',),) if n==3 else ())
    p=replace(p,melds=((),(),other)+p.melds[3:])
    high=outlook(t,p,network_defense(p,all_seats=True))
    key='上家' if n==3 else '对家'
    assert high['对手'][key]['公开宝牌']==(5 if n==3 else 4)
    assert high['对手'][key]['明示役番']==1
    assert high['对手'][key]['参考情景']['支付']>=8000
    assert exposure(high,'1m')>exposure(v,'1m')


@pytest.mark.parametrize('op',[2,3,4,5,6,7,8,9,10,11])
def test_preserve_calls_wins_and_reach(op):
    _,p,d,v=situation(4,ops=(op,))
    plan=Plan(op,p.options)
    assert advise(p,{},d,plan,v) is plan
    if op in (8,9):
        assert v['判定']=='和牌优先'


@pytest.mark.parametrize('dealer,expected',[(0,.95),(2,.90)])
def test_three_simple_calls_change_loss_not_tile_danger(dealer,expected):
    t,p,_,_=situation(4)
    t=replace(t,seat=1,dealer=dealer,wind=0,length=8,scores=(25000,)*4)
    groups=(('2p','4p','3p'),('4p','6p','5p'),('6m','7m','8m'))
    p=replace(p,seat=1,riichi=(),melds=(groups,(),(),()),doras=('4m',),
              events=(dict(p.events[0],oya=dealer,scores=t.scores),))
    d=network_defense(p,all_seats=True)
    v=outlook(t,p,d)
    o=v['对手']['上家']
    assert o['副露明细']==['234筒','456筒','678万']
    assert '疑似断幺·明宝0' in summary(v,None) and o['代价系数']==expected
    assert o['危险度']==d.seats[0]['危险度']
    one=dict(v,对手={'上家':o})
    old=dict(v,对手={'上家':dict(o,代价系数=1.)})
    assert exposure(one,'2p')<exposure(old,'2p')
    assert outlook(replace(t,length=dealer+1),p,d)['对手']['上家']['代价系数']==1
    for changed in (replace(p,doras=('4p',)),
                    replace(p,melds=((groups[0],('4p','0p','6p'),groups[2]),(),(),())),
                    replace(p,melds=((groups[0],groups[1],('2m','3m','4m')),(),(),())),
                    replace(p,melds=((groups[0],groups[1],('5z',)*3),(),(),()))):
        assert outlook(t,changed,d)['对手']['上家']['代价系数']==1


def test_keep_a_live_one_shanten_and_respect_forbidden():
    t,p,d,v=situation(4,'2247m3344566p22s3z')
    assert d.depth==1
    base=Plan(1,(1,),'3z')
    moves=[('3z',1,7,[]),('3p',2,17,[])]
    assert advise(p,{},d,base,v,moves)==base
    for rival in v['对手'].values():
        rival['危险度'].update({'3z':91,'3p':0})
    moves[1]=('3p',1,7,[])
    assert advise(p,{},d,base,v,moves).tile=='3p'
    action=dict(ops=[dict(seat=0,types=[1],combinations=[['3p']])])
    assert advise(p,action,d,base,v,moves)==base
    assert advise(p,{},replace(d,locked=True),base,v,moves)==base


def test_last_place_push_and_nearly_tied_leader():
    t,p,d,v=situation(4)
    t=replace(t,scores=(12000,38000,24000,26000))
    assert outlook(t,p,d)['追分']
    t=replace(t,scores=(30800,30600,24000,14600))
    assert not outlook(t,p,d)['守先']
    t=replace(t,scores=(48000,30000,12000,10000))
    assert outlook(t,p,d)['守先']


def test_match_strategy_default_and_rollback(monkeypatch):
    monkeypatch.delenv('RIICHI_MATCH_STRATEGY',raising=False)
    assert NetworkSession(Feed(),True).match_strategy
    monkeypatch.setenv('RIICHI_MATCH_STRATEGY','0')
    assert not NetworkSession(Feed(),True).match_strategy
    monkeypatch.setenv('RIICHI_MATCH_STRATEGY','1')
    assert NetworkSession(Feed(),True).match_strategy
    assert not NetworkSession(Feed(),True,match_strategy=False).match_strategy


@pytest.mark.parametrize('mode',range(6))
def test_practice_both_tables_use_legal_rankings(mode):
    from engine import Game
    from practice_match import order
    from placement import practice_table
    g=Game(28,mode)
    original=g.choices[0]
    ranked,d,line=order(g.obs[0],g.env.kita_tiles,g.log,practice_table(g).length,original,show=True)
    assert len(d.seats)==g.players-1 and '第' in line
    assert sorted(id(a) for a,_ in ranked)==sorted(id(a) for a,_ in original)
    assert not g.sanma_fallback


def test_strong_preference_resists_weak_override():
    _,p,d,v=situation(3)
    base=Plan(1,(1,),'5p')
    for rival in v['对手'].values():
        rival['危险度'].update({'5p':95,'2p':0})
    choices=[('5p',d.depth,12,[]),('2p',d.depth,12,[])]
    assert advise(p,{},d,base,v,choices,scores={'5p':2.,'2p':1.}).tile=='5p'
    assert advise(p,{},d,base,v,choices,scores={'5p':2.,'2p':1.8}).tile=='2p'


def test_sanma_missing_encoder_model_uses_offline_backup(monkeypatch):
    import engine
    def missing(name):
        raise FileNotFoundError(name)
    monkeypatch.setattr(engine,'session',missing)
    g=engine.Game(28,3)
    assert g.sanma_fallback=='FileNotFoundError' and g.choices[0]


def test_four_limits_protect_turns_and_south_push():
    from practice_match import four_limit
    t,_,d,_=situation(4)
    assert four_limit(t,replace(d,locked=True)) is None
    assert four_limit(t,replace(d,depth=0,stage=1)) is None
    assert four_limit(t,replace(d,depth=1,stage=2))==.35
    leader=replace(t,scores=(40000,20000,20000,20000))
    assert four_limit(leader,replace(d,depth=2,stage=2))==1.25
    assert four_limit(replace(t,length=8),replace(d,depth=0,stage=0)) is None
    assert four_limit(t,replace(d,depth=0,stage=0))==.25
    assert four_limit(replace(t,scores=t.scores[:3]),d) is None


@pytest.mark.parametrize('event,gap,changed',[
    ('tsumo',.1,True),('tsumo',2.,False),('reach',.1,False),
    ('pon',.1,False),('chi',.1,False)])
def test_pace_checks_first_model_choice_before_endgame_override(monkeypatch,event,gap,changed):
    import practice_match as pm
    from engine import Game,Act,code
    g=Game(28,2)
    o=g.obs[0]
    actions=[a for a in o.legal_actions() if a.action_type==Act.Discard]
    a=actions[0]
    b=next(x for x in actions if code(x.tile)!=code(a.tile))
    p,t,h=pm.situation(o,g.env.kita_tiles,[],8)
    t=replace(t,wind=1,dealer=3,scores=(11000,19000,30000,40000))
    monkeypatch.setattr(pm,'situation',lambda *args:(p,t,h))
    monkeypatch.setattr(pm,'choose',lambda *args:code(b.tile))
    result,_,_=pm.order(o,g.env.kita_tiles,[dict(type=event)],8,[(a,1.),(b,1.-gap)],'pace')
    assert result[0][0]==(b if changed else a)
    default,_,_=pm.order(o,g.env.kita_tiles,[dict(type=event)],8,[(a,1.),(b,1.-gap)],show=True)
    adaptive,_,_=pm.order(o,g.env.kita_tiles,[dict(type=event)],8,[(a,1.),(b,1.-gap)],'adapt')
    assert default==adaptive
    previous,_,_=pm.order(o,g.env.kita_tiles,[dict(type=event)],8,[(a,1.),(b,1.-gap)],'final')
    assert previous[0][0]==b
