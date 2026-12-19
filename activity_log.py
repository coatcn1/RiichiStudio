"""助手页的内存日志。仅从已确认的本家视角和可见动作生成摘要。"""
from collections import deque
from datetime import datetime
from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame,QHBoxLayout,QVBoxLayout,QPlainTextEdit,QPushButton
from engine import ACTIONS,from_mjai,label
from table_read import SEATS
from studio_ui import Choice,label as caption,separator

COLORS={'系统':'#99b0c5','连接':'#85c7fc','牌局':'#9fead6','动作':'#b4cde5',
        '建议':'#ffda89','攻守':'#debcff','提醒':'#ffab91'}
GROUPS={'全部':tuple(COLORS),'局面':('牌局','动作'),'决策':('建议','攻守'),'运行':('系统','连接','提醒')}


def event_text(pos,event,cut=''):
    kind=event['type']
    if kind=='dora':
        return '新增宝牌指示牌  '+label(from_mjai(event['dora_marker']))
    if 'actor' not in event or kind=='reach_accepted':
        return ''
    who=SEATS[pos.side(event['actor'])]
    if kind=='tsumo':
        if event['actor']!=pos.seat or event.get('pai')=='?':
            return ''
        return '自己摸入  '+label(from_mjai(event['pai']))
    if kind=='nukidora':
        return who+'拔北'
    if kind not in ACTIONS:
        return ''
    verb=(cut or '打') if kind=='dahai' else ACTIONS[kind]
    names=event.get('consumed',[]) if kind in ('chi','ankan') else []
    if event.get('pai'):
        names=[*names,event['pai']]
    return who+verb+'  '+' '.join(label(from_mjai(t)) for t in names)


class ActivityLog(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName('panel')
        self.rows=deque(maxlen=600)
        self.reset_session()
        layout=QVBoxLayout(self)
        layout.setContentsMargins(16,12,16,12)
        layout.setSpacing(9)
        toolbar=QHBoxLayout()
        toolbar.addWidget(caption('运行日志','section'))
        toolbar.addStretch()
        self.group=Choice()
        self.group.addItems(list(GROUPS))
        self.group.setAccessibleName('筛选运行日志')
        toolbar.addWidget(self.group)
        self.clear_button=QPushButton('清屏')
        self.clear_button.setObjectName('quiet')
        self.clear_button.setToolTip('仅清空当前窗口里的日志，保留磁盘上的对局记录。')
        toolbar.addWidget(self.clear_button)
        layout.addLayout(toolbar)
        layout.addWidget(separator())
        self.view=QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setUndoRedoEnabled(False)
        self.view.setMaximumBlockCount(self.rows.maxlen)
        self.view.setAccessibleName('运行日志内容')
        self.view.setPlaceholderText('等待新的记录…')
        self.view.setStyleSheet('QPlainTextEdit{background:transparent;border:0;font-size:14px;color:#d5e3ee}')
        self.view.setMinimumHeight(108)
        layout.addWidget(self.view,1)
        footer=QHBoxLayout()
        self.count=caption('','caption')
        footer.addWidget(self.count,1)
        self.latest=QPushButton('跟随最新')
        self.latest.setObjectName('quiet')
        self.latest.setToolTip('滚动到最新一条，向上滚动可暂停跟随。')
        footer.addWidget(self.latest)
        layout.addWidget(separator())
        layout.addLayout(footer)
        self.latest.clicked.connect(self.bottom)
        self.view.verticalScrollBar().valueChanged.connect(self.track)
        self.clear_button.clicked.connect(self.clear)
        self.group.currentTextChanged.connect(self.refresh)
        self.follow=True
        self.writing=False
        self.refresh()

    def reset_session(self):
        self.round_key=None
        self.finished_key=None
        self.event_count=0
        self.last_action=None
        self.last_strategy=''
        self.last_reading=None
        self.observed=None

    def track(self,value):
        if not self.writing:
            self.follow=value>=self.view.verticalScrollBar().maximum()-1
            self.latest.setText('跟随最新' if self.follow else '回到最新 ↓')

    def bottom(self):
        bar=self.view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.follow=True
        self.latest.setText('跟随最新')

    def clear(self):
        self.rows.clear()
        self.refresh()

    def refresh(self):
        self.view.clear()
        self.bottom()
        self.write(list(self.rows))

    def write(self,rows):
        allowed=GROUPS[self.group.currentText()]
        bar=self.view.verticalScrollBar()
        old=bar.value()
        self.writing=True
        try:
            for stamp,kind,text in rows:
                if kind in allowed:
                    body=escape(text).replace('  ','&nbsp;&nbsp;')
                    self.view.appendHtml(f'<p style="margin:4px 0"><span style="color:#879fb3">{stamp}</span>'
                                         f' &nbsp; <b style="color:{COLORS[kind]}">{kind}</b> &nbsp; {body}</p>')
            if self.follow:
                bar.setValue(bar.maximum())
            else:
                bar.setValue(old)
            self.count.setText(f'本次保留 {len(self.rows)} 条')
        finally:
            self.writing=False

    def add(self,kind,text):
        row=(datetime.now().strftime('%H:%M:%S'),kind,' '.join(str(text).splitlines()))
        self.rows.append(row)
        self.write([row])

    def report(self,event,reason):
        if event in ('决策','浮层','视觉') and reason in ('正常','定位正常','已定位'):
            return
        kind='提醒' if any(word in reason for word in ('异常','失败','冲突','不可用','超时')) else (
             '连接' if event in ('网络','采集','窗口') else '系统')
        self.add(kind,event+'  ·  '+reason)

    def network(self,key,pos,obs):
        if pos is None:
            return
        if self.round_key!=key:
            self.round_key=key
            self.event_count=0
            self.last_action=None
            self.last_strategy=''
            self.last_response=''
            self.idle=frozenset()
            self.idle_pending=frozenset()
            self.add('牌局',pos.title+'  ·  '+str(pos.players)+' 人  ·  '+('中途接入' if pos.step else '开局'))
        idle=getattr(obs,'idle',frozenset())
        pending=getattr(obs,'idle_pending',frozenset())
        for who in sorted(pending-self.idle_pending):
            self.add('攻守',SEATS[pos.side(who)]+'  ·  超时观察，保留正常防守')
        for who in sorted(self.idle_pending-pending-idle):
            self.add('攻守',SEATS[pos.side(who)]+'  ·  超时观察结束')
        self.idle_pending=pending
        for who in sorted(idle^self.idle):
            note='已恢复出牌，解除挂机标记'
            if who in idle:
                note=('沿用同场挂机标记' if who in getattr(pos.timing,'carried',())
                      else '连续定时摸切，疑似挂机')+'，已排除主动威胁'
            self.add('攻守',SEATS[pos.side(who)]+'  ·  '+note)
        self.idle=idle
        # 快照可能合并多次更新，从上一个游标补齐动作。切回同一局不会重复抄写整条牌河。
        for event,cut in pos.public_events(self.event_count):
            if event['type']=='dahai' and event['actor']==pos.seat:
                self.last_response=''
            text=event_text(pos,event,cut)
            if text:
                self.add('动作',text)
        self.event_count=len(pos.events)
        if obs.response_note and self.last_response!=obs.response_note:
            self.add('攻守',obs.response_note)
            self.last_response=obs.response_note
        if pos.options and self.last_action!=(key,pos.step,obs.advice):
            self.last_action=(key,pos.step,obs.advice)
            self.add('建议',obs.advice)
            if obs.strategy and self.last_strategy!=obs.strategy:
                self.last_strategy=obs.strategy
                self.add('攻守',obs.strategy)

    def reading(self,obs):
        if obs.source.startswith(('观战','牌谱')):
            # 切视角和倒带会替换整条牌河。只报告在原有序列后新增的弃牌。
            group=(obs.netid[0][0],obs.netid[1],obs.netid[3]) if obs.netid else (
                obs.log_epoch,obs.players,obs.round_id)
            rivers={side:tuple(m.name for m in obs.river if m.seat==side) for side in SEATS}
            if self.observed and self.observed[0]==group:
                old=self.observed[1]
                for side,tiles in rivers.items():
                    if len(tiles)==len(old[side])+1 and tiles[:-1]==old[side]:
                        who='当前视角' if side=='own' else SEATS[side]
                        self.add('动作',who+'打出  '+label(tiles[-1]))
            self.observed=group,rivers
        else:
            self.observed=None
        key=(obs.round_id,obs.netid,obs.advice,obs.strategy)
        if key!=self.last_reading and obs.advice:
            self.last_reading=key
            self.add('建议',obs.advice)
            if obs.strategy and self.last_strategy!=obs.strategy:
                self.last_strategy=obs.strategy
                self.add('攻守',obs.strategy)
