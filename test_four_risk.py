"""副露风险回归，固定决策前的公开信息和候选排序。"""
from collections import Counter
from types import SimpleNamespace
import pytest

from engine import TILES, index
from four_risk import Public, probability
from konten_practice import own_ranking


def example(which):
    if which==0:
        marker,wind,dealer = 'S','E',2
        river = '21p 38s 0F 11m 23m 39p 09s 12m 21p 33s 08s 19m 29m 34p 09s 18m 2E 3+E 3F 01m 1F 22s 31p 03m 1C 3+C 39m'
        hand = '5m 6m 8m 8m 4p 4p 6p 8p 8p 2s 3s 4s 3z 7m'
        ranking = [('3z',.12239),('4p',.05774),('8m',-2.138)]
    else:
        marker,wind,dealer = '4s','S',1
        river = '1N 2E 3C 03m 12s 2N 3S 0+S 07s 1+7s 1C 28p 31p 06m 13m 29s 39p 1+9p 15s 28m 31s 1+1s 1P 27m 33s'
        hand = '1p 2p 5p 6p 8s 3z 4z 5z 6z 7z 3z'
        ranking = [('8s',.31956),('7z',-1.12098),('4z',-1.53433),('5z',-2.07362)]
    events = [dict(type='start_kyoku',dora_marker=marker,bakaze=wind,oya=dealer)]
    for item in river.split():
        actor,pai = int(item[0]),item[1:]
        if pai.startswith('+'):
            events.append(dict(type='pon',actor=actor,pai=pai[1:],consumed=[pai[1:]]*2))
        else:
            events.append(dict(type='dahai',actor=actor,pai=pai))
    events.append(dict(type='tsumo',actor=0))
    counts = Counter(hand.split())
    state = SimpleNamespace(player_id=0,self_riichi_declared=False,at_turn=7,
                            tehai=[counts[t] for t in TILES[:34]],akas_in_hand=[False]*3)
    return state,events,[(index(t),q) for t,q in ranking]


@pytest.mark.parametrize('which,target',[(0,'4p'),(1,'7z')])
def test_open_threat(which,target):
    state,events,ranking = example(which)
    audit,metrics = {},Counter()
    picked = own_ranking(state,events,ranking,metrics,audit=audit)
    assert TILES[picked[0][0]]==target
    assert audit['类别']=='副露避险' and metrics['risk_changes']==1
    assert audit['新风险分']<audit['原风险分']
    assert audit['新进张']>=audit['原进张']*(.5 if which==0 else 1)


def test_called_tile_counted_once():
    _,events,_ = example(0)
    pub = Public(events)
    fixed,fn = pub.opponent(3)
    assert pub.seen['1z']==pub.seen['7z']==3
    assert fixed[5]==2 and probability(fn('4p'))==0


def test_no_reach_or_win_override():
    state,events,ranking = example(0)
    for special in [37,42,43,44]:
        choices = [(special,9.),*ranking]
        assert own_ranking(state,events,choices,Counter())[0][0]==special
    state.self_riichi_declared = True
    assert own_ranking(state,events,ranking,Counter())==ranking


def test_live_and_practice_choose_same_tile():
    from engine import Act
    from konten_practice import own_order
    for which in (0,1):
        state,events,ranking = example(which)
        actions = [(SimpleNamespace(action_type=Act.Discard,tile=4*k+1),q) for k,q in ranking]
        live,practice = {},{}
        expected = own_ranking(state,events,ranking,Counter(),audit=live)
        actual = own_order(state,events,actions,actions,Counter(),audit=practice)
        assert actual[0][0].tile//4==expected[0][0]
        assert live==practice
        planned = actions[::-1]
        assert own_order(state,events,actions,planned,Counter()) is planned


def test_strong_first_and_riichi_are_preserved():
    state,events,ranking = example(0)
    ranking[0] = (ranking[0][0],3.)
    metrics = Counter()
    assert own_ranking(state,events,ranking,metrics)==ranking
    events.insert(-1,dict(type='reach',actor=2))
    own_ranking(state,events,ranking,metrics)
    assert metrics['risk_changes']==0


def test_risk_evidence_requires_open_discard():
    from konten_exam import sample_id
    from konten_evidence import score_row
    step = next(j for j in range(1,128) if 8<=sample_id('a',0,j)<64)
    raw = [3,12,[]]
    plans = dict(base=raw,planned=raw,style=[1,6,[]],human=raw)
    row = dict(game='a',hand=0,step=step,k='discard',plans=plans,diff=[[0,0,100]])
    with pytest.raises(ValueError,match='覆盖'):
        score_row(row,1)
    assert score_row(dict(row,risk_change=True),1)[2]==100
    with pytest.raises(ValueError,match='副露避险'):
        score_row(dict(row,k='reach',risk_change=True),1)
