"""只在公开留出局面分叉。四手保持不变，未发部分重排，首选之后统一由原生模型续打。"""
from collections import Counter, defaultdict
import hashlib
import argparse
import json
from pathlib import Path
import random
import sys
import time

import numpy as np

from engine import Act, PlayerState, RiichiEnv, action_id, code, from_mjai, visible
from konten_records import ROOT, games, rounds, sources
from konten_practice import reordered


def wall(prefix, seed):
    """只取四家的起手、已发生的摸牌和明示的宝牌指示牌。禁止用实际未来的牌序。"""
    first = prefix[0]
    pool = defaultdict(list)
    for tile in range(136):
        pool[code(tile)].append(tile)
    def take(t):
        return pool[from_mjai(t)].pop()
    dealer = first['oya']
    order = [first['tehais'][(i + dealer) % 4] for i in range(4)]
    result = [take(tile) for k in (0,4,8,12) for hand in order for tile in hand[k:k+4]]
    result.extend(take(e['pai']) for e in prefix if e['type'] == 'tsumo')
    dora = take(first['dora_marker'])
    unknown = [t for group in pool.values() for t in group]
    random.Random(seed).shuffle(unknown)
    result.extend(unknown)
    result.insert(131, dora)
    if sorted(result) != list(range(136)):
        raise ValueError('剩余牌山与已见牌不守恒')
    return result


def same_event(a, b):
    fields = ('type', 'actor', 'target', 'pai', 'tsumogiri')
    return (all(a.get(k) == b.get(k) for k in fields)
            and sorted(a.get('consumed', [])) == sorted(b.get('consumed', [])))


def find_action(event, options, drawn, last_discard=None):
    k = event['type']
    if k == 'dahai':
        tile = from_mjai(event['pai'])
        return next((a for a in options if a.action_type == Act.Discard and code(a.tile) == tile
                     and (a.tile == drawn) == event['tsumogiri']), None)
    if k == 'reach':
        return next((a for a in options if a.action_type == Act.Riichi), None)
    if k in ('pon', 'chi'):
        # 引擎的候选动作没有序列化出牌人。来源必须由牌桌最后一张弃牌核实。
        if last_discard is None or event['target'] != last_discard[0]:
            return None
        return next((a for a in options if a.action_type in (Act.Pon,Act.Chi)
                     and same_event(event, dict(json.loads(a.to_mjai()),target=last_discard[0]))), None)
    return None


def restore(prefix, seat, seed):
    first = prefix[0]
    env = RiichiEnv(game_mode=0, validate_actions=True)
    obs = env.reset(oya=first['oya'], round_wind='ESWN'.index(first['bakaze']), scores=first['scores'],
                    kyotaku=first['kyotaku'], honba=first['honba'], wall=wall(prefix, seed), seed=seed)
    path = [e for e in prefix if e['type'] in ('dahai', 'reach', 'pon', 'chi')]
    cursor = 0
    seen = defaultdict(list)
    for _ in range(220):
        claimed = False
        moves = {}
        for who, o in obs.items():
            legal = o.legal_actions()
            action = None
            if cursor < len(path) and path[cursor]['actor'] == who:
                action = find_action(path[cursor], legal, o.drawn_tile, env.last_discard)
                if action is not None:
                    claimed = True
            if action is None:
                action = next((a for a in legal if a.action_type == Act.Pass), None)
            if action is not None:
                moves[who] = action
        after_call = prefix[-1]['type'] in ('chi', 'pon') and prefix[-1]['actor'] == seat
        if cursor == len(path) and seat in obs and (prefix[-1]['type'] == 'dahai' or after_call or
                                                  obs[seat].drawn_tile is not None):
            break
        if not obs or len(moves) != len(obs) or env.done():
            raise ValueError('prefix')
        for who, o in obs.items():
            seen[who].extend(o.new_events())
        obs = env.step(moves)
        cursor += int(claimed)
    else:
        raise ValueError('long')
    log = env.mjai_log[1:]
    if (len(log) != len(prefix) or any(not same_event(a,b) for a,b in zip(log[1:],prefix[1:]))
            or any(first[k] != log[0][k] for k in ('kyoku','honba','bakaze','oya','scores','kyotaku','dora_marker'))
            or any(sorted(a) != sorted(b) for a,b in zip(first['tehais'],log[0]['tehais'],strict=True))):
        raise ValueError('events')
    return env, obs, seen


def anchors(table, archive, audit):
    # 每局每类只取第一次，筛选过程不使用模型结果、实战选择及实战输赢。
    chosen = defaultdict(dict)
    for r in table['data']:
        chosen[r['game']].setdefault((r['hand'],r['k']),r)
    for meta, events in games(archive, 2026, sources(), Counter()):
        rows = list(rounds(events))
        for (hand,kind), rec in chosen[meta['game']].items():
            row = rows[hand]
            prefix = row[:rec['step']+1]
            audit['anchors'] += 1
            if any(e['type'] in ('dora','ankan','kakan','daiminkan') for e in prefix):
                audit['kan'] += 1
                continue
            answer = [e for e in row[len(prefix):] if e['type'] not in ('reach_accepted', 'dora')][:2]
            # 留出的真实选择只能作为对照分支的第一步，立直与宣言牌视为一组。
            if rec['action'] == 45:
                answer = []
            elif rec['action'] != 37:
                answer = answer[:1]
            yield rec, prefix, answer


class Continuation:
    def __init__(self, rec, prefix, answer, seed, contextual=False):
        self.seat = seat = rec['view']['seat']
        self.env, self.obs, self.seen = restore(prefix, seat, seed)
        self.states = {}
        self.start = prefix[0]['scores'][seat]
        self.riichi_tile = None
        self.rec = rec
        self.answer = answer
        self.prefix = prefix
        self.seed = seed
        self.contextual = contextual
        self.moves = {}
        self.steps = 0

    def check_view(self):
        # 以独立的公开事件重建编码，避免模拟器起手或其他座位的暗牌进入决策。
        state = PlayerState(self.seat)
        for event in self.prefix:
            state.update(json.dumps(visible(event, self.seat)))
        if self.seat not in self.states or not all(
                np.array_equal(a,b) for a,b in zip(state.encode_obs(4,False),
                                                    self.states[self.seat].encode_obs(4,False), strict=True)):
            raise ValueError('observation')

    def prepare(self, jobs, work):
        self.moves = {}
        for i, o in self.obs.items():
            if i not in self.states:
                state = self.states[i] = PlayerState(i)
                for text in self.seen[i]:
                    if '"start_game"' not in text:
                        state.update(text)
            for text in o.new_events():
                if '"start_game"' not in text:
                    self.states[i].update(text)
            if self.riichi_tile and i == self.seat:
                self.moves[i] = find_action(self.riichi_tile, o.legal_actions(), o.drawn_tile)
                self.riichi_tile = None
                if self.moves[i] is None:
                    raise ValueError('reach_discard')
            elif len(o.legal_actions()) == 1:
                self.moves[i] = o.legal_actions()[0]
            else:
                x, mask = self.states[i].encode_obs(4,False)
                jobs.append((x,mask))
                work.append((self,i,o,mask))

    def score(self, i, o, mask, values):
        ranked = [(a,float(values[action_id(a)])) for a in o.legal_actions() if mask[action_id(a)]]
        ranked.sort(key=lambda p:(p[1],p[0].tile == o.drawn_tile,
                                  sum(t in (16,52,88) for t in p[0].consume_tiles)), reverse=True)
        self.moves[i] = ranked[0][0]
        if self.steps == 0 and i == self.seat:
            if set(action_id(a) for a,q in ranked) != set(self.rec['view']['ids']):
                raise ValueError('legal')
            history = [visible(e,i) for e in self.prefix]
            self.initial = ranked
            self.select(i, o, history, ranked)
            if self.answer:
                self.human = find_action(self.answer[0], o.legal_actions(), o.drawn_tile, self.env.last_discard)
            else:
                self.human = next((a for a,q in ranked if a.action_type == Act.Pass),None)
            if self.human is None or action_id(self.human) != self.rec['action']:
                raise ValueError('human')
            self.base = self.moves[i]

    def select(self, i, o, history, ranked):
        self.style = reordered(self.states[i],history,ranked,self.rec['name'],Counter(),
                               contextual=self.contextual)[0][0]

    def plans(self):
        # 同一种牌的摸切与手切也必须按实际实体核对。
        def key(a):
            return (action_id(a), a.tile, tuple(sorted(a.consume_tiles)))
        if not hasattr(self,'base'):
            raise ValueError('absent')
        keys = {name:key(getattr(self,name)) for name in ('base','style','human')}
        if keys['human'][0] == 37:
            keys['human'] += (self.answer[1]['pai'], self.answer[1]['tsumogiri'])
        return keys

    def step(self, plan):
        if self.steps == 0:
            self.moves[self.seat] = getattr(self,plan)
            if plan == 'human' and self.rec['action'] == 37:
                self.riichi_tile = self.answer[1]
        self.obs = self.env.step(self.moves)
        self.steps += 1
        if self.steps > 230:
            raise ValueError('round')
        if self.env.done():
            if sum(e['type']=='start_kyoku' for e in self.env.mjai_log) != 1:
                raise ValueError('mixed_round')
            return self.env.scores()[self.seat] - self.start
        return None


def policy(trials, model):
    jobs, work = [], []
    for trial in trials:
        trial.prepare(jobs, work)
    if jobs:
        for (trial,i,o,mask), scores in zip(work, model(jobs), strict=True):
            trial.score(i,o,mask,scores)


def evaluate(positions, model, repeats, batch, audit, contextual=False, previous=None):
    from itertools import islice
    while group := list(islice(positions, batch)):
        # 先比首个动作，完全相同的两条路径差值恒为零，不耗费续打推理。
        pending = []
        for rec, prefix, answer in group:
            try:
                trial = Continuation(rec, prefix, answer, 4711,contextual)
                policy([trial], model)
                trial.check_view()
                keys = trial.plans()
            except ValueError as e:
                audit[str(e)] += 1
                continue
            result = dict(game=rec['game'], hand=rec['hand'], step=rec['step'], kind=rec['k'],
                          name=rec['name'], actions=keys, diff=[], changed=keys['style']!=keys['base'])
            if contextual:
                result['contextual'] = True
            if previous is not None:
                key = rec['game'],rec['hand'],rec['step'],rec['k']
                old = previous.pop(key)
                serialized = json.loads(json.dumps(keys))
                if (old['name'] != rec['name'] or len(old['diff']) != repeats or
                        any(serialized[n] != old['actions'][n] for n in ('base','human'))):
                    raise ValueError('两批实验的真实首步、模型或重复次数不一致')
                if serialized['style'] == old['actions']['style']:
                    # 有同一首步和相同的剩余牌山，续打全部由原生完成，差值必然相同。
                    result['diff'] = old['diff']
                    result['reused'] = True
                    yield result
                    continue
            if len(set(keys.values())) == 1:
                result['diff'] = [[0,0]] * repeats
                yield result
            else:
                pending.append((result,rec,prefix,answer))
        for j in range(repeats):
            active, mapping = [], []
            for i, (result,rec,prefix,answer) in enumerate(pending):
                label = f"{rec['game']}-{rec['hand']}-{rec['step']}-{j}"
                seed = int(hashlib.sha256(label.encode()).hexdigest()[:8],16)
                unique = {}
                mapping.append(unique)
                for plan, move in result['actions'].items():
                    if move in unique:
                        continue
                    unique[move] = plan
                    active.append((Continuation(rec, prefix, answer, seed,contextual), plan, i))
            scores = [{} for _ in pending]
            while active:
                policy([row[0] for row in active], model)
                keep = []
                for trial,plan,i in active:
                    if not trial.steps and trial.plans() != pending[i][0]['actions']:
                        raise ValueError('未知牌改变了首个动作')
                    gain = trial.step(plan)
                    if gain is None:
                        keep.append((trial,plan,i))
                    else:
                        scores[i][plan] = gain
                active = keep
            for i, (result,_,_,_) in enumerate(pending):
                g = {name:scores[i][mapping[i][move]] for name,move in result['actions'].items()}
                result['diff'].append([g[k]-g['human'] for k in ('base','style')])
        yield from (item[0] for item in pending)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('data',type=Path)
    p.add_argument('archive',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--count',type=int)
    p.add_argument('--repeats',type=int,default=16)
    p.add_argument('--batch',type=int,default=160)
    p.add_argument('--cases',action='store_true')
    p.add_argument('--reuse',type=Path,help='复用同一批局面、相同首步和重复次数的原生续打')
    p.add_argument('--stress',type=Path,help='只复核所选陪练改选的全部局面，并核验原有每次重排')
    args = p.parse_args()
    sys.path.insert(0,str(ROOT/'dev'))
    from arena_gpu import GPU
    from itertools import islice
    table = json.loads(args.data.read_text('utf8'))
    audit = Counter()
    if table['year'] != 2026 or args.repeats < 1 or args.batch < 1:
        p.error('只读 2026 年留出集，重复次数和批大小必须为正')
    positions = islice(anchors(table,args.archive,audit),args.count)
    previous = None
    extra = {}
    if args.stress:
        if args.count or args.reuse:
            p.error('压力复核只接受完整的原始实验')
        from konten_report import paired_forks
        baseline = paired_forks(args.stress,table)
        if args.repeats <= baseline['repeats']:
            p.error('需要增加复核的重复次数')
        for line in args.stress.read_text('utf8').splitlines():
            r = json.loads(line)
            if 'game' in r and bool(r.get('contextual'))!=args.cases:
                raise ValueError('已选陪练与原始实验不一致')
            if r.get('changed'):
                extra[r['game'],r['hand'],r['step'],r['kind']] = r
        positions = ((r,history,action) for r,history,action in positions
                     if (r['game'],r['hand'],r['step'],r['k']) in extra)
    if args.reuse:
        if not args.cases or args.count:
            p.error('只有全量的情境复核可以复用原生续打')
        from konten_report import paired_forks
        paired_forks(args.reuse,table)
        previous = {}
        for line in args.reuse.read_text('utf8').splitlines():
            if 'game' in (r:=json.loads(line)):
                previous[r['game'],r['hand'],r['step'],r['kind']] = r
    start = time.monotonic()
    with args.output.open('x',encoding='utf8') as f:
        for n, result in enumerate(evaluate(positions,GPU(32),args.repeats,args.batch,audit,
                                            args.cases,previous),1):
            if args.stress:
                old = extra.pop((result['game'],result['hand'],result['step'],result['kind']))
                if (json.loads(json.dumps(result['actions'])) != old['actions'] or
                        old['diff'] != result['diff'][:len(old['diff'])]):
                    raise ValueError('相同的首选与重排没有复现实验结果')
                audit['stress'] += 1
            f.write(json.dumps(result,ensure_ascii=False)+'\n')
            if n % 100 == 0:
                f.flush()
                print(n,audit,round(time.monotonic()-start,1),flush=True)
        if previous or extra:
            raise ValueError('存在未对齐的原生续打')
        f.write(json.dumps(dict(audit=audit))+'\n')
    print(audit)


if __name__ == '__main__':
    main()
