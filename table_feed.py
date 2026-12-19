"""窗口助手的网络识别和牌风档案的历史牌谱导入共用本机接收端。"""
import json
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from seat_activity import SeatMemory

ORIGIN='chrome-extension://dpfggfolmpepnjcbbldamfebljebkjfo'
ADDRESS=('127.0.0.1',38647)


@dataclass(frozen=True)
class Viewport:
    page: str
    width: int
    height: int
    layout: int
    hover: int | None = None
    staged: bool = False

    @property
    def key(self):
        return self.page,self.width,self.height,self.layout

    @classmethod
    def parse(cls,page,value):
        if not isinstance(value,dict):
            return None
        w,h,n=(value.get(k) for k in ('width','height','layout'))
        if not (all(type(i) is int for i in (w,h,n)) and 0<w<=65536 and 0<h<=65536 and n>=0):
            return None
        x=value.get('x')
        return cls(page,w,h,n,x if type(x) is int and 0<=x<=1000 else None,value.get('staged') is True)


def timed_record(previous,now,page,revision,record):
    """只信本机首次收到连续步骤的单调时钟。心跳保活不改变弃牌时间。"""
    if not record or record['mode']!='live':
        return record
    current=dict(record,_received=None,_gaps={},_draw_ms={},_activity=None)
    if previous is None:
        return current
    at,old_page,rev,old=previous
    if (old_page!=page or not old or old['mode']!='live' or old['serial']!=record['serial']
            or now-at>1.65 or old.get('ended')):
        return current
    before,after=old['actions'],record['actions']
    if revision==rev and before==after:
        # 心跳只继承计时。结算等状态即使未追加动作也必须立即更新，不能继续投递旧点击。
        current.update(_received=old['_received'],_gaps=old['_gaps'],_draw_ms=old['_draw_ms'])
        return current
    if revision!=rev+1 or len(after)!=len(before)+1 or before!=after[:-1]:
        return current
    current['_received']=now
    current['_gaps']=old['_gaps']
    current['_draw_ms']=old['_draw_ms']
    if old['_received'] is not None and isinstance(before[-1],dict) and isinstance(after[-1],dict):
        # 旧快照同时供日志线程和决策线程使用，不能原地追加后续时差。
        a,b=before[-1],after[-1]
        ms=round((now-old['_received'])*1000)
        if a.get('name')=='DiscardTile' and b.get('name')=='DealTile':
            current['_gaps']={**old['_gaps'],len(before)-1:ms}
        elif (a.get('name')=='DealTile' and b.get('name')=='DiscardTile'
              and a.get('actor')==b.get('actor')):
            current['_draw_ms']={**old['_draw_ms'],len(before):ms}
    return current


class Receiver(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def do_POST(self):
        result=403
        body=b''
        try:
            size=int(self.headers.get('Content-Length','0'))
            if (self.path=='/round' and self.headers.get('Origin')==ORIGIN
                    and self.headers.get('Host')=='127.0.0.1:38647'
                    and self.headers.get_content_type()=='application/json' and 0<size<=2000000):
                self.connection.settimeout(2)
                command=self.server.feed.accept(json.loads(self.rfile.read(size)))
                if command:
                    body=json.dumps(command).encode()
                result=200 if body else 204
        except (ValueError,TypeError,KeyError,RecursionError,TimeoutError):
            result=400
        self.send_response(result)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Content-Type','application/json')
        self.end_headers()
        if body:
            self.wfile.write(body)


class Feed:
    def __init__(self,journal=None):
        self.journal=journal
        self.seats=SeatMemory(getattr(journal,'last_activity',None),getattr(journal,'save_activity',None))
        self.logged=None
        self.lock=threading.Lock()
        self.changed=threading.Event()
        self.tabs={}
        self.view=None
        self.protocol=0
        self.command=None
        self.delivery=None
        self.armed=None
        self.intervened=None
        self.canvas_note=''
        self.canvas_result=None
        self.canvas_sequence=0
        self.hover_release=None
        self.server=None

    def start(self):
        server=ThreadingHTTPServer(ADDRESS,Receiver)
        server.feed=self
        self.server=server
        threading.Thread(target=server.serve_forever,args=(.1,),daemon=True).start()
        return self

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server=None
        with self.lock:
            self.tabs.clear()
            self.view=None
            self.command=None
            self.delivery=None
            self.armed=None
            self.intervened=None
            self.canvas_note=''
            self.canvas_result=None
            self.hover_release=None
            self.changed.set()

    def cancel_input(self):
        with self.lock:
            if self.command or self.armed:
                self._canvas_failed()
            self.command=None
            self.armed=None
            self.delivery=None
            self.hover_release=None

    def _canvas_failed(self):
        if self.canvas_result:
            self.canvas_result=(self.canvas_result[0],'cancelled',time.monotonic())

    def canvas_status(self,version):
        with self.lock:
            if self.canvas_result and self.canvas_result[0]==version:
                _,state,stamp=self.canvas_result
                if state=='pending' and time.monotonic()-stamp>1.5:
                    state='timeout'
                return state,stamp

    def take_intervention(self):
        with self.lock:
            version,self.intervened=self.intervened,None
            return version

    def confirm_input(self,data):
        # 核对请求不应冒充牌局心跳。确认只生效一次，不会重置时差或刷新网络步骤。
        with self.lock:
            if not self.armed or len(self.tabs)!=1:
                return
            tab,version,stamp,until=self.armed
            if (data.get('tab'),data.get('page'),data.get('revision'),data.get('check'))!=(
                    tab,version[0][0],version[1],stamp):
                return
            self.armed=None
            entry=self.tabs.get(tab)
            if not entry or time.monotonic()>=until:
                return
            _,page,rev,record=entry
            if (record and not record.get('ended') and record['mode']=='live'
                    and ((page,record['serial']),rev)==version):
                return {'allow':stamp}

    def take_canvas_note(self):
        with self.lock:
            note,self.canvas_note=self.canvas_note,''
            return note

    def take_hover_release(self,delay=0):
        with self.lock:
            if self.hover_release and time.monotonic()-self.hover_release[2]<delay:
                return None
            item,self.hover_release=self.hover_release,None
            return item

    def viewport(self):
        # 尺寸变化不应产生新的牌局版本，也不能复用上一页的鼠标位置。
        with self.lock:
            if not self.view or len(self.tabs)!=1:
                return None
            at,page,_,_=next(iter(self.tabs.values()))
            age=time.monotonic()-at
            if self.view.page!=page or age>1.65:
                return None
            v=self.view
            return v if age<.24 or v.hover is None else Viewport(v.page,v.width,v.height,v.layout,staged=v.staged)

    def activity(self,record,previous,tab,page,revision):
        if not record or record['mode']!='live' or len(record['actions'])>512:
            return
        if previous and previous[1:3]==(page,revision):
            old=previous[3]
            if (old and old.get('_activity') and old['serial']==record['serial']
                    and old['actions']==record['actions']):
                record['_activity']=old['_activity']
                return
        # 在接收时按顺序处理，决策线程即使跳过结算帧也不会错过最后一次手切。
        from network_round import live_seat
        try:
            actions=record['actions']
            if actions[0]['name']!='NewRound' or len(actions[0]['scores']) not in (3,4):
                return
            seat=live_seat(actions)
            record['_activity']=self.seats.update((tab,page),record,seat)
        except (KeyError,ValueError,IndexError,AttributeError,TypeError,OverflowError):
            # 未确认本家座位前不引用上局座位，确认后从本局第零步补算。
            return

    def queue_input(self,version,point,layout=None,renderer=None):
        with self.lock:
            if self.protocol!=3 or len(self.tabs)!=1 or self.command:
                return False
            if layout and (not self.view or self.view.key!=layout):
                return False
            tab,entry=next(iter(self.tabs.items()))
            at,page,rev,record=entry
            if (not record or record.get('mode')!='live' or record.get('ended')
                    or ((page,record['serial']),rev)!=version or time.monotonic()-at>.65):
                return False
            self.command=tab,version,time.monotonic()+.65,point,renderer
            self.canvas_sequence+=1
            self.canvas_result=(version,'pending',time.monotonic())
            return True

    def accept(self,data):
        if not isinstance(data,dict):
            raise ValueError()
        if 'check' in data:
            return self.confirm_input(data)
        tab,page,revision,record=(data[k] for k in ('tab','page','revision','round'))
        if not isinstance(tab,int) or not isinstance(page,str) or len(page)>64 or not isinstance(revision,int):
            raise ValueError()
        if record is not None and (not isinstance(record,dict) or record.get('mode') not in ('live','replay','watch')
                or not isinstance(record.get('serial'),int) or not isinstance(record.get('actions'),list)
                or (record['mode']=='watch' and (record['actions'] or record.get('players') not in (3,4)))
                or (record['mode']!='watch' and not 1<=len(record['actions'])<=4096)):
            raise ValueError()
        with self.lock:
            now=time.monotonic()
            self.tabs={k:v for k,v in self.tabs.items() if now-v[0]<3.5}
            if tab in self.tabs and self.tabs[tab][1]==page and self.tabs[tab][2]>revision:
                return
            if len(self.tabs)<8 or tab in self.tabs:
                self.protocol=data.get('protocol',1)
                view=Viewport.parse(page,data.get('view'))
                ack=data.get('canvas')
                if self.delivery and isinstance(ack,dict) and (tab,page,ack.get('id'))==self.delivery[:3]:
                    if not self.command and self.canvas_result and self.canvas_result[0]==self.delivery[3]:
                        self.canvas_result=(self.delivery[3],str(ack.get('state')),now)
                    # 扩展只能证明事件是否派发。弃牌成功仍由后续牌局动作独立核对。
                    self.canvas_note={'sent':'已向画布派发操作，等待牌局回执','blocked':'目标画布不可用或操作已过期',
                                      'noFrame':'已派发，但期间未观察到网页刷新帧，请检查页面是否暂停',
                                      'manual':'画布另有按下，本次派发已中止',
                                      'stale':'页面或步骤已改变，取消派发'}.get(str(ack.get('state')),'')
                    if ack.get('state')=='manual':
                        self.intervened=self.delivery[3]
                    if (ack.get('state') in ('sent','noFrame') and self.delivery[4] and view
                            and view.key==self.delivery[5] and record and record['serial']==self.delivery[3][0][1]):
                        self.hover_release=(self.delivery[4],view.key,now)
                    self.delivery=self.armed=None
                if (view and view.key)!=(self.view and self.view.key):
                    self.armed=None
                    if self.command:
                        self.canvas_note='页面或分栏尺寸变化，撤销待发点击'
                        self._canvas_failed()
                    self.command=None
                self.view=view
                previous=self.tabs.get(tab) if len(self.tabs)==1 else None
                record=timed_record(previous,now,page,revision,record)
                if not self.tabs or (len(self.tabs)==1 and tab in self.tabs):
                    self.activity(record,previous,tab,page,revision)
                self.tabs[tab]=(now,page,revision,record)
                self.changed.set()
                if self.journal and self.journal.enabled and len(self.tabs)==1 and record and record['mode']!='watch':
                    key=(page,record['serial'])
                    if self.logged!=(key,revision):
                        # 只排队，解析和文件操作不能阻塞接收端。心跳不重复写入。
                        self.journal.network(key,record)
                        self.logged=key,revision
                if self.command:
                    # 只在同一标签、同一页面、同一小局和同一网络步骤的下一次心跳投递一次。
                    target,version,until,point,renderer=self.command
                    self.command=None
                    if (now<until and self.protocol==3 and tab==target and len(self.tabs)==1
                            and record and record['mode']=='live' and not record.get('ended')
                            and ((page,record['serial']),revision)==version):
                        stamp=str(time.monotonic_ns())
                        self.delivery=(tab,page,stamp,version,renderer,view.key if view else None)
                        self.armed=(tab,version,stamp,now+.5)
                        return dict(page=page,revision=revision,serial=record['serial'],point=point,id=stamp,recheck=True)
                    self.canvas_note='待发点击已过期或牌局已变化，未投递'
                    self._canvas_failed()

    def latest(self,max_age=3.5):
        with self.lock:
            active=[v for v in self.tabs.values() if time.monotonic()-v[0]<3.5]
            if len(active)!=1:
                return None,'多个雀魂页面' if active else '等待扩展'
            if time.monotonic()-active[0][0]>max_age:
                return None,'等待扩展心跳'
            _,page,revision,record=active[0]
            if not record:
                return None,('等待开局' if self.protocol in (2,3) else '旧扩展，请重新加载')
            return ((page,record['serial']),revision,record),''

