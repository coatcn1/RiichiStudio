"""三麻、四麻动态攻守和标注回归。"""
from dataclasses import replace
from collections import Counter
import pytest
from analysis_board import parse
from defense import assess,danger,practice_defense,practice_order,network_defense,distance
from engine import Act,Game,code
from network_session import defend,NetworkSession,defensive_discard_note
from network_auto import Plan
from network_round import positions
from test_network import hand_reading
from test_network_auto import table
from test_model_update import three
from table_feed import Feed


@pytest.mark.parametrize('n',[3,4])
def test_attack_and_protection(n):
    hand=parse('19m258p1469s12346z',n)
    rivers={i:[] for i in range(n)}
    rivers[1]=['1m','1z']
    leader=assess(hand,rivers,[1],[],n,scores=[46000]+[18000]*(n-1))
    trailing=assess(hand,rivers,[1],[],n,scores=[12000]+[30000]*(n-1))
    assert leader.stage==3 and trailing.stage<leader.stage and '保排名' in leader.reason
    assert '追分' in trailing.reason and leader.risks['1m'].level==0
    assert leader.risks['5p'].level==4
    assert leader.discard(hand,hand,'5p') in rivers[1]
    assert leader.discard(hand,['5p'],'5p')=='5p'
    assert assess(hand,rivers,[],[],n,scores=[46000]+[18000]*(n-1)).stage==0


def test_suji_walls_and_dora():
    counts=Counter({'3s':4})
    assert danger('4s',{'1s','7s'},counts,[],4)[0]<danger('4s',{'1s'},counts,[],4)[0]
    assert danger('4s',set(),counts,[],4)[0]<danger('4s',set(),Counter(),[],4)[0]
    assert danger('4s',set(),counts,['4s'],4)[0]>danger('4s',set(),counts,[],4)[0]
    assert danger('4s',{'4s'},counts,['4s'],4)[0]==0
    assert danger('1m',set(),Counter({'1m':3}),[],3)[0]<danger('1m',set(),Counter(),[],3)[0]


def test_multi_riichi_and_locked():
    hand=parse('19m258p1469s12346z',3)
    d=assess(hand,{0:[],1:['0p','1z'],2:['5p']},[1,2],[],3)
    assert d.stage==3 and d.risks['5p'].level==0 and d.risks['1z'].level!=0
    assert d.discard(hand,hand,'1z')=='5p'
    assert replace(d,locked=True).discard(hand,hand,'1z')=='1z'


def test_dealer_single_wait_after_four_melds():
    from types import SimpleNamespace
    hand=parse('2346m3z')
    melds={0:[['8p']*3,['0s','6s','7s'],['2m','4m','3m']],
           1:[['4z']*3,['7s','9s','8s'],['1z']*3,['4s','5s','6s']]}
    d=assess(hand,{0:[],1:['1p','8m','4p'],2:[],3:[]},[],['6m','9s'],4,
             dealer=1,seat=0,scores=[25000]*4,melds=melds)
    assert d.depth==0 and '单骑' in d.reason and '索' in d.reason
    assert d.risks['3z'].level==4 and 0<d.risks['6m'].score<d.risks['3z'].score
    assert d.discard(hand,hand,'3z')=='6m'
    pos=SimpleNamespace(seat=0,names=hand,melds=melds)
    assert '无役' in defensive_discard_note(pos,Plan(1,(1,),'3z'),Plan(1,(1,),'6m'))
    d=assess(hand,{0:[],1:['3z'],2:[],3:[]},[],[],4,dealer=1,melds=melds)
    assert d.risks['3z'].level==0
    d=assess(parse('2346p3z',3),{0:[],1:[],2:[]},[],[],3,seat=0,melds={1:[['4z']]*4})
    assert '单骑' not in d.reason


def test_last_place_gap_without_threat():
    d=assess(parse('234p133678s3355z'),{i:[] for i in range(4)},[],[],4,
             scores=[13400,36600,25000,25000])
    assert d.stage==0 and '11600' in d.reason


def test_south_four_dealer_flush_before_single_wait():
    # 对家先碰发、吃索子，再碰八索。第三组副露前就应有预警。
    river=['8m','4z','1m','2m','5m']
    melds=[['6z']*3,['8s','9s','7s']]
    def check(hand,base,want):
        d=assess(hand,{0:[],1:[],2:river,3:[]},[],['2m'],4,melds={2:melds},
                 dealer=2,scores=[25300,31400,8200,35100])
        assert '对家庄疑似混一色（索）' in d.reason and d.stage>=2
        assert d.discard(hand,hand,base)==want
        return d
    d=check(parse('34m477p40568s2257z'),'8s','4m')
    assert d.risks['8s'].level>=3
    melds.append(['8s']*3)
    river+=['4m','5p','3p','9p','4m']
    d=check(parse('336m47p14056s3577z'),'7p','7p')
    assert d.risks['1s'].level==4
    river.append('2z')
    hand=parse('336m4p134056s3577z')
    d=check(hand,'6m','6m')
    assert d.risks['3s'].level==4 and d.risks['4p'].score>0
    assert d.risks['7z'].score>d.risks['4p'].score
    assert d.discard(hand,hand,'3s') in ('6m','4p')


@pytest.mark.parametrize('players',[3,4])
def test_flush_guards_and_other_riichi(players):
    hand=parse('19m2356p134678s15z',players)
    groups=[['6z']*3,['0s','5s','5s']]
    river=['1p','3p','5p','9p']
    def check(groups,river,**kw):
        return assess(hand,{0:[],1:river,2:['1s']},kw.pop('declared',[]),[],players,
                      melds={1:groups},**kw)
    assert check(groups,river).flushes==((1,'s',2),)
    assert not check(groups[:1],river).flushes
    assert not check(groups+[(['2p']*3)],river).flushes
    assert not check(groups,river[:2]).flushes
    assert not check(groups,river+['2s']).flushes
    assert not check(groups,river,historical={1:{'7s'}}).flushes
    assert not check([['4z'],groups[1]],river).flushes
    assert not check([['2z']*3,['6z']*3],river).flushes
    d=check(groups,river,declared=[2])
    assert d.risks['5p'].level>=3 and d.risks['1s'].level>=3
    assert check(groups,river).risks['5p'].score==0
    assert not check(groups,river,timing=type('T',(),dict(idle={1},risk=Counter()))()).flushes


def test_full_defense_can_break_tenpai():
    hand=parse('123456789s123p12z')
    d=assess(hand,{0:[],1:['1s'],2:['1s'],3:[]},[1,2],[],4,
             dealer=1,scores=[50000,17000,15000,18000])
    assert d.depth==0
    assert replace(d,stage=3).discard(hand,hand,'1z')=='1s'
    assert replace(d,stage=1).discard(hand,hand,'1z')!='1s'


def test_riichi_deposits_and_called_discards():
    p,r=table([1])
    a=r['actions']+[dict(name='DiscardTile',tile=p.drawn,actor=0,reach=True),
                    dict(name='DealTile',actor=1,tile='?')]
    pos=list(positions(a,0))[-1]
    d=network_defense(pos)
    assert '24000点' in d.standing and d.locked
    assert '25000点' in network_defense(p).standing


def test_special_and_forbidden():
    p,r=table([1],[['1m']])
    names=['1m','9s','4p','1z','3s']
    d=assess(names,{0:[],1:['1m','9s'],2:['9s'],3:[]},[1,2],[],4)
    d.stage=3
    assert defend(p,r,d,names,Plan(1,(1,),'4p')).tile=='9s'
    for op in (8,9,10):
        a=Plan(op,(op,))
        assert defend(replace(p,options=(op,)),r,d,names,a)==a
    assert defend(replace(p,options=(2,3)),r,d,names,Plan(3,(2,3))).op==0


@pytest.mark.parametrize('n',[3,4])
def test_protected_network_choice_and_manual(n):
    r=three() if n==3 else table([1])[1]
    first=r['actions'][0]
    first['hands'][0]=parse('19m258p1469s12346z',n)
    first['doras']=['5z']
    first['scores']=[50000]+[17000]*(n-1)
    r['actions']+= [dict(name='DiscardTile',actor=0,tile='6z',drawn=True)]
    for seat in range(1,n):
        r['actions']+=[dict(name='DealTile',actor=seat,tile='?'),
                       dict(name='DiscardTile',actor=seat,tile='5p' if seat==1 else '3p',reach=seat==1)]
    r['actions'].append(dict(name='DealTile',actor=0,tile='3s',ops=[dict(seat=0,types=[1])]))
    for ai in (True,False):
        r['room']['ai']=ai
        f=Feed()
        f.accept(dict(tab=1,page='test',revision=1,round=r))
        s=NetworkSession(f,dynamic=True)
        s.refresh()
        pos=s.states[0]
        reading=s.apply(replace(hand_reading(pos),players=n))
        assert '全力防守' in reading.strategy and '50000点' in reading.strategy
        # 五筒仅对立直下家安全。新策略会给其他两家（或三麻上家）保留风险。
        assert reading.risks[reading.target].level>0
        assert '仅对下家现物' in reading.strategy
        assert reading.plan.tile==pos.names[reading.target]=='5p'


@pytest.mark.parametrize('mode',[0,3])
def test_practice_full_hand(mode):
    g=Game(0,mode)
    while not g.env.done():
        d=practice_defense(g)
        assert set(d.risks)==set(map(code,g.env.hands[0]))
        if 0 in g.choices:
            before=g.choices[0]
            g.choices[0]=practice_order(d,before,[code(t) for t in g.obs[0].hand])
            assert g.choices[0][0] in before
            if before[0][0].action_type in (Act.Ron,Act.Tsumo):
                assert before[0]==g.choices[0][0]
        g.play()
        assert len(g.history)<500
