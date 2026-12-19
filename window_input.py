"""窗口绑定和浏览器页面定向输入。只有前台可用系统鼠标兜底。"""
import ctypes as ct
import time
from ctypes import wintypes as wt
from dataclasses import dataclass,field

u=ct.WinDLL('user32',use_last_error=True)
dwm=ct.WinDLL('dwmapi')
HWND=wt.HWND
u.GetForegroundWindow.restype=HWND
u.GetWindow.argtypes=[HWND,wt.UINT]
u.GetWindow.restype=HWND
u.WindowFromPoint.argtypes=[wt.POINT]
u.WindowFromPoint.restype=HWND
u.GetAncestor.argtypes=[HWND,wt.UINT]
u.GetAncestor.restype=HWND
u.GetAsyncKeyState.restype=ct.c_short
u.SetWindowPos.argtypes=[HWND,HWND,ct.c_int,ct.c_int,ct.c_int,ct.c_int,wt.UINT]
u.GetWindowTextW.argtypes=[HWND,wt.LPWSTR,ct.c_int]
u.GetWindowThreadProcessId.argtypes=[HWND,ct.POINTER(wt.DWORD)]
u.GetWindowRect.argtypes=[HWND,ct.POINTER(wt.RECT)]
u.PostMessageW.argtypes=[HWND,wt.UINT,wt.WPARAM,wt.LPARAM]
u.ScreenToClient.argtypes=[HWND,ct.POINTER(wt.POINT)]
u.GetClassNameW.argtypes=[HWND,wt.LPWSTR,ct.c_int]
u.EnumChildWindows.argtypes=[HWND,ct.WINFUNCTYPE(wt.BOOL,HWND,wt.LPARAM),wt.LPARAM]
dwm.DwmGetWindowAttribute.argtypes=[HWND,wt.DWORD,ct.c_void_p,wt.DWORD]
for func in (u.IsWindowVisible,u.IsIconic,u.IsWindowEnabled):
    func.argtypes=[HWND]


def title(hwnd):
    text=ct.create_unicode_buffer(512)
    u.GetWindowTextW(hwnd,text,len(text))
    return text.value


def pid(hwnd):
    value=wt.DWORD()
    u.GetWindowThreadProcessId(hwnd,ct.byref(value))
    return value.value


def stopped():
    return bool(u.GetAsyncKeyState(0x77)&0x8000)


def cursor():
    p=wt.POINT()
    if u.GetCursorPos(ct.byref(p)):
        return p.x,p.y
    return None


def outer_size(hwnd):
    rect=wt.RECT()
    if u.GetWindowRect(hwnd,ct.byref(rect)):
        return rect.right-rect.left,rect.bottom-rect.top
    return None


class PageBinding:
    """只跟踪已选窗口中的雀魂渲染子窗，不能按左右顺序或面积大小猜测。"""
    def __init__(self):
        self.view=None
        self.child=None
        self.split=False
        self.reason=''
        self.page=None

    def update(self,view):
        if view and self.page!=view.page:
            self.child=None
        self.view=view

    def choose(self,frame,pages,point=None):
        view=self.view
        self.reason=''
        self.split=len(pages)>1
        if not pages:
            return None
        if self.page and not view:
            self.reason='正在等待原雀魂页面的尺寸心跳'
            return None
        if self.split:
            ordered=sorted(pages)
            if (len(ordered)!=2 or ordered[0][0][2]>ordered[1][0][0]+2
                    or abs(ordered[0][0][1]-ordered[1][0][1])>80):
                self.reason='网页区域重叠，暂停操作'
                return None
            if not view:
                self.reason='分屏需要扩展 0.3.1 的页面尺寸，请检查扩展并刷新雀魂'
                return None
        matches=[]
        for area,child in pages:
            l,t,r,b=area
            if r-l<800 or b-t<450:
                continue
            if view and (abs(r-l-view.width)>4 or abs(b-t-view.height)>4):
                continue
            matches.append((area,child))
        if len(matches)>1:
            # 等宽时优先核对刚刚在本页发生的真实移动。合成的画布事件不能更新这个提示。
            hovered=[]
            if view.hover is not None and point:
                x,y=point[0]-frame[0],point[1]-frame[1]
                for area,c in matches:
                    l,t,r,b=area
                    if l<=x<r and t<=y<b and abs(x-l-view.hover*(r-l)/1000)<32:
                        hovered.append((area,c))
            matches=hovered or [(a,c) for a,c in matches if c==self.child]
            if not matches:
                self.reason='分屏等宽，请把鼠标移到雀魂牌桌一次'
                return None
        if len(matches)!=1:
            self.reason=('请将雀魂分栏放大至至少 800×450' if view and (view.width<800 or view.height<450)
                         else '正在核对雀魂网页尺寸，暂停操作')
            return None
        area,child=matches[0]
        if view:
            self.page,self.child=view.page,child
        return frame,area,child


@dataclass(frozen=True)
class Target:
    hwnd: int
    process: int
    name: str
    binding: PageBinding=field(default_factory=PageBinding,compare=False,repr=False)

    def exists(self):
        return bool(self.process and self.process==pid(self.hwnd))

    def valid(self):
        return bool(self.exists()
                    and u.IsWindowVisible(self.hwnd) and not u.IsIconic(self.hwnd)
                    and title(self.hwnd)==self.name)

    def active(self):
        return self.hwnd==u.GetForegroundWindow() and self.network_valid() and u.IsWindowEnabled(self.hwnd)

    def network_valid(self):
        if self.valid():
            return True
        # 切换分栏焦点时标题会改变。仅允许已绑定的同一可见游戏页继续，采集仍要求原始标题。
        v=self.binding.view
        if not (v and v.page==self.binding.page and self.exists()
                and u.IsWindowVisible(self.hwnd) and not u.IsIconic(self.hwnd)):
            return False
        geometry=self.renderers()
        return bool(geometry and len(geometry[1])==2)

    def has_split(self):
        geometry=self.renderers()
        return bool(geometry and len(geometry[1])>1)

    def page_geometry(self):
        page=self.renderer()
        return page[:2] if page else None

    def table_pressed(self,rect,view):
        # 只在已绑定窗口的牌桌操作区检查实际按下。指针掠过、按住另一栏或点击浮层不能算接管。
        if not self.active() or not u.GetAsyncKeyState(1)&0x8000:
            return False
        point=cursor()
        if not point:
            return False
        l,t,r,b=view
        x,y=point[0]-rect[0],point[1]-rect[1]
        if not (l<=x<r and t+.46*(b-t)<=y<b):
            return False
        hit=u.WindowFromPoint(wt.POINT(*point))
        return bool(hit and u.GetAncestor(hit,2)==self.hwnd)

    def renderer(self):
        if not self.network_valid():
            return None
        geometry=self.renderers()
        if not geometry:
            return None
        frame,pages=geometry
        view=self.binding.view
        point=cursor() if len(pages)==2 and view and view.hover is not None else None
        return self.binding.choose(frame,pages,point)

    def renderers(self):
        """使用浏览器渲染子窗的物理边界，排除标签栏、地址栏及侧栏。"""
        frame=wt.RECT()
        if dwm.DwmGetWindowAttribute(self.hwnd,9,ct.byref(frame),ct.sizeof(frame)):
            return None
        pages=set()
        @ct.WINFUNCTYPE(wt.BOOL,HWND,wt.LPARAM)
        def visit(child,_):
            name=ct.create_unicode_buffer(128)
            u.GetClassNameW(child,name,len(name))
            if name.value=='Chrome_RenderWidgetHostHWND' and u.IsWindowVisible(child):
                r=wt.RECT()
                if (u.GetWindowRect(child,ct.byref(r)) and r.right-r.left>=200 and r.bottom-r.top>=450
                        and frame.left-2<=r.left and r.right<=frame.right+2
                        and frame.top-2<=r.top and r.bottom<=frame.bottom+2):
                    pages.add(((r.left-frame.left,r.top-frame.top,r.right-frame.left,r.bottom-frame.top),child))
            return True
        u.EnumChildWindows(self.hwnd,visit,0)
        return (frame.left,frame.top,frame.right-frame.left,frame.bottom-frame.top),pages

    def rect(self,size):
        # WGC 对普通窗口通常使用可见边框，最大化时可能包含不可见的调整边框。
        for mode in ('visible','outer'):
            rect=wt.RECT()
            if mode=='visible':
                if dwm.DwmGetWindowAttribute(self.hwnd,9,ct.byref(rect),ct.sizeof(rect)):
                    continue
            elif not u.GetWindowRect(self.hwnd,ct.byref(rect)):
                continue
            if (rect.right-rect.left,rect.bottom-rect.top)==size:
                return rect.left,rect.top,*size
        return None


def windows():
    found=[]
    @ct.WINFUNCTYPE(wt.BOOL,HWND,wt.LPARAM)
    def visit(hwnd,_):
        if u.IsWindowVisible(hwnd) and not u.IsIconic(hwnd):
            name=title(hwnd)
            if name.startswith(('雀魂麻將','雀魂麻将','雀魂 -','Mahjong Soul','雀魂-麻将','雀魂 |')):
                found.append(Target(hwnd,pid(hwnd),name))
        return True
    u.EnumWindows(visit,0)
    return found


def place(hwnd,rect):
    # 物理像素定位，Qt 的绘制坐标在浮层内部单独缩放。禁止抢焦点。
    return u.SetWindowPos(hwnd,HWND(-1),*rect,0x0010|0x0040)


def follow(hwnd,target,rect,changed):
    # 失焦时将标注放在游戏窗口正上方，不能覆盖用户正在操作的其他程序。
    if changed and not u.SetWindowPos(hwnd,HWND(-2),0,0,0,0,0x0013):
        return False
    above=u.GetWindow(target,3)
    if above==hwnd:
        return not changed or u.SetWindowPos(hwnd,None,*rect,0x0014)
    return u.SetWindowPos(hwnd,above,*rect,0x0010|0x0040)


class Mouse(ct.Structure):
    _fields_=[('dx',wt.LONG),('dy',wt.LONG),('mouseData',wt.DWORD),
              ('dwFlags',wt.DWORD),('time',wt.DWORD),('extra',ct.c_size_t)]


class Input(ct.Structure):
    _fields_=[('type',wt.DWORD),('mi',Mouse)]


def can_background(stream):
    target=stream.target
    return bool(stream.feed and stream.feed.protocol==3 and hasattr(target,'renderer')
                and target.renderer() and u.IsWindowEnabled(target.hwnd))


def resting_point(page):
    # 在左侧牌墙和牌河之间，避开手牌、操作区和中央点数面板。
    frame,(l,t,r,b),_=page
    scale=min((r-l)/1920,(b-t)/1080)
    return (frame[0]+round((l+r)/2-420*scale),frame[1]+round((t+b)/2+36*scale))


def hand_rest(target,page,point):
    """仅前台单栏的指针落在手牌或抬起牌区域时，给出同一网页内的安全落点。"""
    if not page or not point:
        return None
    frame,(l,t,r,b),_=page
    scale=min((r-l)/1920,(b-t)/1080)
    x,y=point[0]-frame[0]-(l+r)/2,point[1]-frame[1]-(t+b)/2
    if not (-740*scale<=x<=620*scale and 320*scale<=y<=540*scale):
        return None
    if not target.active() or target.has_split() or target.renderer()!=page:
        return None
    dest=resting_point(page)
    for xy in (point,dest):
        hit=u.WindowFromPoint(wt.POINT(*xy))
        if not hit or u.GetAncestor(hit,2)!=target.hwnd:
            return None
    return dest


def clear_hover(target,page):
    """把网页内部的悬停移到牌桌空处，系统鼠标、窗口焦点和其他分栏保持原位。"""
    return bool(page and move_in_page(target,page,resting_point(page)))


def move_in_page(target,page,screen_point):
    """只向已绑定的渲染子窗发送移动，坐标必须仍在原网页内。"""
    if not page or target.renderer()!=page:
        return False
    frame,(l,t,r,b),child=page
    x,y=screen_point
    if not (l<=x-frame[0]<r and t<=y-frame[1]<b):
        return False
    if (u.GetAncestor(child,2)!=target.hwnd or pid(child)!=target.process
            or not u.IsWindowEnabled(target.hwnd)
            or any(u.GetAsyncKeyState(k)&0x8000 for k in (1,2,4))):
        return False
    pos=wt.POINT(x,y)
    if not u.ScreenToClient(child,ct.byref(pos)) or not (0<=pos.x<32768 and 0<=pos.y<32768):
        return False
    return bool(u.PostMessageW(child,0x0200,0,pos.x|(pos.y<<16)))


def browser_click(target,rect,point,verify,interrupted):
    # None 表示没有可用的浏览器通道。状态改变时返回 False，不能对新位置改用系统点击。
    if not hasattr(target,'renderer'):
        return None
    page=target.renderer()
    if getattr(getattr(target,'binding',None),'split',False):
        return False
    if not page:
        return False
    frame,area,child=page
    px,py=point
    x,y=rect[0]+px,rect[1]+py
    l,t,r,b=area
    if not (frame==rect and l<=px<r and t<=py<b and target.rect(rect[2:])==rect):
        return False
    pos=wt.POINT(x,y)
    if not u.ScreenToClient(child,ct.byref(pos)) or not (0<=pos.x<32768 and 0<=pos.y<32768):
        return False
    packed=pos.x|(pos.y<<16)
    def ready():
        return (not interrupted() and target.renderer()==page and u.IsWindowEnabled(target.hwnd)
                and not getattr(getattr(target,'binding',None),'split',False)
                and u.GetAncestor(child,2)==target.hwnd and pid(child)==target.process and verify())
    if not ready():
        return False
    if not u.PostMessageW(child,0x0200,0,packed):
        return None
    time.sleep(.085)
    if not ready():
        return False
    if not u.PostMessageW(child,0x0201,1,packed):
        return None
    # 按下与抬起跨过一帧。按下后即使用户切走，也只能向原子窗释放，不能在另一个位置补按。
    try:
        time.sleep(.09)
    finally:
        if u.GetAncestor(child,2)==target.hwnd and pid(child)==target.process:
            u.PostMessageW(child,0x0202,0,packed)
            # 抬起后立即移开会让低帧率画布在同一帧处理离开事件。给松开留出独立的处理时间。
            time.sleep(.08)
            if not interrupted():
                clear_hover(target,page)
    return True


def background_click(stream,version,rect,point,verify,interrupted):
    """只给已绑定的单个渲染子窗投递消息。拒绝切换焦点、系统鼠标及盲猜分栏。"""
    target=stream.target
    binding=getattr(target,'binding',None)
    view=binding.view if binding else None
    if not view or binding.split or not hasattr(target,'renderer'):
        return None
    child=binding.child
    def current():
        data,_=stream.feed.latest(max_age=.65)
        latest=stream.feed.viewport()
        return bool(data and data[:2]==version and latest and latest.key==view.key and view.page==version[0][0]
                    and binding.page==view.page and child and binding.child==child and not binding.split
                    and target.valid() and not target.active() and verify())
    if not current():
        return False
    return browser_click(target,rect,point,current,interrupted)


def dispatch(target,rect,point,verify,interrupted,report,mouse_only=False):
    if not target.active() or (hasattr(target,'has_split') and target.has_split()):
        return False
    page=target.renderer() if hasattr(target,'renderer') else None
    origin=cursor() if page else None
    if not mouse_only:
        sent=browser_click(target,rect,point,lambda:target.active() and verify(),interrupted)
        if sent is not None:
            if sent:
                # 浏览器定向点击没有动系统指针。只移开整次投递期间停在手牌上、没有移动或按键的指针。
                dest=hand_rest(target,page,origin)
                if (dest and not interrupted() and cursor()==origin
                        and not any(u.GetAsyncKeyState(k)&0x8000 for k in (1,2,4,16,17,18))
                        and u.SetCursorPos(*dest)):
                    report('悬停','已将停在手牌上的指针移至桌面空处')
                report('输入','前台浏览器页面')
            return sent
    if not target.active() or interrupted() or not verify():
        return False
    sent=click(target,rect,point,verify,interrupted)
    if sent:
        if origin and cursor()==origin and target.active():
            clear_hover(target,page)
        report('输入','前台鼠标 · 按下前焦点与落点已核对')
    else:
        report('输入','前台鼠标未完成 · 请核对指针、遮挡、焦点或当前步骤')
    return sent


def absolute_down(point):
    # 鼠标在最后一次检查后仍可能被另一个游戏拉走。把虚拟桌面目标与按下放在同一个事件里。
    x,y=(u.GetSystemMetrics(i) for i in (76,77))
    w,h=(u.GetSystemMetrics(i) for i in (78,79))
    if not (0<=point.x-x<w<=65536 and 0<=point.y-y<h<=65536):
        return None
    return Mouse(dx=((point.x-x)*65536+32768)//w,dy=((point.y-y)*65536+32768)//h,
                 dwFlags=0x8000|0x4000|0x0001|0x0002)


def click(target,rect,point,verify=None,interrupted=stopped):
    # 仅在前台窗口、点击位置、窗口大小和焦点全部吻合时投递。没有重试。
    x,y,w,h=rect
    px,py=point
    if not (0<px<w and 0<py<h) or not target.active() or target.rect((w,h))!=rect:
        return False
    pos=wt.POINT(x+px,y+py)
    def ready():
        hit=u.WindowFromPoint(pos)
        return (hit and u.GetAncestor(hit,2)==target.hwnd and target.active()
                and not (hasattr(target,'has_split') and target.has_split())
                and not interrupted() and target.rect((w,h))==rect
                and not any(u.GetAsyncKeyState(k)&0x8000 for k in (1,2,4,16,17,18)))
    origin=cursor()
    page=target.renderer() if verify is not None and hasattr(target,'renderer') else None
    rest=hand_rest(target,page,origin)
    if origin is None or not ready() or not u.SetCursorPos(pos.x,pos.y):
        return False
    try:
        if verify is not None:
            time.sleep(.105)
            if not verify():
                return False
        down=absolute_down(pos) if verify is not None else Mouse(dwFlags=2)
        if down is None:
            return False
        events=(Input*2)(Input(0,down),Input(0,Mouse(dwFlags=4)))
        if page and target.renderer()!=page:
            return False
        if not ready() or cursor()!=(pos.x,pos.y):
            return False
        if verify is not None:
            # 同一批发送按下和松开并立即还原指针，可能让按钮在处理按下前就失去悬停。
            if u.SendInput(1,events,ct.sizeof(Input))!=1:
                return False
            try:
                time.sleep(.075)
            finally:
                released=u.SendInput(1,ct.byref(events[1]),ct.sizeof(Input))
                if not released:
                    released=u.SendInput(1,ct.byref(events[1]),ct.sizeof(Input))
            time.sleep(.10)
            return released==1
        sent=u.SendInput(2,events,ct.sizeof(Input))
        if sent==1:
            u.SendInput(1,ct.byref(events[1]),ct.sizeof(Input))
        return sent==2
    finally:
        # 单击校验窗自行核对并还原指针。用户主动移动或按住鼠标时不夺回控制。
        if verify is not None and cursor()==(pos.x,pos.y) and not any(
                u.GetAsyncKeyState(k)&0x8000 for k in (1,2,4)):
            if rest and hand_rest(target,page,origin)==rest:
                u.SetCursorPos(*rest)
            else:
                u.SetCursorPos(*origin)
