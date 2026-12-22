"""四麻自家首步与实战首步的配对检验。这里没有实时报文、窗口输入或在线账号。"""
import argparse
from collections import Counter
import hashlib
from itertools import groupby, islice
import json
from pathlib import Path
import sys
import time

import numpy as np

from engine import Act, PlayerState, action_id, ranked, visible
from konten_branches import Continuation, policy
from konten_practice import context_group, own_order, question
from konten_records import ROOT, games, inventory, outcome, rounds, sources
from konten_study import observed
from practice_match import order

NAMES = ('base', 'planned', 'style', 'human')
INDEX = ROOT / 'konten_holdout.json'
WEIGHTS = '738e0d6e3c0ce9671629554ad39abd147d2ffbac676e80b194c83f2acc0fea20'


def sample_id(game, hand, step):
    # 按公开编号、小局、事件号预先等概率抽取。实战动作、输赢与模型均不参与抽样。
    return hashlib.sha256(f'home-v1/{game}/{hand}/{step}'.encode()).digest()[0]


def fresh(archive, year, audit):
    from konten_history import complete
    data = sources(INDEX)
    old = sources() | sources(ROOT / 'konten_external.json')
    if old.keys() & data.keys():
        raise ValueError('实况日期与原有题库重叠')
    dates = {day for _, day in data}
    evidence = data | {k:v for k,v in old.items() if k[1] in dates}
    for uid, items in groupby(games(archive, year, evidence, audit), lambda r:r[0]['game']):
        matched = list(items)
        # 同桌有旧样本或两位入选牌手时整桌不取，避免以换座方式重复计入。
        if any((m['name'],m['date']) in old for m,_ in matched):
            audit['oldTable'] += 1
            continue
        if len(matched) != 1:
            audit['duplicateTable'] += 1
            continue
        meta, events = matched[0]
        if not complete(events,audit):
            continue
        if inventory(events):
            audit['excludedInventory']+=1
            continue
        audit['games'] += 1
        yield meta, events


def positions(meta, events, audit, *, all_choices=False):
    seat = meta['seat']
    for j, row in enumerate(rounds(events)):
        audit['hands'] += 1
        state, history = PlayerState(seat), []
        for i, event in enumerate(row):
            kind = event['type']
            if kind in ('dora','ankan','kakan','daiminkan'):
                # 重建器不推断岭上和额外指示牌的位置。开杠前的机会仍保留。
                audit['kanCut'] += 1
                break
            if kind in ('hora', 'ryukyoku'):
                break
            public = visible(event, seat)
            history.append(public)
            act = state.update(json.dumps(public, separators=(',', ':')))
            if (not act.can_act or state.self_riichi_declared or act.can_agari or act.can_kan or
                    act.can_ryukyoku or kind not in ('tsumo','dahai','pon','chi')):
                continue
            _, mask = state.encode_obs(4,False)
            ids = tuple(map(int, np.flatnonzero(mask)))
            if len(ids) < 2:
                continue
            audit['options'] += 1
            # 全量实战统计不做分叉，也不按行动或成绩筛选。正式续打保留原定的抽样方式。
            sample = 8 if all_choices else sample_id(meta['game'],j,i)
            if sample >= 64:
                continue
            audit['drawn'] += 1
            choice = question(state,history,ids)
            group = choice.kind if choice else ('meld' if kind in ('chi','pon') else 'discard')
            actual = observed(row, i, seat, group)
            if actual is None or actual not in ids:
                audit['contested' if group=='call' else 'unknown'] += 1
                continue
            answer = [e for e in row[i+1:] if e['type'] not in ('reach_accepted','dora')][:2]
            if actual == 37:
                if (len(answer)!=2 or answer[1]['type']!='dahai' or answer[1]['actor']!=seat):
                    audit['unknown'] += 1
                    continue
            else:
                answer = answer[:int(actual!=45)]
            rec = dict(game=meta['game'], name=meta['name'], hand=j, step=i, k=group,
                       action=actual, view=dict(ids=ids, seat=seat), control=sample<8,
                       context=context_group(group,choice.features[3],choice.threat,
                                             choice.shanten,choice.turn) if choice else None,
                       yes=choice.yes if choice else ())
            yield rec, row[:i+1], answer


def key(a):
    return action_id(a), a.tile, tuple(sorted(a.consume_tiles))


class Probe(Continuation):
    def select(self, i, o, history, ranking):
        planned = order(o,self.env.kita_tiles,history,8,ranking,'lead')[0]
        self.planned = planned[0][0]
        stats = Counter()
        self.style = own_order(self.states[i],history,ranking,planned,stats)[0][0]
        self.risk_change = bool(stats['risk_changes'])
        if self.rec['control']:
            # 负对照仅检验量尺能否分辨明显损失。在可摸切时总摸切，否则沿用原生首选。
            self.control = next((a for a,_ in ranking if a.action_type == Act.Discard and
                                 a.tile == o.drawn_tile), ranking[0][0])

    def declaration(self, action):
        # 立直与宣言牌构成一次决策。两套续打都在该决策已冻结之后才接手。
        seat = self.seat
        env = self.env.clone()
        o = env.step({seat:action})[seat]
        state = PlayerState(seat)
        for e in env.mjai_log[1:]:
            state.update(json.dumps(visible(e,seat)))
        discard = ranked(state, o)[0][0]
        if discard.action_type != Act.Discard:
            raise ValueError('declaration')
        return (json.loads(discard.to_mjai())['pai'], discard.tile == o.drawn_tile)

    def plans(self):
        if not hasattr(self,'base'):
            raise ValueError('absent')
        result = {}
        declaration = None
        for name in NAMES + (('control',) if self.rec['control'] else ()):
            action = getattr(self,name)
            move = key(action)
            if move[0]==37:
                if name=='human':
                    pair = self.answer[1]['pai'], self.answer[1]['tsumogiri']
                else:
                    if declaration is None:
                        declaration = self.declaration(action)
                    pair = declaration
                move += pair
            result[name] = move
        return result


class Fork(Continuation):
    def __init__(self, rec, prefix, seed, move):
        super().__init__(rec, prefix, [], seed)
        self.move = move

    def score(self, i, o, mask, values):
        if self.steps or i != self.seat:
            return super().score(i, o, mask, values)
        # 每次只改未发的牌山。重新查找同一实体，避免跨引擎对象复用或把手切变成摸切。
        self.frozen = next((a for a in o.legal_actions() if key(a) == self.move[:3]),None)
        if self.frozen is None or not mask[self.move[0]]:
            raise ValueError('首步在重排后失效')
        if self.move[0]==37:
            self.riichi_tile = dict(type='dahai',actor=i,pai=self.move[3],
                                    tsumogiri=self.move[4])

    def play(self):
        return super().step('frozen')


def wall_seed(rec, index):
    label = f"{rec['game']}-{rec['hand']}-{rec['step']}-{index}"
    return int(hashlib.sha256(label.encode()).hexdigest()[:8],16)


def evaluate(positions, first, rollout, repeats, batch, audit, *, wall_start=0, progress=None):
    while group := list(islice(positions,batch)):
        pending = []
        for rec, prefix, answer in group:
            try:
                probe = Probe(rec,prefix,answer,4711)
                policy([probe], first)
                probe.check_view()
                plans = probe.plans()
            except ValueError as e:
                if str(e) not in ('prefix','long','events','observation','legal','human','absent',
                                  'declaration'):
                    raise
                audit[str(e)] += 1
                continue
            record = {k:rec[k] for k in ('game','name','hand','step','k')}
            record.update(plans=plans, diff=[])
            if probe.risk_change:
                record['risk_change'] = True
            audit['valid'] += 1
            if len(set(plans.values()))==1:
                record['diff'] = [[0]*(len(plans)-1)] * repeats
                yield record
                continue
            pending.append((record,rec,prefix))
        for j in range(wall_start,wall_start+repeats):
            active = []
            scores = [{} for _ in pending]
            for i, (record,rec,prefix) in enumerate(pending):
                seed = wall_seed(rec,j)
                for move in dict.fromkeys(record['plans'].values()):
                    active.append((Fork(rec,prefix,seed,move),i))
                    audit['continuations'] += 1
            while active:
                policy([trial for trial,_ in active],rollout)
                keep = []
                for trial, i in active:
                    net = trial.play()
                    if net is None:
                        keep.append((trial,i))
                    else:
                        scores[i][trial.move] = net
                active = keep
            for i, (record,_,_) in enumerate(pending):
                value = scores[i]
                ref = value[record['plans']['human']]
                record['diff'].append([value[a]-ref for k,a in record['plans'].items() if k!='human'])
            if progress is not None:
                progress(j+1-wall_start)
        yield from (r for r,_,_ in pending)


class Alternate:
    """只加载固定摘要和版本的第二套公开权重，先用常规前向计算校验批量推理。"""
    def __init__(self, path, size=32):
        with path.open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=WEIGHTS:
                raise ValueError('第二套权重校验失败')
            from arena_gpu import torch
            f.seek(0)
            net = torch.load(f, map_location='cpu', weights_only=True)
        sys.path.append(str(ROOT / 'dev' / 'Mortal' / 'mortal'))
        from model import Brain, DQN
        if net['config']['control']['version']!=4 or net['steps']!=582500:
            raise ValueError('对照模型并非预期版本')
        self.brain = Brain(version=4,conv_channels=192,num_blocks=40)
        self.dqn = DQN(version=4)
        self.brain.load_state_dict(net['mortal'])
        self.dqn.load_state_dict(net['current_dqn'])
        for module in (self.brain,self.dqn):
            module.eval().requires_grad_(False).to('cuda')
        self.size = size
        self.checked = 0
        self.torch = torch
        self.x = torch.zeros(size,1012,34,device='cuda')
        self.mask = torch.ones(size,46,dtype=torch.bool,device='cuda')
        stream = torch.cuda.Stream()
        stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(stream):
            for _ in range(3):
                self.out = self.dqn(self.brain(self.x),self.mask)
        torch.cuda.current_stream().wait_stream(stream)
        self.graph = torch.cuda.CUDAGraph()
        with torch.cuda.graph(self.graph):
            self.out = self.dqn(self.brain(self.x),self.mask)

    def __call__(self, jobs):
        if len(jobs)>self.size:
            return np.concatenate([self(jobs[i:i+self.size]) for i in range(0,len(jobs),self.size)])
        n = len(jobs)
        for buf, values in zip((self.x,self.mask),zip(*jobs),strict=True):
            buf[:n].copy_(self.torch.from_numpy(np.stack(values)))
        self.graph.replay()
        scores = self.out[:n].cpu().numpy()
        if self.checked<96:
            ref = self.dqn(self.brain(self.x[:n]),self.mask[:n]).cpu().numpy()
            if (not np.allclose(scores,ref,atol=.001,rtol=.0001) or
                    not (scores.argmax(1)==ref.argmax(1)).all()):
                raise ValueError('独立续打权重前向计算未对齐')
            self.checked += n
        return scores


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('year', choices=('2022','2023','2024','history','earlier','jade'))
    p.add_argument('archive', type=Path,help='单年档案或历史研究的档案目录')
    p.add_argument('output', type=Path)
    p.add_argument('--alternate', type=Path)
    p.add_argument('--count', type=int)
    p.add_argument('--batch', type=int, default=256)
    p.add_argument('--repeats', type=int, default=16)
    args = p.parse_args()
    if min(args.repeats,args.batch,args.count or 1)<1 or args.count==0:
        p.error('重复数、上限、批大小均须为正')
    sys.path.insert(0,str(ROOT/'dev'))
    from arena_gpu import GPU
    from arena_local import fast_depth
    fast_depth()
    first = GPU(32)
    rollout = Alternate(args.alternate) if args.alternate else first
    audit, tables = Counter(), {}
    year = args.year if not args.year.isdecimal() else int(args.year)
    if year=='jade':
        from konten_history import jade
        chosen = jade(args.archive,audit)
    elif year in ('history','earlier'):
        from konten_history import sampled
        chosen = sampled(args.archive,audit,before=year=='earlier')
    else:
        chosen = fresh(args.archive,year,audit)
    def stream():
        for meta, events in chosen:
            game = meta['game']
            if game in tables:
                raise ValueError('对局不能重复计入')
            tables[game] = dict(meta,**outcome(events,meta['seat']))
            yield from positions(meta,events,audit)
    start = time.monotonic()
    with args.output.open('x',encoding='utf8') as f:
        rows = islice(stream(),args.count)
        for i,r in enumerate(evaluate(rows,first,rollout,args.repeats,args.batch,audit),1):
            f.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
            if i%250==0:
                f.flush()
                print(i,audit['games'],audit['continuations'],round(time.monotonic()-start,2),flush=True)
        info = dict(year=year,count=args.count,repeats=args.repeats,source='S42',
                    rollout='582500' if args.alternate else 'S42',audit=audit,
                    checked=[first.checked,rollout.checked],tables=tables)
        f.write(json.dumps(info,ensure_ascii=False,separators=(',',':'))+'\n')
    print(audit,info['checked'],round(time.monotonic()-start,2))


if __name__=='__main__':
    main()
