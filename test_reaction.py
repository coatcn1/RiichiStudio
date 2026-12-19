"""定时线索只使用已到达的网络事件。所有时钟、手牌与输入均在内存中模拟。"""
from dataclasses import replace
from types import SimpleNamespace

import pytest
from analysis_board import parse
from defense import Risk,assess,network_defense
from network_round import positions,timeline
from network_session import NetworkSession
from reaction import Signals,analyze,idle_history,own_response,prefer_draws
from table_feed import Feed
import table_feed


def steps(n):
    hand=parse('19m13p12579s1234z',n)
    actions=[dict(name='NewRound',scores=[30000]*n,dealer=0,wind=0,honba=0,sticks=0,
                  hands=[hand+['7z']],doras=['6s'])]
    for i,tile in enumerate(['7z','6z','9p','5z','8s','1p']):
        if i:
            actions.append(dict(name='DealTile',actor=i%n,tile=tile if i%n==0 else '?'))
        actions.append(dict(name='DiscardTile',actor=i%n,tile=tile,drawn=True))
    actions.append(dict(name='DealTile',actor=6%n,tile='3s' if 6%n==0 else '?'))
    return actions


def test_first_arrival_not_heartbeat_or_reconnect(monkeypatch):
    clock=[0.]
    monkeypatch.setattr(table_feed,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    feed=Feed()
    actions=steps(4)
    def send(i,t,page='p',serial=1):
        clock[0]=t
        raw=dict(mode='live',serial=serial,actions=actions[:i+1],_gaps={1:9999},_draw_ms={3:8888})
        feed.accept(dict(tab=1,page=page,revision=i,round=raw))
        return feed.latest()[0][2]
    assert not send(0,0)['_gaps']
    old=send(1,.5)
    send(1,1.3)
    send(1,2.2)
    assert send(2,2.8)['_gaps']=={1:2300}
    assert not old['_gaps']
    assert send(3,3.3)['_draw_ms']=={3:500}
    assert not send(4,5.5)['_gaps']
    assert not send(6,5.6)['_draw_ms']
    assert not send(7,5.7,'other')['_gaps']
    assert not send(8,6.2,'other',2)['_gaps']


@pytest.mark.parametrize('n',[3,4])
def test_soft_signal_and_boundaries(n):
    actions=steps(n)
    states=list(positions(actions,0))
    gaps={1:500,3:502,5:498,7:524,9:490,11:1700}
    signal=analyze(states,actions,gaps)
    assert signal.audit['判断']=='弱线索'
    assert signal.held['1p']>0
    if n==3:
        assert set(signal.held)=={'1p'}
    else:
        assert signal.held['2p'] and signal.held['3p']
    assert not analyze(states[:-1],actions,gaps).steps
    for ms in (20,520,920,4001):
        assert not analyze(states,actions,{**gaps,11:ms}).steps
    assert not analyze(states,actions,{11:1500}).steps
    for changed in (replace(states[11],options=(3,)),replace(states[11],riichi=(1,))):
        assert not analyze(states[:11]+[changed,states[12]],actions,gaps).steps
    current=timeline(dict(mode='live',serial=1,actions=actions,_gaps=gaps))[0]
    assert current.timing.steps==signal.steps
    base=network_defense(current)
    updated=network_defense(current,signal)
    assert 0<updated.risks['1p'].score-base.risks['1p'].score<=2
    assert updated.risks['1p'].level==base.risks['1p'].level
    agent=NetworkSession(Feed(),dynamic=False,trace=True)
    agent.mode='live'
    agent.version=(('p',1),12)
    agent.record=dict(mode='live',actions=actions,serial=1)
    agent.states=[current]
    obs=agent.decide()
    assert obs.risks==tuple(base.risks[t] for t in current.names)
    assert '停顿判断' not in obs.evidence


@pytest.mark.parametrize('n',[3,4])
def test_no_call_button_does_not_remove_own_exclusion(n):
    pos=list(positions(steps(n),0))[1]
    hand=tuple(parse('19m304p126s11345z',n))
    pos=replace(pos,hand=hand)
    assert own_response(pos,1,'1z')=='本家可碰杠'
    assert own_response(pos,1,'2p')==''
    assert own_response(pos,n-1,'2p')==('本家可吃' if n==4 else '')
    tenpai=replace(pos,hand=tuple(parse('123456789p123s5z',n)))
    assert own_response(tenpai,1,'5z')=='本家可能和牌'
    assert not own_response(tenpai,0,'5z')


@pytest.mark.parametrize('n',[3,4])
def test_only_near_ties_and_no_loss_of_raw_tiles(n):
    timing=Signals()
    timing.held.update({'1p':.2,'2p':.2})
    assert timing.loss([('1p',3),('2p',1)])==.25
    pos=SimpleNamespace(players=n,doras=(),timing=timing)
    moves=[('4p',2,4,[('1p',3),('2p',1)]),('8p',2,4,[('6p',4)])]
    risks={t:Risk(2,45,'') for t in ('4p','8p')}
    def choose(delta):
        return prefer_draws(pos,'4p',moves,{'4p':0,'8p':-delta},risks,{})
    assert choose(.01)=='8p' and choose(.3)=='4p'
    assert moves[0][2]==4
    risks['8p']=Risk(2,46,'')
    assert choose(.01)=='4p'
    risks['8p']=risks['4p']
    pos.doras=('3p',)
    assert choose(.01)=='4p'


@pytest.mark.parametrize('n',[3,4])
def test_idle_and_return(n):
    states=[]
    actions=[]
    times={}
    def event(ms,who=1,drawn=True,kind='DiscardTile',riichi=(),room=None):
        i=len(actions)
        actions.append(dict(name=kind,actor=who,drawn=drawn))
        states.append(SimpleNamespace(players=n,seat=0,step=i,riichi=riichi,last=kind))
        times[i]=ms
        return idle_history(states,actions,times,room)[-1]
    for _ in range(6):
        assert not event(500)
    assert event(502)=={1}
    assert event(306)=={1}
    assert event(496)=={1}
    assert not event(510,drawn=False)
    for ms in (28000,8000,8000,1001,999):
        assert not event(ms)
    assert event(1000)=={1}
    assert not event(900,kind='ChiPengGang')
    for _ in range(10):
        assert not event(500,riichi=(1,))
        assert not event(500,who=0)
    assert not event(500,room=dict(ai=True))


def test_idle_river_stays_visible_and_cannot_create_genbutsu():
    timing=Signals(idle=frozenset({1}))
    rivers={0:[],1:['2s','3s','5s','8s','9s','4z','1z','2p','8p','6z','5z','7z'],2:['1p']}
    names=['1p','5s','4p','3p']
    old=assess(names,rivers,[],[],3)
    new=assess(names,rivers,[],[],3,timing=timing)
    assert '下家终盘' in old.reason and '下家终盘' not in new.reason
    assert new.risks['1p'].score>0
    assert new.depth==old.depth
    assert '下家立直' in assess(names,rivers,[1],[],3,timing=timing).reason


@pytest.mark.parametrize('n',[3,4])
def test_feed_to_decision_and_log(n,monkeypatch,tmp_path):
    import json
    from round_log import RoundLog
    from live_decision import Decisions
    clock=[0.]
    monkeypatch.setattr(table_feed,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    journal=RoundLog(tmp_path)
    feed=Feed(journal)
    decisions=Decisions(feed,dynamic=True,trace=True)
    actions=steps(n)
    try:
        for i in range(len(actions)):
            def send():
                feed.accept(dict(tab=1,page='p',revision=i,round=dict(mode='live',serial=1,actions=actions[:i+1])))
            clock[0]+=.5
            send()
            if i==11:
                clock[0]+=.95
                send()
        decisions.update()
        assert decisions.current.answer.evidence['停顿判断']['判断']=='弱线索'
        assert decisions.current.position.timing.audit['间隔毫秒']==1450
    finally:
        journal.close()
    rows=[json.loads(x) for x in next(tmp_path.glob('*.jsonl')).read_text('utf8').splitlines()]
    assert rows[-1]['上次弃牌到摸牌毫秒']==1450 and rows[-2]['摸牌到弃牌毫秒']==500


@pytest.mark.parametrize('n',[3,4])
def test_own_response_visible_once_and_distinct_from_real_call(n):
    from activity_log import ActivityLog
    from live_window import Overlay
    from reaction import response_note
    actions=steps(n)
    # 补到本家第一个具备足够基线的弃牌，其他人也可以在同一局出现停顿。
    while actions[-1]['actor']!=0:
        actor=actions[-1]['actor']
        actions.append(dict(name='DiscardTile',actor=actor,tile='2s',drawn=False))
        actions.append(dict(name='DealTile',actor=(actor+1)%n,tile='3s' if actor==n-1 else '?'))
    actions.append(dict(name='DiscardTile',actor=0,tile='3s',drawn=True))
    step=len(actions)-1
    gaps={i:500 for i in range(1,step,2)}
    gaps[step]=2062
    deal=dict(name='DealTile',actor=1,tile='?')
    rec=dict(mode='live',serial=1,actions=actions+[deal],_gaps=gaps)
    pos=timeline(rec)[0]
    agent=NetworkSession(Feed(),dynamic=True,trace=True)
    agent.mode='live'
    agent.version=(('p',1),pos.step)
    agent.record=rec
    agent.states=[pos]
    obs=agent.decide()
    assert obs.response_note=='我打3索后停顿2.06秒，可能有人响应'
    ui=SimpleNamespace(reading=obs,note='',key_hint='')
    assert obs.response_note in Overlay.panel_lines(ui)[2]
    entries=[]
    log=SimpleNamespace(round_key=None,add=lambda kind,text:entries.append(text))
    for _ in range(3):
        ActivityLog.network(log,'p',pos,obs)
    assert entries.count(obs.response_note)==1
    assert '下家摸切  发' in entries
    agent.dynamic=False
    assert not agent.decide().response_note
    assert not response_note(pos,rec['actions'],Signals())
    called=actions+[dict(name='ChiPengGang',actor=1,kind=1,tiles=['3s']*3,**{'from':[0,1,1]})]
    new=timeline(dict(rec,actions=called))[0]
    assert response_note(new,called,new.timing)=='我打3索，下家已碰'
    assert all(x.seat!='own' or x.name!='3s' for x in new.marks(()))


@pytest.mark.parametrize('n',[3,4])
def test_opponent_cut_kind_survives_call_and_repeated_tile(n):
    from activity_log import event_text
    actions=steps(n)[:4]
    actions.append(dict(name='ChiPengGang',actor=2,kind=1,tiles=['6z']*3,**{'from':[1,2,2]}))
    actions.append(dict(name='DiscardTile',actor=2,tile='3s',drawn=False))
    for drawn in (False,True):
        actions.extend([dict(name='DealTile',actor=1,tile='?'),
                        dict(name='DiscardTile',actor=1,tile='4p',drawn=drawn)])
    pos=timeline(dict(mode='live',serial=2,actions=actions))[0]
    labels=[event_text(pos,e,c) for e,c in pos.public_events() if e['type']=='dahai']
    assert labels[0]=='自己首打  中'
    assert labels[1]=='下家摸切  发'
    assert labels[-2:]==['下家手切  4筒','下家摸切  4筒']
    assert [(m.name,m.style) for m in pos.marks(()) if m.seat=='right']==[('4p','手切'),('4p','摸切')]
    assert all('style' not in e for e in pos.events)
