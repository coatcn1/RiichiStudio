"""末巡换听和孤张字牌宝牌的离线对照，不依赖个人牌谱。"""
from types import SimpleNamespace

from analysis_board import efficiency,parse
from dev.review_dora import draw_test
from placement import Table,hand_cost


def test_switch_from_kanchan_to_shanpon():
    hand=parse('334450m055p05799s')
    choices={c:w for c,d,n,w in efficiency(hand,['8s','9s']) if d==0}
    assert choices['9s']==[('8s',3)]
    assert choices['7s']==[('5s',2),('9s',1)]
    assert all(tile!='8m' for row in choices.values() for tile,_ in row)
    t=Table((25000,25000,24000,25000),3,0,0,0,1,8)
    for cut,win,amount in [('9s','8s',8000),('7s','9s',12000),('7s','5s',12000)]:
        rest=hand.copy()
        rest.remove(cut)
        assert hand_cost(t,tuple(rest),(),('8s',),win,False,False)['main']==amount


def test_preemptive_dragon_discard_two_draws():
    p=SimpleNamespace(players=4,seat=3,names=parse('99m1115677p7789s6z'),doras=('5z',),
        rivers=tuple(row.split() for row in ('9s 9m 1z 4z 3m 7m 7s','2z 1s 9s 2p 3m 6s 3s 9m 2p',
                     '2z 2z 1m 1z 5z 1m 6m 4z 3p','2z 5z 3z 3z 4s 6m 4m 2m')),
        melds=((),(('6p','7p','8p'),),(),()))
    table=Table((23500,23500,25500,26500),3,1,0,1,1,8)
    kept=draw_test(p,'7s',table)
    early=draw_test(p,'6z',table)
    assert kept['有序组合']==early['有序组合']==85*84
    assert (kept['一摸听牌'],early['一摸听牌'])==(20,29)
    assert (kept['两摸内听牌'],early['两摸内听牌'])==(3406,4099)
    assert (kept['两摸自摸成形'],early['两摸自摸成形'])==(62,104)
    assert (kept['不立直自摸时平均得点'],early['不立直自摸时平均得点'])==(3623,2944)


def test_no_dama_ron_after_discarding_dragon():
    t=Table((22500,23500,25500,26500),3,1,0,1,2,8)
    rest=tuple(parse('99m11156778p789s'))
    for win in ('6p','9p'):
        assert hand_cost(t,rest,(),('5z',),win,False,False) is None
        assert hand_cost(t,rest,(),('5z',),win,True,False)
