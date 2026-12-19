"""信息框单独接收拖动，牌桌上的其他标注继续穿透。"""
from PySide6.QtCore import Qt,QRectF,QSettings,QPoint
from PySide6.QtGui import QColor,QFont,QPainter,QFontMetricsF
from PySide6.QtWidgets import QWidget,QPushButton
import window_input as win


WIDTH=606
DEFAULT=(20,246)
KEY='overlay/infoPosition'


def clamp(point,height=116):
    x,y=point
    return max(0,min(1920-WIDTH,round(x))),max(0,min(1080-height,round(y)))


def panel_rect(rect,view,point,height):
    x,y,_,_=rect
    l,t,r,b=view
    sx,sy=(r-l)/1920,(b-t)/1080
    return (x+l+round(point[0]*sx),y+t+round(point[1]*sy),round(WIDTH*sx),round(height*sy))


def draw_panel(p,lines,switch_visible=False):
    advice,note,river=lines[:3]
    strategy=lines[3] if len(lines)>3 else ''
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(7,25,32,230))
    p.drawRoundedRect(QRectF(0,0,WIDTH,148 if strategy else 116 if river else 84),14,14)
    p.setBrush(QColor('#85aaa9'))
    for x in (13,21):
        for y in (-10,0,10):
            p.drawEllipse(QRectF(x,(56 if river else 40)+y,4,4))
    font=QFont('Microsoft YaHei UI')
    font.setBold(True)
    for text,top,px,tint in ((advice,5,22,'#ffda84'),(note,41,19,'#a6ead9'),
                             (river,75,18,'#8cd1ff'),(strategy,107,18,'#ffc195')):
        if not text:
            continue
        box=QRectF(38,top,WIDTH-50-(130 if switch_visible and top==41 else 0),34)
        font.setPixelSize(px)
        while px>15 and QFontMetricsF(font).horizontalAdvance(text)>box.width():
            px-=1
            font.setPixelSize(px)
        p.setFont(font)
        p.setPen(QColor(tint))
        p.drawText(box,Qt.AlignVCenter|Qt.AlignLeft,
                   QFontMetricsF(font).elidedText(text,Qt.ElideRight,box.width()))
    p.restore()


class InfoPanel(QWidget):
    def __init__(self,settings=None):
        super().__init__(None,Qt.Tool|Qt.FramelessWindowHint|Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.OpenHandCursor)
        self.settings=settings if settings is not None else QSettings('RiichiStudio','WindowAssistant')
        point=self.settings.value(KEY)
        self.point=clamp(point.toTuple()) if isinstance(point,QPoint) else DEFAULT
        self.anchor=self.placed=self.base=None
        self.lines=('','','')
        self.height_units=84
        self.handover=QPushButton('转自动',self)
        self.handover.setFocusPolicy(Qt.NoFocus)
        self.handover.setCursor(Qt.PointingHandCursor)
        self.handover.setStyleSheet('QPushButton {background:#22655c;color:#ecfff8;border:1px solid #64dcc2;border-radius:6px;padding:0;}'
                                    'QPushButton:hover {background:#307b6d;} QPushButton:pressed {background:#113f3b;}')
        self.handover.hide()

    @property
    def dragging(self):
        return self.anchor is not None

    def sync(self,rect,view,lines,live=False):
        self.base=rect,view
        opening=not self.isVisible()
        if self.handover.isHidden()==live:
            self.handover.setVisible(live)
            self.update()
        if lines!=self.lines:
            self.lines=lines
            self.height_units=148 if len(lines)>3 and lines[3] else 116 if lines[2] else 84
            self.point=clamp(self.point,self.height_units)
            self.update()
        if opening:
            self.show()
            self.placed=None
        placed=self.reposition()
        if placed and opening:
            # 换局或从后台返回时，窗口定位完成后一次重画所有行，避免底行沿用隐藏前的结算。
            self.repaint()
        return placed

    def reposition(self):
        if not self.base:
            return False
        rect=panel_rect(*self.base,self.point,self.height_units)
        if rect!=self.placed:
            if not win.place(int(self.winId()),rect):
                return False
            self.placed=rect
        return True

    def paintEvent(self,event):
        p=QPainter(self)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(),Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.scale(self.width()/WIDTH,self.height()/self.height_units)
        draw_panel(p,self.lines,not self.handover.isHidden())
        p.end()

    def resizeEvent(self,event):
        sx,sy=self.width()/WIDTH,self.height()/self.height_units
        self.handover.setGeometry(round(468*sx),round(39*sy),round(124*sx),round(36*sy))
        font=QFont('Microsoft YaHei UI')
        font.setBold(True)
        font.setPixelSize(max(9,round(19*min(sx,sy))))
        self.handover.setFont(font)
        super().resizeEvent(event)

    def mousePressEvent(self,event):
        if event.button()==Qt.LeftButton and self.placed:
            pos=win.cursor()
            if pos:
                self.anchor=pos[0]-self.placed[0],pos[1]-self.placed[1]
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()

    def mouseMoveEvent(self,event):
        if not self.dragging:
            return
        if not event.buttons() & Qt.LeftButton:
            self.finish()
            return
        pos=win.cursor()
        if pos:
            (x,y,_,_),(l,t,r,b)=self.base
            self.point=clamp(((pos[0]-self.anchor[0]-x-l)*1920/(r-l),
                              (pos[1]-self.anchor[1]-y-t)*1080/(b-t)),self.height_units)
            self.reposition()

    def finish(self):
        self.anchor=None
        self.setCursor(Qt.OpenHandCursor)
        self.settings.setValue(KEY,QPoint(*self.point))
        self.settings.sync()

    def mouseReleaseEvent(self,event):
        if event.button()==Qt.LeftButton and self.dragging:
            self.finish()

    def mouseDoubleClickEvent(self,event):
        if event.button()==Qt.LeftButton:
            self.point=DEFAULT
            self.reposition()
            self.finish()

    def hideEvent(self,event):
        if self.dragging:
            self.finish()
        self.lines=('','','','')
        self.base=self.placed=None
        super().hideEvent(event)
