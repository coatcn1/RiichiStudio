"""桌面端通用界面组件。浮层单独绘制，避免主窗口样式影响牌桌。"""
from PySide6.QtCore import Qt,QRectF,QPointF,QSize
from PySide6.QtGui import QColor,QPen,QPainter,QFont,QLinearGradient,QIcon,QPixmap
from PySide6.QtWidgets import (QWidget,QLabel,QPushButton,QFrame,QVBoxLayout,QHBoxLayout,
                               QCheckBox,QSizePolicy,QScrollArea,QComboBox,QSpinBox)
from board import tile

STYLE="""
* {font: 14px 'Microsoft YaHei UI';color:#dee9f1;}
QWidget#root,QDialog,QMessageBox{background:#101720}
QWidget#rail{background:#141f2a;border-right:1px solid #23313e}
QWidget#panel{background:#192430;border:1px solid #293845;border-radius:14px}
QWidget#thin{background:#2b3a46;max-height:1px;min-height:1px}
QLabel{background:transparent}
QLabel#brand{font-size:21px;font-weight:700;color:#f8f9ee}
QLabel#en{font:600 10px 'Segoe UI';color:#89a3b5;letter-spacing:1px}
QLabel#title{font-size:25px;font-weight:700;color:#f2f6fa}
QLabel#section{font-size:16px;font-weight:700;color:#edf5f8}
QLabel#lead{font-size:18px;font-weight:700;color:#8ce8cf}
QLabel#headline{font-size:21px;font-weight:700;color:#f3fff9}
QLabel#sub{font-size:13px;color:#b2d8d0}
QLabel#muted{font-size:13px;color:#a1b5c7}
QLabel#caption{font-size:12px;color:#91a6b9}
QLabel#gold{color:#f5cf8c;font-size:15px;font-weight:600}
QLabel#tag{font-size:12px;font-weight:600;color:#97f1d4;background:#1d524e;padding:4px 10px;border-radius:9px}
QLabel#preview{background:#15202b;border:1px dashed #425567;border-radius:14px;color:#a3b6c7}
QPushButton,QComboBox,QSpinBox,QLineEdit{background:#202f3d;border:1px solid #354757;border-radius:8px;padding:7px 12px;min-height:20px}
QPushButton:focus,QComboBox:focus,QLineEdit:focus,QSpinBox:focus{border-color:#65d5b8}
QPushButton:hover,QComboBox:hover{background:#293e4e;border-color:#526978}
QPushButton:pressed{background:#13212c}
QPushButton:disabled,QComboBox:disabled,QSpinBox:disabled{color:#748797;background:#1b2733;border-color:#2c3c49}
QPushButton#main:enabled{background:#70e1bd;border-color:#70e1bd;color:#0a302b;font-weight:700}
QPushButton#main:hover:enabled{background:#99f1d4}
QPushButton#main:pressed:enabled{background:#4fc59e}
QPushButton#stop{background:#48303a;border-color:#71404c;color:#ffb3b7;font-weight:700}
QPushButton#stop:hover{background:#633843}
QPushButton#quiet{border-color:transparent;background:transparent;color:#adc0ce;font-size:13px}
QPushButton#quiet:hover{background:#233644;color:white}
QPushButton#nav{border:0;background:transparent;text-align:left;padding:12px 14px;border-radius:10px;color:#abbaca;font-size:15px}
QPushButton#nav:hover{background:#1b2b38}
QPushButton#nav:checked{background:#1c403e;color:#87ebca;font-weight:700}
QComboBox QAbstractItemView{background:#20313f;selection-background-color:#28665a;outline:none;padding:4px}
QComboBox::drop-down{width:26px;border:none}
QSpinBox::up-button,QSpinBox::down-button{width:20px;border:0;background:#263747}
QSpinBox::up-button:hover,QSpinBox::down-button:hover{background:#345267}
QCheckBox{spacing:8px;background:transparent}
QCheckBox::indicator{width:14px;height:14px;border:1px solid #688295;border-radius:4px;background:#15212d}
QCheckBox::indicator:checked{border:1px solid #6de0ba;background:#6de0ba}
QCheckBox::indicator:disabled{border-color:#4d606f;background:#25313b}
QCheckBox:disabled{color:#788999}
QScrollArea,QScrollArea>QWidget>QWidget{background:transparent;border:none}
QScrollBar:vertical{width:8px;background:transparent}
QScrollBar::handle:vertical{background:#3c5362;border-radius:4px;min-height:24px}
QScrollBar::sub-line:vertical,QScrollBar::add-line:vertical{height:0px}
QToolTip{color:#fff;background:#233b4a;border:1px solid #425766;padding:4px}
"""


def label(text,kind=''):
    w=QLabel(text)
    w.setObjectName(kind)
    return w


class Choice(QComboBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#a1b7c8' if self.isEnabled() else '#627787'),1.7,Qt.SolidLine,Qt.RoundCap))
        x,y=self.width()-16,self.height()//2
        p.drawLine(x-4,y-2,x,y+2)
        p.drawLine(x,y+2,x+4,y-2)
        p.end()


class Amount(QSpinBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor('#b7cadd'),1.5))
        x=self.width()-11
        for y,dy in ((self.height()//4,2),(3*self.height()//4,-2)):
            p.drawLine(x-3,y+dy,x,y-dy)
            p.drawLine(x,y-dy,x+3,y+dy)
        p.end()


class Check(QCheckBox):
    def paintEvent(self,event):
        super().paintEvent(event)
        if self.isChecked():
            p=QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QPen(QColor('#103b32' if self.isEnabled() else '#93aca9'),1.8,Qt.SolidLine,Qt.RoundCap))
            y=self.height()//2
            p.drawLine(4,y,7,y+3)
            p.drawLine(7,y+3,12,y-3)
            p.end()


def card(spacing=12,margin=20):
    w=QFrame()
    w.setObjectName('panel')
    lay=QVBoxLayout(w)
    lay.setContentsMargins(margin,margin,margin,margin)
    lay.setSpacing(spacing)
    return w,lay


def separator():
    w=QFrame()
    w.setObjectName('thin')
    return w


def scroll(widget):
    container=QScrollArea()
    container.setWidgetResizable(True)
    container.setFrameShape(QFrame.NoFrame)
    container.setWidget(widget)
    return container


def icon(kind,active=False):
    pix=QPixmap(64,64)
    pix.fill(Qt.transparent)
    p=QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(64/24,64/24)
    p.setPen(QPen(QColor('#7ce6c6' if active else '#a2b6c8'),1.75,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
    if kind==2:
        p.drawRoundedRect(QRectF(2,4,20,14),2,2)
        p.drawLine(8,21,16,21)
        p.drawLine(12,18,12,21)
        p.drawLine(6,11,9,11)
        p.drawLine(9,11,11,8)
        p.drawLine(11,8,14,14)
        p.drawLine(14,14,16,11)
        p.drawLine(16,11,18,11)
    elif kind==0:
        p.drawRoundedRect(QRectF(3,5,12,17),2,2)
        p.drawLine(8,2,18,2)
        p.drawLine(18,2,18,16)
        for x,y in ((6,9),(9,13),(12,17)):
            p.drawEllipse(QPointF(x,y),.8,.8)
    elif kind==1:
        p.drawRoundedRect(QRectF(2,3,20,18),3,3)
        p.drawEllipse(QPointF(8,9),2,2)
        p.drawLine(3,18,9,13)
        p.drawLine(9,13,12,16)
        p.drawLine(12,16,17,11)
        p.drawLine(17,11,22,16)
    elif kind==3:
        for x,y in [(5,13),(12,5),(19,9)]:
            p.drawRoundedRect(QRectF(x-2,y,4,21-y),1,1)
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#62dcb8'))
        p.drawRoundedRect(QRectF(2,1,20,22),5,5)
        p.setBrush(QColor('#143834'))
        for x,y in [(8,7),(12,12),(16,17)]:
            p.drawEllipse(QPointF(x,y),2.2,2.2)
    p.end()
    return QIcon(pix)


class Rail(QFrame):
    def __init__(self,tabs,logging,logs):
        super().__init__()
        self.setObjectName('rail')
        self.setFixedWidth(166)
        self.tabs=tabs
        layout=QVBoxLayout(self)
        layout.setContentsMargins(12,25,12,20)
        layout.setSpacing(7)
        brand=QHBoxLayout()
        brand.setContentsMargins(6,0,0,0)
        mark=QLabel()
        mark.setPixmap(icon(-1).pixmap(38,38))
        brand.addWidget(mark)
        words=QVBoxLayout()
        words.setSpacing(1)
        words.addWidget(label('雀研室','brand'))
        words.addWidget(label('RIICHI STUDIO','en'))
        brand.addLayout(words,1)
        layout.addLayout(brand)
        layout.addSpacing(27)
        self.nav={}
        for i,name in ((2,'窗口助手'),(0,'练习牌桌'),(1,'截图分析'),(3,'牌风档案')):
            btn=QPushButton('  '+name)
            btn.setCheckable(True)
            btn.setAutoExclusive(True)
            btn.setObjectName('nav')
            btn.setIconSize(QSize(20,20))
            btn.clicked.connect(lambda checked=False,k=i:tabs.setCurrentIndex(k))
            self.nav[i]=btn
            layout.addWidget(btn)
        layout.addStretch()
        layout.addWidget(separator())
        layout.addSpacing(7)
        logs.setObjectName('quiet')
        layout.addWidget(logs)
        layout.addWidget(logging,0,Qt.AlignCenter)
        tabs.currentChanged.connect(self.select)
        self.select(tabs.currentIndex())

    def select(self,index):
        for i,b in self.nav.items():
            b.setIcon(icon(i,i==index))
            b.setChecked(i==index)


class Switch(QCheckBox):
    def __init__(self,title,hint):
        super().__init__(title)
        self.hint=hint
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
        self.setMinimumHeight(46)
        self.setAccessibleDescription(hint)

    def sizeHint(self):
        return QSize(245,48)

    def hitButton(self,pos):
        return self.rect().contains(pos)

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(.48)
        x,y=self.width()-40,self.height()//2
        for value,size,top,color in ((self.text(),14,y-22,'#e7eff5'),(self.hint,12,y,'#9aafbf')):
            f=QFont('Microsoft YaHei UI')
            f.setPixelSize(size)
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(0,top,x-4,22,Qt.AlignLeft|Qt.AlignVCenter,
                       p.fontMetrics().elidedText(value,Qt.ElideRight,x-4))
        p.setPen(QPen(QColor('#f9d49a'),1) if self.hasFocus() else Qt.NoPen)
        p.setBrush(QColor('#6de0b9' if self.isChecked() else '#445969'))
        p.drawRoundedRect(QRectF(x,y-10,38,21),10.5,10.5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#123831' if self.isChecked() else '#d6e1e9'))
        p.drawEllipse(QRectF(x+(20 if self.isChecked() else 3),y-7,15,15))
        p.end()


class Banner(QFrame):
    def __init__(self):
        super().__init__()
        self.art=True
        self.setMinimumHeight(144)

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w,h=self.width(),self.height()
        grad=QLinearGradient(0,0,w,h)
        grad.setColorAt(0,QColor('#153733'))
        grad.setColorAt(1,QColor('#1d514e'))
        p.setPen(QPen(QColor('#2c5a55')))
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(.5,.5,w-1,h-1),16,16)
        p.setClipRect(12,3,w-24,h-6)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(124,221,182,34),1.1))
        for i in range(16):
            p.drawEllipse(QPointF(w-116,h+30),95+i*14,55+i*9)
        if self.art:
            p.translate(w-134,h/2)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#e9bd75'))
            p.drawEllipse(QPointF(54,-29),30,30)
            for dx,dy,angle,c in [(-55,5,-15,'5p'),(51,9,17,'6z'),(0,-5,2,'7z')]:
                p.save()
                p.translate(dx,dy)
                p.rotate(angle)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(3,20,22,65))
                p.drawRoundedRect(QRectF(-30,-38,68,95),9,9)
                tile(p,-32,-46,64,c)
                p.restore()
        p.end()
