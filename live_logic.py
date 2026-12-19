"""从选定窗口的帧定位手牌。这里不调用输入接口，便于逐帧回放。"""
from collections import Counter
from dataclasses import dataclass
import random
import cv2
import numpy as np
from PIL import Image
from analysis_board import classify, read_faces, parse, efficiency, split, suggest_kita
from engine import label
import hand


from table_mode import viewport,detect_mode,mode_name,kita_button,has_dialog,top_side
from river import river_stamp,river_matches
from table_read import TableReader,call_prompt,option_pair,sticks,SEATS
from table_advice import rank_discards,offered_tile,call_advice
from round_memory import RoundMemory


class ModeMismatch(Exception):
    """手动指定与可见牌桌冲突时，必须停止当前会话。"""


def current_mode(frame):
    l,t,r,b=viewport(frame)
    small=cv2.resize(frame[t:b,l:r],(1920,1080),interpolation=cv2.INTER_LINEAR)
    return detect_mode(cv2.cvtColor(small,cv2.COLOR_BGR2RGB))[0]


class ModeCheck:
    """启动前等两帧一致的证据。识别超时只要求选择人数，绝不默认四麻。"""
    def __init__(self):
        self.last=None
        self.frames=0

    def feed(self,players):
        self.frames+=1
        if players and self.last==players:
            return players
        self.last=players
        return 0 if self.frames>=6 else None


def basic_room(rgb,players=4):
    # 三麻只有左右两个电脑席位。名称比较不能代替用户确认房间。
    masks=[]
    if players not in (3,4):
        return False
    for x,y in [(48,380),(1700,382),(1359,146)][:players-1]:
        # 缩放后文字边缘的灰色像素也含字形信息，直接二值化会使细笔画断裂。
        p=rgb[y:y+42,x:x+120].astype(np.float32)
        ink=np.clip((p.min(2)-82)/145,0,1)*np.clip((80-np.ptp(p,axis=2))/45,0,1)
        masks.append(cv2.GaussianBlur(ink,(5,5),.85))
    glyph=masks[0][8:34,10:110]
    if not (250<glyph.sum()<950 and glyph.std()>.12):
        return False
    for mask in masks[1:]:
        _,score,_,(x,y)=cv2.minMaxLoc(cv2.matchTemplate(mask,glyph,cv2.TM_CCOEFF_NORMED))
        other=mask[y:y+26,x:x+100]
        if score<.86 or other.std()<=.12 or not 250<other.sum()<950:
            return False
        # 整个名称相似时仍需逐段核对，避免只有前缀相同的名称通过。
        for a,b in zip(np.hsplit(glyph,4),np.hsplit(other,4)):
            if min(a.std(),b.std())<.06 or cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0]<.78:
                return False
    return True


def has_timer(rgb):
    r,g,b=rgb[760:860,1410:1600].astype('int16').transpose(2,0,1)
    digits=(r>228)&(r>g+10)&(g>143)&(g>b+39)
    white=(r>192)&(g>168)&(b>145)&(r>b+6)&(r<b+70)
    return (600<digits.sum()<7600 and digits.any(axis=1).sum()>42
            or 550<white.sum()<3600 and white.any(axis=1).sum()>62)


def fingerprint(frame,view):
    # 保留每个手牌位置的图像差异，单张变化不能被整张桌面的平均值掩盖。
    x,y,r,b=view
    bottom=frame[y+int(.79*(b-y)):b,x:r,:3]
    return cv2.resize(bottom,(320,40),interpolation=cv2.INTER_AREA)


def matches(a,b):
    diff=cv2.absdiff(a,b).reshape(40,20,16,3)
    return diff.mean(axis=(0,2,3)).max()<3.0 and (diff>45).sum()<130


def sheen(a,b,delta):
    # 宝牌周期性的斜向扫光会同时提亮纸面和笔画。只准许同一字形及白色纸面局部变亮，
    # 不能把正常换牌或赤五变化当成扫光。鼠标点击仍独立核对未放宽的原图。
    if delta.mean()>32 or delta.max()>195:
        return False
    paper=(a.min(2)>203)&(b.min(2)>203)&(delta.min(2)>12)
    if paper.mean()<.045 or cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0]<.75:
        return False
    for brighter,darker in ((a,b),(b,a)):
        y,x=np.where(cv2.subtract(brighter,darker).max(2)>22)
        if len(y)>16 and np.std(x+.4*y)>2.55:
            return False
    return True


def same_hand(reading,stamp):
    # 倒计时尾部、立绘和网络动画也会进入底部区域。只在手牌和下一张摸牌的范围比对。
    if matches(reading.stamp,stamp):
        return True
    if not reading.cards:
        return False
    diff=cv2.absdiff(reading.stamp,stamp)
    for card in reading.cards:
        l,t,r,b=card['quad']
        roi=np.s_[max(0,round((t-853)/5.67)+1):round((b-853)/5.67)-1,
                  round(l/6)+1:round(r/6)-1]
        patch=diff[roi]
        if not patch.size:
            return False
        if patch.mean()>3 or (patch>45).sum()>23:
            if not sheen(reading.stamp[roi],stamp[roi],patch):
                return False
    if len(reading.cards)%3==1:
        end=round(reading.cards[-1]['quad'][2]/6)
        if (diff[14:37,end+1:end+24]>45).sum()>40:
            return False
    return True


class TileCache:
    def __init__(self):
        self.items={}

    @staticmethod
    def _same_face(a,b):
        # 边缘会受牌桌动画影响。内部逐通道比较，限制单点和整体偏差，避免漏掉赤色和小笔画。
        if a.shape!=b.shape or a.shape[0]<90 or a.shape[1]<60:
            return False
        delta=cv2.absdiff(a[8:-8,6:-6],b[8:-8,6:-6])
        return delta.max()<=4 and delta.mean()<=.035

    def predict(self,crops,templates):
        # 每张牌只与实际送入模型的原图比较，不以上次命中的近似图作为新基准。
        keys=[]
        missing={}
        for crop,template in zip(crops,templates,strict=True):
            key=(crop.size,crop.tobytes())
            if key not in self.items:
                pixels=np.asarray(crop)
                for old,(original,hint,(name,prob)) in self.items.items():
                    if (hint==template==name and prob>=.70
                            and self._same_face(pixels,original)):
                        key=old
                        break
                else:
                    missing[key]=(crop,pixels,template)
            keys.append(key)
        if missing:
            outputs=classify([row[0] for row in missing.values()])
            for (key,(_,pixels,template)),output in zip(missing.items(),outputs,strict=True):
                self.items[key]=(pixels,template,output)
        self.items={k:self.items[k] for k in keys}
        return [self.items[k][2] for k in keys]


@dataclass
class Reading:
    view: tuple
    size: tuple
    cards: list
    target: int | None
    advice: str
    blocked: str
    stamp: object
    players: int | None=None
    button: tuple | None=None
    dialog: bool=False
    river: tuple=()
    river_stamp: object=None
    river_note: str=''
    show_river: bool=False
    call: str=''
    skip: bool=False
    round_id: int=0
    threats: tuple=()
    indicators: tuple=()
    check_reach: bool=False
    source: str=''
    netid: tuple=()
    plan: object=None
    upper: str | None=None
    menu: tuple=()
    hints: tuple=()
    verified: tuple=()
    risks: tuple=()
    strategy: str=''
    evidence: dict | None=None
    log_origin: tuple | None=None
    log_epoch: int=0
    reach_tile: str=''
    offered_at: float | None=None
    budget_ms: int=5000
    idle: frozenset=frozenset()
    idle_pending: frozenset=frozenset()
    response_note: str=''
    five_backup: str=''
    meld_notes: tuple=()

    def center(self):
        l,t,r,b=self.view
        x,y,u,v=self.button or self.cards[self.target]['quad']
        return round(l+(x+u)*(r-l)/3840),round(t+(y+v)*(b-t)/2160)


class Analyzer:
    def __init__(self,manual=None,with_river=False,network=None,auto=False,dynamic=False,trace=False):
        if manual not in (None,3,4):
            raise ValueError('人数必须选择三人或四人')
        self.manual=manual
        self.cache=TileCache()
        self.river=TableReader()
        self.show_river=with_river
        self.memory=RoundMemory()
        self.network=network
        self.dynamic=dynamic
        if network:
            network.dynamic=dynamic
        self.auto=auto
        self.previous=None
        self.network_round=None
        self.trace=trace
        self.log_epoch=0
        self.observing=False
        self.last_view_hand=None

    def observe_hand(self,names):
        # 切换玩家、跳进度后，画面里的方位可能已经旋转。用牌的多重集判断整手替换，
        # 避免理牌、正常摸打或一次吃碰杠把同一视角的牌河清掉。
        hand=Counter(names)
        if self.last_view_hand is not None and sum((self.last_view_hand-hand).values())>=4:
            self.memory=RoundMemory()
            self.river=TableReader()
            self.log_epoch+=1
        self.last_view_hand=hand

    def read(self,frame):
        h,w=frame.shape[:2]
        view=viewport(frame)
        x,y,r,b=view
        stamp=fingerprint(frame,view)
        image=Image.fromarray(cv2.cvtColor(frame[y:b,x:r],cv2.COLOR_BGR2RGB))
        image=image.resize((1920,1080),Image.Resampling.LANCZOS)
        rgb=np.asarray(image)
        detected,clear=detect_mode(rgb)
        players=self.manual or detected
        if self.network:
            self.network.refresh()
            if self.network.decisions and self.network.version and self.network.mode=='live' and (
                    self.network.pending or self.network.record.get('ended')):
                raise ValueError('等待本局网络建议')
            if self.network.version:
                key=(self.network.version[0],self.network.mode)
                if self.network_round!=key:
                    self.network_round=key
                    self.log_epoch+=1
                    self.previous=None
                    self.memory=RoundMemory()
                    self.river=TableReader()
                    self.cache=TileCache()
            if (self.network.states and self.network.mode=='live'
                    and self.network.decisions):
                players=self.network.states[0].players
                if self.manual and players!=self.manual:
                    raise ModeMismatch('网络人数与手动选择不符，请重新选择人数')
                detected=None
            elif self.network.states and not players:
                players=self.network.states[0].players
        if self.manual and detected and detected!=self.manual:
            raise ModeMismatch('识别为'+mode_name(detected)+'，与手动选择不符，请重新选择人数。')
        prev=self.previous
        if (prev and players==prev.players and (w,h)==prev.size and view==prev.view
                and not any(c.get('uncertain_face') for c in prev.cards)
                and not (self.network and self.auto and (prev.source.startswith('视觉') or
                         (prev.target is not None and prev.cards[prev.target]['low'])))
                and same_hand(prev,stamp)):
            cards=prev.cards
            # 始终对比最初识别过的像素，避免连续缓慢变化绕过牌面校验。
            stamp=prev.stamp
        else:
            self.previous=None
            split._FRAME_CACHE.clear()
            hand_frame=cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR)
            # 视觉兜底也要排除左下角副露和工具栏。标准手牌从横坐标约 222 开始。
            hand_frame[790:,:190]=0
            found=hand.read_hand(hand_frame)
            cards=found['tiles']
            if len(cards) not in (1,2,4,5,7,8,10,11,13,14):
                raise ValueError('等待完整手牌')
            if any(not 60<=a['quad'][2]-a['quad'][0]<=118 or a['quad'][1]<800 for a in cards):
                raise ValueError('手牌位置不稳定')
            templates=[c['name'] for c in cards]
            # 完整网络手牌和高置信度模板相互核对。换牌动画期间不在旧手牌上重复做整手推理。
            pos=self.network.states[0] if self.network and len(self.network.states)==1 else None
            if pos and pos.players==players and len(pos.names)==len(templates) and self.network.mode=='live':
                # 用含赤五的差集缩小二次识别范围。多余的同名牌全部复查，不靠猜测补回漏牌。
                extra=Counter(templates)-Counter(pos.names)
                for c in cards:
                    c['low']=False
                uncertain=[c for c in cards if c['name'] in extra or c['score']<.40]
                if uncertain:
                    read_faces(image,uncertain,lambda crops:self.cache.predict(crops,[c['name'] for c in uncertain]))
            elif pos and self.auto and len(pos.names)!=len(cards):
                raise ValueError('等待手牌张数对齐')
            else:
                read_faces(image,cards,lambda crops:self.cache.predict(crops,templates))
        if not players:
            self.previous=Reading(view,(w,h),cards,None,'人数未确认 · 暂停建议','请显示完整点数区',stamp)
            return self.previous
        if (cards and cards[0]['low'] and cards[0]['name']=='5z'
                and not (self.network and self.network.states)):
            # 低置信度的白色区域可能是残留界面，未核实前不把它当作白板参与出牌。
            cards[0]['uncertain_face']=True
            self.previous=Reading(view,(w,h),cards,None,'首张牌待核对 · 暂停建议','手牌未确认',stamp,
                                  players,source='视觉 · 首张待核对',round_id=self.memory.round)
            return self.previous
        names=parse(''.join(c['name'] for c in cards),players)
        dialog=has_dialog(rgb)
        if not dialog and (self.observing or (self.network and self.network.version and self.network.mode=='replay')):
            self.observe_hand(names)
        upper=top_side(rgb,players)
        options=not dialog and option_pair(rgb)
        call=call_prompt(rgb) if options and len(names)%3==1 else ''
        if self.network and self.network.states and not dialog:
            # 实时数据已有完整牌河，只核对画面中的手牌和操作位置。牌谱另需用画面定位时间点。
            if self.network.mode=='live':
                pos=self.network.states[0]
                if Counter(pos.names)==Counter(names) and pos.players==players:
                    obs=Reading(view,(w,h),cards,None,'等待摸牌','仅手动标注',stamp,players,
                                show_river=self.show_river,call=call,check_reach=7 in pos.options and options,upper=upper)
                    result=self.network.apply(obs)
                    if self.auto and result.netid:
                        from network_auto import prepare
                        result=prepare(result,rgb,clear,has_timer(rgb))
                    if result.netid:
                        from overlay_hints import menu_hints
                        result.hints=menu_hints(result,rgb,bool(result.menu))
                        self.previous=result
                        return result
                if self.network.decisions:
                    # 网络已给出建议。动画中的残缺手牌不应另算牌效或触发视觉回退。
                    raise ValueError('等待定位当前手牌')
        river=()
        indicators=[]
        threats=()
        board_stamp=None
        river_note='牌河未确认 · 仅按手牌计算'
        pending=False
        if not dialog and (clear or upper):
            board_stamp=river_stamp(frame,view)
            river,indicators=self.river.read(rgb,players,names)
            declared=tuple(upper if upper and s=='across' else s for s in sticks(rgb))
            river=self.memory.update(rgb,players,names,river,indicators,declared)
            threats=self.memory.threats
            pending=self.memory.uncertain
            total=Counter(m.seat for m in river)
            river_note='弃牌  '+'  '.join(s+str(total[k]) for k,s in SEATS.items() if players==4 or k!='across')
            if indicators:
                river_note+=' · 宝牌'+''.join(label(hand.dora_of(t,players)) for t in indicators)
        moves=efficiency(names,[m.name for m in river]+indicators,players)
        evidence={} if self.trace else None
        moves,reason=rank_discards(moves,names,river,indicators,players,threats,trace=evidence)
        from defense import visual_defense
        defense=visual_defense(names,river,threats,indicators,players)
        if (self.dynamic and not self.auto and moves and moves[0][0] and not options and not pending and not dialog
                and not any(c['low'] for c in cards) and threats and 'own' not in threats):
            selected=defense.discard(names,[m[0] for m in moves],moves[0][0])
            if selected!=moves[0][0]:
                if evidence is not None:
                    evidence['防守改选']=selected
                moves.sort(key=lambda m:m[0]!=selected)
                reason=defense.risks[selected].reason
        kita=kita_button(rgb) if players==3 else None
        if kita:
            options=False
        extract=players==3 and suggest_kita(names,moves,[m.name for m in river]+indicators)
        button=kita if extract else None
        target=None
        if moves:
            tile,depth,n,_=moves[0]
            if tile:
                target=max(i for i,c in enumerate(names) if c==tile)
            advice=('打 '+label(tile) if tile else '等待摸牌')+f' · {depth}向听 · 最多{n}张'
            if reason:
                advice+=' · '+reason
        else:
            advice='牌形已完成，请核对和牌'
        if extract:
            target=None
            advice='建议拔北 · 等待补牌' if button else '可考虑拔北 · 等待按钮'
            if river:
                n=next(count for tile,_,count,_ in moves if tile=='4z')
                advice+=f' · 最多 {n} 张'
        skip=False
        check_reach=bool(options and len(names)==14 and moves and moves[0][1]==0)
        if call:
            target=button=None
            offer=offered_tile(rgb,call,names,river)
            if evidence is not None:
                evidence['可鸣来牌']=offer
            advice,skip=call_advice(call,offer,names,moves,players,threats)
        elif check_reach:
            advice='请确认立直 · 打'+label(moves[0][0])+'听牌 · 最多'+str(moves[0][2])+'张'
        elif options:
            target=button=None
            advice='发现操作选项 · 请手动确认'
        advice=mode_name(players)+('（手动）' if self.manual else '')+'  ·  '+advice
        if evidence is not None:
            evidence['识别状态']=('操作菜单' if options else '独立摸牌' if cards[-1]['drawn'] else '手牌')
            if moves and moves[0][0] is None:
                evidence['当前向听']=moves[0][1]
                evidence['进张上限']=moves[0][2]
                evidence['进张']=moves[0][3]
        light=[np.percentile(rgb[t:v,l:u],85) for l,t,u,v in (c['quad'] for c in cards)]
        checks=[
            (not dialog,'检测到弹窗，暂停操作'),
            (not call,'请手动选择'+call+'或跳过'),
            (not options,'请手动确认操作按钮'),
            (not pending,'正在复核牌河'),
            (not moves or moves[0][2]>0,'有效进张已用尽，请人工判断'),
            (clear or self.manual is not None,'点数区被遮挡'),
            (not extract or button is not None,'未确认拔北按钮'),
            (not kita or button is not None,'请手动确认是否保留北'),
            (target is not None or button is not None,'等待摸牌或和牌'),
            (min(light)>=180,'画面变暗或手牌受限，请手动处理'),
            (cards[-1]['drawn'],'未确认独立摸牌'),
            (basic_room(rgb,players),'未确认电脑席位'),
            (has_timer(rgb),'未确认出牌倒计时'),
            (not any(c['low'] for c in cards),'有橙框，请人工核对'),
            (all(0<=c['quad'][0]<c['quad'][2]<=1920 for c in cards),'手牌超出画面')]
        blocked=next((reason for ok,reason in checks if not ok),'')
        self.previous=Reading(view,(w,h),cards,target,advice,blocked,stamp,players,button,dialog,
                              river,board_stamp,river_note,self.show_river,call,skip,
                              self.memory.round,threats,tuple(indicators),check_reach,upper=upper,evidence=evidence,log_epoch=self.log_epoch,
                              risks=tuple(defense.risks[t] for t in names) if river and not pending else (),
                              strategy=defense.line(self.dynamic and not self.auto) if river and not pending else '牌河未确认 · 暂不评估风险')
        if self.network:
            self.previous=self.network.apply(self.previous)
        from overlay_hints import menu_hints
        self.previous.hints=menu_hints(self.previous,rgb,options or bool(kita))
        return self.previous


def still_valid(frame,reading,manual=None):
    # 点击前重新检查最新画面中的人数、按钮与倒计时，避免弹窗消失后点到桌面。
    try:
        view=viewport(frame)
    except ValueError:
        return False
    if reading.blocked or view!=reading.view:
        return False
    stamp=fingerprint(frame,view)
    # 操作栏出现后，倒计时会侵入底部指纹。网络模式单独核对每张手牌和按钮。
    if not (same_hand(reading,stamp) if reading.plan else matches(stamp,reading.stamp)):
        return False
    if not river_matches(frame,reading):
        return False
    l,t,r,b=view
    rgb=cv2.cvtColor(cv2.resize(frame[t:b,l:r],(1920,1080)),cv2.COLOR_BGR2RGB)
    players,clear=detect_mode(rgb)
    if players and players!=reading.players:
        return False
    if not clear and manual!=reading.players:
        return False
    if has_dialog(rgb) or not has_timer(rgb):
        return False
    if reading.netid:
        from network_auto import valid_button
        return clear and valid_button(rgb,reading)
    if not basic_room(rgb,reading.players) or (option_pair(rgb) and not reading.button):
        return False
    return reading.players==4 or kita_button(rgb)==reading.button


class TurnGate:
    """同一手最多点一次。丢帧或识别失败都不能解除已点击状态。"""
    def __init__(self,lo,hi):
        self.lo,self.hi=lo,hi
        self.sent=False
        self.players=None
        self.failure=''
        self.confirmed=''
        self.reset()

    def reset(self):
        self.pending=None
        self.observed=None

    def check(self,now):
        if self.sent and now>=self.deadline and not self.failure:
            self.failure='未能确认'+self.action+'的结果，已停止，请核对牌桌'
        return self.failure

    def _receipt(self,reading,names):
        # 牌会重新排序，用含赤牌的牌张计数核对。动画、模糊或遮挡会打断连续确认。
        current=Counter(names)
        before=self.before
        rest=before-Counter([self.tile])
        idle=len(names)==before.total()-1 and not reading.cards[-1]['drawn']
        if idle:
            if current==rest and self.kita:
                return None
            return current==rest
        if (self.kita and len(names)==before.total() and reading.cards[-1]['drawn']
                and current['4z']<before['4z']):
            # 只接受北被移走且其余牌都还在的补牌。同样补到北时无法可靠区分原画面。
            return rest<=current
        return None

    def advance(self,reading,now):
        if self.check(now):
            return False
        if reading.players and self.players and reading.players!=self.players:
            self.failure='对局人数发生变化，自动操作已停止，请重新确认房间'
            return False
        self.players=self.players or reading.players
        if (not reading.players or reading.dialog or not reading.cards
                or any(c.get('low') for c in reading.cards)):
            self.reset()
            return False
        names=tuple(c['name'] for c in reading.cards)
        if self.sent:
            result=self._receipt(reading,names)
            if result is None:
                self.reset()
                return False
            key=(names,result)
            if self.observed!=key:
                self.observed=key
                return False
            if not result:
                lost=list((self.before-Counter(names)).elements())
                actual='，实际少了'+label(lost[0]) if len(lost)==1 else ''
                self.failure='预期'+self.action+actual+'，手牌不符，已停止'
                return False
            self.sent=False
            self.confirmed='已核对'+self.action
            self.reset()
        if reading.blocked or (reading.target is None and not reading.button):
            self.pending=None
            return False
        key=(reading.players,reading.round_id,reading.netid,reading.view,reading.size,reading.target,reading.button,reading.river,reading.indicators,
             tuple((c['name'],tuple(c['quad'])) for c in reading.cards))
        if self.pending!=key:
            self.pending=key
            self.until=now+random.randint(self.lo,self.hi)/1000
            return False
        if now<self.until:
            return False
        self.before=Counter(names)
        self.kita=bool(reading.button)
        self.tile='4z' if self.kita else names[reading.target]
        self.action='拔北' if self.kita else '打'+label(self.tile)
        self.deadline=now+10
        self.sent=True
        self.pending=None
        return True
