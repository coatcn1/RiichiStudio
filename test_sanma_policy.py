"""三麻模型、役牌价值及国士可达性。仅构造本家可见数据。"""
from dataclasses import replace
import pytest

from analysis_board import efficiency,parse,suggest_kita
from defense import assess
from network_round import positions
from sanma_policy import adjust,pon_reason,predict,winds,yakuhai
from test_steady import offer,start
from test_model_update import result


def test_exhausted_orphans_and_north():
    tiles=parse('19m139p689s12467z1m',3)
    visible=['5z']*4+['4z']*3+['7z']*3
    moves=efficiency(tiles,visible,3)
    assert min(m[1] for m in moves)==5
    assert suggest_kita(tiles,moves,visible)
    assert min(m[1] for m in efficiency(tiles,visible[1:],3))==2
    d=assess(tiles,{0:[],1:[],2:[]},[],[],3,melds={2:[['5z']*4]})
    assert d.depth==5
    assert min(m[1] for m in efficiency(tiles,['5z']*4,4))==5


def test_exhaustion_after_discard_and_live_kokushi():
    tiles=parse('19m19p19s1234567z2s',3)
    choices=efficiency(tiles,['5z']*3,3)
    depth={t:d for t,d,_,_ in choices}
    assert depth['2s']==0 and depth['5z']>1
    assert not suggest_kita(tiles,choices,['5z']*3)
    assert efficiency(parse('19m19p19s1234567z1m',3),['5z']*3,3)==[]


@pytest.mark.parametrize('wind,dealer,expected,can_pon',[(0,1,('3z','1z'),True),
    (2,0,('1z','3z'),True),(2,1,('3z','3z'),True),(0,0,('1z','1z'),False)])
def test_valued_winds(wind,dealer,expected,can_pon):
    pos=list(positions(offer()['actions'],0))[-1]
    names=tuple(parse('9m299p25789s3356z',3))
    pos=replace(pos,group=(1,wind,dealer,0),hand=names,rivers=((),('3z',),()),doras=('3p',))
    assert winds(pos)==expected
    assert bool(pon_reason(pos,'3z'))==can_pon
    if expected[0]==expected[1]:
        assert yakuhai(*expected)[expected[0]]==2
    assert not pon_reason(replace(pos,riichi=(1,)),'3z')


def test_live_honor_pair_not_dead_pair():
    names=parse('3468p34555788s55z',3)
    trace={}
    for visible in ([],['5z','5z']):
        moves=efficiency(names,visible,3)
        adjust(names,visible,moves,{},yakuhai('3z','2z'),True,(),{},trace)
        assert (trace['役牌保留代价'].get('5z',0)>0)==(not visible)
    plain={}
    adjust(names,[],moves,{},yakuhai(),False,(),{},plain,dora=['4p'])
    adjust(names,[],moves,{},yakuhai(),True,(),{},trace,dora=['4p'])
    assert trace['役牌保留代价']['5z']>plain['役牌保留代价']['5z']
    assert trace['打点保留代价']['4p']>0


def test_three_policy_discard_and_fallback(monkeypatch):
    import sanma_policy
    r=start('3468p34555788s55z','3p')
    pos=list(positions(r['actions'],0))[-1]
    trace={}
    scores=predict(pos,trace)
    if scores:
        assert '三麻Mortal' in trace
        assert all(0<=i<37 for i in scores)
    def missing(name):
        raise FileNotFoundError()
    monkeypatch.setattr(sanma_policy,'session',missing)
    assert predict(pos,trace)=={} and '三麻模型回退' in trace
    assert result(r).plan.tile!='5z'


def test_opponent_visible_value():
    hand=parse('19m1369p1145s257z',3)
    d=assess(hand,{0:['2s','3s','4p','5p','6s','8p'],1:[],2:[]},(),(),3,
             melds={1:[['5z']*3,['4z'],['4z'],['4z']]})
    assert '明牌高打点' in d.reason
