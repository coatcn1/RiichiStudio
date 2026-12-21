"""只用模拟观察与临时偏好，不访问本机的牌风档案。"""
from collections import Counter
from types import SimpleNamespace as NS
import pytest
from engine import Act,code,index
import offline_four_styles as styles


def example():
    tiles='2m 4m 6m 8m 2p 4p 6p 8p 2s 3s 6s 7s 1z 2z'.split()
    o=NS(hand=[4*index(t)+1 for t in tiles],player_id=0,oya=0,round_wind=1,
         scores=[35000,25000,20000,20000],riichi_declared=[False]*4,melds=[[] for _ in range(4)],
         dora_indicators=[4*index('1m')],drawn_tile=None)
    ranking=[(NS(action_type=Act.Discard,tile=o.hand[j]),q) for j,q in [(0,1.),(-1,.92)]]
    d=NS(locked=False,depth=4,stage=0,exhausted=(),risks={'2m':NS(score=47),'2z':NS(score=12)})
    return o,ranking,d


def choose(style,o,ranking,d,event='tsumo',first=None):
    metrics=Counter()
    revised=styles.select(style,o,[dict(type=event)],ranking,d,first or ranking[0][0],metrics)
    assert Counter((id(a),q) for a,q in revised)==Counter((id(a),q) for a,q in ranking)
    return code(revised[0][0].tile),metrics['styleChanges']


def test_close_decisions_without_editing_profile(monkeypatch):
    o,r,d=example()
    p=NS(count=71,weights=[0]*9,stats={'simple':(44,56)})
    monkeypatch.setattr(styles,'profile',lambda:p)
    assert choose('personal4',o,r,d)==('2z',1)
    p.stats={'simple':(1,1)}
    assert choose('personal4',o,r,d)==('2m',0)
    assert choose('value4',o,r,d)==('2z',1)
    assert choose('cover4',o,r,d)==('2z',1)
    o.scores=[20000,35000,25000,20000]
    assert choose('cover4',o,r,d)==('2m',0)
    o.riichi_declared[1]=True
    assert choose('value4',o,r,d)==('2m',0)


@pytest.mark.parametrize('style',['personal4','cover4','value4','blend4','place4'])
def test_keep_clear_winner_and_protected_decisions(style):
    o,r,d=example()
    keep=('2m',0)
    assert choose(style,o,[r[0],(r[1][0],.77)],d)==keep
    assert choose(style,o,r,d,first=r[1][0])==keep
    for k in ('chi','pon','reach'):
        assert choose(style,o,r,d,k)==keep
    d.depth=0
    assert choose(style,o,r,d)==keep
    d.depth=4
    d.locked=True
    assert choose(style,o,r,d)==keep
    d.locked=False
    r[1][0].action_type=Act.Riichi
    assert choose(style,o,r,d)==keep


def test_dont_break_shape_for_lower_risk():
    o,r,d=example()
    o.hand=[4*index(t)+1 for t in '1m 2m 4m 6m 7m 8m 9m 1p 3p 5p 1s 2s 3s 1z'.split()]
    r[1][0].tile=o.hand[4]
    d.risks['7m']=NS(score=0)
    d.depth=2
    assert choose('cover4',o,r,d)==('2m',0)


def test_check_rotations_and_no_divergence():
    from offline_style_report import checked,NAMES
    def sample(i=None,tag='raw'):
        return dict(seed=8,hands=9,seats=[dict(name=tag if i==j else 'raw',rank=j+1,net=0)
                                         for j in range(4)])
    rows=[sample()]+[sample(i,tag) for i in range(4) for tag in NAMES if tag!='raw']
    assert len(rows)==17
    for totals in checked(rows):
        assert list(totals[:3])==[10,1,1]
        assert totals[10]==2
    with pytest.raises(AssertionError):
        checked(rows[:-1])
    with pytest.raises(AssertionError):
        checked(rows+[rows[0]])
    rows[-1]['hands']+=1
    with pytest.raises(AssertionError):
        checked(rows)
    rows[-1]['seats'][3]['styleChanges']=1
    assert checked(rows)[-1][8]==1


def test_paired_intervals_keep_all_seats_together():
    import numpy as np
    from offline_style_report import intervals
    x=np.zeros((12,5,11))
    x[:,0,0]=10
    x[:,1:,0]=np.arange(5,17)[:,None]
    x[:,3,0]+=1
    ci=intervals(x)
    assert ci.shape==(2,5,2,4)
    assert np.allclose(ci[:,3,1,0],.25)
    assert np.allclose(ci[:,4,1,0],0)


@pytest.mark.parametrize('scores,depth,threat,want',[
    ((39000,31000,20000,10000),2,True,'守一'),
    ((28000,34000,27000,11000),1,False,'保二'),
    ((30000,31000,20000,19000),1,False,'争一速和'),
    ((29000,35000,20000,16000),2,False,'争一打点'),
    ((19000,33000,30000,18000),2,True,'保三避四'),
    ((19000,33000,30000,18000),1,True,'争和避四'),
    ((18000,33000,30000,19000),1,True,'末位争和'),
    ((10000,33000,30000,27000),1,True,'末位追分')])
def test_south_four_objective(scores,depth,threat,want):
    from placement import Table
    t=Table(scores,0,3,1,0,0,8)
    assert styles.objective(t,depth,threat)==want


@pytest.mark.parametrize('rank_changes',[False,True])
def test_combined_priority_and_no_double_counting(monkeypatch,rank_changes):
    o,r,d=example()
    def rank_pick(o,events,ranking,d,candidates,metrics):
        metrics['close']+=1
        if rank_changes:
            metrics['styleChanges']+=1
            return ranking[::-1]
        return ranking
    def sample():
        assert not rank_changes
        return NS(count=71,weights=[0]*9,stats={'simple':(44,56)})
    monkeypatch.setattr(styles,'rank_pick',rank_pick)
    monkeypatch.setattr(styles,'profile',sample)
    stats=Counter()
    result=styles.select('blend4',o,[dict(type='tsumo')],r,d,r[0][0],stats)
    assert result[0][0] is r[1][0]
    assert stats['close']==stats['styleChanges']==1
    assert (stats['byRank'],stats['byProfile'])==((1,0) if rank_changes else (0,1))


def test_blend_report_pairs_and_integrity():
    import numpy as np
    from offline_style_report import BLENDED,checked,report
    def game(i=None,name='raw'):
        seats=[dict(name=name if j==i else 'raw',net=0,rank=j+1) for j in range(4)]
        return dict(seed=1,hands=8,seats=seats)
    rows=[game()]+[game(i,k) for i in range(4) for k in BLENDED if k!='raw']
    totals=checked(rows,BLENDED)
    html=report(np.array([totals,totals]),BLENDED)
    assert '顺位优先＋档案偏好' in html and '分成两半' in html
    last=rows[-1]['seats'][-1]
    last.update(close=1,styleChanges=1,byProfile=1)
    assert checked(rows,BLENDED)[-1][-1]==1
    last['byRank']=1
    with pytest.raises(AssertionError):
        checked(rows,BLENDED)


@pytest.mark.parametrize('mode,learn,count,assisted',[
    (0,True,0,1),(0,False,0,0),(1,True,0,0),(2,True,0,0),(3,True,0,0),(4,True,1,0),(4,False,0,0)])
def test_practice_source_when_matching_model(tmp_path,mode,learn,count,assisted):
    # 同一手牌与同一动作，只改变控制来源。临时档案不能影响用户已有的数据。
    from studio import Practice
    from engine import Game
    from practice_style import Profile
    g=Game(9,2)
    p=Profile(tmp_path/'practice-4.json')
    best=g.choices[0][0][0]
    assert best.action_type==Act.Discard
    table=NS(game=g,busy=False,paused=False,isVisible=lambda:True,mode=NS(currentIndex=lambda:mode),
             timer=NS(stop=lambda:None),learn=NS(isChecked=lambda:learn),level=NS(currentIndex=lambda:0),
             dynamic=NS(isChecked=lambda:False),journal=None,profiles={4:p},update_state=lambda:None)
    Practice.advance(table,best if mode in (0,4) else None)
    assert len(g.history)==1 and g.history[0]['0']==best.to_dict()
    assert p.ranked==p.count==count and p.path.exists()==bool(count or assisted)
    assert Profile(p.path).assisted['samples']==assisted


def test_position_speed_and_rank_guard():
    view={'名次':2,'剩余常规局':0,'领先下位':1000,'对手':{}}
    d=NS(depth=1,stage=0,risks={'a':NS(score=20),'b':NS(score=26)})
    def gain(outs):
        return styles.placement_gain(view,d,{'a':10,'b':outs},'a','b',lambda t:0,.01,'保二')
    assert gain(16)==0
    view.update(名次=4,领先下位=None)
    assert gain(16)>.22
    view.update(名次=2,领先下位=1000)
    d.risks['b'].score=0
    assert gain(8)==0
    d.depth=2
    assert gain(8)==0
    assert gain(15)>.22


def test_mixed_opponents_use_their_own_observation(monkeypatch):
    from engine import Game
    import practice_match
    game=Game(7,0)
    seen=set()
    evaluate=practice_match.order
    def observed(o,kita,events,*args):
        seat=o.player_id
        assert seat in (1,2,3)
        seen.add(seat)
        for j,hand in enumerate(events[0]['tehais']):
            if j!=seat:
                assert set(hand)=={'?'}
        assert all(e['pai']=='?' for e in events if e['type']=='tsumo' and e['actor']!=seat)
        return evaluate(o,kita,events,*args)
    monkeypatch.setattr(practice_match,'order',observed)
    monkeypatch.setattr(styles,'profile',lambda:pytest.fail('陪练不应加载个人档案'))
    while not game.env.done():
        before={i:list(r) for i,r in game.choices.items()}
        styles.sparring(game)
        assert before.get(0)==game.choices.get(0)
        for i,r in before.items():
            assert sorted(id(a) for a,_ in game.choices[i])==sorted(id(a) for a,_ in r)
        game.play()
    assert seen=={1,2,3}
    game=Game(7,3)
    initial=game.choices.copy()
    styles.sparring(game)
    assert game.choices==initial


def test_retest_counts_seat_transitions():
    import numpy as np
    from offline_style_report import RETEST,checked,report
    def sample(i=None,tag='raw'):
        swapped=i==3 and tag=='place4'
        ranks=(1,4,3,2) if swapped else (1,2,3,4)
        seats=[]
        for j,r in enumerate(ranks):
            n=int(swapped and i==j)
            seats.append(dict(name=tag if i==j else 'raw',rank=r,net=5-r,moves=42,
                              close=n,change=n,styleChanges=n,末位争和=n))
        return dict(seed=1,hands=8,seats=seats)
    rows=[sample()]+[sample(i,k) for k in RETEST if k!='raw' for i in range(4)]
    totals=checked(rows,RETEST)
    assert list(totals[-1][17:21])==[1,0,1,0]
    html=report(np.asarray([totals]*4),RETEST)
    assert html.count('<table>')==7 and '第 4 批' in html and '新版保二争一' in html
    rows[-1]['seats'][3]['close']=0
    with pytest.raises(AssertionError):
        checked(rows,RETEST)
