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
    assert p.replay['samples']==1 and p.count==p.ranked==0
    assert not p.add(decisions(g,1),inspect_record(dict(record,serial=12))[2])
    assert 'chi' not in p.stats
    p=Profile(p.path)
    assert not p.add(decisions(g,0),h)
    p.clear()
    assert p.add(decisions(g,1),h)
    assert p.replay['stats']=={'chi':[0,1],'pon':[0,1]} and not p.stats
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
    assert p.rate()==0 and p.legacy['secondary']==3 and p.legacy['samples']==9
    p.add([Decision(events=dict(chi=True,pon=False))],source='independent')
    before=path.read_bytes()
    assert Profile(path).stats=={'chi':[1,1],'pon':[0,1]}
    def fail(*args):
        raise OSError()
    monkeypatch.setattr('practice_style.os.replace',fail)
    with pytest.raises(OSError):
        p.add([Decision(events=dict(pon=True))],source='independent')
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
            p.add([manual_decision(g.obs[0],a,g.choices[0])],source='independent')
        g.play()
    assert p.ranked==p.count and p.count>5 and p.stats['reach']==[1,1]
    assert p.stats['chi'][1]>0 and p.stats['kan'][1]>0


def test_mixed_legacy_does_not_bias_independent_training(tmp_path):
    path=tmp_path/'prefs.json'
    old=dict(version=2,samples=71,ranked=6,secondary=2,weights=[2.5]*9,
             stats={'chi':[15,15],'reach':[10,10]},imported=['a'*64])
    path.write_text(json.dumps(old))
    before=path.read_bytes()
    p=Profile(path)
    assert p.has_records() and p.count==p.ranked==0 and path.read_bytes()==before
    assert p.legacy['weights']==old['weights'] and p.legacy['stats']==old['stats']
    choice=[Decision(events={'chi':True,'pon':False})]*6
    assert not p.add(choice,'a'*64)
    assert not p.add(choice) and not p.add(choice,source='auto')
    assert p.add(choice,source='assisted')
    assert p.add(choice,'b'*64,source='independent')
    p=Profile(path)
    assert p.assisted==p.replay=={'samples':0,'stats':{'chi':[6,6],'pon':[0,6]}}
    assert p.legacy['samples']==71 and p.imported==['a'*64,'b'*64]
    passed=(NS(action_type=Act.Pass),0)
    chi=(NS(action_type=Act.Chi),0)
    assert p.order(None,[passed,chi])[0]==passed and not p.stats
    assert p.rate()==0 and p.weights==[0]*9
    assert p.add(choice,source='independent')
    assert Profile(path).order(None,[passed,chi])[0]==chi
    p.clear()
    assert not Profile(path).has_records()


def test_invalid_auxiliary_source_is_not_overwritten(tmp_path):
    path=tmp_path/'invalid.json'
    p=Profile(path)
    p.add([Decision(events={'reach':True})],source='independent')
    data=json.loads(path.read_text())
    data['assisted']['stats']={'chi':[4,1]}
    path.write_text(json.dumps(data))
    before=path.read_bytes()
    p=Profile(path)
    assert p.error and not p.stats
    assert not p.add([Decision(events={'reach':True})],source='independent')
    assert before==path.read_bytes()


@pytest.mark.parametrize('mode',[0,3])
def test_blind_practice_switch(tmp_path,monkeypatch,mode):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    from studio import Practice,BLIND_PRACTICE
    app=QApplication.instance() or QApplication([])
    ui=Practice()
    ui.profiles={i:Profile(tmp_path/f'practice-{i}.json') for i in (3,4)}
    ui.length.setCurrentIndex(mode)
    ui.game=Game(28,mode)
    ui.show()
    app.processEvents()
    p=ui.profiles[ui.game.players]
    assert ui.game.choices[0][0][0].action_type==Act.Discard
    ui.toggle()
    ui.mode.setCurrentIndex(BLIND_PRACTICE)
    ui.toggle()
    assert ui.board.manual and not ui.board.show_hint and not ui.board.best
    assert not ui.board.defense and not ui.choices.text() and not ui.tip.toolTip()
    assert '对照' in ui.tip.text()
    ui.advance(ui.game.choices[0][0][0])
    assert p.count==0 and p.assisted['samples']==1
    ui.game=Game(28,mode)
    ui.update_state()
    assert '无提示' in ui.tip.text() and not ui.grab().isNull()
    assert ui.board.targets
    ui.advance(ui.game.choices[0][0][0])
    assert p.count==1 and p.assisted['samples']==1
    ui.mode.setCurrentIndex(0)
    assert ui.board.show_hint
    ui.game=Game(28,mode)
    ui.update_state()
    ui.advance(ui.game.choices[0][1][0])
    assert p.count==1 and p.assisted['samples']==2
    ui.close()
    ui.deleteLater()
    app.processEvents()
