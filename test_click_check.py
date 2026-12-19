"""校验窗的状态转换测试，不实例化桌面窗口，不使用真实输入。"""
from types import SimpleNamespace as NS
import pytest
from PySide6.QtCore import Qt,QPointF
import click_check as module
from click_check import ClickCheck
from live_logic import Reading


def armed(monkeypatch):
    now=[10.0]
    mouse=[(24,30)]
    active=[True]
    stopped=[False]
    sent=[]
    done=[]
    restore=[]
    size=(800,450)
    rect=(130,210,*size)
    def send(target,screen,point):
        sent.append((screen,point))
        mouse[0]=(screen[0]+point[0],screen[1]+point[1])
        return True
    target=NS(hwnd=41,process=module.os.getpid(),active=lambda:active[0],name=ClickCheck.title,
              rect=lambda s:rect if s==size else None)
    win=NS(Target=lambda *args:target,outer_size=lambda h:size,cursor=lambda:mouse[0],click=send,
           stopped=lambda:stopped[0],u=NS(SetCursorPos=lambda x,y:restore.append((x,y))))
    overlay=NS(display=lambda reading,rect,text:True,hide=lambda:None,
               isVisible=lambda:True,winId=lambda:42)
    box=NS(stage='waiting',until=12.0,winId=lambda:41,title=ClickCheck.title,
           events=[],sent=False,overlay=overlay,update=lambda:None,origin=None,destination=None,
           box=ClickCheck.box,width=lambda:640,height=lambda:360,
           done=done.append,timer=NS(stop=lambda:None))
    box.finish=lambda text:ClickCheck.finish(box,text)
    monkeypatch.setattr(module,'monotonic',lambda:now[0])
    monkeypatch.setattr(module,'win',win)
    ClickCheck.poll(box)
    assert box.stage=='armed' and isinstance(box.reading,Reading)
    return NS(**locals())


@pytest.mark.parametrize('case',['focus','mouse','f8','input','size','hidden','pid','hwnd','title'])
def test_no_click_after_invalidating_event(monkeypatch,case):
    s=armed(monkeypatch)
    if case=='focus':
        s.active[0]=False
    elif case=='mouse':
        s.mouse[0]=(100,100)
    elif case=='f8':
        s.stopped[0]=True
    elif case=='input':
        s.box.events.append('非预期')
    elif case=='size':
        s.win.outer_size=lambda h:(700,440)
    elif case=='hidden':
        s.overlay.isVisible=lambda:False
    elif case=='pid':
        s.target.process=0
    elif case=='hwnd':
        s.target.hwnd=23
    else:
        s.target.name='其他窗口'
    s.now[0]+=1
    ClickCheck.poll(s.box)
    assert s.done==[0] and not s.sent and not s.restore


@pytest.mark.parametrize('case',['ok','no_release','bad_point','reversed','right','moved'])
def test_receipt_and_pointer_restore(monkeypatch,case):
    s=armed(monkeypatch)
    s.now[0]+=.3
    ClickCheck.poll(s.box)
    assert not s.sent
    s.now[0]+=.5
    ClickCheck.poll(s.box)
    assert s.sent==[(s.rect,(400,326))]
    ClickCheck.poll(s.box)
    assert len(s.sent)==1 and not s.done
    event=NS(position=lambda:QPointF(5 if case=='bad_point' else 320,261),
             button=lambda:Qt.RightButton if case=='right' else Qt.LeftButton)
    actions=['按下','松开']
    if case=='no_release':
        actions.pop()
    elif case=='reversed':
        actions.reverse()
    elif case=='moved':
        s.mouse[0]=(3,9)
    for action in actions:
        ClickCheck.record(s.box,event,action)
    s.now[0]+=1
    ClickCheck.poll(s.box)
    assert s.done==[int(case in ('ok','moved'))]
    assert s.restore==([] if case=='moved' else [(24,30)])
    assert len(s.sent)==1

