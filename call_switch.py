"""仅在实时吃碰杠提示未消失时，短暂切换左侧禁鸣并核对恢复。"""
import ctypes as ct
from ctypes import wintypes as wt
from time import sleep

import window_input as win
from overlay_hints import PASS


_gdi=ct.WinDLL('gdi32')
_gdi.GetPixel.argtypes=[wt.HDC,ct.c_int,ct.c_int]
_gdi.GetPixel.restype=wt.DWORD
win.u.GetDC.argtypes=[wt.HWND]
win.u.GetDC.restype=wt.HDC
win.u.ReleaseDC.argtypes=[wt.HWND,wt.HDC]
PROBES=((44,658),(48,660),(28,665),(31,666),(42,665),(46,667),(26,670),(25,674),(41,673),(43,683))


def needed(gate,obs,now):
    if (not gate.sent or gate.failure or getattr(gate,'call_switch_tried',False)
            or not obs.plan or obs.plan.op!=0 or obs.blocked or obs.button!=PASS
            or not obs.plan.options or not set(obs.plan.options)<={2,3,5}):
        return False
    before=gate.before
    if (before.netid!=obs.netid or before.button!=PASS or before.plan.op!=0
            or before.plan.options!=obs.plan.options or before.cards!=obs.cards
            or before.size!=obs.size or before.view!=obs.view):
        return False
    if obs.plan.options in ((2,),(3,)) and before.plan.phase!='retry':
        return False
    return (obs.offered_at is not None and obs.offered_at+obs.budget_ms/1000-now>=1.05
            and now-gate.first_at>=1.85 and now-gate.clicked_at>=.8)


def point(view,x,y):
    l,t,r,b=view
    return round(l+x*(r-l)/1920),round(t+y*(b-t)/1080)


def switch_state(pixels):
    on=off=0
    for r,g,b in pixels:
        if g>120 and g-r>55 and g-b>40:
            on+=1
        elif 58<r<185 and b-r>23 and r<g<b and b>=103:
            off+=1
    if on>=5 and not off:
        return True
    if off>=5 and not on:
        return False
    return None


def sample_points(target,page,view,points):
    # 不截取窗口图像。只在已绑定网页的可见按钮笔画上读取几个像素，遮挡时不读其他窗口。
    frame,_,child=page
    if target.renderer()!=page or not win.u.IsWindowEnabled(target.hwnd):
        return None
    dc=win.u.GetDC(child)
    if not dc:
        return None
    pixels=[]
    try:
        for x,y in points:
            px,py=point(view,x,y)
            pos=wt.POINT(frame[0]+px,frame[1]+py)
            hit=win.u.WindowFromPoint(pos)
            if not hit or win.u.GetAncestor(hit,2)!=target.hwnd:
                return None
            if not win.u.ScreenToClient(child,ct.byref(pos)):
                return None
            color=_gdi.GetPixel(dc,pos.x,pos.y)
            if color==0xffffffff:
                return None
            pixels.append((color&255,(color>>8)&255,(color>>16)&255))
    finally:
        win.u.ReleaseDC(child,dc)
    return pixels


def sample(target,page,view):
    pixels=sample_points(target,page,view,PROBES)
    return switch_state(pixels) if pixels else None


def cycle(read,press,valid,pause=sleep):
    initial=read()
    if initial is None:
        return '无法核对鸣按钮，未切换',False
    if initial:
        return '原先已开启禁鸣，保留原设置',False
    if not valid() or not press(False):
        return '操作已变，未切换鸣按钮',False
    # 点击鸣可能立即推进到下一步。关回原状必须继续核验原窗口和本局，但不能要求旧步骤仍有效。
    def await_state(expected):
        for delay in (.055,.08,.12,.16):
            pause(delay)
            if read() is expected:
                return True
        return False
    if not await_state(True):
        return '未确认禁鸣是否打开，请检查左侧「鸣」',True
    if not press(True) or not await_state(False):
        return '未确认禁鸣已关闭，请检查左侧「鸣」',True
    return '已开启禁鸣并确认恢复，可继续吃碰杠',False


def run(stream,obs,rect,current,interrupted):
    target=stream.target
    page=target.renderer() if hasattr(target,'renderer') else None
    view=stream.feed.viewport()
    if not page or page[0]!=rect or not view or target.has_split():
        return '无法核对单栏雀魂窗口，未切换鸣按钮',False
    origin=obs.netid[0][0]
    def same_table():
        latest,_=stream.feed.latest(max_age=1.6)
        viewport=stream.feed.viewport()
        return bool(latest and latest[0]==origin and latest[2]['mode']=='live'
                    and not latest[2].get('ended') and viewport and viewport.key==view.key
                    and stream.target is target and target.renderer()==page
                    and not target.has_split() and not stream.cancel.is_set())
    def read():
        if same_table():
            return sample(target,page,obs.view)
    def valid():
        return not interrupted() and current() and same_table()
    def press(restore):
        def check():
            return (restore or valid()) and read() is restore
        if not check():
            return False
        # 左侧第三键在三麻的拔北键上方。开关两次都只允许命中同一窗口的同一按钮。
        xy=point(obs.view,39,674)
        stop=(lambda:False) if restore else interrupted
        if target.active():
            return win.click(target,rect,xy,check,stop)
        return win.browser_click(target,rect,xy,check,stop)
    return cycle(read,press,valid)
