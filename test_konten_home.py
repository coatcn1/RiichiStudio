"""离线自家入口、决策归因、公开留出样本和复核验收。"""
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS
import json

import pytest
from engine import Game, Act, action_id, describe, visible
import konten_practice as study
from konten_home import check_seed, home_stats
from konten_records import ROOT, sources
from offline_style_trial import HOME, layouts


def test_holdout_is_disjoint():
    from konten_exam import INDEX, sample_id
    observed = sources(INDEX)
    assert len(observed) >= 100 and {date[:2] for name,date in observed} >= {'22','23','24'}
    assert not observed.keys() & (sources() | sources(ROOT / 'konten_external.json')).keys()
    assert any(name not in study.SEATS for name,date in observed)
    assert [sample_id('public-game',0,i) for i in range(20)] == [
        sample_id('public-game',0,i) for i in range(20)]
    assert len({sample_id('public-game',0,i) for i in range(40)}) > 10


@pytest.mark.parametrize('values, margin, change', [
    ((0.,1.,2.), .1, True), ((2.,.11,.11),.1,False), ((-8.,2.,3.),.21,False),
    ((3.,-2.,-1.), .05, False), ((-5.,.32,.32),.19,True)])
def test_close_vote_and_match_priority(monkeypatch,values,margin,change):
    skip,take = NS(action_type=Act.Pass),NS(action_type=Act.Pon)
    q = study.Choice('call',(41,),(45,),(1,),1,5,False)
    monkeypatch.setattr(study,'question',lambda *args:q)
    monkeypatch.setattr(study,'load',lambda:dict(call=dict(
        seat=dict(zip(study.SEATS,values)),context=[0],slope=1)))
    ordered = [(skip,0.),(take,-margin)]
    audit,counts = {},Counter()
    chosen = study.own_order(None,[],ordered,ordered,counts,audit=audit)
    assert (chosen[0][0] is take) == audit['改选'] == change
    assert audit['理由'] and counts['styleChanges'] == int(change)
    assert ordered[0][0] is skip
    priority = ordered[::-1]
    assert study.own_order(None,[],ordered,priority,counts,audit=audit) is priority
    assert counts['matchChanges']==1 and not audit['改选']


def test_own_cannot_break_tenpai(monkeypatch):
    reach,discard = NS(action_type=Act.Riichi),NS(action_type=Act.Discard,tile=8)
    q = study.Choice('reach',(37,),(2,),(1,),0,5,False)
    monkeypatch.setattr(study,'question',lambda *args:q)
    monkeypatch.setattr(study,'tiles',lambda state:['3m']*2)
    monkeypatch.setattr(study,'depth',lambda hand:1)
    monkeypatch.setattr(study,'load',lambda:dict(reach=dict(
        seat=dict.fromkeys(study.SEATS,-2.),context=[0],slope=1)))
    ranking = [(reach,1.),(discard,.92)]
    audit = {}
    assert study.own_order(None,[],ranking,ranking,Counter(),audit=audit) is ranking
    assert not audit['改选'] and '向听' in audit['理由']


def test_public_self_only_and_idempotent_refresh(monkeypatch):
    g = Game(818945,2)
    for _ in range(4):
        g.play()
    g.personalize()
    before = g.choices.copy()
    actual = study.own_order
    def check(state, events, original, planned, stats, **kw):
        assert state.player_id==0
        assert all(h==['?']*13 for h in events[0]['tehais'][1:])
        assert all(e['pai']=='?' for e in events if e['type']=='tsumo' and e['actor']!=0)
        return actual(state,events,original,planned,stats,**kw)
    monkeypatch.setattr(study,'own_order',check)
    info = study.own_turn(g)
    assert info['改选'] and info['原生']!=info['最终']
    assert all(g.choices[i] is original for i,original in before.items() if i!=0)
    for _ in range(2):
        g.personalize()
        assert study.own_turn(g)==info
    assert study.own_turn(NS(players=4)) is None
    assert study.own_turn(Game(11,3)) is None


def test_online_action_id_ranking_matches_practice_objects():
    g=Game(818945,2)
    for _ in range(4):
        g.play()
    g.personalize()
    start=next(i for i in range(len(g.log)-1,-1,-1) if g.log[i]['type']=='start_kyoku')
    events=[visible(e,0) for e in g.log[start:]]
    by_id=[(action_id(a),q) for a,q in g.original]
    rebuilt=study.network_state(NS(seat=0,events=events))
    assert rebuilt.tehai==g.states[0].tehai and rebuilt.at_turn==g.states[0].at_turn
    assert rebuilt.self_riichi_declared==g.states[0].self_riichi_declared
    assert rebuilt.akas_in_hand==g.states[0].akas_in_hand
    a,b={},{}
    picked=study.own_ranking(g.states[0],events,by_id,Counter(),audit=a)[0][0]
    chosen=study.own_order(g.states[0],events,g.original,g.original,Counter(),audit=b)[0][0]
    assert picked==action_id(chosen)
    assert a['改选']==b['改选'] and a['类别']==b['类别'] and a['理由']==b['理由']


def test_offscreen_own_move_log_and_hand_back(monkeypatch,tmp_path):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    monkeypatch.delenv('RIICHI_MATCH_STRATEGY',raising=False)
    import studio
    app=studio.QApplication.instance() or studio.QApplication([])
    report = tmp_path/'self.html'
    report.write_text('自家报告','utf8')
    links = []
    monkeypatch.setattr(studio,'HOME_REPORT',report)
    monkeypatch.setattr(studio,'QDesktopServices',NS(openUrl=lambda u:links.append(Path(u.toLocalFile())) or True))
    ui=studio.Practice()
    ui.profiles={n:studio.Profile(tmp_path/f'practice-{n}.json') for n in (3,4)}
    ui.journal=studio.RoundLog(tmp_path)
    try:
        ui.home_btn.click()
        assert links==[report] and not ui.home_btn.isHidden()
        ui.length.setCurrentIndex(2)
        g=ui.game=Game(818945,2)
        ui.mode.setCurrentIndex(studio.OWN_STUDY)
        ui.show()
        for _ in range(4):
            ui.advance()
        actual=ui.study_action
        assert actual['改选'] and '基础牌风' in ui.title.text() and actual['最终'] in ui.tip.text()
        assert actual['理由'] in ui.tip.toolTip()
        assert ui.round_plan['目标']=='基础牌风'
        ui.mode.setCurrentIndex(1)
        assert ui.study_action is None and describe(g.choices[0][0][0]).strip()==actual['原生']
        ui.mode.setCurrentIndex(studio.OWN_STUDY)
        ui.level.setCurrentIndex(2)
        execute=g.play
        def verify(*args,**kwargs):
            assert kwargs['own_casual']==0
            return execute(*args,**kwargs)
        monkeypatch.setattr(g,'play',verify)
        assert ui.study_action==actual
        assert not ui.study_changes
        count=ui.study_played
        expected=g.choices[0][0][0].to_dict()
        ui.advance()
        assert g.history[-1]['0']==expected
        ui.update_state()
        assert ui.study_played==count+1 and len(ui.study_changes)==1
        assert actual['最终'] in ui.recent.toolTip() and '改选 1 次' in ui.recent.text()
        assert not ui.profiles[4].has_records()
        ui.length.setCurrentIndex(3)
        ui.new()
        assert ui.mode.currentIndex()==1 and not ui.mode.model().item(studio.OWN_STUDY).isEnabled()
        assert ui.study_action is None
        assert not ui.study_played and not ui.study_changes and not ui.recent.toolTip()
    finally:
        ui.timer.stop()
        ui.journal.close()
        ui.close()
        app.processEvents()
    entries=[json.loads(s) for f in tmp_path.rglob('*.jsonl') for s in f.read_text('utf8').splitlines()]
    assert any(r.get('自家基础牌风')==actual for r in entries)
    assert any(r.get('操作','').strip()==actual['最终'] for r in entries)


def seed_rows(seed,styles=HOME):
    return [dict(seed=seed,hands=9,seats=[
        dict(name=name,rank=i+1,net=(3-2*i)*500,moves=100) for i,name in enumerate(layout)
    ]) for _,_,layout in layouts(seed,styles)]


def test_local_mode_persists_without_touching_live_config(tmp_path,monkeypatch):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    import studio
    app=studio.QApplication.instance() or studio.QApplication([])
    path=str(tmp_path/'test.ini')
    def fake_studio():
        # 只把配置读写接在临时存储上，避免注册快捷键或连接真实窗口。
        box=lambda:studio.combo(['一','二'])
        check=lambda:studio.Check('测试')
        ui=NS(practice=studio.Practice(),logging=check(),review=NS(rules=box()),
              style_panel=NS(mode=box()),queue_config=lambda *a:None,
              live=NS(dynamic=check(),base_style=check(),river=check(),mode=box(),activity=NS(group=box()),
                      shortcuts=NS()),
              settings=studio.QSettings(path,studio.QSettings.IniFormat),
              config_timer=studio.QTimer(),isMinimized=lambda:True,config_status=studio.QLabel())
        ui.live.shortcuts.saved=ui.logging.toggled
        studio.Studio.setup_config(ui)
        return ui
    first=fake_studio()
    first.practice.length.setCurrentIndex(2)
    first.practice.new()
    first.practice.mode.setCurrentIndex(studio.OWN_STUDY)
    first.practice.level.setCurrentIndex(1)
    first.live.base_style.setChecked(True)
    studio.Studio.save_config(first)
    second=fake_studio()
    assert second.practice.game.mode==2 and second.practice.mode.currentIndex()==studio.OWN_STUDY
    assert second.practice.level.currentIndex()==1 and second.live.mode.currentIndex()==0
    assert second.live.base_style.isChecked()
    for ui in (first,second):
        ui.practice.timer.stop()
        ui.practice.close()
    app.processEvents()


def test_missing_layout_or_bad_change_counts(tmp_path):
    rows=seed_rows(11)
    assert check_seed(rows,Counter()).shape==(3,4)
    with pytest.raises(ValueError,match='不完整'):
        check_seed(rows[:-1],Counter())
    with pytest.raises(ValueError,match='重复'):
        check_seed([*rows[:-1],rows[0]],Counter())
    rows[2]['seats'][0]['styleChanges']=1
    with pytest.raises(ValueError,match='归因'):
        check_seed(rows,Counter())
    path=tmp_path/'games.jsonl'
    path.write_text(json.dumps(seed_rows(11))+'\n','utf8')
    with pytest.raises(ValueError,match='没|范围'):
        home_stats(path,11,2)
    assert home_stats(path,11,1)['effect']==[[0.,0.,0.],[0.,0.,0.]]


def test_component_runs_cannot_double_count_original_simulations(tmp_path):
    from konten_home import subset_seed,components
    from offline_style_trial import COMPONENTS
    normal=seed_rows(11)
    cases=[dict(seed=seed,hands=9,seats=[
        dict(name=name,rank=i+1,net=(3-2*i)*500,moves=100) for i,name in enumerate(layout)
    ]) for seed,_,layout in layouts(11,COMPONENTS)]
    assert len(cases)==25
    full=normal[2]['seats'][0]
    full.update(styleChanges=1,change=1,call_changes=1,call_opportunity=1)
    with pytest.raises(ValueError,match='复现'):
        subset_seed(normal,cases)
    cases[2]['seats'][0].update(full)
    without_call=cases[3]['seats'][0]
    assert without_call['name']=='omit4_call'
    with pytest.raises(ValueError,match='正确撤掉'):
        subset_seed(normal,cases)
    without_call.update(withheld=1,deal=1)
    cases.reverse()
    for key,items in [('home',normal),('components',cases)]:
        (tmp_path/f'konten-{key}-11.jsonl').write_text(json.dumps(items)+'\n','utf8')
    stats=components(tmp_path,[(11,1)])
    assert stats['checked']==9 and stats['extra']==16 and stats['seeds']==1
    assert stats['active']['call']==1 and stats['active']['honor']==0
    assert stats['effect']['call'][2]==pytest.approx(-1/36)
    assert stats['bands']['honor']==[[0.]*3]*2
    with pytest.raises(ValueError,match='重复使用'):
        components(tmp_path,[(11,1),(11,1)])
    cases[0]['seats'][1]['win']=1
    with pytest.raises(ValueError,match='不同结果'):
        subset_seed(normal,cases)


def test_call_separation_and_unseen_seeds(tmp_path):
    from konten_home import call_check
    from offline_style_trial import CALLS
    items=seed_rows(202,CALLS)
    output=tmp_path/'konten-calls-202.jsonl'
    def run(n=1):
        output.write_text(json.dumps(items[::-1])+'\n',encoding='utf8')
        return call_check(tmp_path,202,n,exclude=((112,90),))
    with pytest.raises(ValueError,match='独立的新牌山'):
        call_check(tmp_path,202,1,exclude=((112,91),))
    with pytest.raises(ValueError,match='没有跑完'):
        run(2)
    items[2]['seats'][0].update(change=2,styleChanges=2,call_changes=2,call_opportunity=2)
    items[3]['seats'][0].update(withheld=1,win=1)
    with pytest.raises(ValueError,match='两个吃碰方向'):
        run()
    items[4]['seats'][0].update(withheld=2,withheldChi=1)
    with pytest.raises(ValueError,match='计数'):
        run()
    items[4]['seats'][0].update(withheldPon=1,deal=1)
    res=run()
    assert res['checked']==9 and res['extra']==12 and res['main']['games']==9
    assert res['active']=={'call':1,'enter':1,'skip':0}
    assert res['effect']['enter'][2]==pytest.approx(-1/36)
    items[5]['seats'][0].update(win=1)
    with pytest.raises(ValueError,match='没有撤回'):
        run()
    items[5]['seats'][0].update(withheld=1,withheldPon=1)
    assert run()['active']=={'call':1,'enter':1,'skip':1}
    items[-1]['seed']=205
    with pytest.raises(ValueError,match='牌山'):
        run()
