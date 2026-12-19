import sys
from action_timing import practice_delay
import os
from uuid import uuid4
from PySide6.QtCore import QSettings,QUrl,QByteArray,QSignalBlocker
from PySide6.QtGui import QDesktopServices
from round_log import RoundLog
from itertools import groupby
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QThread, Signal, QRectF, QStandardPaths
from PySide6.QtGui import QColor, QPainter, QFont, QPen, QPixmap
from studio_ui import Check,Choice
from PySide6.QtWidgets import (QApplication,QWidget,QFrame,QLabel,QPushButton,
    QVBoxLayout,QHBoxLayout,QFileDialog,QDialog,QMessageBox,QStackedWidget,QLineEdit,QSizePolicy)
from PIL.ImageQt import ImageQt
from engine import ROOT,Game,Act,describe,unique,label,from_mjai,ACTIONS
from board import Board
from live_window import Live
from analysis_board import scan,parse,efficiency,table_marks,confirmed_marks,suggest_kita
from table_mode import mode_name
from practice_style import Profile
from style_events import manual_decision
from sanma_model import model_name,weights

from studio_ui import STYLE,Rail,scroll,icon,card,separator
def txt(value,kind=''):
    w=QLabel(value)
    w.setObjectName(kind)
    return w

def button(name,fn,primary=False):
    b=QPushButton(name)
    if primary:
        b.setObjectName('main')
    b.clicked.connect(lambda checked=False:fn())
    b.setCursor(Qt.PointingHandCursor)
    return b

def row(*widgets):
    lay=QHBoxLayout()
    lay.setSpacing(8)
    for w in widgets:
        if w is None:
            lay.addStretch()
        else:
            lay.addWidget(w)
    return lay

def combo(items):
    c=Choice()
    c.addItems(items)
    return c

def panel(parent,width):
    w=QFrame()
    w.setObjectName('panel')
    w.setFixedWidth(width)
    parent.addWidget(w)
    lay=QVBoxLayout(w)
    lay.setContentsMargins(17,16,17,16)
    lay.setSpacing(8)
    return lay

class Practice(QWidget):
    def __init__(self):
        super().__init__()
        self.journal=None
        self.timer=QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.advance)
        self.game=None
        self.paused=False
        self.busy=False
        outer=QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(14)
        self.length=combo(['四麻 · 一局','四麻 · 东风场','四麻 · 半庄','三麻 · 一局','三麻 · 东风场','三麻 · 半庄'])
        self.mode=combo(['手动打牌 · AI 标注','AI 自动对局','AI 自动 · 我的风格','AI 自动 · 孤张宝牌'])
        self.mode.setToolTip('只影响练习桌自家。个人风格按动作分别累计 5 次后生效。\n孤张宝牌为实验策略，需新开四麻半庄并开启动态攻守。')
        self.pause=button('暂停',self.toggle)
        self.new_btn=button('新开一局',self.new,True)
        toolbar,actions=card(8,12)
        actions.addLayout(row(self.length,self.mode,self.new_btn,self.pause,None,
                              button('存档',self.save),button('读档',self.load),button('设置',self.preferences)))
        outer.addWidget(toolbar)
        body=QHBoxLayout()
        body.setSpacing(14)
        outer.addLayout(body,1)
        base=Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation))/'RiichiStudio'
        self.profiles={n:Profile(base/f'practice-{n}.json') for n in (3,4)}
        self.learn=Check('学习我的手动打法')
        self.learn.setChecked(True)
        self.learn.setToolTip('默认开启。记录练习桌手动弃牌、吃碰杠、立直及放弃机会，自动动作和读档历史不计。历史牌谱请在「牌风档案」导入。')
        self.learned=txt('','muted')
        self.dynamic=Check('动态攻守')
        self.dynamic.setChecked(True)
        self.dynamic.setToolTip('仅对自家应用。根据对手威胁和点数自动攻守，防守时暂停随机次选弃牌。')
        self.dynamic.toggled.connect(self.update_state)
        self.reset_style=button('清空偏好',self.clear_style)
        self.learned.setWordWrap(True)
        self.reset_style.setObjectName('quiet')
        self.board=Board()
        self.board.setMinimumWidth(405)
        body.addWidget(self.board,1)
        self.board.picked.connect(self.advance)
        self.title=txt('','section')
        self.tip=txt('','gold')
        self.tip.setWordWrap(True)
        self.choices=txt('','muted')
        self.choices.setWordWrap(True)
        summary,info=card(8,10)
        status=row(self.title,self.tip,self.choices)
        status.setStretch(2,1)
        self.choices.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        info.addLayout(status)
        outer.addWidget(summary)
        self.options=QDialog(self)
        self.options.setWindowTitle('练习设置')
        self.options.setMinimumWidth(400)
        side=QVBoxLayout(self.options)
        side.setContentsMargins(22,22,22,22)
        side.setSpacing(10)
        side.addWidget(txt('练习偏好','section'))
        side.addWidget(self.learn)
        side.addWidget(self.dynamic)
        side.addLayout(row(self.learned,self.reset_style))
        self.recent=txt('','muted')
        self.level=combo(['标准 · 首选动作','轻松 · 10% 次选弃牌','入门 · 25% 次选弃牌','自家 · 按练习次选率'])
        self.level.setToolTip('次选指第 2、3 种候选弃牌，不一定是失误。按练习次选率只影响自家自动弃牌，满 5 次样本后生效。')
        side.addWidget(separator())
        side.addWidget(txt('电脑难度','muted'))
        side.addWidget(self.level)
        side.addWidget(txt('思考 1–5 秒 · 摸切较快，换牌和鸣牌较慢','muted'))
        self.note=txt('四人日麻   /   Mortal-S42   /   本地推理','muted')
        side.addWidget(self.note)
        side.addWidget(separator())
        side.addWidget(txt('最近动作','section'))
        side.addWidget(self.recent)
        side.addWidget(button('完成',self.options.accept,True))
        self.mode.currentIndexChanged.connect(self.update_state)
        self.new()

    def preferences(self):
        self.timer.stop()
        self.options.exec()
        self.update_state()

    def clear_style(self):
        self.timer.stop()
        profile=self.profiles[self.game.players]
        if QMessageBox.question(self,'清空偏好',f'清空{mode_name(self.game.players)}的练习偏好和牌谱学习记录？另一种人数的记录会保留。',
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            try:
                profile.clear()
            except OSError:
                QMessageBox.warning(self,'清空失败','请检查本机应用数据目录是否可写。')
        self.update_state()

    def new(self):
        self.timer.stop()
        self.log_id=uuid4().hex
        self.game=Game(mode=self.length.currentIndex())
        self.paused=False
        self.update_state()

    def toggle(self):
        self.paused=not self.paused
        self.update_state()

    def save(self):
        self.timer.stop()
        path,_=QFileDialog.getSaveFileName(self,'保存练习进度','牌局.riichi','练习存档 (*.riichi)')
        try:
            if path:
                self.game.save(path)
        except Exception as ex:
            QMessageBox.warning(self,'保存失败',str(ex))
        self.update_state()

    def load(self):
        self.timer.stop()
        path,_=QFileDialog.getOpenFileName(self,'恢复练习进度','','练习存档 (*.riichi)')
        try:
            if path:
                self.game=Game.load(path)
                self.log_id=uuid4().hex
                self.length.setCurrentIndex(self.game.mode)
                self.paused=True
        except Exception as ex:
            QMessageBox.warning(self,'读档失败',str(ex))
        self.update_state()

    def advance(self,manual=None):
        g=self.game
        if self.busy or self.paused or g.env.done() or not self.isVisible():
            return
        human=self.mode.currentIndex()==0 and 0 in g.obs
        if (manual is not None)!=human:
            return
        self.timer.stop()
        self.busy=True
        try:
            sample=manual_decision(g.obs[0],manual,g.choices[0]) if human and self.learn.isChecked() else None
            level=self.level.currentIndex()
            own_rate=self.profiles[g.players].rate() if level==3 else None
            if self.dynamic.isChecked() and self.board.defense and self.board.defense.stage:
                own_rate=0
            key=self.journal.practice(self) if self.journal else None
            action=g.play(manual,[0,.10,.25,0][level],own_casual=own_rate)
            if self.journal:
                self.journal.played(key,g,action)
            if sample:
                try:
                    self.profiles[g.players].add([sample])
                except OSError:
                    self.learn.setChecked(False)
                    QMessageBox.warning(self,'偏好保存失败','本次动作已完成，学习已关闭。请检查应用数据目录是否可写。')
        except Exception as ex:
            self.paused=True
            QMessageBox.warning(self,'对局暂停',str(ex))
        finally:
            self.busy=False
        self.update_state()

    def update_state(self):
        self.timer.stop()
        g=self.game
        human=self.mode.currentIndex()==0 and 0 in g.obs
        profile=self.profiles[g.players]
        personal=self.mode.currentIndex()==2
        g.personalize(profile if personal else None)
        from defense import practice_defense,practice_order
        from placement import practice_table,practice_choice,forecast,brief
        from engine import code
        self.board.dynamic=self.dynamic.isChecked()
        whole=self.board.dynamic and os.environ.get('RIICHI_MATCH_STRATEGY')!='0'
        # 按正在进行的牌局判断，避免切换待开局的场次时改变当前打法。
        allow_dora=whole and g.mode==2
        with QSignalBlocker(self.mode):
            if not allow_dora and self.mode.currentIndex()==3:
                self.mode.setCurrentIndex(1)
            self.mode.model().item(3).setEnabled(allow_dora)
        self.board.defense=None
        self.board.match_note=''
        self.round_plan=None
        self.tip.setToolTip('')
        strategy=''
        if whole and not g.env.done() and 0 in g.choices:
            from practice_match import order
            original=g.choices[0]
            trace={}
            start=next(i for i in range(len(g.log)-1,-1,-1) if g.log[i]['type']=='start_kyoku')
            # 仅练习桌使用，个人牌风和窗口识别不读这个实验选项。
            variant='final' if personal else None
            if allow_dora and self.mode.currentIndex()==3:
                variant='dora'
            g.choices[0],self.board.defense,strategy=order(g.obs[0],g.env.kita_tiles,
                g.log[start:],practice_table(g).length,g.choices[0],variant=variant,show=True,
                use_scores=not g.sanma_fallback,trace=trace)
            self.board.match_note='整场攻守'
            if not personal and g.mode==2 and original:
                from practice_plan import explain
                self.round_plan=explain(g.obs[0],g.env.kita_tiles,g.log[start:],
                                        self.board.defense,original,g.choices[0],trace)
                self.board.match_note=self.round_plan['目标']
                strategy=self.round_plan['说明']
                self.tip.setToolTip(self.round_plan['详情'])
        elif not g.env.done():
            self.board.defense=practice_defense(g,all_seats=whole)
        if self.board.dynamic and not whole and self.board.defense and 0 in g.choices:
            table=practice_table(g)
            if not self.board.defense.stage:
                strategy=brief(forecast(table))
                g.choices[0]=practice_choice(g,table,g.choices[0])
            g.choices[0]=practice_order(self.board.defense,g.choices[0],[code(t) for t in g.obs[0].hand])
        self.learn.setEnabled(self.mode.currentIndex()==0 and not profile.error)
        self.reset_style.setEnabled(bool(profile.count or profile.stats or profile.error))
        ready=profile.count>=5 or any(v[1]>=5 for v in profile.stats.values())
        status=' · 使用基础策略' if personal and not ready else ' · 风格已应用' if personal else ''
        self.learned.setText(mode_name(g.players)+' · '+profile.summary()+status)
        model='四麻   /   Mortal-S42'
        if g.players==3:
            model='三麻   /   Mortal 3P' if not g.sanma_fallback else '备用 · '+model_name()
        self.note.setText(model+'   /   本地推理')
        end=g.env.done()
        self.pause.setEnabled(not end)
        self.pause.setText('继续' if self.paused else '暂停')
        self.board.game=g
        self.board.manual=human and not self.paused and not end
        self.board.targets=[]
        self.board.update()
        self.board.offer([])
        lines=[]
        for v in reversed(g.log):
            k=v['type']
            if k=='start_kyoku':
                break
            if k in ('dahai','reach','chi','pon','ankan','daiminkan','kakan','hora','kita'):
                lines.append(g.names[v['actor']]+'    '+ACTIONS[k]+'  '+(label(from_mjai(v['pai'])) if 'pai' in v and k!='kita' else ''))
            if len(lines)==4:
                break
        self.recent.setText('\n'.join(lines) or '已配牌，等待第一手。')
        self.choices.setText('')
        if end:
            event=next((v for v in reversed(g.log) if v['type'] in ('hora','ryukyoku')),None)
            self.title.setText('对局结束')
            self.tip.setText('流局' if not event or event['type']=='ryukyoku' else g.names[event['actor']]+('自摸' if event['actor']==event['target'] else '荣和 · '+g.names[event['target']]+'放铳'))
            self.choices.setText('   '.join(f'{g.names[i]} {v:+d}' for i,v in enumerate(event.get('deltas',[])[:g.players])) if event else '')
            return
        if self.paused:
            self.tip.setToolTip('')
            self.title.setText('已暂停')
            self.tip.setText('可切换模式，点击继续恢复对局。')
            return
        own=list(unique(g.choices.get(0,[])))
        if own:
            self.title.setText('轮到你了' if human else 'AI 正在打牌')
            self.tip.setText('推荐   '+('跳过' if own[0][0].action_type==Act.Pass else describe(own[0][0]))
                             +(' · '+strategy if strategy else ''))
            self.choices.setText('其他选择    '+'   /   '.join(describe(a) for a,q in own[1:3]) if len(own)>1 else '只有一个合法动作')
            if human:
                specials=[a for a in g.obs[0].legal_actions() if a.action_type!=Act.Discard]
                self.board.offer(specials,own[0][0])
                return
        else:
            self.title.setText('等待其他家')
            self.tip.setText(' · '.join(g.names[i] for i in g.obs)+' 行动中')
        if self.isVisible() and not self.options.isVisible():
            self.timer.start(practice_delay(g))

    def showEvent(self,event):
        self.update_state()

    def hideEvent(self,event):
        self.timer.stop()

class Reader(QThread):
    result=Signal(object)
    def run(self):
        try:
            self.result.emit(scan(self.path))
        except Exception as ex:
            self.result.emit(str(ex))

class Review(QWidget):
    def __init__(self):
        super().__init__()
        self.reader=Reader(self)
        self.reader.result.connect(self.ready)
        self.reader.finished.connect(lambda:self.open_btn.setEnabled(True))
        self.data=None
        self.original=None
        self.annotated=None
        self.tiles=[]
        outer=QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(14)
        self.setAcceptDrops(True)
        self.open_btn=button('导入牌桌截图',self.open_file,True)
        self.export_btn=button('导出标注图',self.export)
        self.export_btn.setEnabled(False)
        self.message=txt('支持中途截图，建议使用完整的 16∶9 牌桌画面。','muted')
        toolbar,tools=card(8,12)
        self.message.setWordWrap(True)
        controls=row(self.open_btn,self.message,self.export_btn)
        controls.setStretch(1,1)
        tools.addLayout(controls)
        outer.addWidget(toolbar)
        body=QHBoxLayout()
        body.setSpacing(14)
        outer.addLayout(body,1)
        self.preview=txt('拖入牌桌截图，或点击上方导入\n\nPNG    /    JPG    /    WebP','preview')
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setWordWrap(True)
        self.preview.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Ignored)
        body.addWidget(self.preview,1)
        side=panel(body,324)
        side.addWidget(txt('核对手牌','section'))
        side.addWidget(txt('也可以直接输入手牌进行分析','muted'))
        self.entry=QLineEdit()
        self.entry.setPlaceholderText('123456m 234p 789s 11z')
        self.entry.returnPressed.connect(self.calculate)
        self.entry.textEdited.connect(self.invalidate)
        self.rules=combo(['自动识别人数','三人 · 手动指定','四人 · 手动指定'])
        self.rules.currentIndexChanged.connect(self.invalidate)
        side.addWidget(self.rules)
        side.addWidget(self.entry)
        hint=txt('m 万  ·  p 筒  ·  s 索  ·  z 字  ·  0 赤五\n1–7z 对应东南西北白发中。按原顺序修改。','muted')
        side.addWidget(hint)
        self.extra=Check('扣除识别到的桌面明牌')
        self.extra.toggled.connect(self.invalidate)
        side.addWidget(self.extra)
        side.addWidget(button('确认手牌并分析',self.calculate,True))
        self.details=txt('','muted')
        self.details.setWordWrap(True)
        side.addWidget(separator())
        side.addWidget(self.details)
        self.advice=txt('','gold')
        self.advice.setWordWrap(True)
        side.addWidget(self.advice)
        self.stats=txt('')
        self.stats.setWordWrap(True)
        side.addWidget(self.stats)
        side.addStretch()
        limit=txt('单张图只计算向听和进张上限。\n未考虑防守、役种、振听或完整历史。','muted')
        side.addWidget(limit)

    def dropped(self,event):
        urls=event.mimeData().urls()
        if not self.reader.isRunning() and len(urls)==1 and urls[0].isLocalFile():
            path=Path(urls[0].toLocalFile())
            if path.suffix.lower() in ('.png','.jpg','.jpeg','.webp') and path.is_file():
                return str(path)

    def dragEnterEvent(self,event):
        if self.dropped(event):
            event.acceptProposedAction()

    def dropEvent(self,event):
        path=self.dropped(event)
        if path:
            event.acceptProposedAction()
            self.begin(path)

    def open_file(self):
        path,_=QFileDialog.getOpenFileName(self,'选择截图','','牌桌截图 (*.png *.jpg *.jpeg *.webp)')
        if path:
            self.begin(path)

    def begin(self,path):
        if self.reader.isRunning():
            return
        self.data=self.original=self.annotated=None
        self.open_btn.setEnabled(False)
        self.export_btn.setEnabled(False)
        self.preview.setText('正在识别牌面…')
        self.entry.clear()
        self.details.clear()
        self.invalidate()
        self.message.setText('本机分析中，请稍候…')
        self.reader.path=path
        self.reader.start()

    def ready(self,value):
        if isinstance(value,str):
            self.message.setText('未能读取截图')
            self.preview.setText(value[:100])
            return
        image,self.data=value
        self.original=QPixmap.fromImage(ImageQt(image))
        hand=self.data['hand']['tiles']
        self.tiles=[t.get('name') or '?' for t in hand]
        self.entry.setText(' '.join(''.join(t[0] for t in group)+suit for suit,group in groupby(self.tiles,key=lambda t:t[1:])))
        self.entry.setCursorPosition(0)
        n=sum(t['low'] for t in hand)
        name=mode_name(self.data.get('players'))
        self.message.setText(f'{name}   ·   手牌 {len(hand)} 张   ·   待核对 {n} 张   ·   金框推荐弃牌')
        dora=' '.join(label(t) for t in self.data['dora']['indicators'] if t) or '未识别'
        self.details.setText('宝牌指示牌  '+dora+'\n牌河  '+'  '.join(f"{s['name']} {len(s['tiles'])}" for s in self.data['seats'].values()))
        if self.data.get('unreliable_table'):
            self.details.setText(self.details.text()+'\n桌面橙框存疑，暂不扣除明牌。')
            self.extra.setChecked(False)
        self.extra.setEnabled(not self.data.get('unreliable_table'))
        self.mark(None)
        if not self.data.get('players') and not self.rules.currentIndex():
            self.advice.setText('未能辨认人数，请先选择三人或四人再分析。')
        elif n or len(hand) not in (13,14):
            self.advice.setText('请核对暗牌和摸牌，然后确认分析。')
        else:
            self.calculate()

    def invalidate(self):
        self.advice.clear()
        self.stats.clear()
        if self.data:
            self.mark(None)

    def calculate(self):
        self.invalidate()
        try:
            players=(self.data.get('players') if self.data else None,3,4)[self.rules.currentIndex()]
            if not players:
                raise ValueError('请先选择三人或四人。')
            tiles=parse(self.entry.text(),players)
            extra=confirmed_marks(self.data) if self.data and self.extra.isChecked() else []
            choices=efficiency(tiles,extra,players)
            if not choices:
                self.advice.setText('手牌形状已完成，请核对和牌条件。')
                return
            discard,depth,count,draws=choices[0]
            kita=players==3 and suggest_kita(tiles,choices,extra)
            suggestion='建议打 '+label(discard) if discard else '等待摸牌'
            if kita:
                suggestion='建议拔北，若保留则打 '+label(discard)
            self.advice.setText(mode_name(players)+' · '+suggestion+'  ·  '+(f'{depth} 向听' if depth else '听牌'))
            others='\n'.join(f'打 {label(c)}    {s} 向听  ·  {n} 张' for c,s,n,_ in choices[1:3])
            self.stats.setText(f'有效进张 {len(draws)} 种，最多 {count} 张\n'+'  '.join(label(c) for c,_ in draws)+'\n\n'+others)
            if self.data and len(tiles)==len(self.tiles):
                self.mark(None if kita else discard,tiles)
            elif self.data:
                self.stats.setText(self.stats.text()+'\n张数不同，未定位推荐牌。')
        except ValueError as ex:
            self.advice.setText(str(ex))

    def mark(self,discard,confirmed=None):
        pix=self.original.copy()
        p=QPainter(pix)
        p.setFont(QFont('Microsoft YaHei UI',14,QFont.Bold))
        for item in table_marks(self.data):
            q=item.get('quad')
            if q is None:
                continue
            if isinstance(q[0],(list,tuple)):
                xs,ys=zip(*q)
                q=(min(xs),min(ys),max(xs),max(ys))
            x,y,r,b=map(int,q)
            p.setPen(QPen(QColor('#f59551' if item.get('low') else '#69dbd2'),2))
            p.drawRect(x,y,r-x,b-y)
        for i,t in enumerate(self.data['hand']['tiles']):
            x,y,r,b=t['quad']
            name=confirmed[i] if confirmed else self.tiles[i]
            best=discard and name==discard
            color=QColor('#ffdc66' if best else '#ff914d' if t['low'] and not confirmed else '#77e6cd')
            p.setPen(QPen(color,6 if best else 3))
            p.drawRect(x,y,r-x,b-y)
            rect=QRectF(x,max(0,y-36),r-x,34)
            p.fillRect(rect,color)
            p.setPen(QColor('#092d2d'))
            p.drawText(rect,Qt.AlignCenter,('打 ' if best else '')+label(name))
        p.end()
        self.annotated=pix
        self.export_btn.setEnabled(True)
        self.rescale()

    def rescale(self):
        if self.annotated:
            self.preview.setPixmap(self.annotated.scaled(self.preview.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))

    def resizeEvent(self,event):
        QTimer.singleShot(0,self.rescale)

    def export(self):
        path,_=QFileDialog.getSaveFileName(self,'导出标注','标注.png','PNG (*.png)')
        if path and not self.annotated.save(path,'PNG'):
            QMessageBox.warning(self,'导出失败','请检查目标目录。')

class Studio(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName('root')
        self.setWindowTitle('雀研室  ·  Riichi Studio')
        self.setWindowIcon(icon(-1))
        self.resize(1180,744)
        self.setMinimumSize(970,680)
        frame=QHBoxLayout(self)
        frame.setContentsMargins(0,0,0,0)
        frame.setSpacing(0)
        layout=QVBoxLayout()
        layout.setContentsMargins(26,21,26,22)
        layout.setSpacing(18)
        base=Path(QStandardPaths.writableLocation(QStandardPaths.GenericDataLocation))/'RiichiStudio'
        self.settings=QSettings('RiichiStudio','WindowAssistant')
        self.logging=Check('记录对局日志')
        self.logging.setChecked(self.settings.value('logs/enabled',True,type=bool))
        self.journal=RoundLog(base/'logs',self.logging.isChecked() and '--self-check' not in sys.argv)
        self.logging.setToolTip('仅本机保存本家手牌、公开牌河、模型评分和建议。按局分文件，取消后停止新增。')
        self.logging.toggled.connect(self.toggle_log)
        self.log_status=txt('','gold')
        self.log_timer=QTimer(self)
        self.log_timer.timeout.connect(self.show_log_error)
        self.log_timer.start(1500)
        self.heading=txt('','title')
        self.subtitle=txt('','muted')
        self.subtitle.setWordWrap(True)
        layout.addLayout(row(self.heading,txt('  /  ','caption'),self.subtitle,None,self.log_status))
        self.tabs=QStackedWidget()
        self.practice=Practice()
        self.review=Review()
        self.live=Live()
        self.live.journal=self.practice.journal=self.journal
        from style_panel import StylePanel
        self.style_panel=StylePanel(self.practice.profiles,self.live)
        self.pages=[self.practice,self.review,self.live,self.style_panel]
        for page in self.pages:
            self.tabs.addWidget(scroll(page))
        self.tabs.setCurrentIndex(2)
        self.rail=Rail(self.tabs,self.logging,button('打开日志目录',self.open_logs))
        frame.addWidget(self.rail)
        frame.addLayout(layout,1)
        self.tabs.currentChanged.connect(self.change_tab)
        layout.addWidget(self.tabs,1)
        self.change_tab(2)
        self.config_status=txt('自动保存配置','caption')
        self.config_status.setAlignment(Qt.AlignCenter)
        self.config_status.setWordWrap(True)
        self.config_save=button('保存配置',self.save_config)
        self.config_save.setToolTip('改动后自动保存，也可立即写入。练习对局进度请使用“存档”。')
        self.rail.layout().addSpacing(8)
        self.rail.layout().addWidget(self.config_save)
        self.rail.layout().addWidget(self.config_status)
        self.config_timer=QTimer(self)
        self.config_timer.setSingleShot(True)
        self.config_timer.timeout.connect(self.save_config)
        self.config_ready=False
        if '--self-check' not in sys.argv:
            self.setup_config()
        for btn in self.findChildren(QPushButton):
            btn.setCursor(Qt.PointingHandCursor)

    def setup_config(self):
        p,l=self.practice,self.live
        self.flags={'options/liveDefense':l.dynamic,'options/practiceDefense':p.dynamic,
                    'options/river':l.river,
                    'options/learn':p.learn,'logs/enabled':self.logging}
        self.choices={'live/operation':l.mode,'practice/length':p.length,
                      'practice/mode':p.mode,'practice/level':p.level,'review/players':self.review.rules,
                      'style/players':self.style_panel.mode,'live/filter':l.activity.group}
        for name,control in self.flags.items():
            control.setChecked(self.settings.value(name,control.isChecked(),type=bool))
            control.toggled.connect(self.queue_config)
        for name,box in self.choices.items():
            value=self.settings.value(name,box.currentIndex())
            if str(value).isdecimal() and len(str(value))<4 and int(value)<box.count():
                box.setCurrentIndex(int(value))
            box.currentIndexChanged.connect(self.queue_config)
        if p.length.currentIndex()!=p.game.mode:
            p.new()
        # 旧版人机专用模式不自动升级成所有对局的点击授权。
        l.shortcuts.saved.connect(self.queue_config)
        geometry=self.settings.value('window/geometry')
        if isinstance(geometry,QByteArray):
            self.restoreGeometry(geometry)
        self.config_ready=True

    def queue_config(self,*args):
        if getattr(self,'config_ready',False):
            self.config_status.setText('正在保存…')
            self.config_timer.start(350)

    def save_config(self):
        if not self.config_ready:
            return
        self.config_timer.stop()
        values={k:c.isChecked() for k,c in self.flags.items()}
        values.update({k:c.currentIndex() for k,c in self.choices.items()})
        if not self.isMinimized():
            values['window/geometry']=self.saveGeometry()
        for key,value in values.items():
            self.settings.setValue(key,value)
        self.settings.sync()
        if self.settings.status()==self.settings.Status.NoError:
            self.config_status.setText('配置已保存')
        else:
            self.config_status.setText('配置未保存，请重试')

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.queue_config()

    def moveEvent(self,event):
        super().moveEvent(event)
        self.queue_config()

    def toggle_log(self,enabled):
        self.journal.enabled=enabled

    def show_log_error(self):
        if self.log_status.text()!=self.journal.error:
            self.log_status.setText(self.journal.error)

    def open_logs(self):
        try:
            self.journal.folder.mkdir(parents=True,exist_ok=True)
            if QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.journal.folder))):
                return
        except OSError:
            pass
        QMessageBox.warning(self,'无法打开日志目录',str(self.journal.folder))

    def change_tab(self,index):
        title,note=[('练习牌桌','本地对局与 AI 陪练'),('截图分析','识别手牌与计算进张'),
                    ('窗口助手','实时识别与出牌建议'),('牌风档案','个人打法与牌谱学习')][index]
        self.heading.setText(title)
        self.subtitle.setText(note)
        if self.pages[index]!=self.live:
            self.live.stop('切换页面，已停止')

    def closeEvent(self,event):
        self.save_config()
        self.config_ready=False
        self.style_panel.disconnect_feed()
        self.live.shutdown()
        self.practice.timer.stop()
        self.journal.close()
        self.review.reader.wait()
        event.accept()

def self_check(w):
    # 只在显式自检时使用合成牌面，退出码供本地打包测试读取。
    import tempfile
    from demo import fixture,SAMPLE
    try:
        with tempfile.TemporaryDirectory() as tmp:
            sample=Path(tmp)/'sample.png'
            fixture(sample,1280,'#354874')
            w.tabs.setCurrentIndex(1)
            w.review.ready(scan(sample))
            w.review.rules.setCurrentIndex(2)
            w.review.calculate()
            if w.review.tiles!=SAMPLE or not w.review.annotated or '建议打' not in w.review.advice.text():
                return 2
            import numpy as np
            from PIL import Image
            from live_logic import Analyzer
            with Image.open(sample) as image:
                frame=np.asarray(image)[:,:,::-1].copy()
            analyzer=Analyzer()
            obs=analyzer.read(frame)
            overlay=w.live.overlay
            overlay.reading=obs
            overlay.resize(*obs.size)
            if ([t['name'] for t in obs.cards]!=SAMPLE or not obs.blocked or
                    analyzer.read(frame).cards is not obs.cards or overlay.grab().isNull()):
                return 5
            g=Game(0)
            while not g.env.done():
                g.play()
            w.tabs.setCurrentIndex(0)
            w.practice.game=g
            w.practice.update_state()
            if w.grab().isNull() or not g.history:
                return 3
            w.practice.game=Game(28,2)
            w.practice.update_state()
            if (not w.practice.round_plan or w.practice.board.match_note!=w.practice.round_plan['目标']
                    or '当前目标' not in w.practice.tip.toolTip() or w.grab().isNull()):
                return 31
            w.practice.length.setCurrentIndex(3)
            w.practice.new()
            if w.practice.round_plan or w.practice.tip.toolTip():
                return 32
            if w.practice.game.players!=3 or w.grab().isNull() or weights() is None:
                return 6
            if '仅网络' not in w.live.source.currentText() or not w.practice.learn.isChecked():
                return 7
            w.live.mode.setCurrentIndex(1)
            if '1–5 秒' not in w.live.mode_hint.text():
                return 8
            if (not w.practice.board.defense or not w.practice.dynamic.isChecked() or not w.live.dynamic.isChecked()
                    or w.live.mode.currentText()!="自动打牌" or w.grab().isNull()):
                return 9
            # 自检写到独立的临时目录，不夹入真实牌局。
            import json
            check=RoundLog(Path(tmp)/'logs')
            key=check.practice(w.practice)
            check.close()
            if not key or check.error or not json.loads(check.files[key].read_text(encoding='utf8'))['手牌']:
                return 10
            # 使用内存中的起手事件验证打包版的无画面推理，绝不启动网络接收端。
            from table_feed import Feed
            from live_decision import Decisions
            from engine import code
            for mode in (0,3):
                game=Game(3,mode)
                initial=game.obs[0]
                first=dict(name='NewRound',wind=0,dealer=0,honba=0,sticks=0,
                           scores=list(game.env.scores()),hands=[list(map(code,initial.hand))],
                           doras=list(map(code,initial.dora_indicators)),ops=[dict(seat=0,types=[1])])
                feed=Feed()
                feed.accept(dict(page='check',tab=1,revision=1,round=dict(mode='live',serial=1,actions=[first])))
                decisions=Decisions(feed,trace=True)
                decisions.update()
                answer=decisions.current.answer
                if not answer or answer.players!=game.players or answer.target is None or answer.stamp is not None:
                    return 11
                if mode==3 and not answer.evidence.get('三麻Mortal'):
                    return 12
            return 0
    except Exception:
        import traceback
        if sys.stderr:
            traceback.print_exc()
        return 4

if __name__=='__main__':
    check='--self-check' in sys.argv
    if check:
        os.environ['QT_QPA_PLATFORM']='offscreen'
    app=QApplication(sys.argv)
    if check:
        from PySide6.QtGui import QFontDatabase
        for font in ('msyh.ttc','msyhbd.ttc'):
            QFontDatabase.addApplicationFont(str(Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/font))
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    if check:
        import window_input
        window_input.windows=lambda:[]
    w=Studio()
    w.show()
    if check:
        sys.exit(self_check(w))
    sys.exit(app.exec())

