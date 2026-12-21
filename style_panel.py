"""牌风档案与牌谱导入。仅在本页可见时接收扩展同步的牌谱。"""
import json
from pathlib import Path
from PySide6.QtCore import QTimer,QUrl
from PySide6.QtGui import QDesktopServices
from studio_ui import Choice
from PySide6.QtWidgets import (QWidget,QFrame,QLabel,QVBoxLayout,QHBoxLayout,QGridLayout,
                               QPushButton,QFileDialog,QMessageBox,QInputDialog)
from studio_ui import separator
from PySide6.QtWidgets import QProgressBar
from style_events import NAMES
from style_replay import inspect_record,seat_labels,decisions,replay_url
from table_feed import Feed
from table_mode import mode_name


def text(value='',kind=''):
    w=QLabel(value)
    w.setObjectName(kind)
    return w


def row(parent,*items):
    line=QHBoxLayout()
    for w in items:
        if w is None:
            line.addStretch()
        else:
            line.addWidget(w)
    parent.addLayout(line)


def card(parent):
    w=QFrame()
    w.setObjectName('panel')
    lay=QVBoxLayout(w)
    lay.setContentsMargins(20,14,20,14)
    lay.setSpacing(9)
    parent.addWidget(w)
    return lay


class StylePanel(QWidget):
    def __init__(self,profiles,live):
        super().__init__()
        self.profiles=profiles
        self.live=live
        self.feed=None
        self.key=None
        self.pending=None
        self.previous_page=None
        self.timer=QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.poll)
        outer=QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        outer.setSpacing(12)
        self.mode=Choice()
        self.mode.addItems(['四麻','三麻'])
        self.source=Choice()
        self.source.addItems(['自主练习','有提示手动','导入牌谱','旧版汇总'])
        self.summary=text('','gold')
        self.clear=QPushButton('清空该人数全部档案')
        self.clear.clicked.connect(self.reset)
        self.clear.setObjectName('quiet')
        row(outer,self.mode,self.source,self.summary,None,self.clear)
        self.values={}
        self.bars={}
        groups=QHBoxLayout()
        groups.setSpacing(12)
        outer.addLayout(groups)
        for title,keys in [('鸣牌与立直',('chi','pon','kan','reach')),
                           ('做牌倾向',('suit','pairs','simple')),('攻守选择',('safe','push'))]:
            group=card(groups)
            groups.setStretch(groups.count()-1,1)
            group.addWidget(text(title,'section'))
            group.addWidget(separator())
            for key in keys:
                name=text(NAMES[key],'muted')
                name.setWordWrap(True)
                self.values[key]=text('','caption')
                row(group,name,None,self.values[key])
                bar=QProgressBar()
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                bar.setStyleSheet('QProgressBar{background:#324350;border:0;border-radius:2px}'
                                  'QProgressBar::chunk{background:#6cdbb6;border-radius:2px}')
                self.bars[key]=bar
                group.addWidget(bar)
            group.addStretch()
        self.info=text('','muted')
        self.info.setWordWrap(True)
        outer.addWidget(self.info)
        imports=card(outer)
        self.open=QPushButton('读取本地 JSON')
        self.open.clicked.connect(self.load_file)
        self.connect=QPushButton('重新连接扩展')
        self.connect.clicked.connect(self.start_feed)
        self.link=QPushButton('打开牌谱链接')
        self.link.clicked.connect(self.open_link)
        row(imports,text('导入历史牌谱','section'),None,self.link,self.open,self.connect)
        h=text('粘贴分享链接，或在已加载扩展的 Edge 中打开牌谱。保持牌谱标签选中，按首局座风和起手确认自己。','muted')
        h.setWordWrap(True)
        imports.addWidget(h)
        self.status=text()
        self.status.setWordWrap(True)
        imports.addWidget(self.status)
        self.seat=Choice()
        self.seat.setSizeAdjustPolicy(Choice.AdjustToMinimumContentsLengthWithIcon)
        self.seat.setMinimumContentsLength(15)
        self.seat.currentIndexChanged.connect(self.check_selection)
        self.apply=QPushButton('导入对照档案')
        self.apply.setObjectName('main')
        self.apply.clicked.connect(self.import_current)
        row(imports,self.seat,self.apply)
        self.result=text('只保存汇总统计和去重摘要。不会自动导入其他座位或正在进行的对局。','muted')
        self.result.setWordWrap(True)
        imports.addWidget(self.result)
        outer.addWidget(text('每项显示选择次数 / 机会数。仅自主练习训练牌风，自动动作不记录。','caption'))
        outer.addStretch()
        self.mode.currentIndexChanged.connect(self.refresh)
        self.source.currentIndexChanged.connect(self.refresh)
        self.refresh()
        self.invalidate()

    def refresh(self):
        p=self.profiles[4-self.mode.currentIndex()]
        i=self.source.currentIndex()
        count,stats=p.sources()[i]
        self.summary.setText(p.summary() if not i or p.error else f'{count} 次弃牌 · 仅供对照')
        self.info.setText(('在练习牌桌选择「自主练习 · 无提示」。即使独立选择恰好与模型相同，也会记录。',
                           '有提示时，采纳或改选都不影响个人偏好。看过提示后切换到自主练习，该步仍只作对照。',
                           f'累计已导入 {len(p.imported)} 场（含旧版）。牌谱无法区分手动和自动，旧数据请看「旧版汇总」。',
                           '旧版混合了练习和历史牌谱，无法逐手还原来源。原始统计和权重保留，不参与训练。')[i])
        for k,w in self.values.items():
            yes,total=stats.get(k,(0,0))
            self.bars[k].setValue(round(100*yes/total) if total else 0)
            w.setText('三麻无吃牌' if k=='chi' and self.mode.currentIndex()==1 else
                      f'{yes} / {total}   {yes/total:.0%}' if total else '暂无机会')
        self.clear.setEnabled(p.has_records())
        self.check_selection()

    def reset(self):
        n=4-self.mode.currentIndex()
        if QMessageBox.question(self,'清空档案',f'清空{mode_name(n)}所有偏好和导入记录？',
                                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes:
            try:
                self.profiles[n].clear()
                self.result.setText('已清空'+mode_name(n)+'档案。')
                self.refresh()
            except OSError:
                self.result.setText('未清空，请检查应用数据目录是否可写。')

    def invalidate(self):
        self.pending=None
        self.seat.clear()
        self.seat.addItem('请选择你的首局座风')
        self.check_selection()

    def check_selection(self):
        ok=False
        if self.pending:
            n,_,digest=self.pending
            p=self.profiles[n]
            ok=(self.seat.currentIndex()>0 and n==4-self.mode.currentIndex()
                and not p.error and digest not in p.imported)
        self.apply.setEnabled(ok)

    def showEvent(self,event):
        self.refresh()
        self.start_feed()

    def hideEvent(self,event):
        self.disconnect_feed()
        self.invalidate()

    def disconnect_feed(self):
        self.timer.stop()
        self.previous_page=None
        if self.feed:
            self.feed.close()
        self.feed=None
        self.key=None

    def start_feed(self):
        self.disconnect_feed()
        self.invalidate()
        self.status.setText('等待扩展同步完整历史牌谱…')
        self.feed=Feed()
        self.timer.start()
        self.poll()

    def poll(self):
        if not self.feed.server:
            if self.live.worker:
                return
            try:
                self.feed.start()
            except OSError:
                self.status.setText('本机接收端口被占用，请停止其他识别会话后重新连接。')
                self.timer.stop()
                return
        data,reason=self.feed.latest()
        if self.previous_page is not None:
            if not data or data[0][0]==self.previous_page or data[-1].get('mode')!='replay':
                self.status.setText('等待新牌谱 · 请在 Edge 选中刚打开的牌谱标签，确认扩展已启用。')
                return
            self.previous_page=None
        if not data or data[-1].get('mode')!='replay':
            self.key=None
            self.invalidate()
            self.status.setText(('等待历史牌谱 · '+reason) if not data else '当前是实时对局，仅接收已结束的历史牌谱。')
            return
        if self.key!=data[:2]:
            self.key=data[:2]
            view=self.live.replay_view
            seat=view[1] if view and view[0]==self.key else None
            self.read_record(data[-1],seat)

    def open_link(self):
        value,ok=QInputDialog.getText(self,'打开牌谱链接','粘贴雀魂牌谱分享文字或链接')
        if not ok:
            return
        try:
            url=replay_url(value)
        except ValueError as exc:
            self.result.setText(str(exc))
            return
        if not self.feed or not self.timer.isActive():
            self.start_feed()
        if not self.feed.server:
            self.result.setText('接收端还未就绪，请等待识别停止或重新连接扩展。')
            return
        data,_=self.feed.latest()
        if not QDesktopServices.openUrl(QUrl('microsoft-edge:'+url)):
            self.result.setText('无法打开 Edge，请在已安装扩展的浏览器中打开牌谱。')
            return
        # 新标签加载期间旧标签仍可能发送心跳，不能把旧牌谱当作新链接的结果。
        self.previous_page=data[0][0] if data else ''
        self.key=None
        self.invalidate()
        self.result.setText('收到牌谱后请核对座位。点击导入前不会写入档案。')
        self.poll()

    def load_file(self):
        self.disconnect_feed()
        path,_=QFileDialog.getOpenFileName(self,'读取雀研室扩展的历史牌谱事件','','历史牌谱事件 (*.json)')
        if not path:
            self.start_feed()
            return
        self.invalidate()
        try:
            if Path(path).stat().st_size>2000000:
                raise ValueError()
            self.read_record(json.loads(Path(path).read_text(encoding='utf-8-sig')))
        except (ValueError,OSError,RecursionError):
            self.status.setText('读取失败，需小于 2 MB 的雀研室历史牌谱事件 JSON。')

    def read_record(self,record,seat=None):
        self.invalidate()
        try:
            n,groups,digest=inspect_record(record)
            names=list(seat_labels(groups[0][0]))
        except (ValueError,IndexError,KeyError,TypeError,AttributeError,OverflowError):
            self.status.setText('无法确认完整牌谱，请检查文件或重新打开已结束的牌谱。')
            return
        self.pending=(n,groups,digest)
        self.mode.setCurrentIndex(4-n)
        self.seat.addItems(names)
        title=f'{mode_name(n)} · 共 {len(groups)} 局'
        if digest in self.profiles[n].imported:
            title+=' · 已导入，跳过重复导入'
        elif seat is not None and seat in range(n):
            self.seat.setCurrentIndex(seat+1)
            title+=' · 已定位最近回放视角，请核对是否为本人'
        else:
            title+=' · 扩展不传昵称，请核对座位'
        self.status.setText(title)
        self.check_selection()

    def import_current(self):
        previous=self.key
        if self.feed:
            self.poll()
            if previous!=self.key:
                self.result.setText('牌谱已切换，请重新核对座位。')
                return
        if not self.pending or not self.apply.isEnabled():
            return
        n,groups,digest=self.pending
        seat=self.seat.currentIndex()-1
        p=self.profiles[n]
        try:
            samples=decisions(groups,seat)
            if not p.add(samples,digest):
                self.result.setText('没有新增可统计的选择。')
                return
        except (ValueError,IndexError,KeyError,TypeError,AttributeError,OverflowError,StopIteration):
            self.result.setText('牌谱动作不完整或与手牌冲突，档案未更改。')
            return
        except OSError:
            self.result.setText('保存失败，请检查应用数据目录是否可写。')
            return
        count=sum(d.sample is not None for d in samples)
        offers=sum(k in ('chi','pon','kan','reach') for d in samples for k in d.events)
        self.source.setCurrentIndex(2)
        self.result.setText(f'已归入对照档案 · {self.seat.currentText()[:4]} · {count} 次弃牌、{offers} 次吃碰杠或立直机会。')
        self.status.setText('本场已导入，不影响个人风格。')
        self.refresh()
