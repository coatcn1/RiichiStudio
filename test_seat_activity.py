"""用本地事件验证同场联动、跨进程续接、短时异常和对手关闭鸣牌的边界。"""
from dataclasses import replace
from types import SimpleNamespace

import pytest
import table_feed
from network_round import positions,timeline
from network_session import NetworkSession
from reaction import Signals
from round_log import RoundLog
from seat_activity import SeatMemory,observe
from table_feed import Feed
from test_reaction import steps


def opening(n):
    return dict(steps(n)[0],wind=1,scores=[26000,41000,38000] if n==3 else [25000,5000,30000,40000])


def sample(n,delays,manual=()):
    actions=[opening(n),dict(name='DiscardTile',actor=0,tile='7z',drawn=True)]
    times={}
    for i,ms in enumerate(delays):
        actions.extend([dict(name='DealTile',actor=1,tile='?'),
                        dict(name='DiscardTile',actor=1,tile='1p',drawn=i not in manual)])
        times[len(actions)-1]=ms
    return dict(mode='live',serial=8,actions=actions,_draw_ms=times)


@pytest.mark.parametrize('n',[3,4])
def test_short_pause_recovers_without_exclusion_and_midround_trust(n):
    def check(delays,manual=(),room=None):
        record=sample(n,delays,manual)
        return observe(record['actions'],n,0,record['_draw_ms'],room)
    for times in ([28000],[7800,7900],[28000,8000,990,1000]):
        status=check(times)
        assert status.pending=={1} and not status.idle
        recovered=check([*times,2000],(len(times),))
        assert not recovered.pending and not any(recovered.history)
    assert check([28000,8000,990,1000,991]).idle=={1}
    # 高顺位与低顺位都可从正常出牌直接切为固定节奏。不靠分差或长考单独下结论。
    assert check([2350]+[500]*8,(0,)).idle=={1}
    assert not check([500]*10,(0,)).idle
    assert not check([500]*8,room={'bots':[False,True]+[False]*(n-2)}).idle
    assert not check([500]*8,room={'ai':True}).idle
    assert not check([2100]+[500]*7,(0,)).idle
    assert not check([500]*6+[1800,2000]).idle
    assert check([500]*7+[1910]).idle=={1}
    assert not check([500]*7+[1910,2600]).idle


@pytest.mark.parametrize('n',[3,4])
def test_same_page_across_honba_then_dealer_and_end_of_session(n):
    mem=SeatMemory()
    rec=sample(n,[28000,8000,1000,1000,1000])
    assert mem.update('a',rec,0,100).idle=={1}
    scores=opening(n)['scores']
    ended=dict(rec,actions=rec['actions']+[dict(name='End',scores=scores)])
    mem.update('a',ended,0,110)
    last=mem.last
    repeat=dict(mode='live',serial=9,actions=[dict(opening(n),honba=1)])
    assert mem.update('a',repeat,0,120).carried=={1}
    next_dealer=dict(repeat,serial=10,actions=[dict(opening(n),dealer=1)])
    assert mem.update('a',next_dealer,0,130).history[0]=={1}
    # 庄家首打没有独立摸牌，不能用该动作的 drawn=False 判恢复。
    next_dealer['actions'].append(dict(name='DiscardTile',actor=1,drawn=False))
    assert mem.update('a',next_dealer,0,140).idle=={1}
    for change in (dict(name='ChiPengGang'),dict(name='AnGangAddGang'),dict(name='BaBei'),
                   dict(name='DiscardTile',drawn=True,reach=True),dict(name='DiscardTile',drawn=False)):
        after=dict(next_dealer,actions=next_dealer['actions']+[dict(change,actor=1)])
        recovered=SeatMemory(mem.last).update('a',after,0,150)
        assert not recovered.idle and not recovered.carried
    for page,record,seat,stamp in [
        ('b',repeat,0,120),('a',repeat,2,120),('a',repeat,0,3000),
        ('a',dict(repeat,serial=11),0,120),('a',dict(repeat,room={'category':1}),0,120),
        ('a',dict(repeat,actions=[dict(opening(n),wind=0)]),0,120),
        ('a',dict(repeat,actions=[dict(opening(n),dealer=1,scores=[30000]*n)]),0,120),
        ('a',dict(repeat,actions=[dict(opening(7-n),honba=1)]),0,120)]:
        assert not SeatMemory(last).update(page,record,seat,stamp).idle


@pytest.mark.parametrize('n',[3,4])
def test_reconnect_remembers_only_confirmed_seats(n):
    mem=SeatMemory()
    record=sample(n,[500]*7)
    assert mem.update('p',record,0).idle=={1}
    restored=dict(record,serial=9,_draw_ms={},restored=True)
    assert mem.update('p',restored,0).idle=={1}
    restored['actions'].append(dict(name='DiscardTile',actor=1,drawn=False))
    assert not mem.update('p',restored,0).idle
    assert not mem.update('p',dict(record,serial=10,actions=[dict(opening(n),honba=1)]),0).idle
    pending=sample(n,[22000,7900])
    assert mem.update('p',pending,0).pending=={1}
    assert not mem.update('p',dict(record,serial=9,actions=[dict(opening(n),honba=1)]),0).pending


@pytest.mark.parametrize('n',[3,4])
def test_restart_on_same_page_and_immediate_return(n,tmp_path,monkeypatch):
    clock=[0.]
    monkeypatch.setattr(table_feed,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    def push(feed,revision,serial,actions):
        clock[0]+=.5
        feed.accept(dict(tab=8,page='private-tab',revision=revision,
                         round=dict(mode='live',serial=serial,actions=list(actions))))
        return feed.latest()[0][2]
    log=RoundLog(tmp_path)
    feed=Feed(log)
    try:
        actions=[opening(n),dict(name='DiscardTile',actor=0,tile='7z',drawn=True)]
        for i in range(7*n):
            actor=(i+1)%n
            tile=str(i%9+1)+'ps'[i%2]
            actions.extend([dict(name='DealTile',actor=actor,tile=tile if not actor else '?'),
                            dict(name='DiscardTile',actor=actor,tile=tile,drawn=actor in (0,1))])
        for i in range(len(actions)):
            record=push(feed,i,1,actions[:i+1])
        assert timeline(record)[0].timing.idle=={1}
        push(feed,len(actions),1,actions+[dict(name='End',reason='NoTile')])
    finally:
        log.close()
    assert not log.error
    saved=log.resume_file.read_text('utf8')
    assert 'private-tab' not in saved and 'hands' not in saved
    log=RoundLog(tmp_path)
    feed=Feed(log)
    try:
        new=[dict(opening(n),honba=1)]
        push(feed,1000,2,new)
        session=NetworkSession(feed,dynamic=True,trace=True)
        session.refresh()
        pos=session.states[0]
        assert pos.step==0 and pos.timing.carried=={1} and not any(pos.rivers)
        answer=session.decide()
        assert '下家疑似挂机' in answer.river_note
        assert answer.evidence['挂机识别']['下家']['当前顺位']==(1 if n==3 else 4)
        new.extend([dict(name='DiscardTile',actor=0,tile='7z',drawn=True),
                    dict(name='DealTile',actor=1,tile='?'),
                    dict(name='DiscardTile',actor=1,tile='3p',drawn=False)])
        assert not push(feed,1003,2,new)['_activity'].idle
    finally:
        log.close()
    assert not log.error and not log.resume_file.exists()


@pytest.mark.parametrize('n',[3,4])
def test_silent_opponent_does_not_increase_others_weight(n):
    before=list(positions(steps(n),0))[1]
    now=replace(before,step=2)
    def seen(excluded):
        signal=Signals()
        signal.add(before,now,0,'7z',1600,excluded)
        return signal
    everyone=seen(set())
    fewer=seen({1})
    assert not fewer.risk[1,'7z']
    assert 0<fewer.risk[2,'7z']==everyone.risk[2,'7z']<1
    assert fewer.held['7z']<everyone.held['7z']
    assert fewer.steps[0]['对手鸣牌开关']=='未知'
    assert not seen(set(range(1,n))).steps
