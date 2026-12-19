"""不改系统焦点或鼠标，验证后台投递隔离和前台兜底。"""
from types import SimpleNamespace as NS
import pytest
import window_input as win
from live_window import Live,player_pressed,send_action
from network_auto import NetworkGate,Plan
from table_feed import Feed


def state():
    f=Feed()
    msg=dict(page='a',revision=2,tab=1,protocol=3,
             round=dict(mode='live',serial=1,actions=[dict(name='DealTile')]))
    f.accept(msg)
    return f,msg,f.latest()[0][:2]


@pytest.mark.parametrize('case',['once','cancel','step','page','tab','replay','ended','timeout','old'])
def test_bound_input(case):
    f,msg,version=state()
    assert f.queue_input(version,(.6,.9))
    assert not f.queue_input(version,(.6,.9))
    if case=='cancel':
        f.cancel_input()
    elif case=='step':
        msg['revision']+=1
    elif case=='page':
        msg['page']='b'
    elif case=='tab':
        msg['tab']=4
    elif case=='replay':
        msg['round']['mode']='replay'
    elif case=='ended':
        msg['round']['ended']=True
    elif case=='timeout':
        f.command=1,version,0,(.6,.9),None
    elif case=='old':
        msg['protocol']=2
    assert bool(f.accept(msg))==(case=='once')
    assert f.accept(msg) is None


@pytest.mark.parametrize('case',['sent','inside','entered','pending','split','manual','other'])
def test_background_pass_after_canvas_dispatch(monkeypatch,case):
    from overlay_hints import PASS
    f,msg,version=state()
    msg['view']=dict(width=1920,height=1080,layout=1,staged=True)
    f.accept(msg)
    frame=(100,200,1920,1080)
    area=(0,0,1920,1080)
    binding=NS(view=f.viewport(),split=case=='split',child=15)
    stream=NS(feed=f,target=NS(active=lambda:False,binding=binding,renderer=lambda:(frame,area,15)),report=lambda *a:None)
    obs=NS(netid=(version,),center=lambda:(1290,870),view=area,
           plan=Plan(0,(7,) if case=='other' else (2,3),phase='retry'),button=PASS)
    monkeypatch.setattr(win,'can_background',lambda stream:True)
    monkeypatch.setattr(win,'dispatch',lambda *a,**kw:pytest.fail('不能用系统鼠标'))
    monkeypatch.setattr(f,'canvas_status',lambda v:('pending' if case=='pending' else 'sent',0))
    inside=[case=='inside']
    monkeypatch.setattr(win,'cursor',lambda:(240,410) if inside[0] else (30,10))
    posted=[]
    def background(s,v,rect,point,check,interrupted):
        assert rect==frame and point==obs.center() and v==version
        inside[0]=case=='entered'
        if not check():
            return False
        posted.append(point)
        return True
    monkeypatch.setattr(win,'background_click',background)
    sent=send_action(stream,obs,frame,lambda:case!='manual',lambda:False,True)
    assert bool(posted)==(case=='sent')
    assert bool(f.command)==(case in ('inside','split','other'))
    assert sent==bool(posted or f.command)


def test_no_background_mouse(monkeypatch):
    f,msg,version=state()
    monkeypatch.setattr(win,'can_background',lambda stream:True)
    monkeypatch.setattr(win,'click',lambda *a:pytest.fail('不能移动鼠标'))
    monkeypatch.setattr(win,'browser_click',lambda *a:pytest.fail('不能抢焦点'))
    stream=NS(target=NS(active=lambda:False),feed=f,report=lambda *a:None)
    obs=NS(netid=(version,),center=lambda:(900,750),view=(100,30,1700,830))
    assert send_action(stream,obs,(),lambda:True,lambda:False)
    assert f.accept(msg)['point']==(.5,.9)
    assert not send_action(stream,obs,(),lambda:False,lambda:False)


@pytest.mark.parametrize('active,retry',[(True,False),(False,True)])
def test_staged_discard_uses_bound_canvas(monkeypatch,active,retry):
    f,msg,version=state()
    msg['view']=dict(width=1920,height=1080,layout=7,staged=True)
    f.accept(msg)
    frame=(0,0,1920,1080)
    page=(frame,frame,44)
    binding=NS(view=f.viewport(),split=False)
    stream=NS(feed=f,target=NS(active=lambda:active,binding=binding,renderer=lambda:page),report=lambda *a:None)
    obs=NS(netid=(version,),center=lambda:(960,972),view=frame,plan=Plan(1,(1,),'5s'),button=None)
    monkeypatch.setattr(win,'can_background',lambda stream:True)
    monkeypatch.setattr(win,'dispatch',lambda *a,**k:pytest.fail('画布派发不应调用系统鼠标'))
    monkeypatch.setattr(win,'background_click',lambda *a:pytest.fail('无需向子窗按下'))
    assert send_action(stream,obs,frame,lambda:True,lambda:False,retry)
    assert f.canvas_sequence==1
    assert f.canvas_status(version)[0]=='pending'
    cmd=f.accept(msg)
    assert cmd['point']==(.5,.9)
    f.accept(dict(msg,canvas=dict(id='old',state='sent')))
    assert f.canvas_status(version)[0]=='pending'
    f.accept(dict(msg,canvas=dict(id=cmd['id'],state='sent')))
    assert f.canvas_sequence==1
    assert f.canvas_status(version)[0]=='sent' and not f.canvas_status((version[0],3))


def test_absolute_down_negative_monitor_and_pointer_race(monkeypatch):
    point=[(100,180)]
    def get(p):
        p._obj.x,p._obj.y=point[-1]
        return True
    def interrupt():
        if len(point)==2:
            point.append((100,180))
        return False
    monkeypatch.setattr(win,'u',NS(WindowFromPoint=lambda p:1,GetAncestor=lambda *a:1,
        GetSystemMetrics=lambda i:{76:-1920,77:-20,78:4480,79:1460}[i],GetCursorPos=get,
        GetAsyncKeyState=lambda k:0,SetCursorPos=lambda x,y:point.append((x,y)) or True,
        SendInput=lambda *a:pytest.fail('不能在悬停头像时按下')))
    monkeypatch.setattr(win,'time',NS(sleep=lambda sec:None))
    down=win.absolute_down(win.wt.POINT(-320,900))
    assert (down.dx*4480//65536-1920,down.dy*1460//65536-20)==(-320,900)
    rect=(-1920,0,1920,1080)
    obj=NS(hwnd=1,active=lambda:True,rect=lambda s:rect)
    assert not win.click(obj,rect,(1600,900),lambda:True,interrupt)
    assert point==[(100,180),(-320,900),(100,180)]


@pytest.mark.parametrize('change',['none','page','step','child','layout','focus','split','hidden','stop'])
def test_background_uses_original_renderer_only(monkeypatch,change):
    feed,msg,version=state()
    msg['view']=dict(width=2560,height=1275,layout=1)
    feed.accept(msg)
    binding=win.PageBinding()
    binding.update(feed.viewport())
    frame=(-10,20,2560,1380)
    pane=(0,100,2560,1375)
    pages=[{(pane,11)}]
    active=[False]
    valid=[True]
    stopped=[False]
    posted=[]
    target=NS(binding=binding,hwnd=1,process=8,valid=lambda:valid[0],active=lambda:active[0],
              renderer=lambda:binding.choose(frame,pages[0]),rect=lambda size:frame)
    target.renderer()
    def native(child,p):
        assert child==11
        p._obj.x-=frame[0]
        p._obj.y-=frame[1]+100
        return True
    def post(child,event,keys,xy):
        posted.append((child,event,keys,xy&65535,xy>>16))
        return True
    def wait(t):
        if len(posted)!=1:
            return
        if change=='page':
            feed.accept(dict(msg,page='new'))
        elif change=='step':
            feed.accept(dict(msg,revision=3))
        elif change=='child':
            pages[0]={(pane,12)}
        elif change=='layout':
            feed.accept(dict(msg,view=dict(msg['view'],layout=2)))
        elif change=='focus':
            active[0]=True
        elif change=='hidden':
            valid[0]=False
        elif change=='split':
            pages[0]={((0,100,1276,1375),11),((1284,100,2560,1375),12)}
        elif change=='stop':
            stopped[0]=True
    monkeypatch.setattr(win,'time',NS(sleep=wait))
    monkeypatch.setattr(win,'pid',lambda _:8)
    monkeypatch.setattr(win,'u',NS(IsWindowEnabled=lambda _:True,GetAncestor=lambda *a:1,GetAsyncKeyState=lambda _:0,
                                   PostMessageW=post,ScreenToClient=native))
    monkeypatch.setattr(win,'click',lambda *a:pytest.fail('后台不得操作鼠标'))
    stream=NS(target=target,feed=feed,report=lambda *args:None)
    obs=NS(netid=(version,),center=lambda:(1870,1260),view=(147,100,2414,1375))
    result=send_action(stream,obs,frame,lambda:True,lambda:stopped[0],True)
    assert not feed.command
    assert posted[0]==(11,0x200,0,1870,1160)
    if change=='none':
        assert result
        assert posted[1:]==[(11,0x201,1,1870,1160),(11,0x202,0,1870,1160),(11,0x200,0,784,680)]
        assert send_action(stream,obs,frame,lambda:True,lambda:False)
        assert len(posted)==4 and feed.accept(msg)['revision']==2
    else:
        assert not result and len(posted)==1


@pytest.mark.parametrize('change',['none','manual','blocked','layout','cancel','round','id'])
def test_hover_release_bound_to_canvas_ack(change):
    f,msg,version=state()
    msg['view']=dict(width=1315,height=1160,layout=2)
    f.accept(msg)
    page=((0,0,1326,1265),(6,100,1321,1260),23)
    assert f.queue_input(version,(.4,.9),f.viewport().key,page)
    cmd=f.accept(msg)
    if change=='cancel':
        f.cancel_input()
    if change=='layout':
        msg['view']['layout']=3
    if change=='round':
        msg['round']=dict(msg['round'],serial=2)
    msg['canvas']=dict(id='old' if change=='id' else cmd['id'],
                       state=change if change in ('blocked','manual') else 'sent')
    f.accept(msg)
    hover=f.take_hover_release()
    if change=='none':
        assert hover[:2]==(page,f.viewport().key)
    else:
        assert hover is None
    assert f.take_hover_release() is None


def test_manual_intervention_releases_next_step_only():
    f,msg,version=state()
    gate=NetworkGate(0,0)
    obs=NS(netid=(version,(0,),60,0),view=(0,0,1920,1080),plan=Plan(1,(1,),'3s'))
    gate.clicked(obs,0)
    assert f.queue_input(version,(.7,.9))
    reports=[]
    ui=NS(auto=True,alert=None,gate=gate,wait_step=None)
    stream=NS(target=NS(table_pressed=lambda *a:True),feed=f,report=lambda *a:reports.append(a))
    assert player_pressed(ui,stream,obs,())
    assert not ui.gate.sent and f.accept(msg) is None
    assert '手动按下' in reports[0][1] and Live.click_paused(ui,obs)
    assert not player_pressed(ui,stream,obs,())
    obs.netid=(version,(0,),61,0)
    assert not Live.click_paused(ui,obs)


def test_match_is_not_proof_of_autoplay():
    gate=NetworkGate(0,0)
    obs=NS(netid=((('a',1),60),(0,),60,0),plan=Plan(1,(1,),'3s'))
    gate.clicked(obs,0)
    gate.observe((('a',1),61,dict(mode='live',actions=[{}]*61+[
        dict(name='DiscardTile',tile='3s',actor=0,drawn=True)])))
    assert not gate.sent and not gate.failure and '来源未确认' in gate.confirmed


@pytest.mark.parametrize('change',['none','cancel','step','layout','page','timeout','manual'])
def test_recheck_during_hover(change):
    f,msg,version=state()
    msg['view']=dict(width=1250,height=900,layout=1,staged=True)
    f.accept(msg)
    assert f.viewport().staged and f.queue_input(version,(.3,.9))
    cmd=f.accept(msg)
    assert cmd['recheck']
    check=dict(tab=1,page='a',revision=2,check=cmd['id'])
    assert not f.accept(dict(check,tab=3))
    if change=='cancel':
        f.cancel_input()
    elif change=='step':
        f.accept(dict(msg,revision=3))
    elif change=='layout':
        f.accept(dict(msg,view=dict(msg['view'],layout=2)))
    elif change=='page':
        f.accept(dict(msg,page='other'))
    elif change=='timeout':
        f.armed=(*f.armed[:3],0)
    elif change=='manual':
        f.accept(dict(msg,canvas=dict(id=cmd['id'],state='manual')))
        assert f.take_intervention()==version and not f.take_intervention()
    before=f.tabs.copy()
    assert f.accept(check)==({'allow':cmd['id']} if change=='none' else None)
    assert f.tabs==before and not f.accept(check)


@pytest.mark.parametrize('moved',[True,False])
def test_restore_cursor_unless_user_moved(monkeypatch,moved):
    points=[(15,20)]
    phases=[]
    def get(p):
        p._obj.x,p._obj.y=points[-1]
        return True
    def send(count,event,size):
        import ctypes
        assert count==1
        phases.append(ctypes.cast(event,ctypes.POINTER(win.Input))[0].mi.dwFlags)
        if moved:
            points.append((340,280))
        return 1
    monkeypatch.setattr(win,'u',NS(WindowFromPoint=lambda p:1,GetAncestor=lambda *a:1,
        GetSystemMetrics=lambda i:{76:-1280,77:-10,78:3200,79:1090}[i],
        GetAsyncKeyState=lambda k:0,GetCursorPos=get,SetCursorPos=lambda x,y:points.append((x,y)) or True,SendInput=send))
    monkeypatch.setattr(win,'time',NS(sleep=phases.append))
    rect=(0,0,900,600)
    obj=NS(hwnd=1,active=lambda:True,rect=lambda s:rect)
    assert win.click(obj,rect,(700,400),lambda:True,lambda:False)
    assert phases==[.105,0xc003,.075,4,.10]
    assert points[-1]==((340,280) if moved else (15,20))


@pytest.mark.parametrize('change',['none','moved','held','other','covered','lost','switch','off','split'])
def test_foreground_idle_hand_cursor_only(monkeypatch,change):
    rect=(-100,10,1326,1265)
    page=(rect,(6,100,1321,1260),23)
    idle=(545,1004)
    points=[(500,60) if change=='off' else idle]
    sent=[]
    current=[page]
    active=[True]
    def browser(*args):
        if change=='moved':
            points.append((560,1005))
        if change=='lost':
            active[0]=False
        if change=='switch':
            current[0]=(rect,page[1],24)
        return True
    def hit(p):
        return 0 if change=='other' or (change=='covered' and p.y<900) else 1
    monkeypatch.setattr(win,'cursor',lambda:points[-1])
    monkeypatch.setattr(win,'browser_click',browser)
    monkeypatch.setattr(win,'u',NS(GetAsyncKeyState=lambda k:0x8000 if change=='held' else 0,
        SetCursorPos=lambda x,y:sent.append((x,y)) or True,WindowFromPoint=hit,GetAncestor=lambda c,_:c))
    target=NS(active=lambda:active[0],hwnd=1,renderer=lambda:current[0],has_split=lambda:change=='split')
    assert win.dispatch(target,rect,(645,994),lambda:True,lambda:False,lambda *a:None)==(change!='split')
    assert sent==([win.resting_point(page)] if change=='none' else [])
