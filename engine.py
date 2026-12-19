"""三人、四人日麻练习桌。所有动作只提交给本进程内的 RiichiEnv。"""
import json
import random
from functools import lru_cache
from pathlib import Path

import onnxruntime as ort
from riichienv import RiichiEnv, ActionType as Act
import libriichi
PlayerState = libriichi.state.PlayerState

ROOT = Path(__file__).resolve().parent
TILES = [f'{i}{s}' for s in 'mpsz' for i in range(1, 8 if s == 'z' else 10)] + ['0m','0p','0s']
WINDS = '东南西北'
NAMES = ['自家', '下家', '对家', '上家']
ACTIONS = {'dahai':'打', 'reach':'立直', 'chi':'吃', 'pon':'碰', 'daiminkan':'明杠',
           'ankan':'暗杠','kakan':'加杠','hora':'和牌','ryukyoku':'九种九牌','none':'过',
           'tsumo':'自摸','ron':'荣和','kita':'拔北'}

def code(t):
    return TILES[34 + (t-16)//36] if t in (16,52,88) else TILES[t//4]

def normal(c):
    return c.replace('0','5')

def index(c):
    return TILES.index(normal(c))

def from_mjai(s):
    if s in 'ESWNPFC':
        return str('ESWNPFC'.index(s)+1)+'z'
    return '0'+s[1] if s.endswith('r') else s

def label(c):
    if not c or c=='?':
        return '?'
    return '东南西北白发中'[int(c[0])-1] if c[1]=='z' else ('赤五' if c[0]=='0' else c[0]) + dict(m='万',p='筒',s='索')[c[1]]

def describe(a):
    if a.action_type==Act.Kita:
        return '拔北'
    if a.action_type==Act.Tsumo:
        return '自摸'
    if a.action_type==Act.Ron:
        return '荣和'
    d=json.loads(a.to_mjai())
    tiles=[from_mjai(t) for t in d.get('consumed',[])]
    if d.get('pai') and (not tiles or d['type']=='chi'):
        tiles.append(from_mjai(d['pai']))
    return ACTIONS[d['type']]+' '+' '.join(map(label,sorted(tiles,key=index)))

def action_id(a,players=4):
    k=a.action_type
    if k==Act.Discard:
        return TILES.index(code(a.tile))
    if players==3:
        return {Act.Riichi:37,Act.Pon:38,Act.Ankan:39,Act.Kakan:39,Act.Daiminkan:39,
                Act.Kita:40,Act.Ron:41,Act.Tsumo:41,Act.KyushuKyuhai:42,Act.Pass:43}[k]
    if k==Act.Chi:
        d=json.loads(a.to_mjai())
        called=index(from_mjai(d['pai']))
        return 38+sum(index(from_mjai(t)) < called for t in d['consumed'])
    return {Act.Riichi:37,Act.Pon:41,Act.Ankan:42,Act.Kakan:42,Act.Daiminkan:42,
            Act.Ron:43,Act.Tsumo:43,Act.KyushuKyuhai:44,Act.Pass:45}[k]

@lru_cache(maxsize=3)
def session(name):
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=1 if name=='Mortal-3p' else 4
    opts.inter_op_num_threads=1
    return ort.InferenceSession(str(ROOT/'assets'/name/'model.onnx'),sess_options=opts,
                                providers=['CPUExecutionProvider'])

def visible(event,seat):
    if event['type']=='start_kyoku':
        return dict(event,tehais=[t if i==seat else ['?']*13 for i,t in enumerate(event['tehais'])])
    if event['type']=='tsumo' and event['actor']!=seat:
        return dict(event,pai='?')
    return event

def ranked(state,obs,players=4):
    legal=obs.legal_actions()
    if len(legal)==1:
        return [(legal[0],None)]
    features,mask=state.encode_obs(4,False)
    if players==3:
        q=session('Mortal-3p').run(None,{'obs':features[None]})[0][0]
    else:
        q=session('Mortal-S42-onnx').run(None,{'obs':features[None],'mask':mask[None]})[0][0]
    result=[]
    for a in legal:
        i=action_id(a,players)
        if mask[i]:
            result.append((a,float(q[i])))
    if not result:
        raise ValueError('对局引擎和模型的合法动作不一致，已暂停。')
    # 同牌优先摸切，吃碰有赤五时优先保留其得点价值。
    return sorted(result,key=lambda p:(p[1],p[0].tile==obs.drawn_tile,
                   sum(t in (16,52,88) for t in p[0].consume_tiles)),reverse=True)

def unique(ranking):
    seen=set()
    for a,q in ranking:
        name=describe(a)
        if name not in seen:
            seen.add(name)
            yield a,q

def sanma_ranked(obs,kita):
    """三人规则下只比较当前座位合法动作，不把三人事件塞进四人的编码器。"""
    from analysis_board import efficiency,suggest_kita
    from hand import dora_of
    actions=obs.legal_actions()
    if len(actions)<=1:
        return [(a,None) for a in actions]
    own=[code(t) for t in obs.hand]
    # 同一张被鸣走的牌可能同时出现在舍牌和副露中，按实体编号去重。
    seen=set(obs.dora_indicators)
    for pile in [*obs.discards,*kita]:
        seen.update(pile)
    for melds in obs.melds:
        for m in melds:
            seen.update(m.tiles)
    seen.difference_update(obs.hand)
    discarding=any(a.action_type==Act.Discard for a in actions)
    options=efficiency(own,[code(t) for t in seen],3) if discarding else []
    from sanma_model import sanma_values
    discards={t:(s,n) for t,s,n,_ in options}
    extract=suggest_kita(own,options,[code(t) for t in seen])
    bonus=[dora_of(code(t),3) for t in obs.dora_indicators]
    threats=[{normal(code(t)) for t in obs.discards[i]} for i,r in enumerate(obs.riichi_declared)
             if i!=obs.player_id and r]
    future=sanma_values(own,[code(t) for t in seen],options,bonus,threats)
    from sanma_policy import adjust,yakuhai,chasing
    wind=(obs.player_id-obs.oya)%3
    roles=yakuhai(str(1+wind)+'z',str(1+obs.round_wind)+'z')
    adjust(own,[code(t) for t in seen],options,future,roles,
           chasing(list(obs.scores),obs.player_id),threats,{},dora=bonus,
           melds=[list(map(code,m.tiles)) for m in obs.melds[obs.player_id]])
    def value(a):
        k=a.action_type
        if k in (Act.Tsumo,Act.Ron):
            return 5000
        if k==Act.Kita:
            return 4000 if extract else -2000
        if k==Act.Riichi:
            return 3500
        if k==Act.Discard:
            t=code(a.tile)
            s,n=discards.get(t,(8,0))
            safe=sum(normal(t) in pile for pile in threats)
            return (1000-150*s+n+future.get(t,0)-6*(t[0]=='0')-5*bonus.count(normal(t))
                    +safe*(165 if s>=2 else 8)+.1*(a.tile==obs.drawn_tile))
        if k==Act.Pon:
            # 只主动碰有役牌，避免开门后无役。
            return 40 if a.tile is not None and a.tile//4 in (27+wind,27+obs.round_wind,31,32,33) else -1
        if k in (Act.Ankan,Act.Kakan) and not threats:
            return 1150
        return 0 if k==Act.Pass else -10
    return sorted(((a,value(a)) for a in actions),key=lambda v:v[1],reverse=True)

class Game:
    def __init__(self,seed=None,mode=0):
        if mode not in range(6):
            raise ValueError('无效的对局模式')
        self.seed=seed if seed is not None else random.randrange(1<<31)
        self.mode=mode
        self.env=RiichiEnv(game_mode=mode,validate_actions=True)
        self.obs=self.env.reset(seed=self.seed)
        self.players=self.env.num_players
        self.names=NAMES if self.players==4 else ['自家','下家','上家']
        self.states=[PlayerState(i) for i in range(4)] if self.players==4 else []
        self.sanma_states={}
        self.sanma_fallback=''
        self.cursor=0
        self.history=[]
        self.refresh()

    def refresh(self):
        self.log=self.env.mjai_log
        self.choices={}
        self.original=None
        if self.env.done():
            return
        if self.players==3:
            try:
                from libriichi3p.state import PlayerState as SanmaState
                for i,o in self.obs.items():
                    # 每个座位只消费自己的可见增量。引擎与编码器对拔北的事件名不同。
                    for text in o.new_events():
                        kind=json.loads(text)['type']
                        if kind in ('start_game','hora','ryukyoku','end_kyoku','end_game'):
                            continue
                        if kind=='start_kyoku':
                            self.sanma_states[i]=SanmaState(i)
                            self.sanma_fallback=''
                        self.sanma_states[i].update(text.replace('"kita"','"nukidora"'))
                    self.choices[i]=ranked(self.sanma_states[i],o,3)
            except BaseException as exc:
                if not isinstance(exc,Exception) and type(exc).__name__!='PanicException':
                    raise
                self.sanma_states.clear()
                self.sanma_fallback=type(exc).__name__
                self.choices={i:sanma_ranked(o,self.env.kita_tiles) for i,o in self.obs.items()}
            return
        # 只让每家的编码器看到自己手里的牌和公开事件。
        for event in self.log[self.cursor:]:
            if event['type'] in ('hora','ryukyoku','end_kyoku','end_game'):
                continue
            if event['type']=='start_kyoku':
                self.states=[PlayerState(i) for i in range(4)]
            for i,s in enumerate(self.states):
                s.update(json.dumps(visible(event,i)))
        self.cursor=len(self.log)
        self.choices={i:ranked(self.states[i],o) for i,o in self.obs.items()}

    def personalize(self,profile=None):
        if 0 not in self.choices:
            return
        if self.original is None:
            self.original=self.choices[0]
        self.choices[0]=profile.order(self.obs[0],self.original) if profile else self.original

    def play(self,manual=None,casual=0,rng=random,own_casual=None):
        if self.env.done():
            return
        moves={}
        for seat,options in self.choices.items():
            a=options[0][0]
            rate=own_casual if seat==0 and own_casual is not None else casual
            if seat==0 and manual is not None:
                a=manual
            elif rate and a.action_type==Act.Discard and rng.random()<rate:
                # 练习难度只在合法弃牌之间变化，不跳过和牌，也不改写规则。
                discards=[b for b,_ in unique(options) if b.action_type==Act.Discard]
                if len(discards)>1:
                    a=rng.choice(discards[1:3])
            moves[seat]=a
        self.obs=self.env.step(moves)
        # 同名牌也要保留实体编号，否则重放会混淆手切和摸切。
        self.history.append({str(i):a.to_dict() for i,a in moves.items()})
        self.refresh()
        return moves.get(0)

    def save(self,path):
        Path(path).write_text(json.dumps(dict(seed=self.seed,mode=self.mode,history=self.history)),encoding='utf8')

    @classmethod
    def load(cls,path):
        data=json.loads(Path(path).read_text(encoding='utf8'))
        if data['mode'] not in range(6) or len(data['history'])>5000:
            raise ValueError('存档格式或局数不正确')
        g=cls(data['seed'],data['mode'])
        # 逐手重放合法动作，不反序列化外部对象。重放完再统一编码。
        for entry in data['history']:
            if set(entry)!=set(map(str,g.obs)) or g.env.done():
                raise ValueError('存档座次不一致')
            moves={}
            for i,o in g.obs.items():
                match=next((a for a in o.legal_actions() if a.to_dict()==entry[str(i)]),None)
                if match is None:
                    raise ValueError('存档动作不合法')
                moves[i]=match
            g.obs=g.env.step(moves)
            g.history.append(entry)
        g.refresh()
        return g

