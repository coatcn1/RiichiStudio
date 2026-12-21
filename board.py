from PySide6.QtCore import Qt, QRectF, QPointF, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QRadialGradient,QLinearGradient,QPainterPath,QPixmap
from PySide6.QtWidgets import QWidget
from call_buttons import CallButton,polygon
from math import sin,cos
from engine import Act, NAMES, WINDS, code, label, from_mjai, describe

def text(p,x,y,w,h,s,size,color='#e5f3ee',bold=False):
    f=QFont('Microsoft YaHei UI')
    f.setPixelSize(size)
    f.setBold(bold)
    p.setFont(f)
    p.setPen(QColor(color))
    p.drawText(QRectF(x,y,w,h),Qt.AlignCenter,s)

def box(p,x,y,w,h,r,color,border=None):
    p.setBrush(QColor(color))
    p.setPen(QPen(QColor(border),1.2) if border else Qt.NoPen)
    p.drawRoundedRect(QRectF(x,y,w,h),r,r)

def tile(p,x,y,w,c,lit=False):
    p.save()
    p.translate(x,y)
    p.scale(w/50,w/50)
    if lit:
        box(p,-3,-3,56,77,7,'#ffcd71')
    box(p,0,2,50,69,5,'#afbaae')
    box(p,0,0,50,67,5,'#fffdf4' if not lit else '#fff0c6')
    num=int(c[0]) or 5
    red,green,blue='#b63237','#097758','#183959'
    if c[1]=='z':
        shade=red if num==7 else green if num==6 else blue
        if num==5:
            box(p,9,9,32,48,3,'#faffff',blue)
        else:
            text(p,0,0,50,67,'東南西北白發中'[num-1],35,shade,True)
    elif c[1]=='m':
        text(p,0,0,50,33,'一二三四五六七八九'[num-1],27,red if c[0]=='0' else blue,True)
        text(p,0,30,50,36,'萬',28,red,True)
    else:
        patterns={1:[(0,0)],2:[(0,-1),(0,1)],3:[(-1,-1),(0,0),(1,1)],
                  4:[(-1,-1),(1,-1),(-1,1),(1,1)]}
        patterns[5]=patterns[4]+[(0,0)]
        patterns[6]=[(x,y) for y in (-1,0,1) for x in (-1,1)]
        patterns[7]=[(0,-1)]+[(x,y) for y in (0,1) for x in (-1,0,1)]
        patterns[8]=[(x,y) for y in (-1.2,-.4,.4,1.2) for x in (-1,1)]
        patterns[9]=[(x,y) for y in (-1,0,1) for x in (-1,0,1)]
        for i,(dx,dy) in enumerate(patterns[num]):
            tx,ty=25+dx*13.8,33+dy*18
            ink=red if c[0]=='0' or (num in (3,5,7) and dx==0 and (dy==0 or num==7)) else (green if c[1]=='s' or i%2 else blue)
            if c[1]=='s':
                box(p,tx-4.5,ty-7,9,14,2,ink)
                box(p,tx-1,ty-5,2,10,1,'#eff4d3')
            else:
                radius=15 if num==1 else 8 if num<5 else 6
                p.setPen(Qt.NoPen)
                for frac,color in [(1,ink),(.65,'#fffaf1'),(.4,red if num==1 else ink)]:
                    p.setBrush(QColor(color))
                    p.drawEllipse(QPointF(tx,ty),radius*frac,radius*frac)
    p.restore()

def rivers(log):
    piles=[[] for _ in range(4)]
    marked=set()
    for event in log:
        kind=event['type']
        i=event.get('actor')
        if kind=='start_kyoku':
            piles=[[] for _ in range(4)]
            marked.clear()
        elif kind=='reach':
            marked.add(i)
        elif kind=='dahai':
            piles[i].append((from_mjai(event['pai']),i in marked))
            marked.discard(i)
        elif kind in ('chi','pon','daiminkan'):
            src=event['target']
            if piles[src].pop()[1]:
                marked.add(src)
    return piles

class Board(QWidget):
    picked=Signal(object)

    def __init__(self):
        super().__init__()
        self.game=None
        self.targets=[]
        self.manual=True
        self.show_hint=True
        self.defense=None
        self.dynamic=False
        self.hover=None
        self.setMinimumSize(500,370)
        self.setMouseTracking(True)
        self.groups={}
        self.buttons=[]
        self.paper=None
        self.best=''

    def offer(self,actions,best=None):
        self.groups={}
        self.best=describe(best).strip() if best is not None else ''
        unique={}
        for action in actions:
            unique.setdefault(describe(action).strip(),action)
        for a in sorted(unique.values(),key=lambda act:act.action_type==Act.Pass):
            self.groups.setdefault(a.action_type,[]).append(a)
        self.menu()

    def menu(self,kind=None):
        for btn in self.buttons:
            btn.setEnabled(False)
            btn.hide()
            btn.deleteLater()
        self.buttons=[]
        groups=list(self.groups.items()) if kind is None else [(kind,[a]) for a in self.groups[kind]]+[(None,[])]
        for category,actions in groups:
            selected=any(describe(a).strip()==self.best for a in actions)
            btn=CallButton(self,category,actions,selected,kind is not None and bool(actions))
            btn.clicked.connect(lambda checked=False,b=btn:self.choose(b))
            self.buttons.append(btn)
        self.arrange()
        for btn in self.buttons:
            btn.show()
        self.update()

    def choose(self,button):
        if button not in self.buttons or not self.manual:
            return
        if not button.actions:
            self.menu()
        elif len(button.actions)>1:
            self.menu(button.actions[0].action_type)
        else:
            self.picked.emit(button.actions[0])

    def arrange(self):
        # 只使用牌河与手牌之间的操作带。多个牌型在同一位置展开，不覆盖桌心。
        n=len(self.buttons)
        if n:
            w,h=self.width(),self.height()
            width=int(min(w*.157,h*.235,w*.64/n))
            right=round(w*.89)
            y=round(h*.817-width*.51)
            for i,btn in enumerate(self.buttons):
                btn.setGeometry(right-(n-i)*width,y,width-3,round(width*.51))

    def resizeEvent(self,event):
        self.paper=None
        super().resizeEvent(event)
        self.arrange()

    def find(self,event):
        return next((a for rect,a in self.targets if rect.contains(event.position())),None)

    def mouseMoveEvent(self,event):
        self.hover=self.find(event)
        self.setCursor(Qt.PointingHandCursor if self.hover else Qt.ArrowCursor)
        self.update()

    def leaveEvent(self,event):
        self.hover=None
        self.update()

    def mousePressEvent(self,event):
        a=self.find(event)
        if a and event.button()==Qt.LeftButton:
            self.picked.emit(a)

    def paintEvent(self,event):
        g=self.game
        if not g:
            return
        p=QPainter(self)
        try:
            self.draw(p,g)
        finally:
            p.end()

    def backdrop(self):
        # 静态桌布按窗口尺寸缓存，移动指针时只重绘牌面。
        pix=QPixmap(self.size())
        pix.fill(Qt.transparent)
        p=QPainter(pix)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width()/1200,self.height()/700)
        clip=QPainterPath()
        clip.addRoundedRect(QRectF(0,0,1200,700),16,16)
        p.setClipPath(clip)
        grad=QRadialGradient(575,265,710)
        for stop,c in [(0,'#387b73'),(.54,'#235861'),(1,'#0c233b')]:
            grad.setColorAt(stop,QColor(c))
        p.fillPath(clip,grad)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(251,219,153,172))
        p.drawEllipse(QPointF(994,112),59,59)
        for i in range(3):
            pts=[(0,700)]
            for x in range(0,1210,6):
                y=135+i*66+abs(x-1010)*.035+sin(x/57+i)*27+sin(x/19+i)*9+cos(x/6)*4
                pts.append((x,y))
            pts.append((1200,700))
            p.setBrush(QColor(['#235062','#194452','#143946'][i]))
            p.setOpacity(.26+i*.12)
            p.drawPolygon(polygon(pts))
        p.setOpacity(1)
        for side in (0,1):
            p.save()
            p.setBrush(Qt.NoBrush)
            if side:
                p.translate(1200,0)
                p.scale(-1,1)
            for i in range(24):
                p.setPen(QPen(QColor(129,212,192,26),1))
                path=QPainterPath(QPointF(-10,337+i*9))
                path.cubicTo(158,460+i*11,208,365+i*8,416,519+i*8)
                path.cubicTo(525,603+i*8,714,469+i*8,875,597+i*8)
                p.drawPath(path)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(4,27,40,115))
            for x,y,angle in [(5,260,-55),(41,316,-21),(101,403,31),(0,423,13),(31,478,38)]:
                p.save()
                p.translate(x,y)
                p.rotate(angle)
                for j in range(6):
                    p.rotate(31)
                    p.drawPolygon(polygon([(0,0),(24,-6),(72,3),(23,6)]))
                p.restore()
            p.restore()
        p.setPen(QPen(QColor(211,200,151,88),1.4))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(13,12,1174,676),11,11)
        p.end()
        return pix

    def draw(self,p,g):
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        if self.paper is None:
            self.paper=self.backdrop()
        p.drawPixmap(0,0,self.paper)
        # 水平使用实际桌宽，牌面保持等比。不同窗口比例下独立锚定手牌与桌心。
        scale=min(self.width()/1100,self.height()/700)
        w=self.width()/scale
        p.translate(0,(self.height()-700*scale)*.5)
        p.scale(scale,scale)
        e=g.env
        scores=e.scores()
        start=next(v for v in reversed(g.log) if v['type']=='start_kyoku')
        piles=rivers(g.log)
        cx,cy=w/2,261
        title=label(from_mjai(start['bakaze']))+' '+str(start['kyoku'])+' 局'
        box(p,cx-99,cy-78,198,156,13,'#0b1928','#99794b')
        box(p,cx-94,cy-73,188,146,11,'#223344','#58616a')
        box(p,cx-66,cy-43,132,86,7,'#071b29','#485f69')
        text(p,cx-65,cy-40,130,38,title,26,'#84e3de',True)
        text(p,cx-67,cy+2,134,32,'牌局结束' if e.done() else f'余  {max(0,len(e.wall)-14)}',22,'#88dcd8',True)
        box(p,25,24,207,102,12,'#101e30','#c49d60')
        for j in range(5):
            x=37+j*37
            if j<len(e.dora_indicators):
                tile(p,x,33,33,code(e.dora_indicators[j]))
            else:
                self.back(p,x,33,33)
        text(p,30,86,197,28,f'{e.honba} 本场    ·    供托 {e.riichi_sticks}',16,'#f9d499',True)
        for i in range(g.players):
            pos=3 if g.players==3 and i==2 else i
            active=i in g.choices
            wind=WINDS[(i-start['oya'])%g.players]
            p.save()
            p.translate(cx,cy)
            p.rotate(-90*pos)
            y=105 if pos%2 else 84
            for j,(name,reach) in enumerate(piles[i]):
                row=min(j//6,2)
                x=(j-row*6-3)*28
                tile(p,x,y+row*38,26.5,name,reach)
            # 风位和分数环绕中央牌盘，金色灯条指向当前行动者。
            dy=85 if pos%2 else 59
            text(p,-51,dy-14,102,28,str(scores[i]),19,'#ffda8b',True)
            if active:
                box(p,-35,dy+12,70,4,2,'#ffcb5c')
            if e.riichi_declared[i]:
                box(p,-38,dy-13,76,4,2,'#f9f5db')
                box(p,-4,dy-14,8,6,3,'#cc2437')
            p.restore()
            sx,sy=[(cx-78,cy+58),(cx+78,cy+58),(cx+78,cy-58),(cx-78,cy-58)][pos]
            box(p,sx-14,sy-13,28,26,5,'#a6343b' if wind=='东' else '#11243a')
            text(p,sx-14,sy-13,28,26,wind,19,'#f7e8c9',True)
            x,y=[(w*.087,506),(w-209,185),(cx+202,21),(52,185)][pos]
            box(p,x,y,155,57,9,'#112539' if not active else '#124841','#ffce79' if active else '#66808a')
            text(p,x+4,y+2,48,53,wind,27,'#ffce79',True)
            text(p,x+48,y+3,100,23,g.names[i]+(f'  北×{len(e.kita_tiles[i])}' if g.players==3 else ''),15,'#dcf1ea',True)
            text(p,x+46,y+25,103,26,str(scores[i]),21,'#ffebbb',True)
            if pos:
                p.save()
                if pos==2:
                    p.translate(cx-len(e.hands[i])*12.5,3)
                else:
                    p.translate(35 if pos==3 else w-35,265)
                    p.rotate(90 if pos==3 else -90)
                    p.translate(-len(e.hands[i])*12.5,0)
                for k in range(len(e.hands[i])):
                    self.back(p,k*25,0,24)
                p.restore()
                for j,m in enumerate(e.melds[i]):
                    for k,t in enumerate(m.tiles):
                        tile(p,x+10+k*30,y+65+j*40,28,code(t))
        acts=g.choices.get(0,[])
        if self.defense:
            line=getattr(self,'match_note','') or self.defense.line(self.dynamic)
            text(p,30,137,206,28,line.split(' · ')[0],17,'#ffdf9b',True)
        best=acts[0][0] if acts and self.show_hint else None
        self.targets=[]
        hand=sorted(e.hands[0])
        drawn=e.drawn_tile if e.current_player==0 else None
        if drawn in hand:
            hand.remove(drawn)
            hand.append(drawn)
        pitch=min(68,w*.84/14.3)
        left=cx-pitch*7.15
        bottom=700+(self.height()/scale-700)*.5
        for j,t in enumerate(hand):
            a=next((a for a,q in acts if a.action_type==Act.Discard and a.tile==t),None)
            if a is None and 0 in g.obs:
                a=next((v for v in g.obs[0].legal_actions() if v.action_type==Act.Discard and v.tile==t),None)
            lit=a is not None and best is not None and best.action_type==Act.Discard and best.tile==t
            x=left+j*pitch+(.28*pitch if t==drawn else 0)
            y=bottom-pitch*1.39-24-(10 if lit or (a is not None and a is self.hover) else 0)
            if lit:
                box(p,x,y-19,pitch-2,20,4,'#ffcf60')
                text(p,x,y-19,pitch-2,20,'推荐',14,'#34250a',True)
            tile(p,x,y,pitch-2,code(t),lit)
            if self.defense:
                from defense import COLORS,LEVELS
                level=self.defense.risks[code(t)].level
                box(p,x,bottom-22,pitch-2,20,4,COLORS[level])
                text(p,x,bottom-22,pitch-2,20,LEVELS[level],15,'#051925',True)
            if a and self.manual:
                self.targets.append((p.transform().mapRect(QRectF(x,y,pitch-2,pitch*1.39)),a))
        for j,m in enumerate(e.melds[0]):
            for k,t in enumerate(m.tiles):
                tile(p,cx+pitch*(7.1-(j+1)*3+k*.71),bottom-pitch*1.12-15,pitch*.69,code(t))

    @staticmethod
    def back(p,x,y,size):
        box(p,x,y,size,size*1.39,3,'#476e9d','#9ab8d4')
        box(p,x+2,y+2,size-4,size*1.39-4,2,'#527fa8','#82a9c7')
        p.save()
        p.translate(x+size/2,y+size*.69)
        p.scale(size/24,size/24)
        p.setPen(QPen(QColor('#dbe6d8'),1.1))
        p.setBrush(Qt.NoBrush)
        for _ in range(5):
            p.drawEllipse(QRectF(-2.5,-8,5,6))
            p.rotate(72)
        p.restore()


