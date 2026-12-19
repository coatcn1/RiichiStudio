"""历史牌谱与练习学习的边界和合法性检查。"""
import json
from types import SimpleNamespace as NS
import pytest

from engine import Act,Game
from style_events import Decision,context,indicators,manual_decision,prefer_actions
from practice_style import Profile
from style_replay import action_stats,inspect_record,decisions,replay_url
from test_network import opening


def test_pasted_replay_url():
    url='https://game.maj-soul.com/1/?paipu=261217-deadbeef-0123-4567-89ab-0123456789ab_a123'
    assert replay_url('  雀魂牌譜:'+url.replace(':',r'\:')+'\n')==url
    assert replay_url('雀魂牌谱： '+url)==url
    assert replay_url(url[:-5])==url[:-5]
    for invalid in (url.replace('.com/','.com.example/'),url+'&other=1',url+'#page','file:///a',url[:44]):
        with pytest.raises(ValueError):
            replay_url(invalid)


def test_link_waits_for_new_replay_and_explicit_seat(monkeypatch,tmp_path):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    import style_panel
    app=QApplication.instance() or QApplication([])
    ui=style_panel.StylePanel({i:Profile(tmp_path/f'{i}.json') for i in (3,4)},NS(replay_view=None))
    record=dict(mode='replay',actions=[opening(),dict(name='End')])
    page=['old']
    ui.feed=NS(server=True,latest=lambda:(((page[0],1),1,record),''),close=lambda:None)
    ui.timer.start()
    ui.poll()
    ui.seat.setCurrentIndex(1)
    assert ui.apply.isEnabled()
    url='https://game.maj-soul.com/1/?paipu=261217-deadbeef-0123-4567-89ab-0123456789ab_a123'
    opened=[]
    monkeypatch.setattr(style_panel,'QInputDialog',NS(getText=lambda *a:(url,True)))
    monkeypatch.setattr(style_panel,'QDesktopServices',NS(openUrl=lambda u:opened.append(u.toString()) or True))
    ui.link.click()
    assert opened==['microsoft-edge:'+url]
    assert not ui.pending and not ui.apply.isEnabled()
    page[0]='new'
    ui.poll()
    assert ui.pending and not ui.apply.isEnabled() and not ui.profiles[4].imported
    ui.disconnect_feed()
    ui.deleteLater()
    app.processEvents()


def test_record_one_seat_and_duplicate(tmp_path):
    first=opening()
    tile=first['hands'][0][-1]
    record=dict(mode='replay',actions=[first,dict(name='DiscardTile',actor=0,tile=tile,drawn=True,
                ops=[dict(seat=1,types=[2,3])]),dict(name='DealTile',actor=1,tile='3p'),dict(name='End')])
    n,g,h=inspect_record(record)
    assert n==4 and len(g)==1
    p=Profile(tmp_path/'style.json')
    assert p.add(decisions(g,0),h)
    assert p.count==1 and p.ranked==0
    assert not p.add(decisions(g,1),inspect_record(dict(record,serial=12))[2])
    assert 'chi' not in p.stats
    p=Profile(p.path)
    assert not p.add(decisions(g,0),h)
    p.clear()
    assert p.add(decisions(g,1),h)
    assert p.stats=={'chi':[0,1],'pon':[0,1]}
    assert not p.count
    with pytest.raises(ValueError):
        decisions(g,4)
    for invalid in (dict(record,mode='live'),dict(record,actions=record['actions'][:-1])):
        with pytest.raises(ValueError):
            inspect_record(invalid)


@pytest.mark.parametrize('ops,after,expected',[
    ((2,3),dict(name='ChiPengGang',actor=1,kind=0),dict(chi=True,pon=False)),
    ((2,3),dict(name='ChiPengGang',actor=2,kind=1),{}),
    ((3,5),dict(name='ChiPengGang',actor=1,kind=2),dict(pon=False,kan=True)),
    ((1,4,6),dict(name='AnGangAddGang',actor=1),dict(kan=True)),
    ((1,7),dict(name='DiscardTile',actor=1,reach=False),dict(reach=False)),
    ((1,7),dict(name='DiscardTile',actor=1,reach=True),dict(reach=True)),
    ((3,9),dict(name='End'),{}),
    ((1,7,8),dict(name='End'),{})])
def test_offered_only(ops,after,expected):
    assert action_stats(NS(seat=1,options=ops),after)==expected


def test_form_and_threat_choices():
    from analysis_board import parse
    names=parse('112233456m456p11z')
    rules=context(names,[['1z','4m'],['1z']])
    seen=indicators(rules,names,'4p')
    assert seen['suit'] and seen['pairs'] and not seen['safe']
    assert 'safe' not in indicators(rules,['1m','4m'],'1m')
    hand=parse('123456789m123p15z')
    remaining=context(hand,[['1m']])
    assert indicators(remaining,hand,'5z')['push']
    assert not indicators(remaining,hand,'1m')['push']
    assert 'push' not in context(hand,[['1z']])


def test_migrate_and_commit_failure(tmp_path,monkeypatch):
    path=tmp_path/'style.json'
    path.write_text(json.dumps(dict(version=1,samples=9,secondary=3,weights=[0]*9)))
    p=Profile(path)
    assert p.rate()==pytest.approx(1/3)
    p.add([Decision(events=dict(chi=True,pon=False))])
    before=path.read_bytes()
    assert Profile(path).stats=={'chi':[1,1],'pon':[0,1]}
    def fail(*args):
        raise OSError()
    monkeypatch.setattr('practice_style.os.replace',fail)
    with pytest.raises(OSError):
        p.add([Decision(events=dict(pon=True))])
    assert path.read_bytes()==before and p.stats['pon']==[0,1]


def test_special_preference_never_suppresses_win():
    passed=(NS(action_type=Act.Pass),0)
    pon=(NS(action_type=Act.Pon),0)
    ron=(NS(action_type=Act.Ron),0)
    assert prefer_actions([passed,pon],dict(pon=[4,4]))[0]==passed
    assert prefer_actions([passed,pon],dict(pon=[5,5]))[0]==pon
    assert prefer_actions([pon,passed],dict(pon=[0,5]))[0]==passed
    assert prefer_actions([ron,passed,pon],dict(pon=[5,5]))[0]==ron


def test_actual_practice_learns_choices(tmp_path):
    p=Profile(tmp_path/'local.json')
    g=Game(28,0)
    while not g.env.done():
        if 0 in g.obs:
            a=g.choices[0][0][0]
            p.add([manual_decision(g.obs[0],a,g.choices[0])])
        g.play()
    assert p.ranked==p.count and p.count>5 and p.stats['reach']==[1,1]
    assert p.stats['chi'][1]>0 and p.stats['kan'][1]>0
