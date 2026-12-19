"""离线验证按局日志、画面提示和模型分数。"""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from defense import practice_defense
from engine import Game
from network_session import NetworkSession
from round_log import RoundLog
from table_feed import Feed
from test_network import hand_reading,opening
from test_network_auto import table
from test_steady import start,offer


def rows(folder):
    return [[json.loads(line) for line in file.read_text(encoding='utf8').splitlines()]
            for file in sorted(folder.glob('*.jsonl'),key=lambda f:f.stem.split('_')[-1])]


def record_view(log,session,record,revision):
    session.feed.accept(dict(tab=1,page='secret_page',revision=revision,round=record))
    session.refresh()
    pos=session.states[0]
    screen=replace(hand_reading(pos),players=pos.players)
    obs=session.apply(screen)
    assert obs.netid and obs.evidence
    stream=SimpleNamespace(log_id='test',auto=False,dynamic=True)
    for _ in range(15):
        log.view(stream,obs,obs,'手动出牌')
    return obs,stream


def test_join_pon_and_new_round(tmp_path):
    log=RoundLog(tmp_path)
    feed=Feed(log)
    session=NetworkSession(feed,dynamic=True,trace=True)
    rec=offer()
    rec['room']['username']='secret_account'
    rec['actions'][0]['hands'].append(['secret_hand']*13)
    rec['actions'][2]['private']='secret_draw'
    obs,stream=record_view(log,session,rec,1)
    log.view(stream,obs,replace(obs,advice='正在核对'),'暂停','暂停')
    ended=dict(rec,ended=True,actions=rec['actions']+[dict(name='End',reason='NoTile')])
    for _ in range(4):
        feed.accept(dict(tab=1,page='secret_page',revision=2,round=ended))
    new=start('19m1369p1145s257z8p','1p',2)
    new['actions'][0].update(dealer=1,ops=[dict(seat=1,types=[1])])
    new['room']['bots']=[True,False,True]
    record_view(log,session,new,3)
    log.close()
    assert not log.error
    first,second=rows(tmp_path)
    assert [r['事件'] for r in first]==['牌桌']*4+['建议','暂停','结算']
    assert first[0]['补录'] and first[3]['弃牌']=='5z'
    assert first[4]['牌河']['下家']==['5z'] and '三元牌' in first[4]['依据']['动作依据']
    assert first[5]['浮层提示']!=first[5]['建议']
    assert first[-1]['结果']=='荒牌流局'
    assert second[0]['局名']=='东2局' and not any(second[0]['牌河'].values())
    evidence=second[1]['依据']
    assert evidence['开局修正']['6p']<0 and second[1]['建议弃牌'] in ('1m','9m')
    assert {row['打'] for row in evidence['弃牌比较']}==set(second[1]['手牌'])
    assert 'secret_' not in str(first+second)


def test_mortal_and_replay_and_visual(tmp_path):
    log=RoundLog(tmp_path)
    session=NetworkSession(Feed(log),trace=True)
    obs,stream=record_view(log,session,table([1])[1],1)
    assert obs.evidence['合法动作分数'][0][0]==obs.evidence['模型首选']
    rec=dict(mode='replay',serial=9,actions=[opening(4),dict(name='End'),opening(6)])
    session.feed.accept(dict(tab=1,page='secret_page',revision=2,round=rec))
    session.refresh()
    for p in session.states:
        if p.seat==0:
            view=session.recommend(hand_reading(p),p)
            log.view(stream,view,view,'牌谱')
    for num in (1,1,2):
        visual=replace(obs,source='',netid=(),round_id=num)
        log.view(stream,visual,visual,'视觉')
    log.close()
    assert not log.error
    actual=rows(tmp_path)
    assert [len(x) for x in actual]==[2,1,1,1,1]
    assert sorted(actual[1][0]['手牌'])==sorted(rec['actions'][0]['hands'][0])
    assert actual[-1][0]['局名']=='视觉第2局'


@pytest.mark.parametrize('mode',[0,3])
def test_practice_log(tmp_path,mode):
    log=RoundLog(tmp_path)
    g=Game(3,mode)
    test=SimpleNamespace(log_id='test',mode=SimpleNamespace(currentText=lambda:'练习'),game=g)
    test.round_plan={'目标':'优先速和','名次':1}
    while not g.env.done():
        g.personalize()
        test.board=SimpleNamespace(defense=practice_defense(g),dynamic=False)
        key=log.practice(test)
        log.played(key,g,g.play())
    log.close()
    assert not log.error
    history,=rows(tmp_path)
    assert history[0]['候选分数'] and history[-1]['事件']=='结算'
    assert history[0]['本局目标']==test.round_plan
    assert sum(r['事件']=='实际操作' for r in history)==sum('0' in a for a in g.history)


def test_log_disabled_and_io_failure(tmp_path):
    log=RoundLog(tmp_path,False)
    rec=offer()
    log.network(('test',1),rec)
    log.close()
    assert not rows(tmp_path)
    bad=tmp_path/'file'
    bad.write_text('existing')
    log=RoundLog(bad)
    log.network(('test',1),rec)
    log.close()
    assert '写入失败' in log.error and bad.read_text()=='existing'


def test_fast_replay_does_not_lose_changes(tmp_path):
    log=RoundLog(tmp_path)
    session=NetworkSession(Feed(log),trace=True)
    obs,stream=record_view(log,session,offer(),1)
    for i in range(1200):
        raw=replace(obs,advice='短暂漏识别' if i%2 else obs.advice)
        log.view(stream,raw,obs,str(i))
    log.close()
    assert not log.error
    history,=rows(tmp_path)
    assert [r['状态'] for r in history[-1200:]]==list(map(str,range(1200)))
    assert history[-1]['浮层提示']==obs.advice and history[-1]['浮层依据']==history[4]['依据']
