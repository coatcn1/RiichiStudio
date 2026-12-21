"""公共样本时序、固定宣言牌、结果校验与统计分组。"""
from collections import Counter
from datetime import date

import numpy as np
import pytest

from engine import Game, visible
import konten_exam as exam
from konten_history import complete,labels,select
from konten_evidence import calibration,score_row,outcome_band


def test_rank_windows_and_one_table_per_day():
    candidates = dict(labels({'test':(12,date(2021,5,25))},2021))
    assert candidates['test','210424']['before']
    assert ('test','210425') not in candidates and ('test','210525') not in candidates
    assert ('test','210526') not in candidates
    assert not candidates['test','210527']['before']
    assert ('test','210824') in candidates and ('test','210825') not in candidates
    assert not dict(labels({'test':(12,date(2021,5,25))},2022))
    rows = [dict(game=str(i),date=f'2106{1+i//2:02d}',ordinal=10) for i in range(20)]
    chosen = select(rows)
    assert len(chosen)==4 and len({r['date'] for r in chosen.values()})==4
    assert chosen==select(rows[::-1])
    with pytest.raises(ValueError,match='重复'):
        select([rows[0],rows[0]])


def test_missing_settlement_excludes_whole_table():
    audit=Counter()
    start=dict(type='start_kyoku',bakaze='E',scores=[25000]*4)
    end=[dict(type='end_kyoku'),dict(type='end_game')]
    assert not complete([start,dict(type='dahai'),*end],audit)
    assert not complete([start,dict(type='ryukyoku'),*end],audit)
    assert complete([start,dict(type='hora',deltas=[-26000,26000,0,0]),*end],audit)
    assert audit==dict(missingSettlement=1,short=1)


def test_no_lookahead_and_declaration_frozen_for_both_rollouts(monkeypatch):
    monkeypatch.setattr(exam,'sample_id',lambda *args:9)
    game=Game(2)
    while not game.env.done():
        game.play()
    def from_seat(seat):
        return list(exam.positions(dict(game='local',name='testing',seat=seat),game.log[1:],Counter()))
    rec,prefix,answer=next(t for t in from_seat(0) if t[0]['action']==37)
    assert prefix[-1]['type']=='tsumo' and [e['type'] for e in answer]==['reach','dahai']
    probe=exam.Probe(rec,prefix,answer,125)
    from dev.arena_local import CPU
    first=CPU(4)
    exam.policy([probe],first)
    probe.check_view()
    plans=probe.plans()
    assert plans['human'][3:]==(answer[1]['pai'],answer[1]['tsumogiri'])
    assert plans['base'][0]==37
    for seed in (100,101):
        branch=exam.Fork(rec,prefix,seed,plans['base'])
        for _ in range(2):
            # 即使续打方把所有分数翻转，已经确定的宣言牌也不能再改。
            exam.policy([branch],lambda jobs:-first(jobs))
            assert branch.play() is None
        # 无人能响应时引擎会在同一步推进到下一家摸牌。
        reach,declaration=branch.env.mjai_log[1+len(prefix):3+len(prefix)]
        assert reach['type']=='reach' and declaration['type']=='dahai'
        assert reach['actor']==declaration['actor']==0
        assert (declaration['pai'],declaration['tsumogiri'])==plans['base'][3:]
    record,public,action = next(t for t in from_seat(1) if t[0]['k']=='meld')
    post = exam.Probe(record,public,action,9081)
    exam.policy([post],first)
    post.check_view()
    assert post.plans()['human'][0]==record['action']
    assert all(v=='?' for v in visible(public[0],1)['tehais'][0])


def test_reject_broken_pairs_and_wrong_denominators():
    i=next(j for j in range(1,128) if 8<=exam.sample_id('a',0,j)<64)
    raw=[3,12,[]]
    moves=dict(base=raw,planned=raw,style=[1,6,[]],human=[37,None,[],'3s',True])
    row=dict(game='a',hand=0,step=i,k='honor',plans=moves,diff=[[0,0,1000],[100,100,400]])
    # 分支的点差先在同一局面内聚合，改选幅度另减原策略，不能把每次重排当成新样本。
    assert score_row(row,2).tolist()==[50,50,700,650,0]
    with pytest.raises(ValueError,match='重排'):
        score_row(row,1)
    with pytest.raises(ValueError,match='宣言牌'):
        score_row(dict(row,plans=dict(moves,human=[37,None,[]])),2)
    with pytest.raises(ValueError,match='相同动作'):
        score_row(dict(row,diff=[[0,100,200],[200,200,500]]),2)
    with pytest.raises(ValueError,match='覆盖'):
        score_row(dict(row,plans=dict(moves,planned=[2,9,[]])),2)


def test_confirm_changes_use_the_original_decisions_on_new_walls(tmp_path):
    import json
    import konten_recheck as check

    i = next(j for j in range(1, 128) if 8 <= exam.sample_id('a', 0, j) < 64)
    raw = [3, 12, []]
    plans = dict(base=raw, planned=raw, style=[1, 6, []], human=raw)
    row = dict(game='a', hand=0, step=i, name='甲', k='honor', plans=plans,
               diff=[[0, 0, 300]] * check.REPEATS)
    known = {check.key(row): dict(kind='honor', name='甲', plans=plans)}
    info = dict(judge='S42', offset=check.START, repeats=check.REPEATS, checked=[96, 96],
                audit=dict(valid=1, continuations=2 * check.REPEATS))
    dest = tmp_path / check.filename('S42')

    def run(*values):
        dest.write_text(''.join(json.dumps(value) + '\n' for value in values), encoding='utf8')
        return check.verify_run(dest, 'S42', known)

    first = {exam.wall_seed(row, n) for n in range(check.START)}
    later = {exam.wall_seed(row, check.START + n) for n in range(check.REPEATS)}
    assert not first & later and len(later) == check.REPEATS
    scores, count = run(row, info)
    assert scores[check.key(row)][3] == 300 and count == 2 * check.REPEATS
    with pytest.raises(ValueError, match='重排范围'):
        run(row, dict(info, offset=0))
    with pytest.raises(ValueError, match='不完整'):
        run(info)
    with pytest.raises(ValueError, match='样本重复'):
        run(row, row, info)
    with pytest.raises(ValueError, match='首步'):
        run(dict(row, plans=dict(plans, style=raw)), info)


def test_bootstrap_by_actor_not_by_move_or_game():
    def row(name,p,game):
        return dict(cluster=name,game=game,net=np.full((2,5),p,dtype=float))
    data=[row('甲',3,'210202-a'),row('甲',3,'210301-b'),row('乙',-6,'210302-c')]
    stats=outcome_band(data)
    assert stats['clusters']==2 and stats['n']==3 and stats['games']==3
    assert stats['means'][0][2]==0 and stats['bands'][0][0][2]==-6
    assert outcome_band(data[:2])['bands'] is None
    assert outcome_band([]) is None


def test_matched_rank_check_without_duplicate_game():
    def group(game,names):
        return dict(index=[dict(game=game)],players=[
            dict(name=k,result=dict(means=[[v]*5]*2)) for k,v in names.items()])
    current=group('abc',{'a':-5,'b':0,'c':999})
    prior=group('def',{'a':-1,'b':8,'d':-999})
    result=calibration(current,prior)
    assert result['players']==2 and result['means'][1][2]==6
    with pytest.raises(ValueError,match='复用'):
        calibration(current,current)


def test_pairing_requires_matching_rollouts_and_seats(tmp_path):
    import json
    from konten_evidence import evidence,JUDGES
    meta=next(m for m in exam.sources(exam.INDEX).values() if m['date'].startswith('24'))
    game=meta['date']+'-00001111-2222-3333-4444-aabbccddeeff'
    item=dict(meta,game=game,seat=0,hands=9,deal=0,win=2,reach=1,open=3)
    i=next(n for n in range(1,150) if 8<=exam.sample_id(game,0,n)<64)
    plans=dict(base=[0,1,[]],planned=[0,1,[]],style=[0,1,[]],human=[1,4,[]])
    row=dict(game=game,name=item['name'],hand=0,step=i,k='discard',plans=plans,diff=[[-200]*3])
    audit=dict(options=4,valid=1,drawn=1,hands=9,games=1,continuations=2)
    def save(j,change=None,count=None):
        info=dict(audit=audit,tables={game:item},year=2024,repeats=1,count=count,
                  source='S42',rollout=j,checked=[98,100])
        record=dict(row,**(change or {}))
        (tmp_path/f'konten-exam-2024-{j}.jsonl').write_text(
            json.dumps(record)+'\n'+json.dumps(info)+'\n',encoding='utf8')
    for j in JUDGES:
        save(j)
    result=evidence(tmp_path,(2024,))
    assert result['games']==1 and result['continuations']==4
    assert result['groups']['all']['means'][1][2]==-200
    save(JUDGES[1],count=1)
    with pytest.raises(ValueError,match='试跑'):
        evidence(tmp_path,(2024,))
    save(JUDGES[1],dict(plans=dict(plans,human=[2,8,[]])))
    with pytest.raises(ValueError,match='改变了首步'):
        evidence(tmp_path,(2024,))


def test_real_action_text_with_red_tile():
    from konten_examples import text_action
    assert text_action([39,16,[13,21]])=='吃4万 赤五万 6万'
    assert text_action([41,122,[121,123]])=='碰北 北 北'
    assert text_action([37,None,[],'5sr',False])=='立直打赤五索'
    assert text_action([45,None,[]])=='跳过'
    assert text_action([33,135,[]])=='打中'


def test_catalog_aligns_seats_and_omits_prior_games(tmp_path,monkeypatch):
    import csv
    import konten_catalog as board
    def entry(day,seat,**more):
        return dict(date=day,game=day+'-00001111-2222-3333-4444-aabbccddeeff',seat=seat,**more)
    early=entry('200515',0,promoted='200705',ordinal=4,name='名册 004',before=True)
    after=entry('200711',2,promoted='200705',ordinal=4,name='名册 004',before=False)
    new=entry('230311',3,source='ABCDEFGHIJK',name='实况')
    events=[dict(type='start_kyoku'),dict(type='hora',actor=2,target=3),dict(type='end_kyoku')]
    monkeypatch.setattr(board,'roster',lambda path:{})
    monkeypatch.setattr(board,'inventory',lambda row:None)
    monkeypatch.setattr(board,'candidate_tables',
                        lambda p,y,n,a:[(early,events),(after,events)] if y==2020 else [])
    monkeypatch.setattr(board,'fresh',lambda p,y,a:[(new,events)] if y==2023 else [])
    data=dict(history=dict(index=[after.copy()]),earlier=dict(index=[early]),evidence=dict(index=[new.copy()]))
    result=board.catalog(tmp_path,data)
    assert result['tested']==result['all']==2 and result['old']==result['modern']==1
    with (tmp_path/'konten-games.csv').open(encoding='utf-8-sig',newline='') as f:
        head,first,second=list(csv.reader(f))
    assert first[2:9]==['2020-07-11','2020-07-05','3','是','1','1','0']
    assert second[3:9]==['','4','是','1','0','1'] and second[-1].endswith(new['source'])
    assert first[11]==after['game'] and second[11]==new['game']
    data['history']['index'][0]['seat']=1
    with pytest.raises(ValueError,match='座位'):
        board.catalog(tmp_path,data)
    data['history']['index'][0]['seat']=2
    data['earlier']['index'].append(after)
    with pytest.raises(ValueError,match='升段前'):
        board.catalog(tmp_path,data)
    new['name']='=1+1'
    with pytest.raises(ValueError,match='公式'):
        board.catalog(tmp_path,data)


def test_full_archive_statistics_are_player_weighted():
    from konten_catalog import distribution
    def game(who):
        return dict(ordinal=who,before=False,hands=10,win=who,deal=1,open=2,reach=3)
    rows=[game(i) for i in range(1,5) for _ in range(20)]
    rows.extend([game(4)]*300+[game(5)]*19)
    rows.extend([dict(game(5),before=True)]*25)
    rows.extend([dict(game(5),before=None)]*80)
    stats=distribution(rows)
    assert stats['players']==4 and stats['games']==380 and stats['hands']==3800
    assert stats['metrics']['win']==pytest.approx([.175,.25,.325])
    assert not distribution(rows,21)['metrics']


def test_room_comparison_uses_identical_opportunity_weights():
    from konten_evidence import TOPICS,cohort_gap
    def data(prefix,gap):
        return [dict(game=prefix+str(i),cluster=i,kind=k,net=np.full((2,5),v*100+gap))
                for i in range(4) for v,k in enumerate(TOPICS)]
    post=data('p',0)
    jade=data('j',7)
    res=cohort_gap(post,jade+[jade[1]]*300)
    assert res['gap']==[7,7] and res['bands']==[[7,7],[7,7]]
    assert sum(res['weights'].values())==pytest.approx(1.)
    with pytest.raises(ValueError,match='复用'):
        cohort_gap(post,post)
    with pytest.raises(ValueError,match='缺少可比'):
        cohort_gap(post,[r for r in jade if r['kind']!='call'])


def test_room_verification_omits_names_and_repeated_dates(tmp_path,monkeypatch):
    import hashlib
    import io
    import json
    import tarfile
    import zstandard
    import konten_history as sample
    monkeypatch.setattr(sample,'JADE_COUNT',2)
    monkeypatch.setattr(sample,'roster',lambda f:{})
    monkeypatch.setattr(sample,'inventory',lambda row:None)
    target=tmp_path/'konten-study-jade-2020.tar'
    with tarfile.open(target,'w') as f:
        for j,day in enumerate(['200101','200101','200102']):
            uid=f'{day}_0000000{j}_0000_0000_0000_000000000000.mjai.json.zst'
            rows=[dict(type='start_game',names=[f'private-{j}-{i}' for i in range(4)]),
                  dict(type='start_kyoku',bakaze='S'),dict(type='ryukyoku'),
                  dict(type='end_kyoku'),dict(type='end_game')]
            buf=zstandard.ZstdCompressor().compress('\n'.join(map(json.dumps,rows)).encode())
            info=tarfile.TarInfo(uid)
            info.size=len(buf)
            f.addfile(info,io.BytesIO(buf))
    monkeypatch.setattr(sample,'JADE_DIGEST',hashlib.sha256(target.read_bytes()).hexdigest())
    audit=Counter()
    result=list(sample.jade(tmp_path,audit))
    assert 'private-' not in repr(result)
    assert audit['games']==audit['days']==2
    assert {m['date'] for m,_ in result}=={'200101','200102'}


def test_previous_training_table_cannot_reenter_from_a_different_seat(tmp_path):
    import json
    from konten_evidence import check_corpora
    item=dict(game='x',seat=2)
    old=tmp_path/'konten-2024.json'
    old.write_text(json.dumps(dict(games=[item])),'utf8')
    with pytest.raises(ValueError,match='复用'):
        check_corpora(tmp_path,[dict(index=[dict(item,seat=1)])])
    valid=dict(index=[dict(item,game='y')])
    assert check_corpora(tmp_path,[valid])['total']==1
    with pytest.raises(ValueError,match='重复'):
        check_corpora(tmp_path,[valid,valid])


def test_full_reference_counts_all_choices_without_leaking_test_games(monkeypatch):
    from konten_context import summary,signature
    counts={n:Counter(n=20,yes=n) for n in (2,4,6,8)}
    counts[0]=Counter(n=19,yes=19)
    result=summary(counts)
    assert result['players']==4 and result['n']==99 and result['chosen']==39
    assert result['spread']==pytest.approx([.175,.25,.325])
    with pytest.raises(ValueError,match='重复桌'):
        signature([dict(game='a',seat=0),dict(game='a',seat=1)])
    table=Game(2)
    while not table.env.done():
        table.play()
    monkeypatch.setattr(exam,'sample_id',lambda *args:132)
    args=[dict(game='local',name='example',seat=0),table.log[1:]]
    assert not list(exam.positions(*args,Counter()))
    audit=Counter()
    records=[r for r,p,a in exam.positions(*args,audit,all_choices=True)]
    assert len(records)==audit['drawn']==audit['options'] and records
    assert {'call','honor','reach'}<={r['k'] for r in records}
    assert all((r['context'] in (0,1))==bool(r['yes']) for r in records)
    assert all(not r['control'] for r in records)


def test_all_hands_must_own_their_discards_and_red_counts():
    from konten_records import inventory
    from copy import deepcopy
    game=Game(2)
    while not game.env.done():
        game.play()
    events=deepcopy(game.log[1:])
    assert inventory(events) is None
    # 复现暗手里已经没有这张牌，其他座位仍要过很多巡才会看到第五张的旧档案。
    play=next(e for e in events if e['type']=='dahai')
    play['pai']='?'
    assert inventory(events)=='absentDiscard'
    # 同一花色的赤五在整副牌中至多一张。
    events=deepcopy(game.log[1:])
    events[1:1]=[dict(type='dora',dora_marker='5mr')]*2
    assert inventory(events)=='redCount'


def test_direct_risk_reproduces_real_ron_only_at_that_discard(monkeypatch):
    import konten_risk
    from konten_records import rounds
    from dev.arena_local import CPU
    g=Game(5)
    while not g.env.done():
        g.play()
    hand=list(rounds(g.log[1:]))[-1]
    rec,prefix,answer=list(exam.positions(dict(game='local',name='example',seat=1),
                                        g.log[1:],Counter(),all_choices=True))[-1]
    probe=exam.Probe(rec,prefix,answer,4711)
    exam.policy([probe],CPU(4))
    plans=probe.plans()
    row=dict(rec,plans=plans,cluster=1,change=plans['style']!=plans['planned'])
    tail=hand[rec['step']+1:]
    assert [e['type'] for e in tail]==['dahai','hora']
    observed=konten_risk.check(rec,prefix,tail,row)
    assert observed['actual'] and observed['verified'] and observed['moves']['human'][0]
    # 加入后续摸牌，后面的荣和不再属于这张牌。两条分支的即时规则判断不变。
    other=konten_risk.check(rec,prefix,[tail[0],dict(type='tsumo'),tail[1]],row)
    assert not other['actual'] and other['moves']==observed['moves']
    with pytest.raises(ValueError,match='归档'):
        konten_risk.check(rec,prefix,[dict(tail[0],pai='?')],row)
    monkeypatch.setattr(konten_risk,'_independent',lambda *a:(set(),False))
    mismatch=konten_risk.check(rec,prefix,tail,row)
    assert mismatch['missed'] and not mismatch['verified']
    result=konten_risk.results([observed,mismatch,dict(other,cluster=2,threat=True)])
    assert result['all']['n']==2 and result['excluded']==1
    assert result['threat']['n']==1 and result['threat']['bands'] is None
    assert result['all']['total']['style']['ron']==2
    assert result['all']['bands']==[[0.,0.],[0.,0.]]


def test_equal_players_and_equal_decisions_are_different_estimands():
    from konten_direct import aggregate
    from konten_risk import results
    def table(name,n,unsafe):
        options={k:(k=='style' and unsafe,False) for k in exam.NAMES}
        record=dict(cluster=name,moves=options,verified=True,missed=False,actual=False,
                    threat=not unsafe,change=unsafe)
        return dict(name=name,risk=results([record]*n))
    rows=[table('甲',10,True),table('甲',10,True),table('乙',2,False),table('乙',2,False),
          table('丙',6,False)]
    data=aggregate(rows,minimum=2)
    assert data['summary']['verified']==30
    assert data['all']['weighted']['rates']['style'][0]==pytest.approx(20/30)
    assert data['all']['equal']['rates']['style'][0]==.5
    assert data['all']['equal']['people']==2 and data['all']['equal']['n']==24
    assert data['changed']['equal']['people']==1 and data['changed']['equal']['bands'] is None
    rows[0]['risk']['all']['total']['style']['new']-=1
    with pytest.raises(ValueError,match='配对'):
        aggregate(rows)
