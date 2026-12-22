"""牌桌事件与画面对应。网络不可用时保留原始视觉建议，不把两种来源的数量相加。"""
from collections import Counter
from dataclasses import replace
import os

from analysis_board import efficiency,suggest_kita,dora_of
from engine import label,TILES,normal
from defense import network_defense,distance,SUITS
from placement import network_table,forecast,brief,network_choice,win_preview
from network_round import SeatPending,timeline,mortal,move_text,room_label,tile
from network_auto import plan_for,combinations,Plan
from reaction import prefer_draws,response_note
from sanma_model import sanma_values,model_name
from table_advice import rank_discards
from table_read import SEATS
from sanma_policy import adjust,chasing,pon_reason,predict,public_tiles,winds,yakuhai


def hand_progress(defense,options,names,target):
    if set(options).intersection((8,9)):
        return '可和牌'
    def status(depth):
        return '已成和牌形' if depth<0 else '已听牌' if depth==0 else f'{depth}向听'
    current=status(defense.depth)
    # 推进和防守可能选择不同的弃牌，退向听时同时显示当前值与打出后的值。
    if target is not None and len(names)%3==2:
        rest=names[:target]+names[target+1:]
        after=distance(tuple(sorted(rest)),defense.players,defense.exhausted)
        if after!=defense.depth:
            return current+' → '+status(after)
    return current


def five_backup(pos,plan,action,defense,ranked):
    # 只在普通摸打时使用模型给过合法分数的备选。立直、鸣后禁打、锁手都不能替换。
    if (not plan or plan.op!=1 or plan.options!=pos.options or pos.options!=(1,)
            or defense.locked or pos.last not in ('DealTile','NewRound')
            or combinations(action,pos.seat,1) or not pos.drawn):
        return ''
    held=pos.names if pos.step==0 else pos.hand
    def ambiguous(t):
        return (pos.step==0 or t!=pos.drawn) and any(u!=t and normal(u)==normal(t) for u in held)
    if plan.tile not in held or not ambiguous(plan.tile):
        return ''
    def after(t):
        rest=list(pos.names)
        rest.remove(t)
        return distance(tuple(sorted(rest)),pos.players,defense.exhausted)
    depth=after(plan.tile)
    bonus={dora_of(t,pos.players) for t in pos.doras}
    for t in ranked:
        if (t in pos.names and not ambiguous(t) and not t.startswith('0') and t not in bonus
                and defense.risks[t].score<=defense.risks[plan.tile].score and after(t)<=depth):
            return t
    return ''


def draw_note(pos,discard=None,evidence=None,moves=None):
    """按最终推荐的弃牌计算未见上限，不能把牌效第一名的进张套在防守改选上。"""
    if moves is None:
        rest=list(pos.names)
        visible=public_tiles(pos)
        if discard is not None:
            rest.remove(discard)
            visible.append(discard)
        if len(rest)%3!=1:
            return ''
        try:
            # 四麻只展开当前建议这一支，避免在实时路径重新遍历所有弃牌。
            moves=efficiency(rest,visible,pos.players)
        except ValueError:
            # 公开牌数据不全或数量矛盾时，省略张数，不影响原建议。
            return ''
        move=moves[0] if moves else None
    else:
        move=next((m for m in moves if m[0]==discard),None)
    if not move:
        return ''
    _,depth,count,draws=move
    if evidence is not None:
        evidence.update(进张上限=count,进张=draws,进张对应弃牌=discard)
    return f'待牌未见{count}张' if depth==0 else f'进张≤{count}张'


def waiting_tiles(pos):
    # 牌形待牌包含最后一张刚被打出的牌。剩余张数再单独扣公开牌，不把牌形成和当作可荣和。
    if len(pos.names)%3!=1:
        return (),0,False
    moves=efficiency(pos.names,(),pos.players)
    if not moves or moves[0][1]!=0:
        return (),0,False
    visible=Counter(map(normal,public_tiles(pos)))
    waits=tuple(t for t,_ in moves[0][3])
    count=sum(max(0,n-visible[t]) for t,n in moves[0][3])
    hit=False
    if pos.last=='DiscardTile' and pos.events and pos.events[-1].get('type')=='dahai':
        who=pos.events[-1]['actor']
        hit=bool(who!=pos.seat and pos.rivers[who] and normal(pos.rivers[who][-1]) in waits)
    return waits,count,hit


def align(states,reading):
    hand=Counter(c['name'] for c in reading.cards)
    seen={s:tuple(m.name for m in reading.river if m.seat==s) for s in SEATS}
    candidates=[]
    for pos in states:
        if pos.players!=reading.players or Counter(pos.names)!=hand:
            continue
        if reading.indicators and pos.doras[:1]!=reading.indicators[:1]:
            continue
        if pos.drawn and reading.cards[-1]['drawn'] and pos.drawn!=reading.cards[-1]['name']:
            if pos.step!=0:
                continue
            # 庄家发牌包是乱序的十四张。游戏把排序后的最后一张独立放置，整手一致后按画面重建。
            held=tuple(c['name'] for c in reading.cards[:-1])
            draw=reading.cards[-1]['name']
            start,tsumo=pos.events
            hands=list(start['tehais'])
            hands[pos.seat]=list(map(tile,held))
            pos=replace(pos,hand=held,drawn=draw,events=(dict(start,tehais=hands),dict(tsumo,pai=tile(draw))))
        distance=0
        for i,river in enumerate(pos.rivers):
            visible=seen[pos.side(i)]
            distance+=abs(len(visible)-len(river))+sum(a!=b for a,b in zip(visible,river))
        candidates.append((distance,pos))
    if not candidates:
        return None
    distance=min(x[0] for x in candidates)
    best=[pos for d,pos in candidates if d==distance]
    # 牌谱包含未来行动。手牌和牌河相同的相邻帧优先采用较早的公开步骤。
    if len({(p.group,p.seat) for p in best})!=1:
        return None
    if len(states)>1 and distance>max(3,len(reading.river)//3):
        return None
    return best[0]


def locate(answer,pos,reading):
    """手牌整手核对后按牌名映射屏幕顺序。绝不修改共享的推理结果。"""
    names=tuple(c['name'] for c in reading.cards)
    wanted=answer.cards[answer.target]['name'] if answer.target is not None else None
    target=max((i for i,t in enumerate(names) if t==wanted),default=None)
    risks={c['name']:risk for c,risk in zip(answer.cards,answer.risks)}
    return replace(answer,view=reading.view,size=reading.size,stamp=reading.stamp,cards=reading.cards,
                   target=target,upper=reading.upper,show_river=reading.show_river,
                   river=pos.marks(reading.river,reading.upper),risks=tuple(risks[t] for t in names),
                   verified=tuple(range(len(names))) if names==pos.names else ())


def reach_option(pos,action,names,moves,preferred):
    """立直分支仅供展示。旧日志缺少组合时只能按听牌反推候选，不能据此执行动作。"""
    offered=tuple(dict.fromkeys(t for group in combinations(action,pos.seat,7) for t in group))
    if moves is None:
        visible=[t for river in pos.rivers for t in river]+list(pos.doras)
        visible.extend(t for side in pos.melds for group in side for t in group)
        moves=efficiency(names,visible,pos.players)
    candidates=[m for m in moves if m[0] and m[1]==0 and (not offered or m[0] in offered)]
    if not candidates and offered:
        candidates=[m for m in moves if m[0] and m[1]==0 and normal(m[0]) in set(map(normal,offered))]
    if not candidates:
        return next((t for t in offered if t in names),''),offered
    own=set(map(normal,pos.rivers[pos.seat]))
    def priority(move):
        t,_,count,waits=move
        return (count==0,any(w in own or w==normal(t) for w,_ in waits),t!=preferred)
    return min(candidates,key=priority)[0],offered


def defend(pos,record,d,names,base):
    """只有原本可用的合法动作才可调整。复盘读取当前步骤，不能读取末尾的选项。"""
    ops=pos.options
    if (not d.stage or d.locked or d.depth<0 or set(ops).intersection((8,9,10))
            or base is None or base.op in (8,9,10)):
        return base
    if 1 not in ops:
        if d.stage>=2 and set(ops).intersection((2,3,5)):
            return Plan(0,ops)
        return base
    if len(names)%3!=2 or (d.stage==1 and base.op!=1):
        return base
    if record['mode']=='live':
        action=record['actions'][-1]
    else:
        starts=[i for i,a in enumerate(record['actions']) if a['name']=='NewRound']
        action=record['actions'][starts[pos.group[0]-1]+pos.step]
    forbidden={normal(t) for c in combinations(action,pos.seat,1) for t in c}
    legal=[t for t in names if normal(t) not in forbidden]
    if not legal or pos.last=='ChiPengGang' and not forbidden:
        return base
    t=d.discard(names,legal,base.tile if base.tile in legal else legal[-1])
    return Plan(1,ops,t)


def defensive_discard_note(pos,base,selected):
    if not base or not selected or base.op!=1 or selected.op!=1 or base.tile==selected.tile:
        return ''
    # 换单骑后向听数可以相同，但副露手若改留幺九字牌，原本的断幺九会消失。
    fixed=[t for group in pos.melds[pos.seat] if len(group)>=3 for t in group]
    if not fixed:
        return ''
    rest=list(pos.names)
    rest.remove(base.tile)
    if (normal(base.tile)[0] in '19' or base.tile.endswith('z')) and all(
            normal(t)[0] not in '19' and not t.endswith('z') for t in rest+fixed):
        return '避险拆断幺，可能无役'
    return ''


class NetworkSession:
    def __init__(self,feed,dynamic=False,trace=False,decisions=None,*,match_strategy=None,
                 native_three=False,base_style=False):
        self.feed=feed
        self.decisions=decisions
        self.answer=None
        self.pending=False
        self.trace=trace
        self.scores=[]
        self.reach_scores=[]
        self.native_ids=[]
        self.dynamic=dynamic
        self.native_three=native_three
        self.base_style=base_style
        self.match_strategy=(os.environ.get('RIICHI_MATCH_STRATEGY')!='0'
                             if match_strategy is None else match_strategy)
        self.version=None
        self.states=[]
        self.decision=None
        self.after_reach=None
        self.last=None
        self.error=''

    def refresh(self):
        data,reason=self.feed.latest()
        self.pending=False
        if data and self.decisions and data[2]['mode']=='live':
            # 视觉线程只消费同一版本的决策快照，不推理，也不等待模型锁。
            self.version=data[:2]
            self.mode='live'
            self.record=data[2]
            current=self.decisions.current
            self.states=[]
            self.answer=None
            self.error='等待本局网络建议'
            if current and current.version==self.version:
                self.error=current.error
                self.answer=current.answer
                if self.answer:
                    self.states=[current.position]
            else:
                self.pending=True
            return
        self.answer=None
        if not data:
            self.states=[]
            self.version=None
            self.decision=self.after_reach=None
            self.last=None
            self.error=reason
            return
        key,revision,record=data
        version=(key,revision)
        if self.version!=version:
            self.last=None
            self.decision=self.after_reach=None
            self.version=version
            self.states=[]
            self.mode=record['mode']
            self.record=record
            try:
                self.states=timeline(record)
                self.error='' if self.states else '本局结束'
            except SeatPending:
                self.error='等待本家座位'
                self.states=[]
            except (ValueError,TypeError,KeyError,AttributeError,IndexError,RuntimeError,OverflowError,StopIteration):
                self.error='局记录不完整'

    def apply(self,reading):
        pos=align(self.states,reading) if not reading.dialog and self.states else None
        if pos is None:
            reason=self.error or '画面与记录未同步'
            if self.version and self.mode=='live' and (self.states or self.record.get('ended')):
                # 换局动画中可能仍显示上一手牌，不能拿这手牌重新给出视觉弃牌建议。
                return replace(reading,source='视觉 · 换局或手牌未同步',advice='等待当前手牌对齐',
                               blocked=reason,target=None,button=None,call='',check_reach=False,skip=False,
                               plan=None,hints=(),menu=(),risks=(),river=(),river_note='',strategy='',
                               threats=(),indicators=(),netid=(),verified=(),evidence=None,log_origin=self.version[0])
            return replace(reading,source='视觉 · '+reason,
                           blocked=reading.blocked or ('等待网络核对' if self.states else '网络中断，暂停点击'))
        try:
            if self.answer is not None:
                return locate(self.answer,pos,reading)
            return self.recommend(reading,pos)
        except BaseException as exc:
            # 原生状态编码器对非法序列可能抛出 PyO3 异常，不允许用损坏状态继续计算。
            if not isinstance(exc,Exception) and type(exc).__name__!='PanicException':
                raise
            return replace(reading,source='视觉 · 模型核对失败',blocked='模型核对失败，请手动确认')

    def decide(self):
        """仅使用当前网络局面，生成无截图、无坐标的本家建议。"""
        from live_logic import Reading
        pos=self.states[0]
        cards=[dict(name=t,drawn=bool(pos.drawn and i==len(pos.names)-1),low=False)
               for i,t in enumerate(pos.names)]
        base=Reading((),(),cards,None,'等待本家操作','仅供提示',None,pos.players)
        return self.recommend(base,pos)

    def styled(self,pos,names,hint,native_plan,evidence):
        """现有线上策略未改选时，再用四麻基础牌风比较同一步的原生候选。"""
        if (not self.base_style or self.mode!='live' or pos.players!=4 or hint is None
                or native_plan is None or self.decision is None or not self.native_ids):
            return hint
        if ((native_plan.op,native_plan.tile,native_plan.consumed)
                !=(hint.op,hint.tile,hint.consumed)):
            if evidence is not None:
                evidence['基础牌风']=dict(类别='沿用现有策略',改选=False,
                                        原生=move_text(self.decision),最终=hint.title)
            return hint
        if len(self.native_ids)!=len(self.scores):
            raise ValueError('动作编号与排序数量不一致')
        ranking=[(i,q) for i,(_,q) in zip(self.native_ids,self.scores,strict=True)]
        if ranking[0][0]!=self.decision:
            raise ValueError('动作编号与排序不一致')
        from konten_practice import network_state,own_ranking
        audit={}
        picked=own_ranking(network_state(pos),list(pos.events),ranking,Counter(),audit=audit)[0][0]
        if picked==self.decision:
            audit.setdefault('类别','沿用原生')
            audit.update(改选=False,原生=move_text(self.decision),最终=hint.title)
            if evidence is not None:
                evidence['基础牌风']=audit
            return hint
        target=None
        if picked<37:
            tile=TILES[picked]
            target=max((i for i,t in enumerate(names) if t==tile),default=None)
            if target is None:
                raise ValueError('推荐弃牌不在手牌')
        elif picked==37:
            if self.after_reach is None:
                branch=replace(pos,events=pos.events+(dict(type='reach',actor=pos.seat),))
                self.after_reach=mortal(branch)
            if self.after_reach is None or self.after_reach>=37:
                audit.update(类别='基础牌风未采用',改选=False,原生=move_text(self.decision),
                             最终=hint.title,理由='立直宣言牌待确认')
                if evidence is not None:
                    evidence['基础牌风']=audit
                return hint
            tile=TILES[self.after_reach]
            target=max((i for i,t in enumerate(names) if t==tile),default=None)
        chosen=plan_for(pos,self.record,picked,names,target)
        if chosen is None:
            audit.update(类别='基础牌风未采用',改选=False,原生=move_text(self.decision),
                         最终=hint.title)
            if evidence is not None:
                evidence['基础牌风']=audit
            return hint
        audit.update(改选=True,原生=move_text(self.decision),最终=chosen.title)
        if evidence is not None:
            evidence['基础牌风']=audit
        return chosen

    def recommend(self,reading,pos):
        netid=(self.version,pos.group,pos.step,pos.seat)
        if self.mode=='live':
            # 同一网络步骤内按钮亮度会周期变化，提示内容只取本家合法选项。
            calls='/'.join(name for op,name in ((2,'吃'),(3,'碰')) if op in pos.options)
            reading=replace(reading,call=calls,check_reach=7 in pos.options,button=None)
        marks=pos.marks(reading.river,reading.upper)
        threats=tuple(pos.side(i) for i in pos.riichi if i!=pos.seat)
        counts=Counter(m.seat for m in marks)
        total='  '.join(s+str(counts[k]) for k,s in SEATS.items() if pos.players==4 or k!='across')
        source='牌谱' if self.mode=='replay' else '网络'
        note=pos.title+' · '+total+' · 副露'+str(sum(map(len,pos.melds)))
        blocked='牌谱仅供复盘' if self.mode=='replay' else reading.blocked
        target=button=None
        skip=False
        names=[c['name'] for c in reading.cards]
        mixed=pos.options==(1,) and any(t.startswith('0') and normal(t) in names for t in names)
        timing=pos.timing if self.dynamic and self.mode=='live' else None
        response=response_note(pos,self.record['actions'],timing) if self.mode=='live' and self.dynamic else ''
        trial=self.dynamic and self.match_strategy and self.mode=='live'
        defense=network_defense(pos,timing,all_seats=True) if trial else network_defense(pos,timing)
        draw_scores={} if timing and timing.held and pos.options==(1,) else None
        table=network_table(pos,self.record)
        # 新策略先在离线牌桌验证，窗口端仅在显式启用试验时参与已有的整场攻守。
        from lead_policy import leading,preserve
        protect=trial and os.environ.get('RIICHI_LEAD_POLICY')=='1' and leading(table)
        goal=forecast(table)
        view=None
        if trial:
            from match_strategy import outlook,advise,summary as match_summary
            view=outlook(table,pos,defense)
        evidence=None
        if self.trace:
            evidence=dict(当前向听=defense.depth,本家座位=pos.seat,合法选项=pos.options,顺位模拟=goal,
                          开局点数=pos.events[0]['scores'],当局=pos.title,
                          副露={pos.side(i):v for i,v in enumerate(pos.melds)})
            if view is not None:
                evidence['整场攻守']=view
            if defense.flushes:
                evidence['染手判断']=[dict(座位=SEATS[pos.side(i)],花色=SUITS[suit],副露数=n,
                                           牌河=list(pos.rivers[i])) for i,suit,n in defense.flushes]
            if timing and (timing.audit or timing.steps):
                evidence.update(停顿判断=timing.audit,停顿线索=timing.steps)
            if response:
                evidence['弃牌响应提示']=response
            if timing and timing.idle:
                evidence['疑似挂机']=[SEATS[pos.side(i)] for i in sorted(timing.idle)]
            if timing and (timing.idle or timing.pending):
                order=table.order(table.scores)
                evidence['挂机识别']={SEATS[pos.side(i)]:dict(
                    状态='短时超时，正常防守' if i in timing.pending else
                        '沿用持续挂机' if i in timing.carried else '持续定时摸切',
                    当前顺位=order.index(i)+1,点数=table.scores[i])
                    for i in sorted(timing.idle|timing.pending)}
        if pos.players==4:
            if self.last!=netid:
                self.scores=[]
                self.reach_scores=[]
                self.native_ids=[]
                if self.base_style and self.mode=='live':
                    self.decision=mortal(pos,self.scores,self.native_ids)
                elif self.trace or draw_scores is not None or protect or mixed:
                    self.decision=mortal(pos,self.scores)
                else:
                    self.decision=mortal(pos)
                self.after_reach=None
                if self.decision==37:
                    # 仅在模型临时副本上声明立直，不写回牌局，不向游戏发送动作。
                    branch=replace(pos,events=pos.events+(dict(type='reach',actor=pos.seat),))
                    self.after_reach=mortal(branch,self.reach_scores) if self.trace else mortal(branch)
                self.last=netid
            choice=self.decision
            if evidence is not None:
                evidence.update(模型首选=move_text(choice),合法动作分数=self.scores,
                                立直后弃牌分数=self.reach_scores,排序规则='Mortal 合法动作原始分数从高到低，非概率')
            source+=' · Mortal'
            advice=move_text(choice)
            if choice is not None and choice<37:
                target=max(i for i,t in enumerate(names) if t==TILES[choice])
                if self.mode=='live' and 1 not in pos.options:
                    blocked='没有确认网络弃牌选项'
            else:
                blocked=blocked or '请手动确认操作'
                skip=choice==45
                if reading.call:
                    advice='可'+reading.call+' · '+advice
            if choice==37:
                advice='建议立直 · 请手动确认'
                if self.after_reach is not None and self.after_reach<37:
                    advice='立直 · '+move_text(self.after_reach)
                    target=max(i for i,t in enumerate(names) if t==TILES[self.after_reach])
                blocked='请手动确认立直'
            elif choice in (38,39,40) and pos.events[-1]['type']=='dahai':
                t=pos.events[-1]['pai']
                low=5 if t.endswith('r') else int(t[0])
                low-=choice-38
                advice='吃成'+''.join(str(n) for n in range(low,low+3))+label('1'+t[1])[-1]
            elif 7 in pos.options:
                advice+=' · 可立直'
                blocked='请手动确认立直'
            if any(v in pos.options for v in (2,3,4,5,6,8,9,10)):
                blocked='请手动确认网络操作'
        else:
            source+=' · '+model_name()
            extra=public_tiles(pos)
            seat_wind,round_wind=winds(pos)
            roles=yakuhai(seat_wind,round_wind)
            behind=chasing(pos.events[0]['scores'],pos.seat)
            from analysis_board import exhausted_orphans,ORPHANS
            missing=[TILES[i] for i in exhausted_orphans(names,extra) if TILES[i] not in names]
            blocked_kokushi=bool(missing and sum(TILES[i] in names for i in ORPHANS)>=9)
            votes=predict(pos,evidence)
            if evidence is not None:
                evidence.update(自风=label(seat_wind),场风=label(round_wind),国士缺牌已绝=missing)
            raw=efficiency(names,extra,3)
            from hand import dora_of
            dora=[dora_of(t,3) for t in pos.doras]
            future=sanma_values(names,extra,raw,dora,threats,trace=evidence)
            adjust(names,extra,raw,future,roles,behind,threats,votes,evidence,dora=dora,melds=pos.melds[pos.seat])
            moves,reason=rank_discards(raw,names,marks,pos.doras,3,threats,future,trace=evidence,scores=draw_scores)
            if moves and moves[0][0]:
                kept=next((t for t,d,n,_ in moves[1:] if roles[t] and names.count(t)==2
                           and extra.count(t)<2 and d==moves[0][1] and n>=moves[0][2]-2),None)
                if blocked_kokushi:
                    reason=label(missing[0])+'已绝，国士不可成'
                elif kept and not threats and reason!='国士无双方向':
                    reason='留'+label(kept)+'对子，可碰'
                if evidence is not None:
                    evidence['牌效理由']=reason or evidence.get('牌效理由','')
                    evidence['排序规则']='先比较有效进张与向听，再按进张、改良、三麻策略分、役牌、宝牌和现物算代价，越低越优'
            advice=reading.advice
            if reading.button and suggest_kita(names,moves,extra):
                button=reading.button
            elif moves and moves[0][0] and not reading.call and not reading.check_reach:
                t=moves[0][0]
                target=max(i for i,c in enumerate(names) if c==t)
                advice=f'打{label(t)}'
                if reason:
                    advice+=' · '+reason
            else:
                blocked=blocked or '请手动确认操作'
        if reading.call or reading.check_reach or reading.dialog:
            blocked=blocked or '请手动确认操作'
        plan=None
        note_yaku=''
        menu=verified=()
        reach_tile=''
        if self.mode=='live':
            room=self.record.get('room')
            description=room_label(room,pos.players)
            if timing and timing.idle:
                idle='、'.join(SEATS[pos.side(i)] for i in sorted(timing.idle))
                description+='，'+idle+'疑似挂机'
            if timing and timing.pending:
                description+='，'+'、'.join(SEATS[pos.side(i)] for i in sorted(timing.pending))+'超时观察'
            note=pos.title+' · '+description+' · '+total
            if pos.players==3:
                note=note.replace(' · ',f'（自风{label(seat_wind)}） · ',1)
            args=(pos,self.record,self.decision if pos.players==4 else None,
                  names,target,moves if pos.players==3 else None,votes if pos.players==3 else None)
            hint=plan_for(*args)
            native_plan=hint if self.base_style and self.mode=='live' and pos.players==4 else None
            # 离线对照分支仅替换已核对的普通弃牌。鸣牌、和牌和立直操作仍按原有合法性检查。
            native_pick=False
            if (self.native_three and pos.players==3 and hint and hint.op==1 and votes
                    and not defense.locked and pos.last=='DealTile' and not blocked_kokushi):
                top=max(votes,key=votes.get)
                if top<37:
                    tile=TILES[top]
                    forbidden={normal(t) for group in combinations(self.record['actions'][-1],pos.seat,1) for t in group}
                    if tile in names and normal(tile) not in forbidden:
                        hint=replace(hint,tile=tile)
                        native_pick=True
            pon=pon_reason(pos,self.record['actions'][-1].get('tile'),votes) if pos.players==3 and hint and hint.op==3 else ''
            if evidence is not None and hint:
                evidence['合法动作核对后']=hint.title
                if pos.players==3:
                    evidence['动作依据']={
                        0:'无满足当前规则的鸣牌或和牌选项，跳过',1:'已立直摸切' if defense.locked else '按可打牌取牌效首选',
                        3:pon,4:'无人立直且只有一组暗杠',6:'无人立直且只有一组加杠',
                        7:'首选弃牌可立直',8:'自摸优先',9:'荣和优先',11:'拔北不退向听且未保留国士孤北'
                    }.get(hint.op,hint.title)
                    if native_pick:
                        evidence['动作依据']='三麻 Mortal 首选合法弃牌'
            if self.dynamic:
                if (draw_scores is not None and hint and hint.op==1 and pos.last=='DealTile'
                        and not defense.stage and not defense.locked and defense.depth>0
                        and not combinations(self.record['actions'][-1],pos.seat,1)):
                    # 不改变和牌、鸣牌、立直、食替及锁定的摸切。终局模拟和确定的避险仍有优先权。
                    try:
                        candidates=moves if pos.players==3 else efficiency(names,public_tiles(pos),4)
                    except ValueError:
                        # 附加牌效检查遇到不完整记录时保留已通过合法性核验的原始模型结果。
                        candidates=[]
                    if pos.players==4:
                        legal=dict(self.scores)
                        draw_scores={t:legal['打'+label(t)] for t in names if '打'+label(t) in legal}
                    tile=prefer_draws(pos,hint.tile,candidates,draw_scores,defense.risks,evidence)
                    if tile!=hint.tile:
                        hint=replace(hint,tile=tile)
                        target=max(i for i,t in enumerate(names) if t==tile)
                        advice=hint.title
                        if evidence is not None:
                            evidence['停顿改选']=hint.title
                if not defense.locked and defense.stage==0 and table.left in (0,1):
                    try:
                        chosen=network_choice(table,pos,self.record['actions'][-1],hint,evidence)
                    except (ValueError,IndexError,KeyError,TypeError):
                        # 估值依赖牌面和计分库，失败时保留已核对的模型动作。
                        chosen=hint
                        if evidence is not None:
                            evidence['顺位回退']='无法完整估值，保留原建议'
                    if chosen!=hint:
                        hint=chosen
                        advice=hint.title
                        target=max(i for i,t in enumerate(names) if t==hint.tile)
                        if evidence is not None:
                            evidence['顺位改选']=hint.title
                previous=hint
                if view is not None:
                    try:
                        native={TILES[i]:q for i,q in votes.items() if i<37} if pos.players==3 else None
                        hint=advise(pos,self.record['actions'][-1],defense,hint,view,
                                    raw if pos.players==3 else None,scores=native)
                        if (protect and hint and hint.op==1 and not defense.locked and
                                pos.last in ('NewRound','DealTile') and
                                not combinations(self.record['actions'][-1],pos.seat,1)):
                            if pos.players==4:
                                legal=dict(self.scores)
                                native={t:legal['打'+label(t)] for t in names if '打'+label(t) in legal}
                            tile=preserve(table,pos,defense,view,native,hint.tile,raw if pos.players==3 else None)
                            if tile!=hint.tile:
                                hint=replace(hint,tile=tile)
                    except (ValueError,IndexError,KeyError,TypeError):
                        view['判定']='估值不全，保留原选'
                        hint=previous
                else:
                    hint=defend(pos,self.record,defense,names,hint)
                if hint!=previous:
                    note_yaku=defensive_discard_note(pos,previous,hint)
                    if evidence is not None:
                        evidence['防守改选']=hint.title
                    advice=hint.title
                    button=None
                    skip=hint.op==0
                    target=max((i for i,t in enumerate(names) if t==hint.tile),default=None)
            if self.base_style and self.mode=='live' and pos.players==4:
                try:
                    style_hint=self.styled(pos,names,hint,native_plan,evidence)
                except (OSError,ValueError,KeyError,TypeError,IndexError,AttributeError,StopIteration) as exc:
                    if evidence is not None:
                        evidence['基础牌风']=dict(类别='参数不可用，沿用原策略',改选=False,
                                                异常=type(exc).__name__)
                    style_hint=hint
                if style_hint is not hint:
                    hint=style_hint
                    advice=hint.title
                    target=(max((i for i,t in enumerate(names) if t==hint.tile),default=None)
                            if hint.op in (1,7) else None)
                    button=None
                    skip=hint.op==0
                    if evidence is not None:
                        evidence['合法动作核对后']=hint.title
                source+=' · 基础牌风'
            plan=hint
            if hint and hint.op in (8,9):
                skip=False
            if hint and (pos.players==3 or hint.op in (8,9)):
                advice=hint.title
                if pos.players==3 and hint.op==3 and pon:
                    advice+=' · '+pon
                if pos.players==3 and hint.op==11 and blocked_kokushi:
                    advice+=' · '+label(missing[0])+'已绝，国士不可成'
                if (pos.players==3 and hint.op==1 and moves and hint.tile==moves[0][0] and reason
                        and not defense.locked and not (self.dynamic and defense.stage)):
                    advice+=' · '+reason
                target=max((i for i,t in enumerate(names) if t==hint.tile),default=None)
                if hint.op!=11:
                    button=None
            if not pos.options:
                advice='等待本家操作'
                target=button=plan=None
                skip=False
            if defense.depth==0 and len(pos.names)%3==1:
                waits,count,hit=waiting_tiles(pos)
                if evidence is not None:
                    evidence.update(牌形待牌=waits,待牌未见上限=count,他家打中待牌=hit,可荣和=9 in pos.options)
                if waits and not pos.options:
                    tiles='、'.join(map(label,waits[:4]))+('等' if len(waits)>4 else '')
                    advice=f'听{tiles} · 未见{count}张'
                    if hit:
                        advice+=' · 未收到荣和选项'
            from overlay_hints import strategy_menu
            menu=strategy_menu(pos,hint,self.decision if pos.players==4 else None,advice,target,names)
            if 7 in pos.options and not set(pos.options).intersection((8,9)):
                preferred=names[target] if target is not None else None
                reach_tile,offered=reach_option(pos,self.record['actions'][-1],names,
                                               moves if pos.players==3 else None,preferred)
                if hint and hint.op==7:
                    reach_tile=hint.tile
                elif hint and hint.op==1:
                    advice='不立直 · '+advice.removesuffix(' · 可立直')
                elif reach_tile:
                    detail=('若立直打' if offered else '立直候选打')+label(reach_tile)
                    advice=advice.removesuffix(' · 可立直')+' · '+detail
                elif '立直' not in advice:
                    advice+=' · 立直牌待确认'
                if evidence is not None:
                    evidence.update(立直可打=offered,立直建议=reach_tile)
            # 只在网络和画面逐位吻合时去掉展示层的疑问标记。点击仍使用原始识别置信度。
            if tuple(names)==pos.names:
                verified=tuple(range(len(names)))
        if self.mode=='replay':
            blocked='牌谱仅供复盘'
            if pos.players==3 and 11 in pos.options and suggest_kita(names,moves,extra):
                target=button=None
                advice='建议拔北'+(' · '+label(missing[0])+'已绝，国士不可成' if blocked_kokushi else '')
            elif pos.players==3 and 3 in pos.options and pos.events[-1]['type']=='dahai':
                from engine import from_mjai
                pon=pon_reason(pos,from_mjai(pos.events[-1]['pai']),votes)
                advice='建议碰 · '+pon if pon else '跳过'
                skip=not pon
                target=button=None
            if pos.players==3 and defense.locked and pos.drawn and 1 in pos.options:
                target=max(i for i,t in enumerate(names) if t==pos.drawn)
                advice='立直摸切 · 打'+label(pos.drawn)
            if self.dynamic and defense.stage:
                base=Plan(1,pos.options,names[target]) if target is not None else None
                if 8 in pos.options or 9 in pos.options:
                    base=None
                if not base and set(pos.options).intersection((2,3,5)) and 1 not in pos.options:
                    base=Plan(0,pos.options)
                selected=defend(pos,self.record,defense,names,base)
                if evidence is not None and selected and selected!=base:
                    evidence['防守改选']=selected.title
                if (selected and selected.op==1 and 1 in pos.options and not defense.locked
                        and (selected!=base or defense.stage>=2)):
                    advice=selected.title
                    target=max(i for i,t in enumerate(names) if t==selected.tile)
                elif selected and selected.op==0 and defense.stage>=2 and not set(pos.options).intersection((8,9)):
                    advice='跳过'
                    skip=True
                    target=button=None
        if self.mode=='replay' and (8 in pos.options or 9 in pos.options):
            advice='自摸' if 8 in pos.options else '荣和'
            target=button=None
            skip=False
        # 吃碰等选项未决时不预测副露后的手牌。已听牌等摸时沿用含牌名的待牌提示。
        discarding=target is not None and len(names)%3==2 and (not plan or plan.op in (1,7))
        waiting=not pos.options and len(names)%3==1 and (defense.depth>0 or self.mode=='replay')
        if (discarding or waiting) and not set(pos.options).intersection((8,9)):
            discard=names[target] if discarding else None
            draw=draw_note(pos,discard,evidence,raw if pos.players==3 else None)
            if draw:
                # 先显示动作和张数，窄窗口优先省略后面的策略理由。
                action='打'+label(discard) if discard else ''
                if action and action in advice:
                    advice=advice.replace(action,action+' · '+draw,1)
                else:
                    advice+=' · '+draw
        strategy=defense.line(self.dynamic)
        if self.dynamic and (summary:=brief(goal)):
            try:
                win=win_preview(table,pos)
            except (ValueError,IndexError,KeyError,TypeError):
                win=None
            if win:
                summary=f"预计 +{win['得点']}点 · 和后第{win['和后名次']}"
                if evidence is not None:
                    evidence['和牌估算']=win
            elif defense.stage:
                summary='先防守' if defense.stage>=2 else '优先避险'
            if defense.stage or defense.locked:
                strategy+=' · '+summary
            else:
                # 浮层一行空间有限，分差和目标优先于重复的攻守说明。
                lead=f"差{goal['分差']}点 · " if goal['名次']>1 and not win else ''
                strategy=defense.standing+' · '+lead+summary
        if view is not None and not defense.locked and not set(pos.options).intersection((8,9)):
            strategy=match_summary(view,plan)
        if note_yaku:
            advice+=' · '+note_yaku
            strategy=strategy.replace('，已听牌','，注意役种')
            if evidence is not None:
                evidence['防守代价']=note_yaku
        if self.dynamic and defense.stage and target is not None and not defense.locked:
            advice+=' · '+defense.risks[names[target]].reason
        progress=hand_progress(defense,pos.options,names,target)
        notes=tuple('  '.join(filter(None,(side+'副露','、'.join(other['副露明细']),
                         other['役种倾向'],f"公开宝牌{other['公开宝牌']}张")))
                    for side,other in view['对手'].items() if other['副露明细']) if view else ()
        backup=''
        if mixed and self.mode=='live' and plan and normal(plan.tile).startswith('5') and tuple(names)==pos.names:
            if pos.players==4:
                by_name={'打'+label(t):t for t in names}
                ranked=[by_name[k] for k,_ in self.scores if k in by_name]
            else:
                ranked=[TILES[i] for i in sorted(votes,key=votes.get,reverse=True) if 0<=i<37]
            backup=five_backup(pos,plan,self.record['actions'][-1],defense,ranked)
            if backup and evidence is not None:
                evidence['赤五牌序不明时备选']=backup
        return replace(reading,source=source,advice=source+' · '+progress+' · '+advice,target=target,evidence=evidence,five_backup=backup,
                       button=button,skip=skip,river=marks,river_note=note,blocked=blocked,threats=threats,
                       indicators=pos.doras,round_id=pos.group[0],netid=netid,plan=plan,menu=menu,verified=verified,
                       risks=tuple(defense.risks[t] for t in names),strategy=strategy,
                       reach_tile=reach_tile,idle=timing.idle if timing else frozenset(),
                       idle_pending=timing.pending if timing else frozenset(),response_note=response,meld_notes=notes)
