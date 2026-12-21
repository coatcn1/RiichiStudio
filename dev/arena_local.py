"""固定种子轮换所有座次，只在 RiichiEnv 内运行，不连接牌桌。"""
import argparse
from collections import Counter
from pathlib import Path
import json,sys,time
import numpy as np
from concurrent.futures import ProcessPoolExecutor

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import libriichi3p
from engine import RiichiEnv,Act,PlayerState,action_id,from_mjai,code,ROOT,ort,sanma_ranked
from practice_match import order,situation


def hybrid_plan(board,o,actions):
    """把三麻引擎的合法选项转换为窗口助手使用的内存局面，不启动采集或任何输入。"""
    from dataclasses import replace
    from network_session import NetworkSession
    from table_feed import Feed
    i=o.player_id
    if i in board.reach:
        chosen=board.reach.pop(i)
        return next(a for a in actions if a.action_type==Act.Discard and code(a.tile)==chosen)
    events=tuple(dict(e,type='nukidora') if e['type']=='kita' else e for e in board.events[i])
    pos,_,_=situation(o,board.env.kita_tiles,events,6)
    hand=list(o.hand)
    drawn=None
    if o.drawn_tile in hand:
        hand.remove(o.drawn_tile)
        drawn=code(o.drawn_tile)
    mapping={Act.Discard:1,Act.Pass:0,Act.Pon:3,Act.Ankan:4,Act.Daiminkan:5,Act.Kakan:6,
             Act.Riichi:7,Act.Tsumo:8,Act.Ron:9,Act.KyushuKyuhai:10,Act.Kita:11}
    choices={}
    for a in actions:
        choices.setdefault(mapping[a.action_type],[]).append(a)
    types=tuple(sorted(k for k in choices if k))
    combinations=[]
    for k in types:
        if k==7:
            # 立直与弃牌是引擎的两个动作，只读取本家立直后合法弃牌，不向前模拟摸牌。
            follow=board.env.clone().step({i:choices[k][0]})[i]
            combinations.append([code(a.tile) for a in follow.legal_actions() if a.action_type==Act.Discard])
        elif k==1:
            combinations.append(list(set(pos.names)-{code(a.tile) for a in choices[k]}))
        else:
            combinations.append(['|'.join(map(code,a.consume_tiles)) for a in choices[k]])
    e=events[-1]
    last={'pon':'ChiPengGang','dahai':'DiscardTile'}.get(e['type'],'DealTile')
    pos=replace(pos,hand=tuple(map(code,hand)),drawn=drawn,last=last,events=events,options=types)
    act=dict(name=last,ops=[dict(seat=i,types=types,combinations=combinations)])
    if 'pai' in e:
        act['tile']=from_mjai(e['pai'])
    agent=NetworkSession(Feed(),dynamic=True,trace=True,match_strategy=True,
                         native_three=board.seats[i]=='native3')
    agent.mode='live'
    agent.record=dict(mode='live',room=dict(mode=12,players=3),actions=[act])
    agent.version=(('offline',i),board.steps)
    agent.states=[pos]
    answer=agent.decide()
    whole=answer.evidence.get('整场攻守',{})
    if '保一权重' in whole:
        board.stats[i]['leaderChoices']+=1
        board.stats[i]['leaderChanges']+=int('保一比较' in whole)
    if '三麻模型回退' in answer.evidence:
        board.stats[i]['fallback']+=1
    plan=answer.plan
    if not plan or plan.op not in choices:
        raise ValueError((board.seed,board.steps,plan,types))
    if plan.op==7:
        board.reach[i]=plan.tile
    if plan.op==1:
        return max((a for a in choices[1] if code(a.tile)==plan.tile),key=lambda a:a.tile==o.drawn_tile)
    return choices[plan.op][0]


class CPU:
    def __init__(self,n):
        options=ort.SessionOptions()
        options.intra_op_num_threads=1
        path=ROOT/'assets'/('Mortal-3p' if n==3 else 'Mortal-S42-onnx')/'model.onnx'
        self.model=ort.InferenceSession(str(path),options,providers=['CPUExecutionProvider'])
        self.n=n

    def __call__(self,jobs):
        if self.n==3:
            return [self.model.run(None,{'obs':x[None]})[0][0] for x,m in jobs]
        return self.model.run(None,{'obs':np.stack([x for x,m in jobs]),'mask':np.stack([m for x,m in jobs])})[0]


class Board:
    skip_inert=True

    def __init__(self,seed,n,seats):
        self.seed=seed
        self.n=n
        self.seats=seats
        self.env=RiichiEnv(game_mode=2 if n==4 else 5,validate_actions=True)
        self.obs=self.env.reset(seed=seed)
        self.states={}
        self.events={}
        self.stats=[Counter() for _ in seats]
        self.steps=0
        self.reach={}

    def prepare(self,work,jobs):
        self.moves={}
        self.style_base={}
        self.home_choice={}
        for i,o in self.obs.items():
            for text in o.new_events():
                e=json.loads(text)
                k=e['type']
                if k in ('start_game','hora','ryukyoku','end_kyoku','end_game'):
                    continue
                if k=='start_kyoku':
                    self.states[i]=(PlayerState if self.n==4 else libriichi3p.state.PlayerState)(i)
                    self.events[i]=[]
                self.events[i].append(e)
                self.states[i].update(text.replace('"kita"','"nukidora"'))
            actions=o.legal_actions()
            if self.seats[i] in ('hybrid','native3') and (len(actions)>1 or i in self.reach):
                self.moves[i]=hybrid_plan(self,o,actions)
                continue
            if len(actions)==1:
                self.moves[i]=actions[0]
                continue
            if self.seats[i]=='classic':
                self.moves[i]=sanma_ranked(o,self.env.kita_tiles)[0][0]
                continue
            x,mask=self.states[i].encode_obs(4,False)
            jobs.append((x,mask))
            work.append((self,i,o,actions,mask))

    def decide(self,i,o,actions,mask,q):
        name=self.seats[i]
        metrics=self.stats[i]
        scored=[(a,action_id(a,self.n)) for a in actions]
        ranking=[(a,float(q[j])) for a,j in scored if mask[j]]
        if not ranking:
            raise ValueError((self.seed,i,self.steps,self.events[i][-2:],np.flatnonzero(mask),[j for a,j in scored]))
        ranking.sort(key=lambda p:(p[1],p[0].tile==o.drawn_tile,
                     sum(t in (16,52,88) for t in p[0].consume_tiles)),reverse=True)
        first=ranking[0][0]
        metrics['moves']+=1
        if self.n==4 and name in ('home4','omit4_call','omit4_reach','omit4_safe','omit4_honor',
                                  'omit4_enter','omit4_skip'):
            from konten_practice import own_order
            # 自家四麻半庄与桌面默认动态攻守走同一套决策。非弃牌也要比较立直和吃碰。
            if i not in self.style_base:
                self.style_base[i]=order(o,self.env.kita_tiles,self.events[i],8,ranking,'lead')
            planned=self.style_base[i][0]
            # 同一步只计算一次完整自家选择。逐项对照仅在命中被取消的类别时恢复到攻守策略。
            if i not in self.home_choice:
                delta=Counter()
                picked=own_order(self.states[i],self.events[i],ranking,planned,delta)
                self.home_choice[i]=picked,delta
            result,delta=self.home_choice[i]
            cancel=name.startswith('omit4_') and bool(delta[name[6:]+'_changes'])
            if name in ('omit4_enter','omit4_skip') and delta['call_changes']:
                # 两条试验分支各撤掉一个方向。按该分支自身的轨迹计数，分叉后不再与原桌逐手对应。
                saved,chosen=planned[0][0].action_type,result[0][0].action_type
                if (saved==Act.Pass)==(chosen==Act.Pass):
                    raise ValueError('吃碰改选的两个方向未能区分')
                cancel=(saved==Act.Pass)==(name=='omit4_enter')
                move=chosen if saved==Act.Pass else saved
                if move not in (Act.Chi,Act.Pon):
                    raise ValueError('吃碰分支出现其他操作')
                if cancel:
                    metrics['withheldPon' if move==Act.Pon else 'withheldChi']+=1
            if cancel:
                metrics['withheld']+=1
                result=planned
            else:
                metrics.update(delta)
            metrics['change']+=int(first!=result[0][0])
            self.moves[i]=result[0][0]
            return
        if name in ('study0','study1','study2','case0','case1','case2') and self.n==4:
            from konten_practice import SEATS,reordered
            # 只在离线轮换实验中替换指定座位，其余三席和基线共用同一份原生排序。
            ranking=reordered(self.states[i],self.events[i],ranking,SEATS[int(name[-1])],metrics,
                              contextual=name.startswith('case'))
            metrics['change']+=int(first!=ranking[0][0])
            self.moves[i]=ranking[0][0]
            return
        if self.skip_inert and name in ('goal','guard','final','pace') and self.n==4:
            # 没有末两局的顺位调整，也没有立直或至少两副露时，四麻规则层不会改选。
            endgame=name!='guard' and o.round_wind*4+o.oya>=6
            threat=name!='goal' and (any(o.riichi_declared) or any(len(g)>=2 for g in o.melds))
            if first.action_type!=Act.Discard or not (endgame or threat):
                self.moves[i]=first
                return
        trace={}
        experiment=name in ('value4','cover4','personal4','rank4','blend4','place4')
        if (experiment or name in ('route','routewide','adapt','lead','dora')) and (first.action_type!=Act.Discard or len(ranking)==1):
            self.moves[i]=first
            return
        if name!='raw':
            if experiment:
                from offline_four_styles import select
                # 仅在同一模拟桌、同一决策、同一座位内复用基线；分叉后 prepare 会清空。
                if i not in self.style_base:
                    self.style_base[i]=order(o,self.env.kita_tiles,self.events[i],8,ranking,'lead')
                baseline,d,_=self.style_base[i]
                ranking=select(name,o,self.events[i],baseline,d,first,metrics)
            else:
                ranking,d,_=order(o,self.env.kita_tiles,self.events[i],2*self.n,ranking,name,trace=trace)
                if name=='lead':
                    self.style_base[i]=(ranking,d,'')
            if info:=trace.get('提前切宝牌'):
                metrics['earlyDora']+=1
                metrics['outsGain']+=info['新进张']-info['原进张']
                metrics['rank'+str(info['名次'])]+=1
            if trace.get('leader'):
                metrics['leaderChoices']+=1
                metrics['leaderChanges']+=int(trace['override'])
            if 'mode' in trace:
                metrics[trace['mode']]+=1
                if first!=ranking[0][0]:
                    metrics['改选'+trace['mode']]+=1
            if name=='limited' and first!=ranking[0][0] and d.stage<2:
                ranking=next(([r] for r in ranking if r[0]==first),ranking)
        if first!=ranking[0][0]:
            metrics['change']+=1
            if self.n==4:
                if d.stage:
                    metrics['defensive']+=1
                if o.round_wind==1:
                    metrics['south_change']+=1
                if d.depth==1:
                    metrics['one_change']+=1
                gap=float(q[action_id(first,self.n)])-ranking[0][1]
                metrics['gap_sum']+=round(gap,5)
                metrics['gap_large']+=int(gap>.75)
        self.moves[i]=ranking[0][0]

    def step(self):
        self.steps+=1
        if self.steps>3500:
            raise RuntimeError('超过完整对局步数上限')
        self.obs=self.env.step(self.moves)
        return self.env.done()

    def result(self):
        points=self.env.scores()
        ranks=self.env.ranks()
        assert sorted(ranks)==list(range(1,self.n+1))
        log=self.env.mjai_log
        hands=sum(e['type']=='start_kyoku' for e in log)
        payers=set()
        south=False
        leader=None
        for e in log:
            if e['type']=='start_kyoku':
                payers.clear()
                south=e['bakaze']=='S'
                if leader is None and south and e['kyoku']==self.n:
                    leader=max(range(self.n),key=lambda i:e['scores'][i])
                if south:
                    for counter in self.stats:
                        counter['south_hands']+=1
            if e['type']=='hora':
                i,j=e['actor'],e['target']
                self.stats[i]['win']+=1
                if south:
                    self.stats[i]['south_win']+=1
                if i==j:
                    self.stats[i]['tsumo']+=1
                elif j not in payers:
                    payers.add(j)
                    self.stats[j]['deal']+=1
                    if south:
                        self.stats[j]['south_deal']+=1
        return dict(seed=self.seed,hands=hands,leader=leader,seats=[dict(name=name,rank=ranks[i],
            net=points[i]-(25000 if self.n==4 else 35000),**self.stats[i]) for i,name in enumerate(self.seats)])


def play(tasks,model):
    boards=[Board(*t) for t in tasks]
    results=[]
    while boards:
        jobs,work=[],[]
        for b in boards:
            b.prepare(work,jobs)
        if jobs:
            for (b,i,o,actions,mask),q in zip(work,model(jobs),strict=True):
                b.decide(i,o,actions,mask,q)
        keep=[]
        for b in boards:
            if b.step():
                results.append(b.result())
            else:
                keep.append(b)
        boards=keep
    return results


cpu=None
def fast_depth():
    # 批量离线对战可用引擎原生向听函数，国士已绝时保留项目排除国士的算法。
    import analysis_board
    from functools import lru_cache
    from riichienv import calculate_shanten,calculate_shanten_3p
    original=analysis_board.depth
    @lru_cache(maxsize=24000)
    def fast(counts,players=4,kokushi=True):
        if not kokushi:
            return original(counts,players,False)
        hand=[i*4+j for i,k in enumerate(counts) if k for j in range(k)]
        return (calculate_shanten_3p if players==3 else calculate_shanten)(hand)
    analysis_board.depth=fast


def worker(tasks):
    global cpu
    if cpu is None:
        cpu=CPU(tasks[0][1])
    return play(tasks,cpu)


def shared_rounds(groups,predict):
    """同一种子的多组座次在行动首次不同之前共用引擎，每个座位仍独立计数。"""
    from quad_forks import duplicate
    from itertools import groupby,islice
    width=sum(t[0]==groups[0][0][0] for t in groups[0])
    def start():
        for tasks in groups:
            for seed,rotations in groupby(tasks,key=lambda t:t[0]):
                layouts=[(seats,[Counter() for _ in seats]) for _,_,seats in rotations]
                assert len(layouts)==width
                yield Board(seed,4,layouts[0][0]),layouts
    pending=start()
    results={}
    size=len(groups[0])//width
    active=list(islice(pending,size))
    while active:
        work,inputs=[],[]
        for b,_ in active:
            b.prepare(work,inputs)
        calls={b:[] for b,_ in active}
        for (b,i,o,actions,mask),q in zip(work,predict(inputs),strict=True):
            calls[b].append((i,o,actions,mask,q))
        keep=[]
        for b,layouts in active:
            branches={}
            cache={}
            for names,stats in layouts:
                b.seats,b.stats=names,stats
                for args in calls[b]:
                    i,o=args[:2]
                    name=names[i]
                    if name=='dora' and (len(o.discards[i]) not in range(3,12) or o.melds[i]
                                         or any(o.riichi_declared) or o.round_wind*4+o.oya>=7):
                        name='lead'
                    if name=='lead' and o.round_wind*4+o.oya<7:
                        name='adapt'
                    key=i,name
                    if key not in cache:
                        b.stats=[Counter() for _ in names]
                        b.decide(*args)
                        cache[key]=b.moves[i],b.stats[i]
                    b.moves[i],delta=cache[key]
                    stats[i].update(delta)
                # 同一步的各次选择都来自同一份合法动作表，区分同牌不同实体和摸切。
                key=tuple((i,id(move)) for i,move in b.moves.items())
                if key not in branches:
                    branches[key]=(b.moves.copy(),[])
                branches[key][1].append((names,stats))
            for j,(moves,subset) in enumerate(branches.values(),1):
                child=b if j==len(branches) else duplicate(b)
                child.moves=moves
                if not child.step():
                    keep.append((child,subset))
                    continue
                rows=results.setdefault(b.seed,[])
                for names,stats in subset:
                    child.seats,child.stats=names,stats
                    rows.append(child.result())
                if len(rows)==width:
                    yield results.pop(b.seed)
        free=size-(sum(len(s) for _,s in keep)+width-1)//width
        active=keep+list(islice(pending,free))
    assert not results


def gpu_worker(pipe,groups,shared,merge=False):
    # 子进程推进不同牌桌，显卡只由主进程持有。
    fast_depth()
    import hashlib
    cache={}
    buffer=np.frombuffer(shared,dtype=np.float32).reshape(-1,1012,34)
    def predict(inputs):
        if merge:
            if not inputs:
                return []
            for j,(x,_) in enumerate(inputs):
                buffer[j]=x
            pipe.send(('predict',np.stack([m for _,m in inputs])))
            return pipe.recv()
        # 同种子换座时常有多桌走到相同局面。完整观察和合法掩码都一致才复用网络输出。
        requested=[]
        missing={}
        for x,m in inputs:
            key=(hashlib.sha256(np.ascontiguousarray(x)).digest(),m.tobytes())
            requested.append(key)
            if key not in cache:
                missing[key]=(x,m)
        if missing:
            # 一次请求只有一个在途批次，收到本批分数前不能重用共享区。
            masks=[]
            for j,(x,m) in enumerate(missing.values()):
                buffer[j]=x
                masks.append(m)
            pipe.send(('predict',np.stack(masks)))
            cache.update(zip(missing,pipe.recv(),strict=True))
        result=[cache[k] for k in requested]
        if len(cache)>24000:
            cache.clear()
        return result
    try:
        if merge:
            for rows in shared_rounds(groups,predict):
                pipe.send(('result',rows))
            pipe.send(('done',None))
            return
        # 四个座位全部结算后才写出该种子，其他桌可继续推进，不等待整批最长的一场。
        pending=iter(task for group in groups for task in group)
        results={}
        from itertools import islice
        boards=[Board(*t) for t in islice(pending,len(groups[0]))]
        while boards:
            work,inputs=[],[]
            for b in boards:
                b.prepare(work,inputs)
            for (b,i,o,actions,mask),q in zip(work,predict(inputs),strict=True):
                b.decide(i,o,actions,mask,q)
            keep=[]
            for b in boards:
                if not b.step():
                    keep.append(b)
                    continue
                rows=results.setdefault(b.seed,[])
                rows.append(b.result())
                if len(rows)==b.n:
                    pipe.send(('result',results.pop(b.seed)))
            boards=keep+[Board(*t) for t in islice(pending,len(boards)-len(keep))]
        assert not results
        pipe.send(('done',None))
    finally:
        pipe.close()


def parallel_gpu(groups,jobs,gpu,merge=False):
    from multiprocessing import get_context
    from multiprocessing.connection import wait
    ctx=get_context('spawn')
    pipes={}
    buffers={}
    try:
        for i in range(min(jobs,len(groups))):
            parent,child=ctx.Pipe()
            shared=ctx.RawArray('f',4*len(groups[i])*1012*34)
            buffers[parent]=np.frombuffer(shared,dtype=np.float32).reshape(-1,1012,34)
            proc=ctx.Process(target=gpu_worker,args=(child,groups[i::jobs],shared,merge))
            proc.start()
            child.close()
            pipes[parent]=proc
        while pipes:
            requests=[]
            features=[]
            for pipe in wait(list(pipes)):
                kind,data=pipe.recv()
                if kind=='done':
                    pipes.pop(pipe).join()
                    pipe.close()
                elif kind=='result':
                    yield data
                else:
                    requests.append((pipe,len(features),len(data)))
                    features.extend(zip(buffers[pipe][:len(data)],data,strict=True))
            if features:
                values=gpu(features)
                for pipe,start,n in requests:
                    pipe.send(values[start:start+n])
    finally:
        for pipe,proc in pipes.items():
            pipe.close()
            proc.terminate()
            proc.join()


def main():
    p=argparse.ArgumentParser()
    p.add_argument('names')
    p.add_argument('start',type=int)
    p.add_argument('count',type=int)
    p.add_argument('out',type=Path)
    p.add_argument('--jobs',type=int,default=1)
    p.add_argument('--batch',type=int,default=1)
    p.add_argument('--gpu',action='store_true')
    p.add_argument('--merge',action='store_true')
    p.add_argument('--slots',type=int,default=0)
    p.add_argument('--fast',action='store_true')
    args=p.parse_args()
    names=args.names.split(',')
    n=len(names)
    if args.merge and (n!=4 or args.jobs<2 or not args.gpu):
        p.error('共用相同牌局前缀需要四麻、多进程及 GPU 批量推理')
    assert n in (3,4) and all(x in ('raw','old','match','limited','classic','tuned','final','hybrid','native3','guard','goal','pace','route','routewide','adapt','lead') for x in names)
    assert not set(names)&{'guard','goal','pace','route','routewide','adapt'} or n==4
    assert not set(names)&{'classic','hybrid','native3'} or n==3
    groups=[[(seed,n,names[i:]+names[:i]) for seed in range(start,min(start+args.batch,args.start+args.count))
             for i in range(n)] for start in range(args.start,args.start+args.count,args.batch)]
    start=time.perf_counter()
    pool=None
    if args.gpu:
        from arena_gpu import GPU
        assert n==4
        gpu=GPU(args.slots or n*args.batch*min(3,args.jobs))
        runs=parallel_gpu(groups,args.jobs,gpu,args.merge) if args.jobs>1 else (play(tasks,gpu) for tasks in groups)
    elif args.jobs==1:
        if args.fast:
            fast_depth()
        runs=map(worker,groups)
    else:
        pool=ProcessPoolExecutor(max_workers=args.jobs,initializer=fast_depth if args.fast else None)
        runs=pool.map(worker,groups)
    with args.out.open('x',encoding='utf8') as f:
        count=0
        for results in runs:
            for row in results:
                f.write(json.dumps(row,separators=(',',':'))+'\n')
            f.flush()
            count+=len(results)
            if count%(10*n)==0 or count==n*args.count or count<=n*args.batch:
                print(count,round(time.perf_counter()-start,1),flush=True)
    if pool:
        pool.shutdown()


if __name__=='__main__':
    main()
