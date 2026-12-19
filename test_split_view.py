"""分屏定位和投递回归。所有窗口、指针和浏览器均由内存对象代替。"""
from types import SimpleNamespace as NS
import pytest
import window_input as win
from live_window import send_action
from network_layout import table_area
from table_feed import Feed,Viewport


FRAME=(-200,40,2560,1380)
LEFT=((0,100,1314,1025),11)
RIGHT=((1322,100,2560,1025),12)
EQUAL={((0,100,1276,1025),11),((1284,100,2560,1025),12)}


@pytest.mark.parametrize('pane',[LEFT,RIGHT])
def test_split_known_width_and_child(pane):
    binding=win.PageBinding()
    (l,t,r,b),child=pane
    binding.update(Viewport('a',r-l+1,b-t-1,2))
    assert binding.choose(FRAME,{LEFT,RIGHT})==(FRAME,*pane)
    if pane==LEFT:
        assert table_area(pane[0])==(0,193,1314,932)
    binding.update(Viewport('a',1276,925,3))
    assert binding.choose(FRAME,EQUAL)[2]==child
    binding.update(Viewport('new',1276,925,0))
    assert binding.choose(FRAME,EQUAL) is None
    assert '等宽' in binding.reason


def test_equal_panes_hover_then_swap():
    binding=win.PageBinding()
    binding.update(Viewport('a',1276,925,0,500))
    assert not binding.choose(FRAME,EQUAL,(-180,300))
    assert binding.choose(FRAME,EQUAL,(1722,300))[2]==12
    binding.update(Viewport('a',1276,925,0))
    swapped={((0,100,1276,1025),12),((1284,100,2560,1025),11)}
    assert binding.choose(FRAME,swapped)[1][0]==0
    assert not binding.choose(FRAME,{(a,c+20) for a,c in EQUAL})
    binding.update(None)
    assert not binding.choose(FRAME,{LEFT})


def test_transition_does_not_guess():
    binding=win.PageBinding()
    assert not binding.choose(FRAME,{LEFT,RIGHT})
    assert '0.3.1' in binding.reason
    binding.update(Viewport('a',2560,1275,0))
    assert binding.choose(FRAME,{((0,100,2560,1375),11)})[2]==11
    assert not binding.choose(FRAME,{LEFT,RIGHT})
    binding.update(Viewport('a',1314,925,1))
    assert binding.choose(FRAME,{LEFT,RIGHT})==(FRAME,*LEFT)
    assert not binding.choose(FRAME,{LEFT,(LEFT[0],77)})
    assert not binding.choose(FRAME,{RIGHT})
    binding.update(Viewport('a',700,925,2))
    assert not binding.choose(FRAME,{((0,100,700,1025),11),RIGHT})


def test_title_changes_only_when_bound_and_visible(monkeypatch):
    name=['雀魂麻将']
    pages=[{LEFT,RIGHT}]
    monkeypatch.setattr(win,'title',lambda _:name[0])
    monkeypatch.setattr(win,'pid',lambda _:7)
    monkeypatch.setattr(win,'u',NS(IsWindowVisible=lambda _:True,IsIconic=lambda _:False))
    monkeypatch.setattr(win.Target,'renderers',lambda self:(FRAME,pages[0]))
    target=win.Target(1,7,name[0])
    target.binding.update(Viewport('a',1314,925,1))
    assert target.page_geometry()==(FRAME,LEFT[0])
    name[0]='另一个页面'
    assert not target.valid()
    assert target.network_valid() and target.page_geometry()==(FRAME,LEFT[0])
    pages[0]={LEFT}
    assert not target.network_valid()
    pages[0]={LEFT,RIGHT}
    target.binding.update(Viewport('b',1314,925,1))
    assert not target.network_valid()


@pytest.mark.parametrize('retry',[False,True])
@pytest.mark.parametrize('active',[False,True])
def test_split_uses_only_own_canvas(monkeypatch,retry,active):
    f=Feed()
    msg=dict(tab=2,page='a',revision=1,protocol=3,view=dict(width=1238,height=925,layout=1),
             round=dict(serial=7,mode='live',actions=[dict(name='DealTile')]))
    f.accept(msg)
    binding=win.PageBinding()
    binding.update(f.viewport())
    target=NS(binding=binding,active=lambda:active,hwnd=1,renderer=lambda:binding.choose(FRAME,{LEFT,RIGHT}))
    _,pane,_=target.renderer()
    monkeypatch.setattr(win,'u',NS(IsWindowEnabled=lambda _:True))
    monkeypatch.setattr(win,'dispatch',lambda *a,**k:pytest.fail('分屏不允许系统输入'))
    stream=NS(target=target,feed=f,report=lambda *args:None)
    l,t,r,b=table_area(pane)
    obs=NS(netid=(f.latest()[0][:2],),view=(l,t,r,b),center=lambda:((r+l)/2,t+(b-t)*.9))
    assert send_action(stream,obs,FRAME,lambda:True,lambda:False,retry)
    assert f.accept(msg)['point']==pytest.approx((.5,.9))
    assert f.accept(msg) is None
    assert send_action(stream,obs,FRAME,lambda:True,lambda:False,retry)
    assert f.accept(dict(msg,view=dict(msg['view'],layout=2))) is None
    assert not f.command
    f.accept(dict(msg,tab=3,page='b'))
    assert f.viewport() is None and not f.latest()[0]
    assert not send_action(stream,obs,FRAME,lambda:True,lambda:False,retry)


def test_stale_and_malformed_view(monkeypatch):
    clock=[10.]
    monkeypatch.setattr('table_feed.time',NS(monotonic=lambda:clock[0]))
    feed=Feed()
    msg=dict(tab=2,page='a',revision=1,protocol=3,round=None)
    feed.accept(dict(msg,view=dict(width='1',height=900,layout=0)))
    assert not feed.viewport()
    feed.accept(dict(msg,view=dict(width=1000,height=900,layout=0,x=300)))
    assert feed.viewport().hover==300
    clock[0]+=.4
    assert feed.viewport().hover is None
    clock[0]+=1.4
    assert feed.viewport() is None


def test_background_retry_and_canvas_ack(monkeypatch):
    feed=Feed()
    msg=dict(tab=1,page='p',revision=1,protocol=3,view=dict(width=1920,height=1080,layout=2),
             round=dict(serial=1,mode='live',actions=[dict(name='DealTile')]))
    feed.accept(msg)
    version=feed.latest()[0][:2]
    binding=win.PageBinding()
    binding.update(feed.viewport())
    target=NS(binding=binding,active=lambda:False)
    monkeypatch.setattr(win,'can_background',lambda _:True)
    monkeypatch.setattr(win,'dispatch',lambda *a,**k:pytest.fail('补点不应移动鼠标'))
    stream=NS(target=target,feed=feed,report=lambda *a:None)
    obs=NS(netid=(version,),view=(0,0,1920,1080),center=lambda:(500,950))
    assert send_action(stream,obs,FRAME,lambda:True,lambda:False,True)
    cmd=feed.accept(msg)
    feed.accept(dict(msg,canvas=dict(id='过期',state='sent')))
    assert not feed.take_canvas_note()
    feed.accept(dict(msg,canvas=dict(id=cmd['id'],state='blocked')))
    assert '画布不可用' in feed.take_canvas_note()
    assert not feed.take_canvas_note()
    feed.accept(dict(msg,view=dict(msg['view'],layout=3)))
    assert not send_action(stream,obs,FRAME,lambda:True,lambda:False,True)
