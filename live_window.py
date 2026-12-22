"""牌桌事件和窗口画面分别处理。点击以最新网络步骤和选定窗口为准。"""
import threading
from uuid import uuid4
from dataclasses import replace
import cv2
from time import monotonic
from PySide6.QtCore import Qt,QThread,Signal,QTimer,QRectF
from PySide6.QtGui import QColor,QPainter,QFont,QPen
from studio_ui import Choice
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QMessageBox,
                               QPushButton,QLabel,QFrame)
from windows_capture import WindowsCapture
from engine import label
from live_logic import Analyzer,Reading,same_hand,fingerprint,ModeMismatch,still_valid
from table_mode import mode_name,viewport
from table_read import SEATS
from presentation import PromptStability,HandLayout
from river import river_matches
from click_check import ClickCheck
from table_feed import Feed
from network_session import NetworkSession
from live_decision import Decisions
from five_slots import FiveSlots
from network_round import settlement
from network_layout import table_area,project,followup,opening_delay,chi_pair,chi_choice,use_five_backup
from network_auto import NetworkGate,followup_box
from overlay_hints import PASS,Hint,visual_hints,tile_tag
from overlay_panel import InfoPanel,draw_panel
import window_input as win
import call_switch
from studio_ui import Banner,Switch,card,label as caption,separator
from activity_log import ActivityLog
from live_shortcuts import START,TOGGLE,ShortcutBar


class Stream(QThread):
    result=Signal(object,float)
    decision_ready=Signal()
    message=Signal(str)
    status_event=Signal(str,str)

    def __init__(self,target,with_river=False,auto=False,network=False,dynamic=False,journal=None,reconnect=False,pure=None,fallback=False,replay_capture=False,base_style=False):
        super().__init__()
        self.target=target
        self.latest=None
        self.wake=threading.Event()
        self.cancel=threading.Event()
        self.error=''
        self.pure=network if pure is None else pure
        self.fallback=fallback
        # 牌谱只提供完整事件，当前播放位置需要用窗口画面对齐。实战断联兜底单独授权。
        self.replay_capture=fallback or replay_capture
        self.review_only=replay_capture and not fallback
        self.watch_players=None
        self.fives=FiveSlots()
        self.visual_since=None
        self.visual_kind=''
        self.visual_key=None
        self.visual_issue=''
        self.with_river=with_river
        self.auto=auto
        self.dynamic=dynamic
        self.base_style=base_style
        self.log_id=uuid4().hex
        self.journal=journal
        self.feed=Feed(journal) if network else None
        self.decisions=Decisions(self.feed,dynamic,journal is not None,base_style) if network else None
        if self.decisions and self.pure:
            self.decisions.on_ready=self.decision_ready.emit
        self.second=None
        self.live_key=None
        self.view=None
        self.capture_id=None
        self.lifecycle={}
        self.suspended=False
        self.marks_hidden=False
        self.reconnect=reconnect

    def report(self,event,reason):
        # 连续重试可能使用同一通道，每次投递和用户交接都要单独留痕。
        if event in ('交接','输入') or self.lifecycle.get(event)!=reason:
            self.lifecycle[event]=reason
            self.status_event.emit(event,reason)
            if self.journal:
                self.journal.lifecycle(self,event,reason)

    def recoverable(self):
        return bool(self.reconnect and (self.feed or self.review_only))

    def open_capture(self):
        bound=self.target
        capture=WindowsCapture(window_hwnd=bound.hwnd,cursor_capture=False)
        token=self.capture_id=object()
        @capture.event
        def on_frame_arrived(frame,ctrl):
            if (self.cancel.is_set() or self.capture_id is not token or self.target is not bound or not bound.valid()
                    or (hasattr(bound,'has_split') and bound.has_split())):
                on_closed()
                ctrl.stop()
                return
            now=monotonic()
            last=self.latest
            if last is None or now-last[0]>=.095:
                pixels=frame.frame_buffer.copy()
                if self.capture_id is token:
                    self.latest=(now,pixels)
                    self.wake.set()

        @capture.event
        def on_closed():
            if self.capture_id is token:
                self.capture_id=None
                self.wake.set()
        return capture.start_free_threaded()

    def release_capture(self,control):
        self.capture_id=None
        if control is not None and not control.is_finished():
            control.stop()

    def stop(self):
        self.cancel.set()
        self.wake.set()

    def run(self):
        control=None
        self.report('识别','启动')
        try:
            if self.feed:
                try:
                    self.feed.start()
                    self.decisions.start()
                except OSError:
                    self.error='本机牌桌端口 38647 已占用，请停止其他网络会话'
                    return
            if self.pure and not self.replay_capture:
                self.report('定位','纯网络 · 未启动截图')
                # 纯网络只等停止或用户主动切换到只读，期间不初始化采集器。
                while not self.cancel.is_set() and not self.replay_capture:
                    self.wake.wait()
                    self.wake.clear()
                if self.cancel.is_set():
                    return
            trace=self.journal is not None
            network=NetworkSession(self.feed,trace=trace,decisions=self.decisions,
                                   base_style=self.base_style) if self.feed else None
            reader=None
            epoch=None
            last_frame=monotonic()
            while not self.cancel.is_set():
                if self.replay_capture:
                    # 只在断联或同步牌谱时采集。重连后释放采集器，下次断联重新建立局内记忆。
                    if epoch!=self.visual_since:
                        self.release_capture(control)
                        control=self.latest=self.view=reader=None
                        epoch=self.visual_since
                        # 观战仅识别当前视角可见的牌，不把旁观者当成本家，不消费实战动作。
                        network=(NetworkSession(self.feed,trace=trace,decisions=self.decisions,
                                                base_style=self.base_style)
                                 if self.feed and self.visual_kind!=WATCH_NOTE else None)
                    if epoch is None:
                        self.wake.wait(.2)
                        self.wake.clear()
                        continue
                if reader is None:
                    reader=Analyzer(self.watch_players,self.with_river,network,self.auto and not self.replay_capture,self.dynamic,trace)
                    if self.visual_kind==WATCH_NOTE:
                        reader.observing=True
                        reader.log_epoch=int(epoch*1_000_000)
                target=self.target
                if not target:
                    self.release_capture(control)
                    control=self.latest=None
                    self.cancel.wait(.2)
                    continue
                valid=target.valid()
                if not valid or self.capture_id is None or monotonic()-last_frame>6:
                    # 采集和网络接收独立，等待窗口时保留局内记忆和推理线程。
                    if control is not None or not valid:
                        reason='窗口暂不可用' if not valid else '采集关闭' if not self.capture_id else '画面超时'
                        self.report('采集',reason)
                        self.release_capture(control)
                        control=None
                        self.latest=None
                        if not self.recoverable():
                            self.error=reason+'，已停止'
                            break
                        self.cancel.wait(.4)
                        if (self.target is not target or not target.valid() or self.cancel.is_set()
                                or epoch!=self.visual_since):
                            continue
                    self.wake.clear()
                    try:
                        control=self.open_capture()
                    except Exception as ex:
                        self.capture_id=None
                        self.report('采集','启动失败 '+type(ex).__name__)
                        if not self.recoverable():
                            raise
                        self.cancel.wait(1)
                        continue
                    last_frame=monotonic()
                if not self.wake.wait(.25):
                    continue
                self.wake.clear()
                if self.cancel.is_set():
                    break
                if not self.capture_id or not self.latest:
                    continue
                stamp,frame=self.latest
                last_frame=stamp
                self.report('采集','收到画面')
                try:
                    if self.auto and self.feed and not self.replay_capture:
                        # 允许先启动再开局。没有动作时不在大厅、加载动画或结算面板上寻找按钮。
                        data,reason=self.feed.latest()
                        if not data or data[2]['mode']!='live' or data[2].get('ended'):
                            self.message.emit((reason or '等待新局')+' · 暂停点击')
                            continue
                    if self.replay_capture and (epoch!=self.visual_since or stamp<epoch):
                        continue
                    self.view=(frame.shape[:2],viewport(frame))
                    # 立直后不可打的牌可能变暗，组合菜单也会遮挡手牌。此阶段按原位置重新辨认目标。
                    old=self.second
                    if old and self.feed and old.view==self.view[1] and old.size==frame.shape[:2][::-1]:
                        data,_=self.feed.latest()
                        if data and data[:2]==old.netid[0]:
                            l,t,r,b=old.view
                            rgb=cv2.cvtColor(cv2.resize(frame[t:b,l:r],(1920,1080)),cv2.COLOR_BGR2RGB)
                            box=followup_box(rgb,old)
                            if box:
                                self.result.emit(replace(old,button=box,plan=replace(old.plan,phase='second'),hints=(),
                                                         stamp=fingerprint(frame,old.view)),stamp)
                            continue
                    reader.auto=self.auto and not self.replay_capture
                    reading=reader.read(frame)
                    if reading.dialog:
                        self.message.emit('弹窗遮挡，等待牌桌恢复')
                        continue
                except ModeMismatch as ex:
                    if self.feed:
                        self.report('视觉','人数冲突，等待网络确认')
                        self.message.emit('等待人数确认')
                        continue
                    self.error=str(ex)
                    break
                except ValueError as ex:
                    self.message.emit(str(ex))
                    continue
                except Exception as ex:
                    if not self.feed:
                        raise
                    self.report('视觉','识别异常 '+type(ex).__name__)
                    self.message.emit('画面识别异常，等待新帧')
                    self.cancel.wait(.1)
                    continue
                self.report('视觉','已定位')
                if not self.cancel.is_set():
                    self.result.emit(reading,stamp)
        except Exception as ex:
            self.error='窗口识别停止 · '+str(ex)[:160]
            self.report('异常',type(ex).__name__)
        finally:
            self.report('识别','窗口识别异常' if '异常' in self.lifecycle else self.error or '结束')
            self.cancel.set()
            if self.feed:
                self.decisions.close()
                self.feed.close()
            if control is not None:
                try:
                    self.release_capture(control)
                except Exception:
                    self.error='窗口采集已关闭'
            self.latest=None


class Overlay(QWidget):
    def __init__(self,settings=None):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|
                         Qt.WindowTransparentForInput|Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.reading=None
        self.note=''
        self.key_hint=''
        self.position=None
        self.visual=None
        self.panel=InfoPanel(settings)
        self.muted=False

    def hideEvent(self,event):
        self.panel.hide()
        super().hideEvent(event)

    def panel_lines(self):
        obs=self.reading
        # 逐张变化的牌河统计保留在主窗口。对手正常摸切时让独立文字窗保持静止。
        river=obs.river_note
        if obs.netid and obs.source.startswith('网络'):
            river=' · '.join(river.split(' · ')[:2])
            if obs.response_note:
                river+=' · '+obs.response_note
        return obs.advice,self.note+self.key_hint,river,obs.strategy

    def align(self,rect,behind=None):
        changed=self.position!=(rect,behind)
        if behind:
            ok=win.follow(int(self.winId()),behind,rect,changed)
        else:
            ok=not changed or win.place(int(self.winId()),rect)
        if ok:
            self.position=rect,behind
            # 失焦时只在原浮层内绘制，不让可拖动窗口压在其他程序上。
            visible=self.panel.isVisible()
            if behind or not self.reading or not self.reading.players:
                self.panel.hide()
            else:
                live=bool(self.reading.netid and self.reading.source.startswith('网络'))
                ok=self.panel.sync(rect,self.reading.view,self.panel_lines(),live)
            if visible!=self.panel.isVisible():
                self.update()
        return ok

    def display(self,reading,rect,note,behind=None):
        self.reading=reading
        self.note=note
        if self.muted:
            return True
        if not self.isVisible():
            self.position=self.visual=None
            self.show()
        if not self.align(rect,behind):
            self.hide()
            return False
        visual=(reading.view,reading.size,reading.target,reading.button,reading.reach_tile,
                reading.call,reading.skip,reading.check_reach,reading.hints,reading.indicators,reading.verified,
                tuple(r.level for r in reading.risks),reading.river if reading.show_river else (),
                tuple((t['name'],tuple(t['quad']),t['low']) for t in reading.cards),
                None if self.panel.isVisible() else self.panel_lines(),
                visual_hints(reading) if not reading.menu and not reading.hints else ())
        if visual!=self.visual:
            self.visual=visual
            self.update()
        return True

    def paintEvent(self,event):
        obs=self.reading
        if not obs:
            return
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x,y,r,b=obs.view
        p.scale(self.width()/obs.size[0],self.height()/obs.size[1])
        p.translate(x,y)
        p.scale((r-x)/1920,(b-y)/1080)
        font=QFont('Microsoft YaHei UI')
        font.setPixelSize(23)
        font.setBold(True)
        p.setFont(font)
        for i,t in enumerate(obs.cards):
            l,top,right,bot=t['quad']
            best=i==obs.target
            text,low,bonus=tile_tag(obs,i)
            tint=QColor('#ffcf57' if best else '#e8c3ff' if text.startswith('立直') else '#ff884d' if low else '#6aeac5')
            box=QRectF(l+2,top+2,right-l-4,bot-top-4)
            p.setPen(QPen(QColor('#0b1725'),8 if best else 5))
            p.drawRoundedRect(box,6,6)
            p.setPen(QPen(tint,5 if best else 2))
            p.drawRoundedRect(box,6,6)
            tag=QRectF(l+1,top-35,right-l-2,34)
            p.fillRect(tag,tint)
            p.setPen(QColor('#061925'))
            font.setPixelSize(min(23,int((tag.width()-4)/len(text))))
            p.setFont(font)
            p.drawText(tag,Qt.AlignCenter,text)
            if i<len(obs.risks) and not low:
                from defense import LEVELS,COLORS
                risk=obs.risks[i]
                p.save()
                font.setPixelSize(17)
                p.setFont(font)
                band=QRectF(l+3,bot-26,right-l-6,23)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(COLORS[risk.level]))
                p.drawRoundedRect(band,4,4)
                p.setPen(QColor('#091725'))
                p.drawText(band,Qt.AlignCenter,LEVELS[risk.level])
                p.restore()
            if low or bonus:
                p.save()
                font.setPixelSize(17)
                p.setFont(font)
                p.setPen(Qt.NoPen)
                for left,w,txt,color in ((l+1,40,'待核' if low else '','#ff985c'),
                                          (right-40,39,('宝' if bonus==1 else f'宝{bonus}') if bonus else '','#e8c3ff')):
                    if txt:
                        badge=QRectF(left,top-61,w,25)
                        p.setBrush(QColor(color))
                        p.drawRoundedRect(badge,5,5)
                        p.setPen(QColor('#121329'))
                        p.drawText(badge,Qt.AlignCenter,txt)
                        p.setPen(Qt.NoPen)
                p.restore()
            font.setPixelSize(23)
            p.setFont(font)
        if obs.river and obs.show_river:
            font.setPixelSize(14)
            p.setFont(font)
            for mark in obs.river:
                left,top,right,bottom=mark.box
                if right<=left or bottom<=top:
                    continue
                box=QRectF(left,top,right-left,bottom-top)
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor('#102742'),5))
                p.drawRoundedRect(box,4,4)
                p.setPen(QPen(QColor('#78caff'),2))
                p.drawRoundedRect(box,4,4)
                text=label(mark.name)
                tag_width=44 if mark.name.startswith('0') else 32
                if mark.style and mark.seat!='own':
                    # 右侧单字只表示弃牌方式，浅蓝色仍表示已核对的牌河位置。
                    text+='·'+mark.style[0]
                    tag_width+=19
                tag=QRectF(left,top-4,min(tag_width,right-left),17)
                p.fillRect(tag,QColor('#78caff'))
                p.setPen(QColor('#071a34'))
                if tag.width()<tag_width:
                    font.setPixelSize(11)
                    p.setFont(font)
                p.drawText(tag,Qt.AlignCenter,text)
                if tag.width()<tag_width:
                    font.setPixelSize(14)
                    p.setFont(font)
            font.setPixelSize(23)
            p.setFont(font)
        hints=obs.hints
        if not hints and obs.button:
            if obs.plan and obs.plan.phase=='second' and obs.plan.op==7:
                hints=()
            else:
                text='选这组' if obs.plan else '建议拔北' if obs.players==3 else ''
                hints=(Hint(obs.button,text,True),)
        elif not hints and not obs.menu:
            hints=visual_hints(obs)
        for hint in hints:
            left,top,right,bottom=hint.box
            box=QRectF(left,top,right-left,bottom-top)
            tint=QColor('#ffcf57' if hint.best else '#80e1d1')
            if not hint.banner:
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor('#0b1725'),8 if hint.best else 5))
                p.drawRoundedRect(box,12,12)
                p.setPen(QPen(tint,5 if hint.best else 2))
                p.drawRoundedRect(box,12,12)
            if hint.text:
                width=max(104,min(266,len(hint.text)*26+32))
                tag=QRectF(box.center().x()-width/2,top-47,width,41)
                p.setPen(QPen(QColor('#0b1725'),3))
                p.setBrush(tint if hint.best else QColor('#0e232e'))
                p.drawRoundedRect(tag,9,9)
                font.setPixelSize(24 if hint.best else 21)
                p.setFont(font)
                p.setPen(QColor('#0b1725') if hint.best else tint)
                p.drawText(tag,Qt.AlignCenter,hint.text)
        if not self.panel.isVisible():
            p.translate(*self.panel.point)
            draw_panel(p,self.panel_lines())
        p.end()


def prepare_pass_hover(stream,gate,obs,rect,now):
    # 先跨刷新周期悬停，再让下一次轮询核对心跳和操作。不能在界面线程里睡眠等动画。
    if obs.button!=PASS or obs.plan.op!=0:
        return False
    target=stream.target
    binding=getattr(target,'binding',None)
    if not binding or not binding.view or (target.active() and not binding.split):
        return False
    page=target.renderer()
    view=stream.feed.viewport()
    if (not page or page[0]!=rect or not view or view.key!=binding.view.key
            or view.page!=obs.netid[0][0][0] or binding.child!=page[2]):
        gate.reset()
        return True
    if gate.hover_page:
        if gate.hover_page!=(page,view.key):
            gate.reset()
            return True
        return now<gate.until
    if obs.offered_at is not None and obs.offered_at+obs.budget_ms/1000-now<1.1:
        return False
    x,y=obs.center()
    if win.move_in_page(target,page,(rect[0]+x,rect[1]+y)):
        gate.hover_page=(page,view.key)
        gate.until=now+.16
        stream.report('输入',f'第{obs.netid[2]}步 · 已发送跳过悬停 · 等待160毫秒后复核')
        return True
    return False


def send_action(stream,obs,rect,verify,interrupted,retry=False):
    if not obs.netid or not stream.feed or interrupted() or not verify():
        return False
    binding=getattr(stream.target,'binding',None)
    split=bool(binding and binding.split)
    active=stream.target.active()
    # 前台弃牌也可由已绑定的网页画布直接接收。操作按钮和立直两步走同一条前台校验路径。
    staged=bool(binding and binding.view and getattr(binding.view,'staged',False))
    use_canvas=(active and not split and not retry and staged and obs.plan.op==1
                and not obs.button and win.can_background(stream))
    if split or not active or use_canvas:
        if not win.can_background(stream):
            return False
        x,y=obs.center()
        if not split and not active and retry:
            # 只在上一轮画布已派发、步骤仍未变化时轮换跳过通道。指针在网页内则保持画布路径。
            def off_page():
                point=win.cursor()
                page=stream.target.renderer()
                if not point or not page or page[0]!=rect or page[2]!=binding.child:
                    return False
                l,t,r,b=page[1]
                return not (l<=point[0]-rect[0]<r and t<=point[1]-rect[1]<b)
            native=not staged
            if staged and obs.button==PASS and obs.plan.op==0 and obs.plan.options and set(obs.plan.options)<={2,3,5}:
                status=stream.feed.canvas_status(obs.netid[0])
                if status and status[0]=='pending':
                    return False
                native=bool(status and status[0]=='sent' and off_page())
            if native:
                def current():
                    return (not staged or off_page()) and verify()
                sent=win.background_click(stream,obs.netid[0],rect,(x,y),current,interrupted)
                if sent is not None:
                    if sent:
                        stream.report('输入','后台子窗口补点 · 等待牌局回执')
                    return sent
        l,t,r,b=obs.view
        if r<=l or b<=t or interrupted() or not verify():
            return False
        view=binding.view if binding else None
        renderer=stream.target.renderer() if view and hasattr(stream.target,'renderer') else None
        if stream.feed.queue_input(obs.netid[0],((x-l)/(r-l),(y-t)/(b-t)),view.key if view else None,renderer):
            channel='前台画布' if use_canvas else '分屏画布' if split else '后台补点画布' if retry else '后台画布'
            stream.report('输入',channel+' · 等待牌桌回执')
            return True
        return False
    # 单栏前台保留已验证位置的系统点击，分屏、失焦均已在上方分流。
    direct=bool(obs.button) or obs.plan.op==7 or obs.plan.multiple
    return win.dispatch(stream.target,rect,obs.center(),verify,interrupted,stream.report,mouse_only=retry or direct)


def player_pressed(ui,stream,obs,rect):
    if (not ui.auto or not obs.netid or not obs.plan or ui.wait_step==obs.netid
            or not hasattr(stream.target,'table_pressed') or not stream.target.table_pressed(rect,obs.view)):
        return False
    # 手动点的是哪张要等牌局事件。当前步骤撤销尚未发出的点击，避免紧跟用户再点一次。
    stream.feed.cancel_input()
    state='已投递后检测到手动按下' if ui.gate.sent else '投递前检测到手动按下'
    stream.report('交接',f'第{obs.netid[2]}步 · {state}，本步不再自动点击')
    ui.wait_step=obs.netid
    ui.gate=NetworkGate()
    ui.click_page=ui.blocked_click=None
    return True


def line(*widgets):
    layout=QHBoxLayout()
    layout.setSpacing(12)
    for w in widgets:
        layout.addWidget(w)
    return layout


FALLBACK_NOTE='网络不可用 · 视觉兜底 · 暂停自动点击'
REPLAY_NOTE='牌谱复盘 · 画面定位 · 只读'
WATCH_NOTE='观战 · 当前视角 · 只读'


def fallback_kind(data,reason,review_only=False):
    # 只有主动进入只读模式，才允许在已连接却没有牌局事件时用画面识别。
    if data:
        if data[2]['mode']=='watch':
            return WATCH_NOTE
        if review_only and data[2].get('ended'):
            return WATCH_NOTE
        return REPLAY_NOTE if data[2]['mode']=='replay' else ''
    if review_only and reason!='多个雀魂页面':
        return WATCH_NOTE
    return FALLBACK_NOTE if reason in ('等待扩展','等待扩展心跳') else ''


def network_wait(ui,stream,reason):
    # 网络中断时只显示连接状态。旧手牌和按钮不能延续到另一局，也不能触发点击。
    messages={
        '等待扩展':('网络不可用 · 未收到扩展心跳','保持雀魂标签选中。刚重载过扩展，请在局后刷新雀魂网页。'),
        '等待开局':('扩展已连接 · 等待牌局','实战会自动接入。看牌谱或观战时，在助手中点「切换到只读识别」。'),
        '多个雀魂页面':('检测到多个雀魂页面','请只保留一个雀魂页面。'),
        '牌谱':('已收到牌谱或观战消息','仅网络模式不采集画面。点「切换到只读识别」定位当前进度。'),
        '同步中':('已收到牌局 · 正在计算','等待本局的最新建议。'),
        '已结算':('本局结束 · 等待下一局','已清空上一局的标注。'),
        FALLBACK_NOTE:(FALLBACK_NOTE,'正在核对手牌。刚重载过扩展，请在局后刷新雀魂网页。'),
        REPLAY_NOTE:(REPLAY_NOTE,'正在定位回放进度，请收起牌谱工具列。'),
        WATCH_NOTE:(WATCH_NOTE,'请切到要看的玩家视角，收起左下角工具列，露出底部手牌。'),
        '等待本家座位':('网络已连接 · 等待确认自风','收到本家摸牌或操作选项后自动定位。'),
    }
    title,detail=messages.get(reason,(reason,'已暂停操作，等待新的牌局事件。'))
    if reason in (WATCH_NOTE,REPLAY_NOTE) and stream.visual_issue:
        detail=stream.visual_issue+' · 请保持单栏并收起左下角工具列。'
    if ui.head:
        ui.clear_round()
    ui.state.setText(title)
    ui.details.setText(detail)
    if reason in ('已结算','牌谱','多个雀魂页面') or ui.overlay.muted:
        if ui.overlay.reading:
            ui.overlay.hide()
            ui.overlay.reading=None
        return
    # 留出一次心跳的时间，避免在正常启动及自动切局的间隙闪一下。
    if not getattr(stream,'visual_kind','') and monotonic()-ui.wait_since<1.5:
        return
    geometry=stream.target.page_geometry()
    area=table_area(geometry[1]) if geometry else None
    if not area:
        ui.overlay.hide()
        return
    rect=geometry[0]
    status=Reading(area,rect[2:],[],None,title,reason,None,source='连接状态')
    ui.overlay.display(status,rect,detail,None if stream.target.active() else stream.target.hwnd)


class Live(QWidget):
    def __init__(self):
        super().__init__()
        self.hand_layout=HandLayout()
        self.overlay=Overlay()
        self.journal=None
        self.head=None
        self.replay_view=None
        self.replay_key=None
        self.review_name=''
        self.before_replay_muted=False
        self.worker=None
        self.alert=None
        self.wait_step=None
        self.blocked_click=None
        self.timer=QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.tick)
        self.list=Choice()
        self.list.setMinimumContentsLength(12)
        self.list.setSizeAdjustPolicy(Choice.AdjustToMinimumContentsLengthWithIcon)
        self.list.setPlaceholderText('请选择雀魂窗口')
        self.refresh=QPushButton('刷新')
        self.refresh.clicked.connect(self.reload)
        self.check=QPushButton('测试单击')
        self.check.setToolTip('只在校验框内移动鼠标并单击一次，测试悬浮窗穿透。按 Esc 或 F8 取消。')
        self.check.clicked.connect(self.test_mouse)
        self.mode=Choice()
        self.mode.addItems(['手动出牌 · 悬浮标注','自动打牌'])
        # 来源不随上次会话恢复。每次打开程序都从不截图的纯网络模式开始。
        self.source=Choice()
        self.source.addItems(['仅网络 · 不截图','网络优先 · 视觉兜底','牌谱与观战 · 只读'])
        self.source.setToolTip('仅网络不截图。视觉兜底可在断联时识别画面。只读模式采集所选雀魂窗口，即使没有牌局事件也能看当前视角。')
        self.source.currentIndexChanged.connect(self.configure)
        self.mode.currentIndexChanged.connect(self.configure)
        self.overlay.panel.handover.clicked.connect(self.handover)
        self.river=Switch('牌河蓝框','对手弃牌标注「摸」摸切、「手」手切、「首」庄家首打')
        self.dynamic=Switch('动态攻守','根据点数、排名和对手威胁调整打法')
        self.dynamic.setChecked(True)
        self.dynamic.setToolTip('开启后可根据点数、排名、对手立直及副露调整建议和自动操作。关闭时仍显示风险和攻守评估。')
        self.base_style=Switch('四麻 · 基础牌风','现有策略未改选时参考练习桌自家牌风')
        self.base_style.setChecked(False)
        self.base_style.setToolTip('仅对四麻实时网络建议生效，手动出牌和自动打牌共用。\n已有动态攻守、顺位或末局策略改选时保留该选择。\n三麻和牌谱只读不使用。')
        self.river.setToolTip('随时切换。关闭蓝框后，已确认的弃牌和宝牌指示牌仍参与计算。')
        self.river.toggled.connect(self.refresh_marks)
        self.go=QPushButton('开始连续识别')
        self.go.setObjectName('main')
        self.go.clicked.connect(lambda:self.shortcut(START))
        self.hide_marks=QPushButton('隐藏标注')
        self.hide_marks.setToolTip('隐藏时继续识别、推理、记牌和记录日志，暂停自动点击。牌谱和观战默认隐藏，显示后仍只读。')
        self.hide_marks.setEnabled(False)
        self.hide_marks.clicked.connect(self.toggle_marks)
        self.shortcuts=ShortcutBar(self.shortcut,self)
        self.shortcuts.updated.connect(self.update_keys)
        self.state=caption('等待选择窗口','headline')
        self.details=caption('','sub')
        for w in (self.state,self.details):
            w.setWordWrap(True)
            w.setTextFormat(Qt.PlainText)
        layout=QHBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(14)
        controls=QVBoxLayout()
        controls.setSpacing(6)
        left=QWidget()
        left.setMinimumWidth(330)
        left.setMaximumWidth(390)
        left.setLayout(controls)
        controls.setContentsMargins(0,0,0,0)
        layout.addWidget(left,2)
        right=QVBoxLayout()
        right.setSpacing(12)
        layout.addLayout(right,3)
        self.banner=Banner()
        self.status_layout=QVBoxLayout(self.banner)
        self.status_layout.setSpacing(8)
        self.badge=caption('未启动','tag')
        self.assessment=caption('','gold')
        self.assessment.setWordWrap(True)
        self.assessment.setTextFormat(Qt.PlainText)
        summary=line(self.badge,self.assessment)
        summary.setStretch(1,1)
        self.status_layout.addStretch()
        self.status_layout.addLayout(summary)
        self.status_layout.addWidget(self.state)
        self.status_layout.addWidget(self.details)
        self.review_now=QPushButton('切换到只读识别')
        self.review_now.setToolTip('开始采集选中的雀魂窗口，自动点击关闭。标注默认隐藏。')
        self.review_now.clicked.connect(self.enter_review)
        self.review_now.hide()
        self.status_layout.addWidget(self.review_now,0,Qt.AlignLeft)
        self.status_layout.addStretch()
        self.go.setFixedHeight(42)
        self.hide_marks.setFixedHeight(42)
        controls.addLayout(line(self.go,self.hide_marks))
        right.addWidget(self.banner)
        self.activity=ActivityLog()
        right.addWidget(self.activity,1)
        session,fields=card(5,11)
        controls.addWidget(session)
        fields.addWidget(caption('连接与模式','section'))
        targets=line(self.list,self.refresh)
        targets.setStretch(0,1)
        fields.addLayout(targets)
        self.list.setAccessibleName('雀魂窗口')
        pair=line(caption('模式','muted'),self.mode)
        pair.setStretch(1,1)
        fields.addLayout(pair)
        pair=line(caption('来源','muted'),self.source)
        pair.setStretch(1,1)
        fields.addLayout(pair)
        self.mode_hint=caption('','muted')
        self.mode_hint.setWordWrap(True)
        self.check.setObjectName('quiet')
        fields.addLayout(line(self.mode_hint,self.check))
        strategy,options=card(3,12)
        controls.addWidget(strategy)
        options.addWidget(caption('识别与策略','section'))
        for w in (self.dynamic,self.base_style,self.river):
            w.setFixedHeight(45)
            options.addWidget(w)
        options.addWidget(separator())
        legend=QHBoxLayout()
        for name,color in [('建议','#ffcf63'),('宝牌','#dbb2ff'),('现物','#68d9b6'),('高危','#ff976f'),('极危','#ff676f')]:
            key=caption('●  '+name,'muted')
            key.setStyleSheet('color:'+color)
            legend.addWidget(key)
        options.addSpacing(4)
        options.addLayout(legend)
        controls.addWidget(self.shortcuts)
        controls.addStretch()
        self.dynamic.toggled.connect(lambda on:self.activity.add('系统','动态攻守已开启' if on else '动态攻守已关闭'))
        self.base_style.toggled.connect(lambda on:self.activity.add('系统','基础牌风已开启' if on else '基础牌风已关闭'))
        self.list.currentIndexChanged.connect(self.target_changed)
        self.configure()
        self.set_running(False)

    def update_keys(self):
        run,marks=self.shortcuts.pair
        self.go.setText(('停止识别' if self.worker else '开始识别')+'    '+run)
        action='显示'+self.review_name+'标注' if self.replay_key is not None else '恢复标注'
        self.hide_marks.setText((action if self.overlay.muted else '隐藏标注')+'    '+marks)
        local=self.shortcuts.installed and START not in self.shortcuts.keys.bound
        self.overlay.key_hint='  ·  '+('助手内 ' if local else '')+run+' 停止'

    def set_running(self,running):
        self.assessment.clear()
        self.fit_banner(running)
        self.banner.update()
        self.badge.setText('识别中' if running else '未启动')
        self.go.setObjectName('stop' if running else 'main')
        self.go.style().unpolish(self.go)
        self.go.style().polish(self.go)
        self.shortcuts.set_running(running)

    def fit_banner(self,running):
        self.banner.art=not running and self.width()>=940
        self.status_layout.setContentsMargins(18,14,244 if self.banner.art else 18,14)

    def resizeEvent(self,event):
        self.fit_banner(bool(self.worker))
        super().resizeEvent(event)

    def showEvent(self,event):
        if not self.worker:
            self.reload()

    def reload(self):
        if self.worker:
            return
        old=self.list.currentData()
        self.list.clear()
        for item in win.windows():
            self.list.addItem(f'{item.name}   ·   {item.hwnd:X}',item)
            if old and old==item:
                self.list.setCurrentIndex(self.list.count()-1)
        if self.list.count()==1:
            self.list.setCurrentIndex(0)
        self.list.setPlaceholderText('请选择雀魂窗口' if self.list.count() else '未找到雀魂窗口')
        self.state.setText('窗口已就绪' if self.list.currentData() else '请选择目标窗口' if self.list.count() else '等待雀魂窗口')
        self.details.setText('默认仅网络，不截图。看牌谱或观战时可选择只读来源。' if self.list.count()
                             else '打开雀魂并切到游戏标签页。开始后将持续查找窗口。')
        summary=f'发现 {self.list.count()} 个雀魂窗口' if self.list.count() else '等待雀魂窗口，开始后自动连接'
        if not self.activity.rows or self.activity.rows[-1][2]!=summary:
            self.activity.add('连接',summary)
        self.available()

    def target_changed(self):
        self.list.setToolTip(self.list.currentText())
        if self.list.currentData() and not self.worker:
            self.state.setText('窗口已就绪')
        self.available()

    def test_mouse(self):
        if self.worker or not self.check.isEnabled():
            return
        self.check.setEnabled(False)
        try:
            dialog=ClickCheck(self,self.overlay)
            self.state.setText(dialog.run())
            self.details.setText('校验仅检查本机鼠标和浮层。请在雀魂启用单击出牌。')
            dialog.deleteLater()
        finally:
            self.check.setEnabled(True)

    def configure(self):
        watch=self.source.currentIndex()==2
        self.mode.setEnabled(not watch)
        auto=self.mode.currentIndex()==1 and not watch
        self.overlay.panel.handover.setText('转手动' if auto else '转自动')
        self.check.setVisible(auto)
        self.mode_hint.setText('保持雀魂标签选中，开启自动理牌'
                               +('及单击出牌 · 思考 1–5 秒' if auto else ' · 自动识别三麻和四麻'))
        if watch:
            self.mode_hint.setText('只读当前窗口，标注默认隐藏，不执行点击。')
        if self.worker and not self.worker.cancel.is_set() and self.auto!=auto:
            self.change_driver(auto)
        self.available()

    def handover(self):
        if self.worker and not self.worker.cancel.is_set():
            self.mode.setCurrentIndex(0 if self.auto else 1)

    def change_driver(self,auto):
        # 已发送的点击可能仍在路上。交接时保留这一步，直到牌局真正推进，避免重复点牌。
        stream=self.worker
        if self.alert:
            box,self.alert=self.alert,None
            box.close()
        if stream.feed:
            stream.feed.cancel_input()
        if self.gate.sent:
            self.wait_step=self.gate.before.netid
            stream.report('点击',self.gate.action+'尚未确认，交接后不重发')
        self.auto=stream.auto=auto
        self.last_stamp=monotonic()
        self.gate=NetworkGate()
        stream.second=None
        self.click_page=self.page=self.blocked_click=None
        self.prompts.reset()
        self.overlay.note='自动打牌 · 重新核对' if auto else '手动出牌'
        self.overlay.visual=None
        self.badge.setText('识别中 · 标注已隐藏' if self.overlay.muted else self.overlay.note)
        stream.report('交接','已切到自动打牌' if auto else '已切到手动出牌')

    def available(self):
        self.go.setEnabled(bool(self.worker or not self.list.count() or self.list.currentData()))

    def shortcut(self,key):
        if key==START:
            if self.worker:
                if not self.worker.cancel.is_set():
                    self.stop('已停止识别')
                return
            if not self.check.isEnabled():
                return
            if not self.list.count():
                self.reload()
            if self.list.count()>1 and not self.list.currentData():
                self.state.setText('找到多个窗口，请先选择目标')
                return
            if self.go.isEnabled():
                self.toggle()
        elif key==TOGGLE:
            self.toggle_marks()

    def toggle_marks(self):
        if not self.worker or self.worker.cancel.is_set():
            return
        self.set_marks_hidden(not self.overlay.muted)

    def enter_review(self):
        stream=self.worker
        if not stream or stream.cancel.is_set() or not stream.feed or stream.review_only:
            return
        data,reason=stream.feed.latest()
        if reason=='多个雀魂页面' or (data and data[2]['mode']=='live' and not data[2].get('ended')):
            return
        # 原线程保留扩展缓存和窗口绑定，先撤销输入，再允许只读采集。
        self.review_now.hide()
        self.dismiss_alert()
        self.source.setCurrentIndex(2)
        stream.feed.cancel_input()
        stream.second=None
        self.gate=NetworkGate()
        stream.fallback=False
        stream.review_only=stream.replay_capture=True
        stream.report('来源','已手动切换到牌谱与观战 · 只读')
        self.tick()
        stream.wake.set()

    def sync_replay_marks(self,data,reason):
        # 按页面和整份牌谱记住开关。跳步、换局或短暂丢失心跳都不能覆盖手动选择。
        kind=fallback_kind(data,reason,self.worker.review_only)
        if kind in (WATCH_NOTE,REPLAY_NOTE):
            key=data[0] if data and data[2]['mode'] in ('watch','replay') else self.worker.log_id
            if key==self.replay_key:
                return
            # 先用画面接入，稍后补到牌谱消息时仍沿用用户刚刚按 F9 选的状态。
            keep_visibility=self.replay_key is not None and self.worker.log_id in (key,self.replay_key)
            if self.replay_key is None:
                self.before_replay_muted=self.overlay.muted
            self.replay_key=key
            watch=kind==WATCH_NOTE
            self.review_name='观战' if watch else '牌谱'
            self.worker.watch_players=data[2].get('players') if watch and data else None
            self.worker.visual_key=None
            self.replay_view=None
            self.clear_round()
            self.set_marks_hidden(self.overlay.muted if keep_visibility else True)
        elif self.replay_key is not None and (data or reason=='等待开局'):
            self.replay_key=self.replay_view=None
            self.worker.watch_players=None
            self.review_name=''
            self.clear_round()
            self.set_marks_hidden(self.before_replay_muted)

    def set_marks_hidden(self,hidden):
        self.overlay.muted=hidden
        self.worker.marks_hidden=self.overlay.muted
        if self.overlay.muted:
            self.click_page=None
        if self.worker.feed:
            self.worker.feed.cancel_input()
        self.gate.reset()
        self.overlay.hide()
        self.overlay.reading=None
        self.prompts.reset()
        self.badge.setText('识别中 · 标注已隐藏' if self.overlay.muted else '识别中')
        self.update_keys()
        self.worker.report('标注','隐藏，继续识别' if self.overlay.muted else '恢复')
        # 恢复交给下次网络轮询或新画面，不能重放隐藏前的按钮和动作。

    def toggle(self):
        if self.worker:
            self.stop()
            return
        target=self.list.currentData()
        if not target or not target.valid():
            self.reload()
            target=self.list.currentData()
            if not target and self.list.count():
                self.state.setText('请选择目标窗口')
                return
        watch=self.source.currentIndex()==2
        self.auto=self.mode.currentIndex()==1 and not watch
        self.gate=NetworkGate()
        self.next_window_check=0
        self.page=None
        self.click_page=None
        self.blocked_click=None
        self.focused=False
        self.prompts=PromptStability()
        self.head=None
        self.detail_time=0
        self.changing=False
        self.last=0
        self.last_stamp=0
        self.count=0
        self.reason=''
        for w in (self.source,self.list,self.refresh,self.check,self.dynamic,self.base_style):
            w.setEnabled(False)
        self.overlay.muted=False
        self.hide_marks.setText('隐藏标注')
        self.hide_marks.setEnabled(True)
        self.worker=Stream(target,with_river=self.river.isChecked(),auto=self.auto,network=True,
                           dynamic=self.dynamic.isChecked(),journal=self.journal,reconnect=True,
                           pure=True,fallback=self.source.currentIndex()==1,replay_capture=watch,
                           base_style=self.base_style.isChecked())
        self.wait_since=monotonic()
        self.activity.reset_session()
        self.activity.add('系统',self.source.currentText() if watch else self.mode.currentText()+'  ·  '+self.source.currentText())
        self.worker.status_event.connect(self.activity.report)
        self.worker.report('来源',self.source.currentText())
        self.set_running(True)
        self.hand_layout=HandLayout()
        # 决策完成后立即交给主线程。定时器仍负责窗口位置变化、断线及点击计时。
        self.worker.decision_ready.connect(self.tick,Qt.QueuedConnection)
        self.worker.result.connect(self.ready)
        self.worker.message.connect(self.waiting)
        self.worker.finished.connect(self.finished)
        self.state.setText('等待网络牌桌' if target else '等待雀魂窗口')
        self.details.setText('正在连接本机扩展，请保持雀魂标签选中。')
        if watch:
            self.replay_key=self.worker.log_id
            self.review_name='观战'
            self.set_marks_hidden(True)
            self.state.setText(WATCH_NOTE)
            self.details.setText('正在等待观战画面，请收起工具列。')
        self.timer.start()
        self.worker.start()

    def stop(self,reason='已停止'):
        self.review_now.hide()
        self.dismiss_alert()
        self.overlay.hide()
        self.timer.stop()
        if self.worker:
            if self.worker.feed:
                self.worker.feed.cancel_input()
            self.worker.report('停止请求',reason)
            self.reason=reason
            self.go.setEnabled(False)
            self.worker.stop()
            self.state.setText(reason)

    def finished(self):
        self.review_now.hide()
        self.dismiss_alert()
        # 牌风档案页会按页面和牌谱版本核对刚才的观测座位。
        self.replay_key=None
        self.review_name=''
        self.head=None
        self.hide_marks.setEnabled(False)
        self.hide_marks.setText('隐藏标注')
        self.overlay.muted=False
        self.timer.stop()
        self.overlay.hide()
        self.overlay.reading=None
        worker=self.worker
        self.worker=None
        self.state.setText(self.reason or worker.error or '目标窗口已关闭或切换')
        worker.deleteLater()
        self.details.setText('可以重新选择窗口或更改设置。')
        self.set_running(False)
        for w in (self.mode,self.source,self.list,self.refresh,self.check,self.river,self.dynamic,self.base_style):
            w.setEnabled(True)
        self.configure()

    def dismiss_alert(self):
        box,self.alert=self.alert,None
        self.wait_step=None
        if box:
            box.close()
        self.mode.setEnabled(self.source.currentIndex()!=2)

    def warn_click(self,reason):
        stream=self.worker
        if not self.auto or not stream or stream.cancel.is_set():
            return
        detail=reason+'。\n自动模式仍在运行。只重试当前仍有效的操作，步骤变化后按新局面处理。'
        if self.alert:
            self.alert.setInformativeText(detail)
            return
        self.activity.add('提醒',reason+' · 保持自动')
        stream.report('提醒',reason)
        # 弹窗不抢焦点，不撤销已有的待确认动作。关闭或按 Esc 只收起提醒。
        box=self.alert=QMessageBox(self)
        box.setWindowTitle('雀研室 · 点击提醒')
        box.setWindowModality(Qt.NonModal)
        box.setWindowFlag(Qt.WindowStaysOnTopHint,True)
        box.setAttribute(Qt.WA_ShowWithoutActivating,True)
        box.setIcon(QMessageBox.Warning)
        box.setText('点击结果待核对 · 仍在自动打牌')
        box.setInformativeText(detail)
        keep=box.addButton('知道了',QMessageBox.RejectRole)
        manual=box.addButton('改为手动',QMessageBox.ActionRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        def resolved(_):
            box.deleteLater()
            if self.alert is not box or self.worker is not stream:
                return
            self.alert=None
            if box.clickedButton() is manual:
                self.mode.setCurrentIndex(0)
                if self.auto:
                    self.change_driver(False)
        box.finished.connect(resolved)
        box.show()

    def click_paused(self,obs):
        if self.wait_step:
            if not obs.netid or (obs.netid[0][0],obs.netid[1:])==(self.wait_step[0][0],self.wait_step[1:]):
                return '请手动完成这一步，下一步自动恢复'
            self.wait_step=None
        return ''

    def refresh_marks(self,checked):
        if self.worker and self.overlay.reading:
            self.overlay.reading.show_river=checked
            self.overlay.update()

    def network_text(self,stream,data,active):
        """只需网络局面就更新文字。窗口矩形用于放置信息框，不需要识别出任何一张牌。"""
        decisions=getattr(stream,'decisions',None)
        if not decisions:
            return
        if not data or data[2]['mode']!='live' or data[2].get('ended'):
            if self.head:
                self.clear_round()
            return
        snap=decisions.current
        if not snap or snap.version!=data[:2]:
            if self.head and self.head.netid[0][0]!=data[0]:
                self.clear_round()
            return
        obs=snap.answer
        stream.report('决策',('正常' if obs else snap.error or '等待局面'))
        if not obs:
            if stream.pure:
                network_wait(self,stream,snap.error or '等待完整局面')
            elif self.head:
                self.clear_round()
            return
        changed=self.head is not obs
        if changed:
            self.head=obs
            self.prompts.reset()
            self.gate.reset()
            self.changing=False
            self.activity.network(data[0],getattr(snap,'position',None),obs)
            self.state.setText(obs.advice)
            self.assessment.setText(obs.strategy or '')
            rows=[s+' '+''.join(label(m.name) for m in obs.river if m.seat==seat)
                  for seat,s in SEATS.items() if any(m.seat==seat for m in obs.river)]
            if obs.response_note:
                rows.insert(0,obs.response_note)
            evidence=obs.evidence or {}
            rows.extend(obs.meld_notes)
            if obs.players==3 and evidence.get('三麻Mortal'):
                alternatives=evidence.get('弃牌比较',[])
                if alternatives and alternatives[0].get('打') and 1 in snap.position.options:
                    rows.insert(0,'三麻综合候选  '+'   '.join(
                        f"{label(m['打'])} {m['向听']}向听/{m['进张上限']}张" for m in alternatives[:3]))
            elif evidence.get('三麻模型回退'):
                rows.insert(0,'三麻 Mortal 不可用，已回退本地牌效模型')
            self.details.setText(f'{obs.river_note}  ·  第 {obs.netid[2]+1} 步'
                                 +('\n'+'\n'.join(rows) if rows else ''))
        if stream.pure:
            self.network_view(stream,snap,active,changed)
            return
        latest=stream.latest
        view=stream.view
        if not latest and not view:
            return
        h,w=latest[1].shape[:2] if latest else view[0]
        area=view[1] if view and view[0]==(h,w) else (0,0,w,h)
        old=self.overlay.reading
        if (not changed and old and old.netid==obs.netid and old.size==(w,h)
                and old.view==area and (self.overlay.muted or self.overlay.isVisible())):
            return
        rect=stream.target.rect((w,h))
        if not rect:
            return
        header=self.hand_layout.preview(replace(obs,view=area,size=(w,h)),snap.position,old,self.river.isChecked())
        note=('标注已隐藏 · 暂停点击' if self.overlay.muted else '后台识别 · 不点击' if not active else
              '自动操作 · 核对中' if self.auto else '手动出牌')
        if not self.overlay.display(header,rect,note,None if active else stream.target.hwnd):
            self.position_failed(stream)
            return
        self.last=monotonic()
        if self.journal:
            self.journal.view(stream,obs,header,note,'网络提示',round((self.last-snap.started)*1000))

    def advance_click(self,stream,obs,now):
        scheduled=self.gate.schedule
        fire=self.gate.advance(obs,now)
        if scheduled!=self.gate.schedule:
            stream.report('思考',obs.plan.title+' · '+self.gate.timing)
        return fire

    def network_view(self,stream,snap,active,changed):
        geometry=stream.target.page_geometry()
        binding=getattr(stream.target,'binding',None)
        area=table_area(geometry[1]) if geometry else None
        if not area:
            self.gate.reset()
            stream.feed.cancel_input()
            self.page=self.click_page=None
            self.overlay.hide()
            reason=(binding and binding.reason) or '无法定位网页，请放大雀魂窗口并保持游戏可见'
            stream.report('定位',reason)
            self.state.setText('已接收牌局 · '+reason)
            return
        rect,_=geometry
        if getattr(self,'last_geometry',None)!=geometry:
            self.last_geometry=geometry
            l,t,r,b=area
            stream.report('牌桌区域',f'窗口 {rect[2]}×{rect[3]} · 牌桌 {r-l}×{b-t} · 起点 {l},{t}')
        now=monotonic()
        obs=project(snap.answer,snap.position,rect[2:],area,self.river.isChecked(),now-snap.started)
        if obs.blocked=='赤五与普通五顺序待核对':
            age=now-snap.started
            review=bool(getattr(stream,'fallback',False) and active and not (binding and binding.split))
            start=opening_delay(snap.position,obs.budget_ms)
            sent=self.gate.sent and self.gate.before.netid==obs.netid
            # 同一步第一次派发后固定牌种。切回前台或核色结果变化不能导致第二次改打别的牌。
            fixed=sent and self.gate.before.plan.tile==obs.five_backup
            if review and not fixed and not self.overlay.muted and age>=start:
                obs=stream.fives.check(obs,stream.target,geometry,now)
            checking=review and age<start+.65
            if self.auto and obs.blocked and (fixed or not sent and not checking):
                obs=use_five_backup(obs,snap.position)
            if obs.blocked:
                text='请手动立直再打' if obs.plan.op==7 else '请手动打'
                reason='赤五位置未确认 · '+text+label(obs.plan.tile)
                if checking:
                    reason='核对赤五位置中'
                elif (self.auto and not sent and not self.overlay.muted and not self.wait_step
                      and age>=1.4 and getattr(self,'five_warned',None)!=obs.netid):
                    self.five_warned=obs.netid
                    self.warn_click(reason)
                obs=replace(obs,blocked=reason,target=None,button=None)
            result='牌序不明，改'+obs.plan.title if obs.plan!=snap.answer.plan else '核对通过'
            stream.report('赤五定位',f'第{snap.position.step}步 · '+(obs.blocked or f'{result} · 第{obs.target+1}张'))
        player_pressed(self,stream,obs,rect)
        self.state.setText(obs.advice)
        stream.report('定位','已定位雀魂分栏' if binding and binding.split else '已定位浏览器页面')
        if self.auto and self.gate.sent:
            current,_=stream.feed.latest(max_age=.55)
            if geometry==self.click_page:
                canvas=stream.feed.canvas_status(snap.version) if getattr(self.gate,'via_canvas',False) else None
                obs=followup(obs,self.gate,now,bool(current and current[:2]==snap.version),snap.position,canvas)
            elif self.click_page is None:
                obs=replace(obs,blocked='上次操作待确认 · 暂停补点')
            else:
                obs=replace(obs,blocked='窗口已变化 · 等待回执')
        note='手动出牌'
        fire=False
        use_switch=False
        if obs.blocked=='开局理牌中':
            self.gate.reset()
            note=obs.blocked
        elif self.auto and self.overlay.panel.handover.isDown():
            self.gate.reset()
            note='手动接管中'
        elif self.auto and (paused:=self.click_paused(obs)):
            self.gate.reset()
            if (side:=chi_pair(obs.plan,snap.position)) is not None:
                obs=replace(chi_choice(obs,side),blocked=paused)
            note=paused
        elif self.overlay.muted or ((not active or (binding and binding.split)) and not win.can_background(stream)):
            self.gate.reset()
            self.click_page=None
            note='已隐藏标注 · 暂停点击' if self.overlay.muted else '请检查扩展 0.3.2 · 暂停点击'
        elif self.overlay.panel.dragging:
            # 拖动的是文字框，保留上一次投递时的网页矩形。松开后仍需核对同一步、同一位置和新心跳。
            self.gate.reset()
            self.stable_at=now+.25
            note='正在移动信息框 · 暂停点击'
        elif self.auto and active and self.panel_covers_target(obs,rect):
            self.gate.reset()
            note='请移开信息框'
        elif self.auto:
            if self.page!=geometry:
                self.page=geometry
                self.gate.reset()
                self.stable_at=now+.35
            wait=opening_delay(snap.position,obs.budget_ms)
            if now>=self.stable_at and now-snap.started>=wait:
                fire=self.advance_click(stream,obs,now)
                if not fire and not self.gate.hover_page and geometry==self.click_page and call_switch.needed(self.gate,obs,now):
                    current_step,_=stream.feed.latest(max_age=.55)
                    use_switch=bool(current_step and current_step[:2]==snap.version)
            note=self.gate.failure or obs.blocked or ('等待理牌' if wait>.35 and now-snap.started<wait else
                 '等待回执' if self.gate.sent else '自动打牌' if active else '后台自动打牌')
        elif not active:
            note='后台识别 · 手动出牌'
        note='纯网络 · '+note
        previous=self.overlay.note
        if not self.overlay.display(obs,rect,note,None if active else stream.target.hwnd):
            self.position_failed(stream)
            return
        self.last=now
        if self.journal and (changed or previous!=note or fire):
            # 切换前后台、交接操作等只改变状态，不能把同一建议的停留时长记作推理延迟。
            delay=round((now-snap.started)*1000) if changed and not self.overlay.muted else None
            self.journal.view(stream,snap.answer,obs,note,'建议',delay)
        if not fire and not use_switch:
            return
        def current():
            data,_=stream.feed.latest(max_age=.65)
            return bool(data and data[:2]==snap.version and data[2]['mode']=='live'
                        and self.auto and not self.overlay.muted
                        and (obs.offered_at is None or monotonic()+.25<obs.offered_at+obs.budget_ms/1000)
                        and not data[2].get('ended') and not stream.cancel.is_set()
                        and stream.target.page_geometry()==geometry and stream.decisions.current is snap
                        and not player_pressed(self,stream,obs,rect) and not self.wait_step)
        if use_switch:
            self.gate.call_switch_tried=True
            message,uncertain=call_switch.run(stream,obs,rect,current,self.shortcuts.pending)
            stream.report('禁鸣兜底',f'第{obs.netid[2]}步 · '+message)
            if uncertain:
                self.warn_click(message)
            return
        retry=obs.plan.phase=='retry'
        if obs.button==PASS and (self.shortcuts.pending() or not current()
                                 or prepare_pass_hover(stream,self.gate,obs,rect,monotonic())):
            return
        # 后台单栏隔次尝试定向补点，实际通道还要核对画布回执和指针位置。
        native_retry=retry and (active or self.gate.attempts%2==1)
        # 只有本线程能入队。旧画布回执可能在前台鼠标操作期间到达，不能据此认定这次也走了画布。
        queued=stream.feed.canvas_sequence
        if send_action(stream,obs,rect,current,self.shortcuts.pending,native_retry):
            self.click_page=geometry
            self.blocked_click=None
            self.gate.clicked(obs,monotonic())
            self.gate.via_canvas=stream.feed.canvas_sequence!=queued
            where=('跳过按钮' if obs.button==PASS else '操作按钮') if obs.button else f'第{obs.target+1}张'
            if obs.plan.multiple and obs.plan.phase!='first':
                where=obs.hints[0].text
            where+=f' · 第{self.gate.attempts}次投递'
            x,y=obs.center()
            where+=f' · 窗内({x},{y})'
            if obs.offered_at is not None:
                where+=f' · 自收到选项{round((self.gate.clicked_at-obs.offered_at)*1000)}毫秒'
            stream.report('点击',f'{snap.position.title} 第{snap.position.step}步 · '
                          +('补点' if retry else '')+obs.plan.title+f' · {where} · 等待牌局更新')
        else:
            self.gate.reset()
            self.stable_at=monotonic()+.6
            if self.wait_step:
                return
            if retry:
                # 首次点击仍在等回执。补点受阻不能充当该点击失败的证据，保留原来的超时保护。
                stream.report('点击','补点未投递 · 继续核对首次操作')
                return
            stream.report('点击','位置被遮挡或步骤已更新，等待重新核对')
            if current() and not self.shortcuts.pending():
                if self.blocked_click==obs.netid:
                    self.warn_click('页面未接收点击，请检查雀魂标签、窗口位置和鼠标状态')
                    self.blocked_click=None
                else:
                    self.blocked_click=obs.netid

    def position_failed(self,stream):
        if stream.recoverable():
            self.overlay.hide()
            self.gate.reset()
            stream.report('浮层','定位失败，等待重试')
            return
        self.stop('浮层定位失败，已停止')

    def tick(self):
        stream=self.worker
        if not stream or stream.cancel.is_set():
            return
        if not stream.target or not stream.target.exists():
            if stream.target:
                self.clear_round()
                stream.target=None
                self.list.clear()
                self.page=None
            if monotonic()<self.next_window_check:
                return
            self.next_window_check=monotonic()+.6
            windows=win.windows()
            if len(windows)!=1:
                self.state.setText('等待雀魂窗口' if not windows else '有多个雀魂窗口，请停止后选择目标')
                return
            stream.target=windows[0]
            self.list.clear()
            self.list.addItem(stream.target.name,stream.target)
            self.list.setCurrentIndex(0)
            stream.report('窗口','已连接')
        data,reason=None,''
        if stream.pure and stream.feed and hasattr(stream.target,'binding'):
            viewport=stream.feed.viewport()
            stream.target.binding.update(viewport)
            if viewport:
                stream.report('扩展','分时画布已连接' if viewport.staged else '旧画布时序 · 局后请重新加载 0.3.2 扩展并刷新雀魂')
            valid=stream.target.network_valid()
        else:
            valid=stream.target.valid()
        if not valid:
            if stream.feed:
                stream.feed.cancel_input()
            if stream.recoverable():
                if not stream.suspended:
                    stream.suspended=True
                    self.clear_round()
                    self.badge.setText('等待窗口恢复')
                    self.state.setText('窗口暂不可用，返回原雀魂窗口后恢复标注')
                    stream.report('窗口','暂停标注')
                return
            self.stop('窗口或标签页已改变')
            return
        if stream.suspended:
            stream.suspended=False
            self.badge.setText('识别中 · 标注已隐藏' if self.overlay.muted else '识别中')
            stream.report('窗口','恢复标注')
        if stream.feed:
            data,reason=stream.feed.latest()
            if hasattr(stream,'review_only'):
                self.review_now.setVisible(not stream.review_only and (
                    reason=='等待开局' or (reason in ('等待扩展','等待扩展心跳','旧扩展，请重新加载')
                                          and monotonic()-self.wait_since>=1.5)
                    or bool(data and (data[2].get('ended') or
                                      (not stream.replay_capture and data[2]['mode'] in ('watch','replay'))))))
            if getattr(stream,'replay_capture',False):
                self.sync_replay_marks(data,reason)
            if note:=stream.feed.take_canvas_note():
                stream.report('输入','画布反馈 · '+note)
            if release:=stream.feed.take_hover_release(.12):
                renderer,key,stamp=release
                view=stream.feed.viewport()
                if (self.auto and data and data[2]['mode']=='live' and not self.overlay.muted and view and view.key==key
                        and monotonic()-stamp<.4 and win.clear_hover(stream.target,renderer)):
                    stream.report('输入','已向原网页发送移开悬停')
            stream.report('网络',reason or {'watch':'已连接观战','replay':'已连接牌谱'}.get(
                data[2]['mode'],'已结算' if data[2].get('ended') else '已连接'))
            if data and data[2].get('ended') and data[2]['mode']=='live' and self.activity.finished_key!=data[0]:
                self.activity.finished_key=data[0]
                self.activity.add('牌局',settlement(data[2]))
            old=self.overlay.reading
            if old and old.netid and data and (data[0]!=old.netid[0][0] or data[2].get('ended')):
                self.clear_round()
        if self.auto and stream.feed:
            intervention=stream.feed.take_intervention()
            if intervention and self.gate.sent and self.gate.before.netid[0]==intervention:
                self.wait_step=self.gate.before.netid
                stream.feed.cancel_input()
                stream.report('交接',f'第{self.wait_step[2]}步 · 画布检测到手动按下，本步不再自动点击')
                self.gate=NetworkGate()
                self.click_page=self.blocked_click=None
            if data and data[2]['mode']=='live' and stream.feed.protocol!=3:
                stream.report('扩展','后台点击不可用 · 请重新加载 0.3.2 扩展并刷新雀魂')
            if data and data[2]['mode']=='live' and stream.live_key!=data[0]:
                # 上一局的候选、回执与二次选牌不能进入新局。
                self.gate=NetworkGate()
                stream.live_key=data[0]
                stream.second=None
                self.page=None
            pending=self.gate.sent
            self.gate.observe(data)
            if pending and not self.gate.sent and not self.gate.failure:
                now=monotonic()
                elapsed=round((now-self.gate.clicked_at)*1000)
                total=round((now-self.gate.first_at)*1000)
                timing=f'投递后{elapsed}毫秒'
                if self.gate.first_at!=self.gate.clicked_at:
                    timing+=f' · 首次投递后{total}毫秒'
                stream.report('点击',self.gate.confirmed+' · '+timing)
            if not self.gate.sent:
                stream.second=None
            if failure:=self.gate.take_warning(monotonic()):
                stream.report('点击',failure)
                self.warn_click(failure)
                if not self.gate.sent:
                    stream.second=None
                    self.gate=NetworkGate()
        if getattr(stream,'replay_capture',False):
            kind=fallback_kind(data,reason,stream.review_only)
            if kind==FALLBACK_NOTE and not stream.fallback:
                kind=''
            split_wait=bool(kind and hasattr(stream.target,'has_split') and stream.target.has_split())
            if split_wait:
                # WGC 只能截整个窗口。不能把另一个分栏交给视觉识别。
                kind=''
            if kind==FALLBACK_NOTE and monotonic()-self.wait_since<1.5:
                kind=''
            if kind!=stream.visual_kind or (kind and stream.visual_key!=self.replay_key):
                if stream.feed:
                    stream.feed.cancel_input()
                self.clear_round()
                stream.second=self.page=self.click_page=None
                stream.visual_kind=kind
                stream.visual_issue=''
                stream.visual_key=self.replay_key
                stream.visual_since=monotonic() if kind else None
                stream.wake.set()
                stream.report('来源',kind or '已停止画面定位 · 返回网络')
                self.badge.setText('标注已隐藏' if self.overlay.muted else kind or '识别中')
                if kind:
                    network_wait(self,stream,kind)
                elif stream.feed and data and data[2]['mode']=='live' and not data[2].get('ended'):
                    self.state.setText('网络已恢复 · 正在同步牌局')
            if split_wait:
                if stream.feed:
                    stream.feed.cancel_input()
                self.overlay.hide()
                self.state.setText(self.review_name+' · 请返回单栏定位进度' if self.replay_key is not None
                                   else '分屏时仅使用网络 · 等待雀魂连接或返回单栏')
                return
            if kind:
                self.track_visual(stream,stream.target.active())
                return
        if stream.pure and (not data or data[2]['mode']!='live' or data[2].get('ended')):
            network_wait(self,stream,reason or ('牌谱' if data[2]['mode'] in ('watch','replay') else '已结算'))
            return
        if stream.pure and not self.head:
            snap=stream.decisions.current
            if not snap or snap.version!=data[:2]:
                # 开局首摸前可能连续收到他家动作。等待时复用同一个状态框，避免逐步隐藏再显示。
                old=self.overlay.reading
                if not old or old.blocked!='等待本家座位':
                    network_wait(self,stream,'同步中')
        active=stream.target.active()
        if not active and not (self.auto and win.can_background(stream)):
            self.gate.reset()
        self.focused=active
        if stream.feed:
            self.network_text(stream,data,active)
            if stream.pure or stream.cancel.is_set():
                return
        self.track_visual(stream,active)

    def track_visual(self,stream,active):
        if stream.visual_kind and (not self.overlay.reading or self.overlay.reading.source=='连接状态'):
            network_wait(self,stream,stream.visual_kind)
            return
        latest=stream.latest
        if not latest and not (self.head and stream.view):
            return
        rect=stream.target.rect((latest[1].shape[:2] if latest else stream.view[0])[::-1])
        if not rect:
            self.overlay.hide()
            self.gate.reset()
            return
        if self.overlay.isVisible():
            obs=self.overlay.reading
            if obs.size!=rect[2:] or (not self.head and monotonic()-self.last>4):
                self.overlay.hide()
                self.gate.reset()
            elif not self.head and (obs.call or obs.hints) and monotonic()-self.last>.65:
                self.waiting('操作提示已过期，等待最新画面')
            elif not self.overlay.align(rect,None if active else stream.target.hwnd):
                self.position_failed(stream)
            else:
                stream.report('浮层','定位正常')

    def clear_round(self):
        self.head=None
        self.hand_layout=HandLayout()
        self.prompts.reset()
        self.gate.reset()
        self.overlay.hide()
        self.overlay.reading=None
        self.state.setText('等待新局手牌')
        self.assessment.clear()
        self.details.clear()
        self.detail_time=0

    def waiting(self,text):
        if self.worker and not self.worker.cancel.is_set():
            if self.worker.pure and not self.worker.visual_kind:
                return
            self.gate.reset()
            if self.head:
                # 画面等待只撤销点击，不能覆盖独立的网络文字。
                return
            old=self.overlay.reading
            if old and monotonic()-self.last<.5 and '弹窗' not in text:
                # 短暂缺帧不触发整层重绘。点击权限已在上面立即撤销。
                return
            if self.worker.visual_kind in (WATCH_NOTE,REPLAY_NOTE) and self.worker.visual_issue!=text:
                self.worker.visual_issue=text
                self.worker.report('只读定位',text)
            if old and old.source=='连接状态':
                return
            self.state.setText((self.worker.visual_kind+' · ' if self.worker.visual_kind else '')+text)
            self.assessment.clear()
            # 单帧失败只撤销即时决策，允许短时间保留上次已确认的牌名。
            if old and old.source!='连接状态' and self.overlay.isVisible() and not self.changing:
                self.prompts.reset()
                self.changing=True
                paused=replace(old,target=None,button=None,call='',skip=False,check_reach=False,advice='正在核对手牌',blocked=text,
                               hints=(),menu=(),plan=None,risks=(),strategy='',reach_tile='')
                note=self.worker.visual_kind or '上次识别 · 暂停点击'
                # 同步独立文字窗，避免牌框已撤下而文字仍提示上一张牌。
                target=self.worker.target
                rect=target.rect(old.size) if target and target.valid() else None
                if not rect:
                    self.overlay.hide()
                    return
                self.overlay.display(paused,rect,note,None if target.active() else target.hwnd)
                if self.journal:
                    self.journal.view(self.worker,old,self.overlay.reading,text,'暂停')

    def ready(self,reading,stamp):
        stream=self.worker
        if not stream or stream.cancel.is_set() or stream.suspended or not stream.target or not stream.target.valid():
            return
        if stream.pure and (stream.visual_since is None or stamp<stream.visual_since):
            return
        now=monotonic()
        rect=stream.target.rect(reading.size)
        latest=stream.latest
        if stamp<=self.last_stamp:
            return
        self.last_stamp=stamp
        if stream.feed:
            data,reason=stream.feed.latest()
            if stream.replay_capture:
                # 丢弃推理期间网络已恢复的旧帧，视觉建议不进入自动点击流程。
                if stream.visual_kind!=fallback_kind(data,reason,stream.review_only):
                    return
                if stream.visual_kind==WATCH_NOTE and data and data[2]['mode']=='watch' and self.replay_key!=data[0]:
                    return
                if stream.visual_kind==REPLAY_NOTE and (self.replay_key!=data[0] or not reading.netid
                                                        or not reading.source.startswith('牌谱')):
                    self.waiting('等待手牌与牌谱对齐，请收起左下角工具列')
                    return
            else:
                self.network_text(stream,data,stream.target.active())
            if stream.cancel.is_set():
                return
            if self.head and reading.netid!=self.head.netid:
                self.gate.reset()
                return
            if data and data[2].get('ended') and stream.visual_kind!=WATCH_NOTE:
                if self.overlay.reading:
                    self.clear_round()
                return
            if reading.netid and (not data or reading.netid[0]!=data[:2]):
                self.gate.reset()
                if self.journal:
                    self.journal.view(stream,reading,None,'网络步骤已经改变','未显示')
                return
            old=self.overlay.reading
            if data and old and old.netid and old.netid[0]!=data[:2]:
                self.prompts.reset()
                if data[0]!=old.netid[0][0]:
                    self.clear_round()
        if not rect or not latest or now-latest[0]>.8 or latest[1].shape[:2]!=reading.size[::-1]:
            if self.journal:
                self.journal.view(stream,reading,None,'窗口或画面不稳定','未显示')
            self.waiting('等待最新画面或窗口尺寸稳定')
            return
        if not same_hand(reading,fingerprint(latest[1],reading.view)):
            if self.journal:
                self.journal.view(stream,reading,None,'手牌已经改变','未显示')
            self.waiting('手牌变化，正在核对')
            return
        active=stream.target.active()
        stream.visual_issue=''
        if stream.visual_kind==WATCH_NOTE:
            reading=replace(reading,source='观战 · 视觉',blocked='观战只读',
                            river_note=reading.river_note.replace('自己','观战视角'),
                            call='',button=None,skip=False,check_reach=False,plan=None,hints=(),menu=())
        if reading.netid and reading.source.startswith('牌谱'):
            self.replay_view=(reading.netid[0],reading.netid[3])
        self.last=now
        self.changing=False
        self.count+=1
        n=sum(c['low'] and i not in reading.verified for i,c in enumerate(reading.cards))
        note='手动出牌' if self.head or not n else f'手动出牌 · {n} 张待核对'
        fire=False
        if self.overlay.muted:
            self.gate.reset()
            note='标注已隐藏 · 暂停点击'
        elif stream.replay_capture:
            self.gate.reset()
            note=stream.visual_kind
        elif self.overlay.panel.dragging:
            self.gate.reset()
            note='正在移动信息框 · 暂停点击'
        elif not active and not (self.auto and reading.netid and win.can_background(stream)):
            self.gate.reset()
            note='后台识别 · 不点击'
        elif self.auto and self.overlay.panel.handover.isDown():
            self.gate.reset()
            note='手动接管中'
        elif self.auto and (paused:=self.click_paused(reading)):
            self.gate.reset()
            note=paused
        elif self.auto and active and self.panel_covers_target(reading,rect):
            self.gate.reset()
            note='信息框挡住了操作位置 · 请拖开'
        elif self.auto:
            if now-stamp>.65 or not river_matches(latest[1],reading):
                self.gate.reset()
                note='等待新帧 · 暂停点击'
            else:
                fire=self.advance_click(stream,reading,now)
                note=self.gate.failure or reading.blocked or ('自动操作 · 核对中' if active else '后台自动打牌')
                if reading.menu and reading.blocked in ('等待操作按钮','未确认倒计时'):
                    note='自动操作 · 核对中'
                if self.gate.failure:
                    note=self.gate.failure
                elif self.gate.sent:
                    note='正在核对'+self.gate.action+'的结果'
                elif self.gate.confirmed:
                    note=self.gate.confirmed+' · '+note
        reading.show_river=self.river.isChecked()
        if self.head and reading.netid==self.head.netid:
            self.hand_layout.observe(reading)
        if not stream.replay_capture and reading.source.startswith('视觉'):
            note=reading.source+' · 暂停点击' if self.auto else reading.source
        shown=self.prompts.show(reading,now)
        if shown.netid and not reading.netid and not self.auto and active and not self.overlay.panel.dragging:
            note=self.overlay.note
        if not self.overlay.display(shown,rect,note,None if active else stream.target.hwnd):
            self.position_failed(stream)
            return
        if self.journal:
            self.journal.view(stream,reading,shown,note)
        if not self.head:
            self.activity.reading(shown)
            if self.state.text()!=shown.advice:
                self.state.setText(shown.advice)
            if self.assessment.text()!=(shown.strategy or ''):
                self.assessment.setText(shown.strategy or '')
        if not self.head and now-self.detail_time>=.5:
            self.detail_time=now
            rows=[('观战视角' if stream.visual_kind==WATCH_NOTE and seat=='own' else s)+' '+''.join(label(m.name) for m in shown.river if m.seat==seat) for seat,s in SEATS.items()
                  if any(m.seat==seat for m in shown.river)]
            progress=(shown.river_note.split(' · ')[0]+f' 第 {shown.netid[2]+1} 步' if shown.netid
                      else f'本次第 {shown.round_id} 局')
            if stream.visual_kind in (WATCH_NOTE,REPLAY_NOTE):
                note=f'{self.review_name}只读 · 手牌 {len(shown.cards)} 张 · 弃牌 {len(shown.river)} 张'
                if self.overlay.muted:
                    note+=' · 按 '+self.shortcuts.pair[1]+' 显示标注'
            self.details.setText(f'{note}  ·  {progress}  ·  第 {self.count} 次更新  ·  {round(1000*(now-stamp))} ms'
                                 +('\n'+'\n'.join(rows) if rows else ''))
        if self.auto and fire:
            latest=stream.latest
            if stream.feed:
                data,_=stream.feed.latest()
                if not data or not reading.netid or reading.netid[0]!=data[:2] or data[2]['mode']!='live':
                    self.waiting('网络牌桌已变化，暂停点击')
                    return
            if not latest or monotonic()-latest[0]>.5 or not still_valid(latest[1],reading):
                if not stream.feed:
                    self.gate.sent=False
                self.waiting('出牌条件变化，重新确认')
                return
            def same_step():
                data,_=stream.feed.latest()
                return bool(data and data[:2]==reading.netid[0] and data[2]['mode']=='live'
                            and not data[2].get('ended') and not stream.cancel.is_set())
            if not send_action(stream,reading,rect,same_step,self.shortcuts.pending):
                if self.shortcuts.pending():
                    self.gate.reset()
                    return
                if stream.feed and not same_step():
                    self.waiting('操作已变化，重新核对')
                else:
                    self.warn_click('鼠标、焦点或按键状态变化，无法确认点击位置')
            elif stream.feed:
                self.gate.clicked(reading,monotonic())
                if reading.plan.phase=='first' and (reading.plan.op==7 or reading.plan.multiple):
                    stream.second=reading
                else:
                    stream.second=None

    def panel_covers_target(self,reading,rect):
        panel=self.overlay.panel
        if not panel.isVisible() or (reading.target is None and not reading.button):
            return False
        from overlay_panel import panel_rect
        x,y,w,h=panel_rect(rect,reading.view,panel.point,panel.height_units)
        dx,dy=reading.center()
        return x<=rect[0]+dx<x+w and y<=rect[1]+dy<y+h

    def shutdown(self):
        self.shortcuts.release()
        self.stop()
        if self.worker:
            self.worker.wait()
        self.overlay.close()
