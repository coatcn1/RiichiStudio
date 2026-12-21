"""公开实况离线研究的可见性、机会归因、同牌山与练习边界。"""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from types import SimpleNamespace as NS

import numpy as np
import pytest

from engine import Act, Game, PlayerState, TILES, code, index, visible
import konten_practice as study
from konten_records import FORMAT, outcome, sources
from konten_study import fit_model, fit_cases, observed, snapshot
from konten_branches import restore, wall, find_action
from konten_trial import CASES, STYLES, checked, layouts
from konten_report import (by_occurrence, calibration, cases_audit, followups, once, paired_forks, replication,
                           public_continuation, public_marks, render, ron_examples, transitions, trial_pairs)


def test_archive_names_and_evidence():
    assert FORMAT.fullmatch('260104_4a29075a_832b_443d_8510_6a0ac865127f.mjai.json.zst')
    assert not FORMAT.fullmatch('2024010100gm-00a9-0000-005a39ba.mjai.json.zst')
    index = sources()
    assert set(n for n,d in index) == set(study.SEATS)
    assert all(day[:2] in ('24','26') for n,day in index)
    assert all((n,'260101') not in index for n in study.SEATS)
    with pytest.raises(ValueError,match='留出'):
        fit_model(dict(year=2026, data=[]))
    with pytest.raises(ValueError,match='留出'):
        fit_model(dict(year=2024, data=[dict(game='260101-foreign')]))


def test_taken_away_is_not_pass():
    prefix = [dict(type='dahai',actor=0,pai='3m'),dict(type='reach_accepted',actor=0)]
    def choice(e):
        return observed([*prefix,e],0,1,'call')
    assert choice(dict(type='pon',actor=2)) is None
    assert choice(dict(type='hora',actor=1)) is None
    assert choice(dict(type='ryukyoku')) is None
    assert choice(dict(type='tsumo',actor=1,pai='1s')) == 45
    assert choice(dict(type='pon',actor=1)) == 41
    for j,consumed in enumerate((['4m','5mr'],['2m','4m'],['1m','2m'])):
        assert choice(dict(type='chi',actor=1,pai='3m',consumed=consumed)) == 38+j


def test_claim_source_and_visible_board():
    events = [dict(type='start_kyoku',oya=0,kyoku=1,bakaze='E',honba=0,
                   scores=[25000]*4,tehais=[['?']*13]*4,dora_marker='7p'),
              dict(type='dahai',actor=0,pai='4m'),
              dict(type='chi',actor=1,pai='4m',target=0,consumed=['5mr','6m']),
              dict(type='dahai',actor=1,pai='C')]
    view = snapshot(events,2)
    assert view['rivers'] == [[],['7z'],[],[]]
    assert view['melds'][1] == [['4m','0m','6m']]
    assert 'tehais' not in view and view['scores'] is not events[0]['scores']
    action = NS(action_type=Act.Chi,to_mjai=lambda:json.dumps(
        dict(type='chi',actor=1,pai='4m',consumed=['6m','5mr'])))
    assert find_action(events[2],[action],None,(2,12)) is None
    assert find_action(events[2],[action],None,(0,12)) is action


def test_deal_count_once_and_dont_count_ankan_as_open():
    row = [dict(type='start_kyoku'),dict(type='ankan',actor=0),
           dict(type='hora',actor=1,target=0),dict(type='hora',actor=2,target=0),
           dict(type='end_kyoku')]
    assert outcome(row,0)['deal'] == 1
    assert outcome(row,0)['open'] == 0
    assert outcome(row,1)['win'] == 1
    assert outcome(row,2)['win'] == 1


def test_first_by_hand_and_condition():
    records = [dict(game='A',hand=j,step=i,condition=c) for j,i,c in
               [(0,4,True),(1,3,True),(0,1,True),(0,2,False)]]
    assert {r['step'] for r in once(records,lambda r:r['condition'])} == {1,2,3}
    assert {r['step'] for r in once(records,lambda r:1)} == {1,3}


def test_first_and_repeat_opportunities_ignore_changes_in_context():
    base=dict(game='a',name='one',hand=1,step=1,k='reach',human=0)
    data=dict(data=[dict(base,step=2,human=1,threat=True),base,dict(base,hand=2,human=1),
                    dict(base,game='b',name='two')])
    assert by_occurrence(data,'one')['reach']==[[1,2],[1,1],[2,3]]
    assert by_occurrence(data)['reach']==[[1,3],[1,1],[2,4]]
    assert by_occurrence(data)['safe']==[[0,0]]*3


def test_red_tile_is_safe_as_normal_after_riichi():
    events = [dict(type='dahai',actor=2,pai='1m'),dict(type='dahai',actor=1,pai='P'),
              dict(type='reach',actor=1),dict(type='dahai',actor=1,pai='5mr'),
              dict(type='dahai',actor=0,pai='F')]
    assert study.riichi_safe(events,1) == {'5m','5z','6z'}


def test_no_forced_choices_kan_or_win():
    state = NS(player_id=1,self_riichi_declared=False)
    es = [dict(type='start_kyoku'),dict(type='dahai',actor=0)]
    for ids in ((45,), (38,42,45), (41,43,45), (5,37,44)):
        assert study.question(state,es,ids) is None
    state.self_riichi_declared = True
    assert study.question(state,es,(41,45)) is None


def test_preference_only_in_close_options(monkeypatch):
    who = study.SEATS[0]
    take = NS(action_type=Act.Pon)
    skip = NS(action_type=Act.Pass)
    fake = study.Choice('call',(41,),(45,),(1,),2,6,False)
    monkeypatch.setattr(study,'question',lambda *args:fake)
    monkeypatch.setattr(study,'load',lambda:{'call':dict(context=[0.],slope=1,seat={who:2})})
    metrics = Counter()
    def choice(gap):
        return study.reordered(None,[],[(skip,1.),(take,1.-gap)],who,metrics)[0][0]
    assert choice(.09) is take
    assert choice(.21) is skip
    assert metrics['styleChanges'] == 1


def test_no_future_training_or_counting_repeat_calls():
    r = dict(game='240526-a',hand=0,step=3,k='call',x=[1,0,0,0],threat=False,depth=3,
             turn=1,gap=.2,human=1,name=study.SEATS[0])
    rows = [dict(r,step=4,human=0),dict(r,step=2,gap=study.CASE_GAP+.1),r]
    result = fit_cases(dict(year=2024,data=rows))
    assert result['call'][0]['all']==[[0,0],[1,1]]
    assert result['call'][0][r['name']]==[[0,0],[1,1]]
    with pytest.raises(ValueError,match='留出'):
        fit_cases(dict(year=2024,data=[dict(r,game='260101-b')]))
    with pytest.raises(ValueError,match='留出'):
        fit_cases(dict(year=2026,data=[r]))


def test_context_is_repeatable_and_independent_of_other_hands():
    start = dict(bakaze='S',kyoku=1,honba=2,tehais=[['?']*13,['S','C'],['P'],['N']])
    a = study.disposition(start,1,study.SEATS[0],'reach')
    start['tehais'][0] = ['F']*13
    start['tehais'][1].reverse()
    assert a == study.disposition(start,1,study.SEATS[0],'call')
    assert 1-a == study.disposition(start,1,study.SEATS[0],'safe')
    assert a != study.disposition(dict(start,honba=3),1,study.SEATS[0],'call')


def test_context_not_applied_on_a_clear_decision(monkeypatch):
    fake = study.Choice('call',(41,),(45,),(1,0,0,0,0,0,1,0),2,6,False)
    monkeypatch.setattr(study,'question',lambda *args:fake)
    monkeypatch.setattr(study,'disposition',lambda *args:0.)
    skip,take = NS(action_type=Act.Pass),NS(action_type=Act.Pon)
    def move(margin):
        ranking = [(skip,1.),(take,1.-margin)]
        return study.reordered(NS(player_id=1),[{}],ranking,study.SEATS[0],Counter(),contextual=True)[0][0]
    assert move(study.CASE_GAP/2) is take
    assert move(study.CASE_GAP+.01) is skip


def test_skip_reach_cannot_break_tenpai(monkeypatch):
    # 这里用模拟评分强制触发不立直的偏好，再检查候选弃牌确实不能退听。
    fake = study.Choice('reach',(37,),(27,),(1,1,0,0,0,0,0,0),0,6,False)
    monkeypatch.setattr(study,'question',lambda *args:fake)
    monkeypatch.setattr(study,'disposition',lambda *args:1.)
    monkeypatch.setattr(study,'tiles',lambda st:['1m','2m','3m','1s','2s','3s','7p','8p','9p','5s','6s','8s','1z','1z'])
    reach=NS(action_type=Act.Riichi)
    discard=NS(action_type=Act.Discard,tile=108)
    result=study.reordered(NS(player_id=1),[{}],[(reach,.1),(discard,.05)],study.SEATS[0],
                           Counter(),contextual=True)
    assert result[0][0] is reach


def test_only_offline_opponents_and_no_hidden_hands(monkeypatch):
    actual = study.reordered
    seen = set()
    def verify(state,events,ranking,identity,metrics):
        seat = state.player_id
        assert seat in range(1,4) and identity == study.SEATS[seat-1]
        seen.add(seat)
        assert all(h == ['?']*13 for i,h in enumerate(events[0]['tehais']) if i != seat)
        assert all(e['pai']=='?' for e in events if e['type']=='tsumo' and e['actor']!=seat)
        return actual(state,events,ranking,identity,metrics)
    monkeypatch.setattr(study,'reordered',verify)
    game = Game(29,0)
    while not game.env.done():
        before = game.choices.copy()
        study.sparring(game)
        assert game.choices.get(0) is before.get(0)
        for i, ranking in before.items():
            assert sorted(id(a) for a,q in ranking) == sorted(id(a) for a,q in game.choices[i])
        game.play()
    assert seen == {1,2,3}
    study.sparring(NS(players=4,mode=1))
    sanma = Game(9,3)
    before = sanma.choices.copy()
    study.sparring(sanma)
    assert before == sanma.choices


def test_wall_preserves_all_hands_and_first_decision():
    from engine import RiichiEnv
    env = RiichiEnv(game_mode=0,validate_actions=True)
    env.reset(oya=2,round_wind=1,honba=1,seed=4251)
    prefix = env.mjai_log[1:]
    left, right = (wall(prefix,j) for j in (41,42))
    assert sorted(left) == sorted(right) == list(range(136))
    assert left[:53] == right[:53] and left[131] == right[131] and left != right
    restored,obs,seen = restore(prefix,2,41)
    assert restored.dora_indicators[0]//4 == env.dora_indicators[0]//4
    assert restored.oya == 2 and restored.round_wind == 1
    def encode(log):
        state = PlayerState(2)
        for e in log:
            state.update(json.dumps(visible(e,2)))
        return state.encode_obs(4,False)
    for before,after in zip(encode(prefix),encode(restored.mjai_log[1:]),strict=True):
        assert np.array_equal(before,after)


def test_rotation_validation():
    rows=[dict(seed=seed,hands=8,seats=[dict(name=n,rank=i+1,net=0) for i,n in enumerate(plan)])
          for seed,_,plan in layouts(18)]
    assert checked(rows)[:,3].tolist()==[32.]*5
    with pytest.raises(ValueError):
        checked(rows[:-1])
    rows[1]['seats'][0]['net']=1000
    with pytest.raises(ValueError,match='无分歧'):
        checked(rows)


def test_difference_is_paired_and_first_only(tmp_path):
    sample = dict(game='a',hand=0,step=3,kind='call',changed=False,diff=[[20,20],[0,0]],
                  actions=dict(base=[41],style=[41],human=[45]))
    holdout = dict(data=[dict(game='a',hand=0,step=3,k='call')])
    p=tmp_path/'paired.jsonl'
    def trial():
        p.write_text(json.dumps(sample)+'\n'+json.dumps(dict(audit=dict(anchors=1)))+'\n','utf8')
        return paired_forks(p,holdout)
    assert trial()['gain']==[10.,10.,0.]
    sample['step']=4
    with pytest.raises(ValueError,match='错位'):
        trial()


def test_lab_escapes_embedded_data():
    assert '</script><img' not in render(dict(cards=['</script><img src=x>']))


def test_continuation_hides_opponent_draws():
    events = [dict(type='tsumo',actor=2,pai='3s'),dict(type='dahai',actor=2,pai='1p',tsumogiri=False),
              dict(type='tsumo',actor=3,pai='5pr'),dict(type='reach',actor=3),
              dict(type='dahai',actor=3,pai='9s',tsumogiri=False),
              dict(type='tsumo',actor=0,pai='N'),dict(type='hora',actor=0,target=0)]
    later = public_continuation(events,0,0)
    assert [action for _, action in later['log']] == ['手切 1筒','宣告立直','手切 9索','摸入 北']
    assert later['end'] == '自家自摸'
    step=public_continuation(events,0,0,3)
    assert step['log']==later['log'][:1] and step['end']=='进入下一次选择'
    with pytest.raises(ValueError,match='结算'):
        public_continuation(events,0,0,len(events))
    with pytest.raises(ValueError,match='结算'):
        public_continuation(events[:-1],0,0)


def test_paired_brier_clusters_by_game(monkeypatch):
    import konten_report as report
    monkeypatch.setattr(report,'load',lambda:{'safe':dict(context=[1.],seat={'A':0.},slope=1.)})
    row = dict(k='safe',game='first',name='A',x=[1],gap=0,human=1)
    base={'safe':dict(context=[0.],slope=1.)}
    context={'safe':dict(context=[1.],slope=1.)}
    loss, bounds = calibration(dict(data=[row]*50+[dict(row,game='second')]),base,context)
    assert loss['safe'][0]==51 and bounds['safe'][0]==2
    assert bounds['safe'][1] == pytest.approx(bounds['safe'][2])
    assert bounds['safe'][1] < 0
    assert bounds['safe'][3:]==[0,0]


def test_controls_are_fit_on_training_data_with_excluded_columns_zeroed():
    rows=[]
    for kind in study.KINDS:
        for i in range(60):
            rows.append(dict(game='240105-a',name=study.SEATS[i%3],k=kind,gap=.3 if i<30 else -.3,
                             human=int(i<24 or i>=52),x=[1,int(i<12)]))
    table=dict(year=2024,data=rows)
    gap,context=(fit_model(table,level=z) for z in ('gap','context'))
    for k in study.KINDS:
        assert gap[k]['context'][0] and gap[k]['context'][1]==0
        assert context[k]['context'][1]
        assert not any(gap[k]['seat'].values()) and not any(context[k]['seat'].values())
    with pytest.raises(ValueError,match='未知'):
        fit_model(table,level='unknown')


def test_independent_replication_requires_a_complete_new_block_and_same_fit():
    a=dict(first=13,last=15,seeds=3,fit='A')
    b=dict(a,first=16,last=18)
    assert replication(a,b)==b
    for changes in [dict(first=15,last=17),dict(fit='B'),dict(seeds=2),dict(last=20)]:
        with pytest.raises(ValueError):
            replication(a,dict(b,**changes))


def test_river_marks_follow_called_discard_and_sticks():
    events=[dict(type='start_kyoku',kyotaku=1),dict(type='tsumo',actor=2,pai='?'),
            dict(type='reach',actor=2),dict(type='dahai',actor=2,pai='4s',tsumogiri=True)]
    assert public_marks(events,[[],[],['4s'],[]])==dict(marks=[[],[],[3],[]],left=69,sticks=1)
    events.extend([dict(type='reach_accepted',actor=2),dict(type='chi',target=2,actor=3,pai='4s'),
                   dict(type='dahai',actor=3,pai='P',tsumogiri=False)])
    assert public_marks(events,[[],[],[],['5z']])==dict(marks=[[],[],[],[0]],left=69,sticks=2)


def test_transitions_and_followup_not_crossing_hands(monkeypatch):
    r=dict(game='a',hand=1,step=7,k='safe',human=1)
    table=dict(data=[dict(r,step=1,hand=2),dict(r,step=8,human=0),dict(r,step=9),r])
    assert transitions(table)['safe']==[[0,0],[1,0]]
    monkeypatch.setattr('konten_report.card_view',lambda v:v.copy())
    v=dict(r,kind='safe')
    deck=[v,v.copy(),dict(v,hand=2,step=1)]
    bank=followups(table,deck)
    assert len(bank)==1 and bank[0]['step']==8
    assert deck[0]['follow']==deck[1]['follow']==0 and 'follow' not in deck[2]


def test_final_paired_controls_require_the_same_seed_and_outcome(tmp_path):
    def write(styles,seed=56,points=0):
        file=tmp_path/(styles[0]+'.jsonl')
        rows=[dict(seed=seed,hands=8,seats=[dict(name=n,rank=i+1,net=points) for i,n in enumerate(plan)])
              for _,_,plan in layouts(seed,styles)]
        file.write_text(json.dumps(dict(games=rows))+'\n','utf8')
        return [file]
    first=write(STYLES)
    summary=trial_pairs(first,write(CASES))
    assert summary['gain']==[0.]*5 and summary['pooled']==[0.]*3
    assert summary['pooledBounds']==[[0.]*3]*2
    for second in [dict(seed=57),dict(points=15)]:
        with pytest.raises(ValueError,match='不同'):
            trial_pairs(first,write(CASES,**second))


def test_pooled_trials_weigh_by_hands_and_exclude_mixed_tables(tmp_path):
    def produce(styles, multiple):
        path=tmp_path/(styles[0]+'.jsonl')
        games=[]
        for seed,_,plan in layouts(72,styles):
            single=plan.count('raw')==3
            score=multiple*100 if single else (5000 if 'raw' in plan and plan.count('raw')==1 else 0)
            who=next((i for i,n in enumerate(plan) if n!='raw'),0)
            seats=[dict(name=n,rank=i+1,net=(score if i==who else -score if i==(who+1)%4 else 0),
                        styleChanges=int(i==who and score!=0),change=int(i==who and score!=0))
                   for i,n in enumerate(plan)]
            games.append(dict(seed=seed,hands=(8+2*styles.index(plan[who]) if single else 8),seats=seats))
        path.write_text(json.dumps(dict(games=games))+'\n','utf8')
        return [path]
    result=trial_pairs(produce(STYLES,1),produce(CASES,3))
    assert result['pooled']==[10,30,20]
    assert result['pooledBounds']==[[10,30,20]]*2


def test_case_pair_requires_exact_continuation(tmp_path):
    r=dict(game='a',hand=1,step=7,k='safe',name='A',action=0,human=1,yes=0,no=1)
    first=tmp_path/'base.jsonl'
    second=tmp_path/'context.jsonl'
    row=dict(game='a',hand=1,step=7,kind='safe',name='A',changed=True,
             actions=dict(human=[0],base=[1],style=[0]),diff=[[-100,0]])
    def save(path,record):
        path.write_text(json.dumps(record)+'\n'+json.dumps(dict(audit=dict(anchors=1)))+'\n','utf8')
    save(first,row)
    save(second,dict(row,contextual=True))
    assert cases_audit(first,second,None,dict(data=[r]))[0]['choices']['safe']==[1,1,0,1,1]
    save(second,dict(row,contextual=True,diff=[[-200,0]]))
    with pytest.raises(ValueError,match='原生续打'):
        cases_audit(first,second,None,dict(data=[r]))


def test_dama_without_yaku_and_called_discard_still_counts_for_furiten():
    hand=['2m','3m','4m','8m','0p','6p','7p','3s','3s','0s','6s','7s','7s','9s']
    example=dict(kind='reach',seat=3,oya=2,wind='S',answer=37,declaration='8m',tiles=hand,
                 dora=['5p'],rivers=[[],[],[],[]],melds=[[['7s','8s','9s']],[],[],[]],
                 eff={'8m':[0,3,[['8s',3]]]})
    assert ron_examples(example,[])[0]==dict(discard='8m',blocked=[],scores=[['8s',3,None,8000]])
    events=[dict(type='dahai',actor=3,pai='8s'),dict(type='chi',actor=0,target=3,pai='8s')]
    assert ron_examples(example,events)[0]['blocked']==['8s']


def test_closed_menzen_scores_against_independent_mahjong_library():
    from mahjong.hand_calculating.hand import HandCalculator
    from mahjong.hand_calculating.hand_config import HandConfig, OptionalRules
    page=Path(__file__).resolve().parent/'dev'/'konten-lab.html'
    if not page.exists():
        pytest.skip('尚未生成实战题库')
    bank=json.loads(re.search('id="payload">(.*?)</script>',page.read_text('utf8')).group(1))
    solver=HandCalculator()
    for group in [bank['cards'],bank.get('core',[]),bank.get('advanced',[]),bank.get('examples',[]),bank.get('linked',[]),
                  *bank.get('episodes',[])]:
        for v in group:
            if not v.get('ron'):
                continue
            assert v['kind']=='reach' and not v['melds'][v['seat']]
            pool=defaultdict(list)
            for n in range(136):
                pool[code(n)].append(n)
            hand=[pool[t].pop() for t in v['tiles']]
            dora=[pool[t].pop() for t in v['dora']]
            for ex in v['ron']:
                rest=hand.copy()
                rest.remove(next(i for i in rest if code(i)==ex['discard']))
                for t,number,*scores in ex['scores']:
                    assert number>0
                    win=pool[t][0]
                    for i,expected in enumerate(scores):
                        cfg=HandConfig(is_riichi=bool(i),player_wind=27+(v['seat']-v['oya'])%4,
                                       round_wind=27+'ESWN'.index(v['wind']),
                                       options=OptionalRules(has_aka_dora=True))
                        result=solver.estimate_hand_value([*rest,win],win,dora_indicators=dora,config=cfg)
                        assert result.error in (None,'no_yaku')
                        assert (result.cost['main'] if result.cost else None)==expected


def test_local_study_bank_with_independent_shanten():
    from mahjong.shanten import Shanten
    page=Path(__file__).resolve().parent/'dev'/'konten-lab.html'
    if not page.exists():
        pytest.skip('未生成本地实战练习题')
    payload=re.search('id="payload">(.*?)</script>',page.read_text('utf8')).group(1)
    bank=json.loads(payload)
    solver=Shanten()
    # 使用另一套实现逐个复算，避免验证程序与训练程序共享相同的向听错误。
    walk=[v for group in bank.get('episodes',[]) for v in group]
    for v in [*bank['cards'],*bank.get('advanced',[]),*bank.get('core',[]),*bank.get('examples',[]),*bank.get('linked',[]),*walk]:
        exposed=[t for groups in v['melds'] for group in groups for t in group]
        seen=Counter(index(t) for t in [*v['tiles'],*v['dora'],*sum(v['rivers'],[]),*exposed])
        assert max(seen.values())<=4
        assert len(v['tiles'])+3*len(v['melds'][v['seat']])==(13 if v['kind']=='call' else 14)
        if 'marks' in v:
            assert sum(v['scores'])+1000*v['sticks']==100000
            assert 0<=v['left']<=69
            assert list(map(len,v['marks']))==list(map(len,v['rivers']))
        c=[sum(index(t)==i for t in v['tiles']) for i in range(34)]
        assert solver.calculate_shanten(c)==v['depth']
        for t,(s,n,options) in v.get('eff',{}).items():
            c[index(t)]-=1
            assert solver.calculate_shanten(c)==s
            draws={}
            for i in range(34):
                if seen[i]>=4:
                    continue
                c[i]+=1
                if solver.calculate_shanten(c)<s:
                    draws[TILES[i]]=4-seen[i]
                c[i]-=1
            assert draws==dict(options)
            assert n==sum(draws.values())
            c[index(t)]+=1


def test_offscreen_options_and_local_link(monkeypatch,tmp_path):
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    from PySide6.QtWidgets import QApplication
    import studio
    app = QApplication.instance() or QApplication([])
    lab = tmp_path/'deck.html'
    lab.write_text('<title>实战</title>','utf8')
    seen=[]
    monkeypatch.setattr(studio,'STUDY_REPORT',lab)
    monkeypatch.setattr(studio,'QDesktopServices',NS(openUrl=lambda url:seen.append(url.toLocalFile()) or True))
    w=studio.Practice()
    assert w.level.currentIndex()==0 and w.level.itemText(4)=='四麻 · 混合牌风陪练'
    w.level.setCurrentIndex(studio.STUDY_OPPONENTS)
    assert 'マーク2' in w.opponents.text() and not w.study_btn.isHidden()
    w.study_btn.click()
    assert len(seen)==1 and Path(seen[0])==lab
    w.length.setCurrentIndex(3)
    w.new()
    w.show_opponents()
    assert '标准难度' in w.opponents.text()
    w.timer.stop()
    w.deleteLater()
    app.processEvents()
