"""显式启动的本机鼠标校验，仅向当前进程自己的测试框发送一次点击。"""
import os
from time import monotonic

from PySide6.QtCore import Qt,QTimer,QRectF
from PySide6.QtGui import QPainter,QColor,QFont
from PySide6.QtWidgets import QDialog

from live_logic import Reading
import window_input as win


class ClickCheck(QDialog):
    title='雀研室 · 本地单击校验'
    box=(866,676,1054,888)

    def __init__(self,parent,overlay):
        super().__init__(parent,Qt.Dialog|Qt.FramelessWindowHint)
        self.setWindowTitle(self.title)
        self.setFixedSize(640,360)
        self.overlay=overlay
        self.timer=QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.poll)
        self.result_text='已取消校验'
        self.stage='waiting'
        self.events=[]
        self.origin=None
        self.destination=None
        self.sent=False
        self.target=None

    def run(self):
        self.until=monotonic()+2
        self.timer.start()
        try:
            self.exec()
        finally:
            self.timer.stop()
            self.overlay.hide()
            self.overlay.reading=None
        return self.result_text

    def reject(self):
        self.finish('已取消本地校验')

    def finish(self,text):
        self.result_text=text
        self.timer.stop()
        self.overlay.hide()
        # 仅在指针仍停留于本次点击处、校验窗口仍位于前台时恢复原位。
        if (self.origin and self.destination and self.target.active()
                and win.cursor()==self.destination):
            win.u.SetCursorPos(*self.origin)
        self.done(int(self.sent and self.events==['按下','松开']))

    def poll(self):
        now=monotonic()
        if win.stopped():
            return self.finish('F8 已取消本地校验')
        if self.stage=='waiting':
            if now>=self.until:
                return self.finish('未取得校验窗口焦点，未点击')
            self.target=win.Target(int(self.winId()),os.getpid(),self.title)
            if not self.target.active():
                return
            self.origin=win.cursor()
            size=win.outer_size(self.target.hwnd)
            self.rect_px=self.target.rect(size) if size else None
            if not self.origin or not self.rect_px:
                return self.finish('无法核对窗口坐标，未点击')
            self.reading=Reading((0,0,*size),size,[],None,'本地鼠标校验','',None,button=self.box)
            if not self.overlay.display(self.reading,self.rect_px,'仅点击下方金框一次'):
                return self.finish('浮层定位失败，未点击')
            self.stage='armed'
            self.until=now+.7
            self.update()
            return
        if not self.target.active():
            return self.finish('校验窗口失去焦点，已停止')
        if self.stage=='armed':
            if self.events or win.cursor()!=self.origin:
                return self.finish('检测到鼠标操作，已取消校验')
            if now<self.until:
                return
            if (not self.overlay.isVisible() or self.target.hwnd!=int(self.winId())
                    or self.target.process!=os.getpid() or self.target.name!=self.title):
                return self.finish('本地窗口或浮层有变化，未点击')
            if win.outer_size(int(self.overlay.winId()))!=self.reading.size:
                return self.finish('悬浮框与校验窗口尺寸不一致，未点击')
            x,y=self.reading.center()
            self.destination=self.rect_px[0]+x,self.rect_px[1]+y
            self.stage='sent'
            self.sent=win.click(self.target,self.rect_px,(x,y))
            if not self.sent:
                return self.finish('窗口被遮挡、按键占用或系统未接受完整点击')
            self.until=now+.6
            return
        if self.events==['按下','松开']:
            return self.finish('校验通过 · 金框内收到一次左键按下和松开')
        if self.events and self.events!=['按下']:
            return self.finish('鼠标事件顺序或位置异常，已停止')
        if now>=self.until:
            return self.finish('已发送点击，校验窗口未收到完整的按下和松开')

    def record(self,event,action):
        pos=event.position()
        x,y=pos.x()*1920/self.width(),pos.y()*1080/self.height()
        l,t,r,b=self.box
        if self.stage=='sent' and event.button()==Qt.LeftButton and l<x<r and t<y<b:
            self.events.append(action)
        else:
            self.events.append('非预期')

    def mousePressEvent(self,event):
        self.record(event,'按下')

    def mouseReleaseEvent(self,event):
        self.record(event,'松开')

    def paintEvent(self,event):
        p=QPainter(self)
        p.fillRect(self.rect(),QColor('#10242d'))
        p.setPen(QColor('#ddfcf4'))
        p.setFont(QFont('Microsoft YaHei UI',16,QFont.Bold))
        p.drawText(QRectF(0,30,640,48),Qt.AlignCenter,'本地鼠标校验')
        p.setFont(QFont('Microsoft YaHei UI',11))
        line='请保持鼠标静止，程序将在框内单击一次' if self.stage!='waiting' else '正在等待校验窗口位于前台'
        p.drawText(QRectF(0,132,640,42),Qt.AlignCenter,line)
        p.setPen(QColor('#a8bec6'))
        p.drawText(QRectF(0,173,640,32),Qt.AlignCenter,'不会操作雀魂窗口   ·   按 Esc 或 F8 取消')
        l,t,r,b=self.box
        p.fillRect(QRectF(l/3,t/3,(r-l)/3,(b-t)/3),QColor('#62dcb6'))
        p.end()

