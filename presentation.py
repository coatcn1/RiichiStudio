"""浮层只消费识别结果，不把上一次的建议或按钮交回操作逻辑。"""
from dataclasses import replace
from collections import Counter
from engine import index


class HandLayout:
    """只缓存核对过的屏幕位置，网络先到时按牌槽预画，不向点击通道提供坐标。"""
    def __init__(self):
        self.key=None
        self.held=()
        self.draw=None

    def identity(self,obs):
        return obs.netid[0][0],obs.netid[1],obs.netid[3],obs.view,obs.size

    def observe(self,obs):
        key=self.identity(obs)
        held=tuple(c for c in obs.cards if not c.get('drawn'))
        if key!=self.key or len(held)!=len(self.held):
            self.draw=None
        self.held=held
        self.key=key
        if obs.cards and obs.cards[-1].get('drawn'):
            self.draw=tuple(obs.cards[-1]['quad'])

    def preview(self,obs,pos,old,show_river):
        from network_session import locate
        key=self.identity(obs)
        local=old and old.netid and self.identity(old)==key
        upper=old.upper if local else None
        marks=pos.marks(old.river if local else (),upper)
        bare=replace(obs,cards=[],target=None,button=None,plan=None,blocked='仅网络提示',
                     reach_tile='' if obs.plan and obs.plan.op==1 else obs.reach_tile,
                     check_reach=False,call='',hints=(),show_river=show_river,river=marks,upper=upper,
                     verified=(),risks=())
        # 吃碰后多出一张待打的牌和底牌连在一起。只裁掉最右一格，不推算新的摸牌位置。
        after_call=(len(self.held)%3==2 and len(self.held)==len(pos.hand)+1
                    and not (Counter(pos.hand)-Counter(c['name'] for c in self.held)))
        if self.key!=key or (len(self.held)!=len(pos.hand) and not after_call):
            return bare
        names=[c['name'] for c in self.held]
        if Counter(names)!=Counter(pos.hand):
            # 打牌后可能一直没有合格画面。只对已确认自动理牌、替换了一张的同一排复用牌槽。
            # 赤五和普通五的先后沿用画面；新出现的混合顺序尚未核对时不猜。
            if (sum((Counter(names)-Counter(pos.hand)).values())!=1
                    or names!=sorted(names,key=index)):
                return bare
            if any('0'+s in pos.hand and '5'+s in pos.hand and
                   ('0'+s not in names or '5'+s not in names) for s in 'mps'):
                return bare
            names=sorted(pos.hand,key=lambda t:(index(t),names.index(t) if t in names else 0))
        cards=[dict(name=t,quad=tuple(c['quad']),drawn=False,low=False) for t,c in zip(names,self.held)]
        if pos.drawn and self.draw:
            cards.append(dict(name=pos.drawn,low=False,drawn=True,quad=self.draw))
        shown=locate(obs,pos,replace(bare,cards=cards))
        return replace(bare,cards=cards,target=shown.target,risks=shown.risks,verified=shown.verified)


class PromptStability:
    def __init__(self):
        self.reset()

    def reset(self):
        self.last=None
        self.last_risks=0
        self.since=self.hinted=0
        self.pending=None

    def show(self,obs,now):
        old=self.last
        # 每次变化以牌局、玩家、手牌和网络步骤为界。窗口移动不改变牌局，缩放则重新定位。
        same=(old and not obs.dialog and old.size==obs.size and old.view==obs.view
              and old.players==obs.players and old.upper==obs.upper
              and [c['name'] for c in old.cards]==[c['name'] for c in obs.cards])
        if obs.risks:
            self.last_risks=now
        elif (same and not obs.netid and not old.netid and old.risks and now-self.last_risks<.75
              and old.round_id==obs.round_id and old.log_epoch==obs.log_epoch and old.source==obs.source
              and old.indicators==obs.indicators and old.threats==obs.threats and old.river==obs.river):
            # 同一牌局短暂丢失风险评估时只稳定显示，绝不复用旧的点击许可或建议牌。
            obs=replace(obs,risks=old.risks)
        if same and old.netid and not obs.netid and now-self.since<.45:
            return old
        if (same and old.netid and old.netid==obs.netid and old.menu and old.menu==obs.menu
                and old.plan==obs.plan):
            if len(obs.hints)<len(old.hints) and now-self.hinted<.5:
                obs=replace(obs,hints=old.hints)
            else:
                self.hinted=now
        else:
            self.hinted=now
        if (same and not obs.netid and not old.netid and old.round_id==obs.round_id
                and old.threats==obs.threats and old.indicators==obs.indicators
                and old.source==obs.source and not obs.source.startswith('视觉 · 换局')):
            # 纯视觉的按钮会被动画短暂盖住。来牌变化或首次出现按钮时立即提示。
            before=tuple((m.seat,m.name) for m in old.river)
            after=tuple((m.seat,m.name) for m in obs.river)
            changed=(obs.advice,obs.strategy,obs.river_note,obs.hints,obs.target)
            prior=(old.advice,old.strategy,old.river_note,old.hints,old.target)
            weaker=old.call and (not obs.call or '请确认来牌' in obs.advice)
            if weaker and now-self.since<.45 and (after==before or len(after)<len(before)):
                return old
            if (not old.call and not obs.call and not obs.check_reach and changed!=prior
                    and self.pending!=changed and now-self.since<.35):
                self.pending=changed
                return old
        self.pending=None
        self.since=now
        self.last=replace(obs)
        return self.last
