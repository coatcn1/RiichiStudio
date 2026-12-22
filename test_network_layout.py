"""只使用内存牌局和模拟窗口，不启动浏览器或发送系统输入。"""
from dataclasses import replace
from types import SimpleNamespace
from threading import Event

import pytest

import live_window
from live_decision import Decisions
from live_window import Live,Stream
from network_layout import table_area,project,followup
from network_auto import NetworkGate,Plan
from overlay_hints import MAIN,PASS
from table_feed import Feed
from test_model_update import three
from test_network_auto import table


def snapshot(record):
    feed=Feed()
    feed.accept(dict(tab=7,page='page',revision=1,round=record))
    worker=Decisions(feed)
    worker.update()
    return worker


@pytest.mark.parametrize('record',[three(),table([1])[1]])
def test_real_room_and_slots(record):
    count=len(record['actions'][0]['scores'])
    record['room']=dict(ranked=True,bots=[False]*count,players=count)
    worker=snapshot(record)
    snap=worker.current
    view=table_area((0,0,2550,1275))
    assert view==(142,0,2409,1275)
    assert table_area((10,80,1290,900))==(10,130,1290,850)
    obs=project(snap.answer,snap.position,(2550,1275),view,False)
    assert obs.players==count and obs.plan and not obs.blocked
    assert abs(obs.cards[0]['quad'][0]*2267/1920+142-404)<2
    assert abs(obs.cards[-1]['quad'][0]*2267/1920+142-1896)<3
    assert obs.cards[obs.target]['name']==obs.plan.tile
    assert 'quad' not in snap.answer.cards[0]
    assert obs.stamp is None


def test_network_only_never_opens_capture(monkeypatch):
    stream=Stream(None,network=True,auto=True,reconnect=True)
    monkeypatch.setattr(Feed,'start',lambda self:stream.stop())
    monkeypatch.setattr(live_window,'WindowsCapture',lambda **kw:pytest.fail('不允许截图'))
    monkeypatch.setattr(live_window,'Analyzer',lambda *args:pytest.fail('不允许视觉识别'))
    stream.run()
    assert not stream.error and not stream.latest and not stream.capture_id


def test_live_base_style_switch_is_passed_to_decisions(monkeypatch):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(live_window.win,'windows',lambda:[])
    monkeypatch.setattr(Stream,'start',lambda self:None)
    ui=Live()
    try:
        assert not ui.base_style.isChecked()
        target=SimpleNamespace(valid=lambda:True,exists=lambda:True,active=lambda:True,
                               rect=lambda size:(0,0,*size),has_split=lambda:False,
                               page_geometry=lambda:((0,0,1920,1080),(0,0,1920,1080)))
        ui.list.addItem('模拟窗口',target)
        ui.list.setCurrentIndex(0)
        ui.base_style.setChecked(True)
        ui.toggle()
        ui.timer.stop()
        stream=ui.worker
        assert stream.base_style and stream.decisions.session.base_style
        assert not ui.base_style.isEnabled()
        ui.stop()
        ui.finished()
    finally:
        ui.timer.stop()
        ui.shutdown()
        app.processEvents()


@pytest.mark.parametrize('fallback',[False,True])
def test_disconnect_status_and_recovery(monkeypatch,fallback):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(live_window.win,'windows',lambda:[])
    monkeypatch.setattr(Stream,'start',lambda self:None)
    monkeypatch.setattr(live_window,'send_action',lambda *a:pytest.fail('不能点击'))
    ui=Live()
    assert ui.source.currentIndex()==0
    ui.source.setCurrentIndex(int(fallback))
    target=SimpleNamespace(valid=lambda:True,exists=lambda:True,active=lambda:True,
                           page_geometry=lambda:((0,0,1920,1080),(0,0,1920,1080)))
    ui.list.addItem('模拟窗口',target)
    ui.list.setCurrentIndex(0)
    def display(obs,rect,note,behind):
        ui.overlay.reading=obs
        ui.overlay.note=note
        return True
    monkeypatch.setattr(ui.overlay,'display',display)
    ui.toggle()
    ui.timer.stop()
    s=ui.worker
    ui.tick()
    assert not s.visual_kind and not ui.overlay.reading
    ui.wait_since-=2
    ui.tick()
    assert bool(s.visual_kind)==fallback
    assert ('网络不可用' if fallback else '扩展心跳') in ui.overlay.reading.advice
    assert not ui.overlay.reading.cards and not ui.overlay.reading.plan
    s.feed.accept(dict(page='p',tab=1,revision=0,protocol=3,round=None))
    ui.tick()
    assert not s.visual_kind and s.visual_since is None and '等待牌局' in ui.state.text()
    s.feed.accept(dict(page='p',tab=1,revision=1,protocol=3,round=three()))
    s.decisions.update()
    ui.tick()
    assert ui.overlay.reading.blocked=='开局理牌中' and not ui.overlay.reading.cards
    assert ui.overlay.reading.advice==s.decisions.current.answer.advice
    s.decisions.current=replace(s.decisions.current,started=s.decisions.current.started-1.1)
    ui.tick()
    assert ui.overlay.reading.netid and ui.overlay.reading.cards and ui.overlay.reading.risks
    active=ui.overlay.reading
    ui.ready(None,0)
    ui.waiting('延迟到达的视觉信号')
    assert ui.overlay.reading is active
    s.feed.tabs.clear()
    ui.tick()
    assert bool(s.visual_kind)==fallback and not ui.overlay.reading.cards
    ui.stop()
    ui.finished()
    ui.shutdown()
    app.processEvents()


@pytest.mark.parametrize('source,prior_hidden',[(0,False),(1,True),(2,False)])
def test_replay_visibility_keeps_recognition_and_restores_live(monkeypatch,source,prior_hidden):
    from PySide6.QtWidgets import QApplication
    from test_network import opening,hand_reading
    from network_session import NetworkSession
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(live_window.win,'windows',lambda:[])
    monkeypatch.setattr(Stream,'start',lambda self:None)
    monkeypatch.setattr(live_window,'fingerprint',lambda *a:None)
    monkeypatch.setattr(live_window,'same_hand',lambda *a:True)
    ui=Live()
    ui.source.setCurrentIndex(source)
    ui.mode.setCurrentIndex(1)
    monkeypatch.setattr(ui,'advance_click',lambda *a:pytest.fail('复盘禁止投递'))
    target=SimpleNamespace(valid=lambda:True,exists=lambda:True,active=lambda:True,hwnd=7,
                           rect=lambda size:(0,0,*size),has_split=lambda:False,
                           page_geometry=lambda:((0,0,1920,1080),(0,0,1920,1080)))
    ui.list.addItem('模拟窗口',target)
    ui.list.setCurrentIndex(0)
    visible=[]
    def display(obs,rect,note,behind):
        ui.overlay.reading=obs
        ui.overlay.note=note
        if not ui.overlay.muted:
            visible.append(obs)
        return True
    monkeypatch.setattr(ui.overlay,'display',display)
    ui.toggle()
    ui.timer.stop()
    s=ui.worker
    record=dict(mode='replay',serial=9,actions=[opening(4),dict(name='End'),opening(6)])
    def publish(revision,r):
        s.feed.accept(dict(tab=1,page='p',revision=revision,protocol=3,round=r))
        ui.tick()
    def frame(pos):
        obs=session.apply(hand_reading(pos))
        stamp=max(live_window.monotonic(),ui.last_stamp+.1)
        s.latest=(stamp,SimpleNamespace(shape=(1080,1920,4)))
        ui.ready(obs,stamp)
        return obs
    try:
        if prior_hidden:
            ui.toggle_marks()
        publish(1,record)
        if source==0:
            assert s.visual_since is None and not s.replay_capture and not visible
            assert not ui.review_now.isHidden()
            return
        assert s.visual_kind==live_window.REPLAY_NOTE and s.visual_since is not None
        assert ui.overlay.muted and s.marks_hidden and '显示牌谱标注' in ui.hide_marks.text()
        session=NetworkSession(s.feed,decisions=s.decisions)
        session.refresh()
        first,second=[p for p in session.states if p.seat==0]
        obs=frame(first)
        assert not visible and ui.count==1 and ui.state.text()==obs.advice and ui.replay_view
        assert 'Mortal' in obs.source and obs.blocked=='牌谱仅供复盘'
        ui.shortcut(live_window.TOGGLE)
        frame(second)
        ui.tick()
        assert not s.marks_hidden and visible[-1].netid[1]==second.group
        frame(first)
        assert visible[-1].netid[1]==first.group
        ui.hide_marks.click()
        count=len(visible)
        frame(second)
        assert len(visible)==count and ui.count==4
        ui.toggle_marks()
        s.feed.tabs.clear()
        ui.tick()
        publish(1,record)
        assert not ui.overlay.muted
        target.has_split=lambda:True
        ui.tick()
        assert s.visual_since is None and '单栏' in ui.state.text()
        target.has_split=lambda:False
        publish(2,dict(record,serial=10))
        assert ui.overlay.muted and ui.replay_view is None
        ui.toggle_marks()
        publish(3,three())
        assert ui.overlay.muted==prior_hidden and s.marks_hidden==prior_hidden
        assert s.visual_since is None and ui.replay_key is None
        ui.ready(obs,live_window.monotonic())
        assert ui.count==4
    finally:
        ui.stop()
        ui.finished()
        ui.shutdown()
        app.processEvents()


@pytest.mark.parametrize('source,players',[(2,4),(1,3),(1,4),(0,4)])
def test_watch_current_view_is_read_only(monkeypatch,source,players):
    from PySide6.QtWidgets import QApplication
    from live_logic import Reading
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    monkeypatch.setattr(live_window.win,'windows',lambda:[])
    monkeypatch.setattr(Stream,'start',lambda self:None)
    monkeypatch.setattr(live_window,'fingerprint',lambda *a:None)
    monkeypatch.setattr(live_window,'same_hand',lambda *a:True)
    ui=Live()
    ui.mode.setCurrentIndex(1)
    assert ui.source.currentText()=='仅网络 · 不截图'
    assert ui.source.itemText(ui.source.count()-1)=='牌谱与观战 · 只读'
    ui.source.setCurrentIndex(source)
    target=SimpleNamespace(valid=lambda:True,exists=lambda:True,active=lambda:True,hwnd=7,
                           rect=lambda size:(0,0,*size),has_split=lambda:False,
                           page_geometry=lambda:((0,0,1920,1080),(0,0,1920,1080)))
    ui.list.addItem('模拟窗口',target)
    ui.list.setCurrentIndex(0)
    monkeypatch.setattr(ui,'advance_click',lambda *a:pytest.fail('观战不得点击'))
    visible=[]
    def display(obs,rect,note,behind):
        ui.overlay.reading=obs
        ui.overlay.note=note
        if not ui.overlay.muted:
            visible.append(obs)
        return True
    monkeypatch.setattr(ui.overlay,'display',display)
    ui.toggle()
    ui.timer.stop()
    s=ui.worker
    def frame(river):
        stamp=max(live_window.monotonic(),ui.last_stamp+.1)
        s.latest=(stamp,SimpleNamespace(shape=(1080,1920,4)))
        obs=Reading((0,0,1920,1080),(1920,1080),[dict(name='2m',low=False)],0,
                    '打2万','',None,players,river=river,round_id=1)
        ui.ready(obs,stamp)
    try:
        if source in (0,2):
            # 复现扩展有心跳但没收到观战详情的场景，不能靠重启再碰运气。
            s.feed.accept(dict(tab=1,page='p',revision=1,protocol=3,round=None))
            ui.tick()
            if source==0:
                assert s.auto and s.visual_since is None and not ui.review_now.isHidden()
                ui.review_now.click()
                assert ui.worker is s and ui.review_now.isHidden()
            assert not s.auto and not ui.auto and not ui.mode.isEnabled()
        else:
            record=dict(mode='watch',serial=9,players=players,actions=[])
            s.feed.accept(dict(tab=1,page='p',revision=1,protocol=3,round=record))
            assert not s.feed.queue_input((('p',9),1),(0,0))
        ui.tick()
        assert s.visual_kind==live_window.WATCH_NOTE and s.visual_since and s.marks_hidden
        assert '显示观战标注' in ui.hide_marks.text()
        frame(())
        assert ui.count==1 and not visible
        ui.toggle_marks()
        river=(SimpleNamespace(seat='own',name='2m'),)
        frame(river)
        frame(river)
        assert visible[-1].blocked=='观战只读' and not visible[-1].plan
        assert sum('当前视角打出' in line for _,_,line in ui.activity.rows)==1
        if source==1:
            s.feed.accept(dict(tab=1,page='p',revision=2,protocol=3,round=None))
            ui.tick()
            assert not s.visual_kind and ui.replay_key is None
        else:
            s.feed.accept(dict(tab=1,page='p',revision=2,protocol=3,round=None))
            ui.tick()
            assert not s.marks_hidden and s.visual_kind==live_window.WATCH_NOTE
            s.feed.accept(dict(tab=1,page='p',revision=3,protocol=3,round=dict(
                mode='watch',serial=10,players=players,actions=[])))
            ui.tick()
            assert not s.marks_hidden and s.watch_players==players
            assert not s.auto and not ui.auto
    finally:
        ui.stop()
        ui.finished()
        ui.shutdown()
        app.processEvents()


def test_decision_only_notifies_once_per_update():
    feed=Feed()
    worker=Decisions(feed)
    updates=[]
    worker.on_ready=lambda:updates.append(worker.current.version)
    for rev in (1,1,2):
        feed.accept(dict(page='p',tab=1,revision=rev,round=three()))
        worker.update()
    assert [v[1] for v in updates]==[1,2]


@pytest.mark.parametrize('record',[three(),table([1])[1]])
def test_shanten_survives_strategy_and_waiting(record):
    from defense import network_defense
    from network_session import hand_progress
    from placement import brief
    from copy import deepcopy
    record=deepcopy(record)
    for waiting in (False,True):
        if waiting:
            record['actions'][-1]['ops']=[]
        snap=snapshot(record).current
        d=network_defense(snap.position)
        label=hand_progress(d,snap.position.options,snap.position.names,snap.answer.target)
        assert label in snap.answer.advice and ('向听' in label or '听牌' in label)
        assert hand_progress(replace(d,depth=0),(),(),None)=='已听牌'
        assert hand_progress(d,(9,),(),None)=='可和牌'
    assert brief({'剩余常规局':2,'目标':'均衡','任意荣和升位档':None})=='余2局 · 兼顾速度和打点'


@pytest.mark.parametrize('record',[three(),table([1])[1]])
def test_network_draw_count_tracks_actual_discard_and_wait(record):
    from analysis_board import efficiency
    from sanma_policy import public_tiles
    from copy import deepcopy
    record=deepcopy(record)
    snap=snapshot(record).current
    p=snap.position
    tile=snap.answer.plan.tile
    move=next(m for m in efficiency(p.names,public_tiles(p),p.players) if m[0]==tile)
    expected=f'进张≤{move[2]}张' if move[1] else f'待牌未见{move[2]}张'
    assert expected in snap.answer.advice and '最多' not in snap.answer.advice
    record['actions'].append(dict(name='DiscardTile',actor=p.seat,tile=tile,drawn=tile==p.drawn))
    waiting=snapshot(record).current.answer
    assert not waiting.plan and waiting.target is None
    assert (expected if move[1] else f'未见{move[2]}张') in waiting.advice


def test_network_draw_note_counts_only_unseen_waits():
    from analysis_board import parse
    from network_session import draw_note
    p,_=table([1])
    p=replace(p,hand=tuple(parse('123456789p46s11z')),drawn='5s',doras=('0s',),
              rivers=((),('5s',),(),()))
    evidence={}
    assert draw_note(p,'5s',evidence)=='待牌未见1张'
    assert evidence['进张']==[('5s',1)]
    assert draw_note(replace(p,melds=((),(),(('5s','5s','5s'),),())),'5s')==''


def test_first_thirteen_tiles_do_not_imply_broken_network():
    record=three()
    first=record['actions'][0]
    first['hands'][0]=first['hands'][0][:13]
    first['ops']=[]
    record.update(room=None,actions=[first])
    snap=snapshot(record).current
    assert not snap.answer and snap.error=='等待本家座位'


def test_riichi_skip_and_multiple_no_guess():
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,options=(1,7))
    for op in (1,7):
        plan=Plan(op,pos.options,pos.drawn)
        obs=project(replace(snap.answer,plan=plan),pos,(1920,1080),(0,0,1920,1080),False)
        assert project(replace(snap.answer,plan=replace(plan,multiple=True)),pos,
                       (1920,1080),(0,0,1920,1080),False).blocked
        if op==1:
            assert obs.button is None and not any(h.best or h.box==PASS for h in obs.hints)
            continue
        assert obs.button==MAIN
        gate=NetworkGate(0,0)
        gate.clicked(obs,1)
        assert followup(obs,gate,1.2).blocked
        assert followup(obs,gate,1.6).blocked
        second=followup(obs,gate,1.6,True)
        assert second.button is None and second.plan.phase=='second'
        assert second.cards[second.target]['name']==pos.drawn and second.target==obs.target
        assert not gate.advance(second,1.6) and gate.advance(second,1.8)
        gate.clicked(second,1.8)
        assert not gate.advance(second,2.5)


@pytest.mark.parametrize('n',[3,4])
def test_opening_sorted_separately_from_model_and_later_draw(n):
    from overlay_hints import tile_tag
    from engine import index
    from network_round import timeline
    record=table([1])[1]
    hand='1m 3m 0m 6m 7m 8m 9m 4p 5s 1z 2z 2z 7z 6s'.split()
    if n==3:
        hand='1m 3p 0p 6p 7p 8p 9p 4s 5s 1z 2z 2z 7z 6s'.split()
    record.update(room=dict(players=n,ranked=True,bots=[False]*n))
    first=record['actions'][0]
    first.update(dealer=1,hands=[hand],doras=['2p'],ops=[dict(seat=1,types=[1])],
                 scores=[34300,27300,25000,13400] if n==4 else [35000]*3)
    snap=snapshot(record).current
    pos=snap.position
    assert pos.drawn=='6s' and pos.names[-2]=='7z'
    if n==4:
        assert snap.answer.plan.tile=='7z'
    answer=replace(snap.answer,plan=Plan(1,(1,),'7z'),target=12)
    view=table_area((0,0,2550,1275))
    def render(t):
        return project(answer,pos,(2550,1275),view,True,t)
    early=render(.99)
    assert not early.cards and not early.risks and not early.plan and early.target is None
    assert not NetworkGate(0,0).advance(early,1)
    ready=render(1.)
    assert [c['name'] for c in ready.cards]==sorted(hand,key=index)
    assert [tile_tag(ready,i)[0] for i in range(9,14)]==['6索','东','南','南','打中']
    assert ready.target==13 and 1895<ready.center()[0]<2002
    assert ready.risks[9]==answer.risks[13] and ready.risks[13]==answer.risks[12]
    assert answer.target==12 and [c['name'] for c in answer.cards]==hand
    actions=record['actions']+[dict(name='DiscardTile',actor=1,tile='7z',drawn=False),
                               dict(name='DealTile',actor=1,tile='1s')]
    later=timeline(dict(record,actions=actions))[0]
    from network_layout import slots
    assert list(slots(later))[-1]['name']=='1s'
    assert list(slots(later))[-2]['name']=='2z'


@pytest.mark.parametrize('ops,win,title',[((3,9),9,'荣和'),((2,9),9,'荣和'),((1,7,8),8,'自摸')])
def test_win_in_multiple_menu_is_visible_without_guessing(ops,win,title):
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,options=ops)
    obs=project(replace(snap.answer,plan=Plan(win,ops),target=None),pos,(1920,1080),(0,0,1920,1080),False)
    assert obs.button is None and title in obs.blocked
    assert len(obs.hints)==1 and obs.hints[0].best and obs.hints[0].banner
    assert title in obs.hints[0].text and '跳过' not in obs.hints[0].text
    assert not NetworkGate(0,0).advance(obs,5)


def test_fresh_heartbeat_and_expired_retry():
    snap=snapshot(table([1])[1]).current
    obs=project(snap.answer,snap.position,(1920,1080),(0,0,1920,1080),False)
    obs=replace(obs,offered_at=0,budget_ms=25000)
    gate=NetworkGate(0,0)
    gate.clicked(obs,2.46)
    assert followup(obs,gate,2.46+.79,True).plan.phase=='first'
    assert followup(obs,gate,2.46+2.7,False).plan.phase=='first'
    assert followup(obs,gate,2.46+.81,True).plan.phase=='retry'
    assert followup(replace(obs,budget_ms=5000),gate,4.8,True).plan.phase=='first'
    assert followup(replace(obs,view=(1,0,1920,1080)),gate,5.2,True).plan.phase=='first'


@pytest.mark.parametrize('op,options,allowed',[
    (0,(2,),True),(0,(3,),True),(2,(2,),True),(3,(3,),True),
    (0,(2,3),True),(0,(3,5),True),(5,(5,),False),(9,(9,),True),(8,(8,),True),(11,(11,),False)])
def test_call_retry_is_bounded_and_cannot_outlive_the_prompt(op,options,allowed):
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,options=options)
    obs=project(replace(snap.answer,plan=Plan(op,options),target=None,offered_at=0,budget_ms=25000),
                pos,(1326,1265),(6,310,1321,1050),False)
    gate=NetworkGate(0,0)
    gate.clicked(obs,3)
    retry=followup(obs,gate,3.85,True)
    assert (retry.plan.phase=='retry')==allowed
    if not allowed:
        return
    assert retry.center()==obs.center()==((894,872) if op==0 else (696,872))
    assert followup(obs,gate,3.85,False)==obs
    for change in [dict(button=None),dict(netid=('new',)),dict(cards=[]),dict(blocked='手动'),
                   dict(plan=replace(obs.plan,multiple=True)),dict(budget_ms=4500)]:
        other=replace(obs,**change)
        assert followup(other,gate,3.85,True)==other
    assert not gate.advance(retry,3.85) and gate.advance(retry,3.96)
    gate.clicked(retry,4.1)
    assert gate.first_at==3 and gate.deadline==13
    assert not gate.advance(retry,5.2) and followup(obs,gate,5.2,True)==obs
    assert followup(obs,gate,6,False)==obs
    again=followup(obs,gate,6,True)
    assert again==retry and not gate.advance(again,6) and gate.advance(again,6.1)
    assert followup(obs,gate,24.4,True)==obs
    assert gate.check(13.1)


@pytest.mark.parametrize('op',[1,7])
def test_menu_followup_retries_only_the_chosen_tile(op):
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,options=(1,7))
    obs=project(replace(snap.answer,plan=Plan(op,pos.options,pos.drawn),offered_at=0,budget_ms=25000),
                pos,(1920,1080),(0,0,1920,1080),False)
    gate=NetworkGate(0,0)
    gate.clicked(obs,2)
    second=followup(obs,gate,2.7,True)
    if op==7:
        assert second.plan.phase=='second'
        gate.clicked(second,2.7)
    else:
        assert second==obs and not gate.advance(second,2.7)
    retry=followup(obs,gate,3.6,True)
    assert retry.plan.phase=='retry' and retry.button is None and retry.center()==second.center()
    assert not gate.advance(retry,3.6) and gate.advance(retry,3.75)
    gate.clicked(retry,3.9)
    assert not gate.advance(followup(obs,gate,5,True),5)


def test_riichi_waits_for_first_dispatch_and_fresh_step():
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,options=(1,7))
    obs=project(replace(snap.answer,plan=Plan(7,pos.options,pos.drawn),offered_at=0,budget_ms=25000),
                pos,(1920,1080),(0,0,1920,1080),False)
    gate=NetworkGate(0,0)
    gate.clicked(obs,1)
    for state in ('pending','cancelled','manual','blocked','noFrame','timeout'):
        assert followup(obs,gate,2,True,canvas=(state,1.3)).blocked
    assert followup(obs,gate,2,True,canvas=('sent',1.8)).blocked
    assert followup(obs,gate,2,False,canvas=('sent',1.3)).blocked
    second=followup(obs,gate,4,True,canvas=('sent',1.3))
    assert second.plan.phase=='second' and second.target==obs.target and not second.button
    assert followup(obs,gate,24.6,True,canvas=('sent',1.3)).blocked


@pytest.mark.parametrize('suit',list('mps'))
@pytest.mark.parametrize('width',[54,93,110])
def test_five_template_points(suit,width):
    from engine import ROOT
    from five_slots import face,probes
    from PIL import Image
    for num in '05':
        name=num+suit
        im=Image.open(ROOT/'third_party'/'vision'/'templates'/(name+'.png')).convert('RGB').resize((width,round(width*1.625)))
        points=probes(dict(name=name,quad=(0,0,*im.size)))
        assert face(suit,[im.getpixel((round(x),round(y))) for x,y in points])==name
        assert not face(suit,[(200,200,200)]*len(points))


@pytest.mark.parametrize('draw,alternative,index',[('7s','1s',9),('9s','7s',10)])
def test_five_backup_replays_ordinary_draw(draw,alternative,index):
    from network_session import five_backup,draw_note
    from network_layout import use_five_backup
    from defense import network_defense
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,hand=tuple('0m 5m 6m 3p 4p 0p 8p 9p 1s 1s 7s 2z 2z'.split()),
                step=30,drawn=draw,doras=('7p',),last='DealTile')
    plan=Plan(1,(1,),'5m')
    d=network_defense(pos,all_seats=True)
    backup=five_backup(pos,plan,{},d,['5m','0m','8p',alternative])
    assert backup==alternative
    base=replace(snap.answer,netid=(snap.version,pos.group,30,pos.seat),
                 cards=[dict(name=t) for t in pos.names],plan=plan,five_backup=backup,
                 offered_at=0,budget_ms=25000)
    obs=project(base,pos,(1920,1080),(0,0,1920,1080),False)
    changed=use_five_backup(obs,pos)
    assert obs.blocked and obs.plan==plan and not changed.blocked
    assert changed.plan.tile==alternative and changed.target==index
    assert changed.advice.endswith(draw_note(pos,alternative))
    gate=NetworkGate(0,0)
    assert not gate.advance(changed,2) and gate.advance(changed,2.1)
    gate.clicked(changed,2.2)
    retry=followup(changed,gate,3.4,True)
    assert retry.plan.phase=='retry' and retry.target==index
    assert not five_backup(pos,plan,{},replace(d,locked=True),[alternative])
    assert not five_backup(pos,plan,{},d,['5m','0m','8p'])
    assert not five_backup(pos,plan,dict(ops=[dict(seat=pos.seat,types=[1],combinations=[[alternative]])]),d,[alternative])
    assert not five_backup(replace(pos,options=(1,7)),Plan(7,(1,7),'5m'),{},d,[alternative])
    assert not five_backup(replace(pos,drawn='5m'),plan,{},d,[alternative])


def test_mixed_fives_without_journal_keep_model_ranking(monkeypatch):
    from engine import TILES
    record=table([1])[1]
    record['actions'][0].update(hands=['0m 5m 6m 3p 4p 0p 8p 9p 1s 1s 7s 2z 2z 7s'.split()],doras=['7p'])
    def model(pos,scores):
        scores.extend([('打5万',.38),('打1索',-.03)])
        return TILES.index('5m')
    monkeypatch.setattr('network_session.mortal',model)
    answer=snapshot(record).current.answer
    assert answer.plan.tile=='5m' and answer.five_backup=='1s' and not answer.evidence


def test_riichi_red_five_order_from_local_round(monkeypatch):
    from five_slots import FiveSlots
    snap=snapshot(table([1])[1]).current
    pos=replace(snap.position,hand=tuple('6m 7m 6p 6p 1s 1s 3s 4s 4s 0s 5s 5s 6s'.split()),
                step=36,drawn='5m',options=(1,7),last='DealTile')
    base=replace(snap.answer,netid=(snap.version,pos.group,36,pos.seat),
                 cards=[dict(name=t) for t in pos.names],plan=Plan(7,pos.options,'5s'),
                 offered_at=0,budget_ms=25000)
    area=(0,0,1920,1080)
    obs=project(base,pos,(1920,1080),area,False)
    assert obs.blocked and '赤五' in obs.blocked
    page=(area,area,71)
    target=SimpleNamespace(active=lambda:True,has_split=lambda:False,renderer=lambda:page)
    samples=iter(['5s','5s','5s','5s','5s','0s','5s','5s','0s'])
    def pixels(*args):
        ink=(170,20,20) if next(samples)=='0s' else (20,130,65)
        return [ink]*8+[(220,220,220)]*6
    monkeypatch.setattr('five_slots.sample_points',pixels)
    check=FiveSlots()
    assert check.check(obs,target,page[:2],1).blocked
    assert check.check(obs,target,page[:2],1.2).blocked
    first=check.check(obs,target,page[:2],1.4)
    assert first.target==10 and first.cards[11]['name']=='0s' and not first.blocked and first.button==MAIN
    gate=NetworkGate(0,0)
    gate.clicked(first,2)
    second=followup(check.check(obs,target,page[:2],2.6),gate,2.6,True)
    assert not second.button and second.plan.phase=='second' and second.target==10
    assert second.cards[second.target]['name']=='5s' and obs.cards[9]['name']=='0s'
    target.has_split=lambda:True
    assert check.check(obs,target,page[:2],3).blocked


def test_live_cycle_with_mock_mouse(monkeypatch):
    record=table([1])[1]
    record['room']=None
    decisions=snapshot(record)
    feed=decisions.feed
    clock=[20.]
    monkeypatch.setattr(live_window,'monotonic',lambda:clock[0])
    monkeypatch.setattr(live_window,'NetworkGate',lambda:NetworkGate(0,0))
    monkeypatch.setattr('table_feed.time',SimpleNamespace(monotonic=lambda:clock[0]))
    decisions.current=replace(decisions.current,started=19,answer=replace(decisions.current.answer,
                              offered_at=19,budget_ms=9000))
    calls=[]
    def click(target,rect,point,verify,interrupted):
        assert verify()
        calls.append(point)
        return True
    monkeypatch.setattr(live_window.win,'click',click)
    ignore=lambda *a:None
    geo=[((10,10,1280,800),(0,80,1280,800))]
    focus=[False]
    target=SimpleNamespace(exists=lambda:True,valid=lambda:True,active=lambda:focus[0],
                           page_geometry=lambda:geo[0],hwnd=11)
    stream=SimpleNamespace(feed=feed,target=target,cancel=Event(),pure=True,suspended=False,
                           decisions=decisions,live_key=None,report=ignore,second=None)
    overlay=SimpleNamespace(reading=None,muted=False,note='',hide=ignore,
                            panel=SimpleNamespace(dragging=False,handover=SimpleNamespace(isDown=lambda:False)))
    def display(obs,rect,note,behind):
        overlay.reading=obs
        overlay.note=note
        return True
    overlay.display=display
    control=SimpleNamespace(value=lambda:0,setText=ignore,clear=ignore,isChecked=lambda:False)
    ui=SimpleNamespace(worker=stream,overlay=overlay,gate=NetworkGate(0,0),head=None,auto=True,page=None,
                       alert=None,wait_step=None,
                       activity=SimpleNamespace(network=ignore,finished_key=None,add=ignore),journal=None,
                       state=control,details=control,assessment=control,lo=control,hi=control,river=control,
                       shortcuts=SimpleNamespace(pending=lambda:False),panel_covers_target=lambda *a:False,
                       prompts=SimpleNamespace(reset=ignore))
    for name in ('network_text','network_view','clear_round','click_paused','advance_click'):
        setattr(ui,name,getattr(Live,name).__get__(ui))
    def ticks(n=20):
        for _ in range(n):
            clock[0]+=.06
            for key,(_,page,rev,data) in list(feed.tabs.items()):
                feed.accept(dict(tab=key,page=page,revision=rev,round=data))
            Live.tick(ui)
    ticks()
    assert overlay.reading and not calls
    focus[0]=True
    overlay.muted=True
    ticks()
    overlay.muted=False
    ui.auto=False
    ticks()
    assert not calls
    ui.auto=True
    ticks(4)
    geo[0]=((10,10,1920,1080),(0,0,1920,1080))
    ticks(4)
    assert not calls
    ticks(9)
    assert calls==[overlay.reading.center()]
    # 模拟投递后短暂拖动信息框。旧版会清掉点击时的网页区域，松开后误报窗口变化。
    elapsed=clock[0]-ui.gate.clicked_at
    ticks(max(0,round((.68-elapsed)/.06)))
    overlay.panel.dragging=True
    ticks(2)
    assert '移动信息框' in overlay.note and len(calls)==1
    assert ui.click_page==geo[0]
    overlay.panel.dragging=False
    ticks(24)
    assert calls==[overlay.reading.center()]*2
    ticks(45)
    assert len(calls)==3 and len(set(calls))==1
    ticks(45)
    assert len(calls)==3
    before=decisions.current.answer
    end=dict(record,ended=True,actions=record['actions']+[
        dict(name='DiscardTile',actor=0,tile=before.plan.tile),dict(name='End',reason='NoTile')])
    feed.accept(dict(tab=7,page='page',revision=2,round=end))
    decisions.update()
    ticks()
    assert not overlay.reading and not ui.gate.sent and not stream.cancel.is_set()
    feed.accept(dict(tab=7,page='page',revision=3,round=dict(three(),serial=2)))
    decisions.update()
    decisions.current=replace(decisions.current,started=clock[0],answer=replace(decisions.current.answer,
                              offered_at=clock[0],budget_ms=5000))
    ticks(40)
    assert len(calls)==3 and overlay.reading.players==3
    ticks(16)
    assert len(calls)==4
    feed.accept(dict(tab=8,page='other',revision=1,round=record))
    ticks()
    assert len(calls)==4 and not overlay.reading


def test_click_warning_keeps_session_and_does_not_replay(monkeypatch):
    from PySide6.QtWidgets import QApplication,QWidget,QComboBox,QLabel
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    class Panel(QWidget):
        warn_click=Live.warn_click
        dismiss_alert=Live.dismiss_alert
        click_paused=Live.click_paused
        change_driver=Live.change_driver
    ui=Panel()
    ui.auto=True
    ui.worker=SimpleNamespace(cancel=Event(),auto=True,report=lambda *a:None,feed=None)
    ui.prompts=SimpleNamespace(reset=lambda:None)
    ui.alert=ui.wait_step=None
    ui.badge=QLabel()
    ui.mode=QComboBox()
    ui.mode.addItems(['手动','自动'])
    ui.mode.setCurrentIndex(1)
    ui.overlay=SimpleNamespace(muted=False)
    ui.activity=SimpleNamespace(add=lambda *a:None)
    ui.gate=NetworkGate(0,0)
    snap=snapshot(table([1])[1]).current
    obs=replace(snap.answer,plan=Plan(1,(1,),'2s'))
    ui.gate.clicked(obs,1)
    ui.gate.observe((obs.netid[0][0],2,dict(mode='live',actions=[{},
        dict(name='DiscardTile',actor=0,tile='4m',drawn=True)])))
    assert ui.gate.failure=='建议打2索，实际摸切4万'
    ui.warn_click(ui.gate.failure)
    first=ui.alert
    assert not first.isModal()
    assert ui.gate.failure in ui.alert.informativeText()
    ui.warn_click('重复警告')
    assert ui.alert is first and not ui.click_paused(obs) and ui.mode.isEnabled()
    next(b for b in first.buttons() if b.text()=='知道了').click()
    assert ui.auto and ui.alert is None and not ui.click_paused(obs)
    ui.gate=NetworkGate()
    ui.gate.clicked(obs,1)
    ui.warn_click(ui.gate.check(12))
    ui.alert.close()
    assert ui.auto and ui.gate.sent and not ui.click_paused(obs)
    assert not ui.click_paused(replace(obs,netid=(*obs.netid[:2],1,0)))
    ui.warn_click('点击位置改变')
    next(b for b in ui.alert.buttons() if b.text()=='改为手动').click()
    assert ui.alert is None and not ui.auto and not ui.worker.auto
    assert ui.mode.currentIndex()==0 and not ui.worker.cancel.is_set()
    app.processEvents()


def test_handover_during_wait_and_after_click(monkeypatch):
    from PySide6.QtWidgets import QApplication
    monkeypatch.setenv('QT_QPA_PLATFORM','offscreen')
    app=QApplication.instance() or QApplication([])
    ui=Live()
    assert ui.source.currentIndex()==0 and '仅网络' in ui.source.currentText()
    ui.mode.setCurrentIndex(1)
    target=SimpleNamespace(valid=lambda:True)
    ui.list.addItem('模拟窗口',target)
    ui.list.setCurrentIndex(0)
    monkeypatch.setattr(Stream,'start',lambda self:None)
    monkeypatch.setattr(live_window.win,'click',lambda *args:pytest.fail('不得发送真实鼠标动作'))
    ui.toggle()
    ui.timer.stop()
    stream=ui.worker
    assert stream.pure and stream.auto and ui.mode.isEnabled()
    assert '1–5 秒' in ui.mode_hint.text()
    snap=snapshot(table([1])[1]).current
    obs=project(snap.answer,snap.position,(1920,1080),(0,0,1920,1080),False)
    ui.head=snap.answer
    assert not ui.gate.advance(obs,1) and ui.gate.pending
    ui.overlay.panel.handover.click()
    assert not stream.auto and not ui.auto and not ui.gate.pending
    assert ui.worker is stream and ui.head is snap.answer
    ui.mode.setCurrentIndex(1)
    assert ui.auto and stream.auto and ui.page is None and not ui.gate.sent
    ui.gate.clicked(obs,2)
    stream.second=obs
    ui.overlay.panel.handover.click()
    ui.overlay.panel.handover.click()
    assert stream.second is None and ui.auto and ui.click_paused(obs)
    assert not ui.click_paused(replace(obs,netid=(*obs.netid[:2],1,0)))
    ui.stop()
    ui.finished()
    ui.shutdown()
    app.processEvents()
