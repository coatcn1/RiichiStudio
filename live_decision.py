"""实时事件独立驱动推理。牌谱仍由画面定位步骤，不能用牌谱末尾替代当前局面。"""
from dataclasses import dataclass
from threading import Thread,Event
from time import monotonic

from network_session import NetworkSession
from action_timing import action_budget


@dataclass(frozen=True)
class Snapshot:
    version:tuple
    position:object
    answer:object
    started:float
    error:str=''


class Decisions(Thread):
    def __init__(self,feed,dynamic=False,trace=False,base_style=False):
        super().__init__(name='table-decisions',daemon=True)
        self.feed=feed
        self.session=NetworkSession(feed,dynamic,trace,base_style=base_style)
        self.current=None
        self.on_ready=None
        self.cancel=Event()

    def close(self):
        self.cancel.set()
        self.feed.changed.set()
        if self.is_alive():
            self.join()

    def run(self):
        while not self.cancel.is_set():
            self.feed.changed.clear()
            self.update()
            self.feed.changed.wait(.25)

    def update(self):
        data,_=self.feed.latest()
        if not data or data[2]['mode']!='live' or data[2].get('ended'):
            self.current=None
            return
        version=data[:2]
        if self.current and self.current.version==version:
            return
        started=monotonic()
        try:
            self.session.refresh()
            if self.session.version!=version:
                return
            position=self.session.states[0] if self.session.states else None
            answer=self.session.decide() if position else None
            if answer and position.options:
                answer.offered_at=started
                answer.budget_ms=action_budget(data[2]['actions'][-1],position.seat)
            result=Snapshot(version,position,answer,started,self.session.error)
        except BaseException as exc:
            # 编码器可能拒绝损坏的动作序列，当前步骤暂停建议并等待下一次更新。
            if not isinstance(exc,Exception) and type(exc).__name__!='PanicException':
                raise
            result=Snapshot(version,None,None,started,'网络建议不可用')
        latest,_=self.feed.latest()
        if (not self.cancel.is_set() and latest and latest[:2]==version and
                latest[2]['mode']=='live' and not latest[2].get('ended')):
            self.current=result
            if self.on_ready:
                self.on_ready()
