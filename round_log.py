"""按局保存本家可见信息与当时的决策依据。写盘线程不持有窗口帧。"""
from datetime import datetime
import json
from pathlib import Path
from queue import Queue,Full,Empty
import re
from threading import Thread
from uuid import uuid4

from engine import code,describe,unique
from network_round import positions,bot_seat,live_seat,settlement
from table_read import SEATS


def timestamp():
    return datetime.now().astimezone().isoformat(timespec='milliseconds')


def side_names(players):
    return ['自己','下家','上家'] if players==3 else ['自己','下家','对家','上家']


def risks(names,values):
    return {t:dict(等级=r.level,分数=r.score,依据=r.reason) for t,r in zip(names,values)}


def target(obs):
    return obs.cards[obs.target]['name'] if obs.target is not None else None


def public_state(pos):
    # 只取重建后的公开区域。不能写入扩展原始消息、其他玩家摸牌或牌谱中的其他家起手。
    sides=[SEATS[pos.side(i)] for i in range(pos.players)]
    scores=list(pos.events[0]['scores'])
    for event in pos.events:
        if event['type']=='reach_accepted':
            scores[event['actor']]-=1000
    return dict(局名=pos.title,人数=pos.players,步骤=pos.step,本家座位=pos.seat,动作=pos.last,
                手牌=pos.names,摸牌=pos.drawn,宝牌指示=pos.doras,点数=dict(zip(sides,scores)),
                牌河=dict(zip(sides,pos.rivers)),副露=dict(zip(sides,pos.melds)),
                立直=[sides[i] for i in pos.riichi],可选动作=pos.options)


class RoundLog:
    def __init__(self,folder,enabled=True):
        self.folder=Path(folder)
        self.enabled=enabled
        self.error=''
        self.files={}
        self.steps={}
        self.last={}
        # 加速回放会在一次磁盘调度内涌入整局的牌桌及建议。扩大有界缓冲，保持实时端等待上限。
        self.queue=Queue(maxsize=1536)
        self.handles={}
        self.session=uuid4().hex[:8]
        self.resume_file=self.folder/'seat-activity.json'
        self.last_activity=None
        if enabled:
            try:
                data=json.loads(self.resume_file.read_text('utf8'))
                if isinstance(data,dict) and data.get('idle'):
                    self.last_activity=data
            except (OSError,ValueError,RecursionError):
                pass
        self.thread=Thread(target=self._write_loop,daemon=True,name='round-log')
        self.thread.start()

    def close(self):
        if self.thread.is_alive():
            self.enabled=False
            self.queue.put(None)
            self.thread.join()

    def _send(self,key,kind,row):
        if not self.enabled:
            return
        try:
            # 只有加速回放把队列填满时才让写线程优先消化，磁盘异常不能无限拖住识别。
            self.queue.put((timestamp(),key,kind,row),timeout=.008)
        except Full:
            self.error='日志积压，部分事件未记录'

    def network(self,key,record):
        if record['mode']=='live':
            self._send(('网络',key),'网络更新',record)

    def save_activity(self,checkpoint):
        # F8 停启共用内存。开了本地日志时，进程重启也可接回同一页面的相邻小局。
        self.last_activity=checkpoint
        self._send(None,'座位续接',checkpoint)

    def lifecycle(self,stream,event,reason):
        self._send(('运行',stream.log_id),event,dict(原因=reason,自动=stream.auto,网络=bool(stream.feed)))

    def _history(self,at,key,record):
        actions=record['actions']
        previous=self.steps.get(key,-1)
        if previous>=len(actions)-1:
            return
        try:
            seat=bot_seat(record.get('room'),len(actions[0]['scores']))
            if seat is None:
                seat=live_seat(actions)
        except (ValueError,KeyError,TypeError,IndexError):
            # 座位尚不明确，下一次完整的累积记录到来时再补齐。
            return
        for pos in positions(actions,seat,record['serial']):
            if pos.step<=previous:
                continue
            state=public_state(pos)
            action=actions[pos.step]
            activity=record.get('_activity')
            if activity and activity.history[pos.step]:
                state['疑似挂机']=[SEATS[pos.side(i)] for i in sorted(activity.history[pos.step])]
            if activity and pos.step==0 and activity.history[0]:
                state['沿用上局挂机']=state['疑似挂机']
            if pos.step==0:
                room=record.get('room') or {}
                bots=room.get('bots')
                if isinstance(bots,list) and len(bots)==pos.players and all(type(v) is bool for v in bots):
                    state['电脑座位']=[i for i,v in enumerate(bots) if v]
                if room.get('ai') is True:
                    state['纯人机']=True
            gap=record.get('_gaps',{}).get(pos.step-1)
            if gap is not None and pos.last=='DealTile':
                state['上次弃牌到摸牌毫秒']=gap
            if pos.last=='DealTile':
                state['计时版本']=1
            if 7 in pos.options:
                from network_auto import combinations
                state['立直组合']=combinations(action,seat,7)
            if 'actor' in action:
                state['动作方']=SEATS[pos.side(action['actor'])]
            if pos.last=='DiscardTile':
                state['弃牌']=action['tile']
                state['摸切']=bool(action.get('drawn'))
                state['弃牌方式']=pos.cuts[-1][1] or '未知'
                state['摸牌到弃牌毫秒']=record.get('_draw_ms',{}).get(pos.step)
            state['补录']=pos.step<len(actions)-1
            self._save(at,key,'牌桌',state)
            self.steps[key]=pos.step
        if actions[-1]['name']=='End':
            self._save(at,key,'结算',dict(步骤=len(actions)-1,结果=settlement(record),
                                        终局点数=actions[-1].get('scores',[])))
            self.steps[key]=len(actions)-1

    def _save(self,at,key,kind,row):
        if kind in ('建议','暂停','未显示','定位未更新') and self.last.get(key)==(kind,row):
            return
        if key not in self.files:
            self.folder.mkdir(parents=True,exist_ok=True)
            prefix=at[:19].replace(':','').replace('T','_')
            title=re.sub(r'[^东南西北0-9局本场视觉第]','',row.get('局名',''))[:18]
            self.files[key]=self.folder/f'{prefix}_{key[0]}_{title}_{self.session}_{len(self.files)+1:04d}.jsonl'
        line=json.dumps(dict(版本=1,时间=at,事件=kind,**row),ensure_ascii=False,allow_nan=False,separators=(',',':'))
        # 同一局密集回放时复用句柄，按行刷新，空闲后释放，以便用户直接打开或移动日志。
        if key not in self.handles:
            if len(self.handles)>=4:
                self.handles.pop(next(iter(self.handles))).close()
            self.handles[key]=self.files[key].open('a',encoding='utf8',buffering=1)
        self.handles[key].write(line+'\n')
        if kind in ('建议','暂停','未显示','定位未更新'):
            self.last[key]=(kind,row)

    def _release(self):
        while self.handles:
            try:
                self.handles.popitem()[1].close()
            except OSError:
                self.error='日志保存失败，请检查磁盘空间'

    def _write_loop(self):
        while True:
            try:
                item=self.queue.get(timeout=1 if self.handles else None)
            except Empty:
                self._release()
                continue
            if item is None:
                self._release()
                return
            at,key,kind,row=item
            try:
                if kind=='座位续接':
                    if row:
                        self.folder.mkdir(parents=True,exist_ok=True)
                        tmp=self.resume_file.with_suffix('.tmp')
                        tmp.write_text(json.dumps(row),'utf8')
                        tmp.replace(self.resume_file)
                    else:
                        self.resume_file.unlink(missing_ok=True)
                elif kind=='网络更新':
                    self._history(at,key,row)
                else:
                    self._save(at,key,kind,row)
            except OSError:
                self._release()
                self.error='日志写入失败，请检查文件夹权限和可用空间'
            except Exception as exc:
                self.error='部分牌局日志不完整 · '+type(exc).__name__

    def view(self,stream,obs,shown,note,kind='建议',delay=None):
        if not self.enabled:
            return
        try:
            key=('视觉',stream.log_id,obs.log_epoch,obs.players,obs.round_id)
            watch=obs.source.startswith('观战')
            if watch:
                key=('观战',*key[1:])
            step=None
            title=f'视觉第{obs.round_id}局'
            if obs.netid:
                (origin,_),group,step,seat=obs.netid
                key=('牌谱',origin,group,seat) if obs.source.startswith('牌谱') else ('网络',origin)
                title=obs.river_note.split(' · ')[0].split('（自风')[0]
            elif obs.log_origin:
                key=('网络',obs.log_origin)
                title='等待对齐'
            names=[c['name'] for c in obs.cards]
            rivers={s:[] for s in side_names(obs.players)}
            for m in obs.river:
                rivers.setdefault(SEATS[m.seat],[]).append(m.name)
            row=dict(局名=title,人数=obs.players,步骤=step,来源=obs.source or '视觉',
                     模式='只读' if watch or obs.source.startswith('牌谱') else '自动' if stream.auto else '手动',动态攻守=stream.dynamic,
                     手牌=names,摸牌=next((c['name'] for c in obs.cards if c.get('drawn')),None),
                     待核对=[i+1 for i,c in enumerate(obs.cards) if c.get('low') and i not in obs.verified],
                     牌河=rivers,宝牌指示=obs.indicators,威胁=obs.threats,风险=risks(names,obs.risks),
                     策略=obs.strategy,建议=obs.advice,建议弃牌=target(obs),依据=obs.evidence or {},
                     识别按钮=[h.text for h in obs.hints],
                     操作计划=obs.plan.title if obs.plan else None,状态=note,
                     执行候选=shown.plan.title if shown and shown.plan and not shown.blocked else None,
                     操作阶段=shown.plan.phase if shown and shown.plan else None,
                     吃牌组合=obs.plan.groups if obs.plan and obs.plan.op==2 else (),
                     选用手牌=obs.plan.consumed if obs.plan else (),
                     浮层提示=shown.advice if shown else None,浮层弃牌=target(shown) if shown else None,
                     浮层策略=shown.strategy if shown else None,
                     浮层响应提示=shown.response_note if shown else None,
                     按钮标注=[h.text for h in shown.hints] if shown else [],
                     高亮建议=[h.text for h in shown.hints if h.best] if shown else [],
                     手牌框数=len(shown.cards) if shown else 0,立直选牌=obs.reach_tile,
                     浮层步骤=shown.netid[2] if shown and shown.netid else None)
            if step==0 and obs.netid:
                row.update(浮层牌序=[c['name'] for c in shown.cards] if shown else [],
                           浮层目标序号=shown.target+1 if shown and shown.target is not None else None)
            if getattr(stream,'marks_hidden',False):
                row.update(标注隐藏=True,浮层提示=None,浮层弃牌=None,浮层步骤=None,浮层策略=None,
                           浮层响应提示=None,按钮标注=[],高亮建议=[],手牌框数=0)
                if '浮层牌序' in row:
                    row.update(浮层牌序=[],浮层目标序号=None)
            if shown and (shown.advice!=obs.advice or shown.hints!=obs.hints):
                row['浮层依据']=shown.evidence or {}
            if delay is not None:
                row['决策到提示毫秒']=delay
            if kind=='未显示' and getattr(stream,'decisions',None) and obs.netid:
                kind='定位未更新'
            self._send(key,kind,row)
        except Exception as exc:
            self.error='提示日志不完整 · '+type(exc).__name__

    def practice(self,table):
        if not self.enabled:
            return None
        try:
            game=table.game
            env=game.env
            start=next(i for i in range(len(game.log)-1,-1,-1) if game.log[i]['type']=='start_kyoku')
            event=game.log[start]
            key=('练习',table.log_id,start)
            sides=side_names(game.players)
            names=[code(t) for t in env.hands[0]]
            defense=table.board.defense
            choices=game.choices.get(0,[])
            original=game.original or choices
            draw=game.obs[0].drawn_tile if 0 in game.obs else None
            wind=dict(E='东',S='南',W='西',N='北').get(event['bakaze'],event['bakaze'])
            row=dict(局名=wind+str(event['kyoku'])+'局',本场=event.get('honba',0),
                     人数=game.players,步骤=len(game.history),模式=table.mode.currentText(),
                     手牌=names,摸牌=code(draw) if draw is not None else None,宝牌指示=list(map(code,env.dora_indicators)),
                     牌河={s:list(map(code,env.discards[i])) for i,s in enumerate(sides)},
                     副露={s:[list(map(code,m.tiles)) for m in env.melds[i]] for i,s in enumerate(sides)},
                     点数=dict(zip(sides,env.scores())),立直=[s for i,s in enumerate(sides) if env.riichi_declared[i]],
                     模型首选=describe(original[0][0]) if original else None,
                     候选分数=[(describe(a),v) for a,v in unique(original)],
                     建议=describe(choices[0][0]) if choices else None,
                     动态攻守=table.board.dynamic,策略=defense.line(table.board.dynamic) if defense else '',
                     风险=risks(names,[defense.risks[t] for t in names]) if defense else {},
                     依据='按合法动作分数排序，唯一动作不打分。最终建议含所选牌风及攻守调整。')
            if getattr(table,'round_plan',None):
                row['本局目标']=table.round_plan
            if getattr(table,'study_action',None):
                row['自家基础牌风']=table.study_action
            if game.players==3:
                row['拔北']={s:len(env.kita_tiles[i]) for i,s in enumerate(sides)}
            self._send(key,'练习',row)
            return key
        except Exception as exc:
            self.error='练习日志不完整 · '+type(exc).__name__

    def played(self,key,game,action):
        if not key or not self.enabled:
            return
        try:
            if action is not None:
                self._send(key,'实际操作',dict(步骤=len(game.history)-1,操作=describe(action)))
            if game.env.done() or any(e['type']=='start_kyoku' for e in game.log[key[-1]+1:]):
                for e in game.log[key[-1]+1:]:
                    if e['type']=='start_kyoku':
                        break
                    if e['type'] in ('hora','ryukyoku'):
                        self._send(key,'结算',dict(结果=e['type'],和牌方=e.get('actor'),来源座位=e.get('target'),
                                                  点数变化=e.get('deltas',[])[:game.players]))
        except Exception as exc:
            self.error='练习结算日志不完整 · '+type(exc).__name__
