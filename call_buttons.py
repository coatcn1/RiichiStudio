"""练习桌动作区。先选择动作，有多个合法组合时再展示实际要用的牌。"""
import json
from PySide6.QtCore import Qt,QPointF,QRectF
from PySide6.QtGui import QColor,QPainter,QPainterPath,QPen,QFont,QPolygonF,QLinearGradient
from PySide6.QtWidgets import QAbstractButton
from engine import Act,describe,from_mjai

STYLES={
    Act.Chi:('吃','#49db94','#066549'),Act.Pon:('碰','#48d7ff','#0a5896'),
    Act.Daiminkan:('杠','#c8a5ff','#6533a7'),Act.Kakan:('加杠','#c8a5ff','#6533a7'),
    Act.Ankan:('暗杠','#c8a5ff','#6533a7'),Act.Riichi:('立直','#ffba56','#be531e'),
    Act.Kita:('拔北','#ff8cb2','#951643'),Act.Tsumo:('自摸','#ff9d68','#b1212f'),
    Act.Ron:('荣和','#ff9d68','#b1212f'),Act.KyushuKyuhai:('流局','#c0abf7','#6b439c'),
    Act.Pass:('跳过','#ded6c5','#655650'),None:('返回','#ded6c5','#655650')
}


def polygon(points):
    return QPolygonF([QPointF(x,y) for x,y in points])


class CallButton(QAbstractButton):
    def __init__(self,parent,kind,actions,selected,variant=False):
        super().__init__(parent)
        name,self.light,self.dark=STYLES[kind]
        self.actions=actions
        self.selected=selected
        self.faces=[]
        if variant:
            move=json.loads(actions[0].to_mjai())
            self.faces=[from_mjai(x) for x in move.get('consumed',[])]
            if not self.faces and move.get('pai'):
                self.faces=[from_mjai(move['pai'])]
        self.setText(describe(actions[0]).strip() if self.faces else name)
        self.setAccessibleName(self.text())
        self.setToolTip('  /  '.join(describe(a).strip() for a in actions) if actions else name)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setAutoRepeat(False)

    def paintEvent(self,event):
        from board import tile
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width()/170,self.height()/86)
        p.translate(0,3 if self.isDown() else -3 if self.underMouse() else 0)
        accent=QColor(self.light)
        def shape(points,fill,stroke=None):
            p.setBrush(fill)
            p.setPen(QPen(stroke,1.4) if stroke else Qt.NoPen)
            p.drawPolygon(polygon(points))
        shape([(6,48),(145,24),(166,77),(23,81)],QColor(0,12,20,145))
        shape([(0,45),(139,21),(158,72),(15,78)],QColor(0,0,0,0),accent)
        grad=QLinearGradient(20,25,90,92)
        grad.setColorAt(0,accent)
        grad.setColorAt(1,QColor(self.dark))
        shape([(8,47),(146,24),(165,73),(25,75)],grad,QColor('#ffe496') if self.selected else None)
        shape([(15,48),(143,26),(147,33)],QColor(255,255,255,95))
        shape([(35,77),(167,76),(83,80)],accent)
        for x,y,r in ((32,59,2.7),(136,51,4.5)):
            p.save()
            p.translate(x,y)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0,10,30,85))
            for n in range(5):
                p.drawEllipse(QRectF(-r*.65,-2.45*r,r*1.3,r*1.75))
                p.rotate(72)
            p.restore()
        if self.faces:
            size=min(36,120/len(self.faces))
            for j,c in enumerate(self.faces):
                tile(p,85+(j-len(self.faces)/2)*size,18,size-1,c)
        else:
            path=QPainterPath()
            font=QFont()
            font.setFamilies(['STXingkai','华文行楷','KaiTi','楷体','Microsoft YaHei UI'])
            font.setPixelSize(56 if len(self.text())==1 else 48)
            font.setBold(True)
            path.addText(0,0,font,self.text())
            p.save()
            p.translate(83,41)
            p.rotate(-5)
            p.translate(-path.boundingRect().center())
            p.setPen(QPen(QColor('#15151f'),6,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.setBrush(QColor('#fff8df'))
            p.drawPath(path)
            p.fillPath(path,QColor('#fff8df'))
            p.restore()
        if self.selected or self.hasFocus():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#ffdb80'))
            p.drawRoundedRect(QRectF(6,13,42,19),5,5)
            f=QFont('Microsoft YaHei UI')
            f.setPixelSize(13)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor('#462b12'))
            p.drawText(QRectF(6,13,42,19),Qt.AlignCenter,'推荐' if self.selected else '选中')
        p.end()
