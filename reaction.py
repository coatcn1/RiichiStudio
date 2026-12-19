"""用实时弃牌后的等待间隔做弱推测，不改变可见张数、合法操作或向听数。"""
from collections import Counter
from dataclasses import dataclass,field
from statistics import median

from defense import distance
from engine import label,normal
from seat_activity import observe


def runs(tile):
    if tile[1]!='z':
        rank=int(tile[0])
        for low in range(max(1,rank-2),min(7,rank)+1):
            yield tuple(str(i)+tile[1] for i in range(low,low+3) if i!=rank)


def own_response(pos,actor,tile):
    if pos.options:
        return '本家有操作'
    if actor==pos.seat:
        return ''
    # “鸣”可能隐藏选项。按弃牌当时的手牌排除可能的本家响应，不能使用下一次摸到的牌。
    hand=Counter(map(normal,pos.names))
    if hand[tile]>=2:
        return '本家可碰杠'
    if pos.players==4 and (actor+1)%4==pos.seat and any(hand[a] and hand[b] for a,b in runs(tile)):
        return '本家可吃'
    if distance(tuple(sorted((*pos.names,tile))),pos.players)<0:
        return '本家可能和牌'
    return ''


def visible(pos):
    seen=Counter(map(normal,pos.names+pos.doras))
    seen.update(normal(t) for row in pos.rivers for t in row)
    seen.update(normal(t) for row in pos.melds for group in row for t in group)
    return seen


def idle_history(states,actions,draw_ms,room):
    now=states[-1]
    return observe(actions[:len(states)],now.players,now.seat,draw_ms,room,states=states).history


@dataclass
class Signals:
    idle:frozenset=frozenset()
    pending:frozenset=frozenset()
    carried:frozenset=frozenset()
    audit:dict=field(default_factory=dict)
    held:Counter=field(default_factory=Counter)
    risk:Counter=field(default_factory=Counter)
    steps:list=field(default_factory=list)

    def loss(self,draws):
        # 只扣排序分，原始进张张数仍为物理上限。多条线索合计不超过四分之一张。
        return round(min(.25,sum(min(.15,self.held[t]) for t,n in draws if n>0)),4)

    def add(self,before,now,actor,tile,ms,excluded):
        n=now.players
        seen=visible(now)
        older=visible(before)
        next_seat=(actor+1)%n
        candidates=[]
        for who in range(n):
            if who in excluded or who in (actor,now.seat) or sum(len(g)>=3 for g in before.melds[who])>=4:
                continue
            if max(seen[tile],older[tile])<=2:
                candidates.append((who,(tile,tile)))
            if n==4 and who==next_seat:
                for pair in runs(tile):
                    if all(max(seen[t],older[t])<4 for t in pair):
                        candidates.append((who,pair))
        if not candidates:
            return False
        # 对手本回合可能关闭鸣牌。为其他延迟保留一份权重，每家平分自己的份额。
        # 即使排除某一席，也不能把他的份额转给别人。下一次弃牌重新估计，不反推开关状态。
        age=now.step-before.step-1
        per_seat=Counter(who for who,_ in candidates)
        budget=(1-age/(6*n))/(n-int(actor!=now.seat))
        for who,pair in candidates:
            weight=budget/per_seat[who]
            for t in pair:
                self.held[t]+=.075*weight
            # 可能碰牌的同张、可能两面搭子的另一端仅作轻微风险提示。
            if pair[0]==pair[1]:
                self.risk[who,tile]+=weight
            elif int(pair[1][0])-int(pair[0][0])==1:
                other=int(tile[0])+(3 if int(tile[0])<int(pair[0][0]) else -3)
                if 1<=other<=9:
                    self.risk[who,str(other)+tile[1]]+=weight
        self.steps.append(dict(步骤=before.step,弃牌=tile,间隔毫秒=ms,可能组合数=len(candidates),
                               可能响应人数=len(per_seat),对手鸣牌开关='未知',每家权重上限=round(budget,4)))
        return True


def analyze(states,actions,gaps,draw_ms=None,room=None,activity=None):
    now=states[-1]
    if activity is None:
        activity=observe(actions[:len(states)],now.players,now.seat,draw_ms or {},room,states=states)
    history=activity.history
    out=Signals(idle=activity.idle,pending=activity.pending,carried=activity.carried)
    fast=[]
    # 立直、鸣牌、拔北等会改变合法操作和手牌结构，旧线索不沿用。
    reset=next((p.step for p in reversed(states) if p.last not in ('DealTile','DiscardTile')),0)
    for i,ms in sorted(gaps.items()):
        if not 0<i<now.step:
            continue
        prev=states[i]
        a,b=actions[i:i+2]
        if (prev.last!='DiscardTile' or b['name']!='DealTile'
                or b['actor']!=(a['actor']+1)%now.players):
            continue
        threshold=max(1000,round(2*median(fast[-12:]))) if len(fast)>=4 else None
        tile=normal(a['tile'])
        reason='正常间隔'
        if prev.riichi:
            reason='已有立直'
        elif prev.options:
            reason='本家有操作'
        elif 300<=ms<=800:
            fast.append(ms)
        elif ms<300 or ms>4000:
            reason='异常间隔'
        elif threshold is None:
            reason='基线不足'
        elif ms>threshold:
            if i<reset or now.riichi or now.step-i-1>=6*now.players:
                continue
            reason=own_response(prev,a['actor'],tile)
            if not reason:
                reason='弱线索' if out.add(prev,now,a['actor'],tile,ms,history[i]|out.idle) else '无可行组合'
        if i==now.step-1:
            out.audit=dict(步骤=i,弃牌=tile,间隔毫秒=ms,阈值毫秒=threshold,判断=reason)
    return out


def response_note(pos,actions,timing):
    """只提示自己最近一次弃牌。实际吃碰杠和未确认的等待使用不同措辞。"""
    i=next((j for j in range(pos.step,0,-1) if actions[j]['name']=='DiscardTile'
            and actions[j]['actor']==pos.seat),None)
    if i is None or i==pos.step:
        return ''
    tile=label(actions[i]['tile'])
    following=actions[i+1]
    if following['name']=='ChiPengGang':
        from table_read import SEATS
        who=SEATS[pos.side(following['actor'])]
        return f"我打{tile}，{who}已{('吃','碰','杠')[following['kind']]}"
    if timing:
        for cue in timing.steps:
            if cue['步骤']==i:
                return f"我打{tile}后停顿{cue['间隔毫秒']/1000:.2f}秒，可能有人响应"
    return ''


def prefer_draws(pos,base,moves,scores,risks,trace):
    """只在模型接近打平、同向听、同进张上限时比较。保留原有宝牌、役牌和听牌判断。"""
    from analysis_board import dora_of
    info=pos.timing
    if not info or not info.held or base not in scores:
        return base
    loss={t:info.loss(draws) for t,_,_,draws in moves}
    if trace is not None:
        trace['停顿进张折减']={t:v for t,v in loss.items() if v}
    if not loss.get(base) or base[1]=='z' or base.startswith('0'):
        return base
    bonus={dora_of(t,pos.players) for t in pos.doras}
    if base in bonus:
        return base
    old=next(m for m in moves if m[0]==base)
    if old[1]<=0:
        return base
    # 四麻分数是模型原始分，三麻分数以进张为单位。修正最多分别为 0.05、0.25。
    scale=.2 if pos.players==4 else 1
    best=base
    for t,d,k,_ in moves:
        if (t not in scores or (d,k)!=old[1:3] or t[1]=='z' or t.startswith('0') or t in bonus
                or risks[t].score>risks[base].score or loss[t]>=loss[base]):
            continue
        if scores[t]-scale*loss[t]>scores[best]-scale*loss[best]:
            best=t
    return best
