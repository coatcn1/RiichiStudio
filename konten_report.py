"""生成单个本地实战练习与研究报告，只嵌入题面所需的公开信息。"""
from collections import Counter, defaultdict
import argparse
import json
from pathlib import Path
import random

import numpy as np

from engine import TILES, NAMES, code, label, from_mjai, index
from konten_practice import KINDS, SEATS, cases, context_group, load
from konten_records import ROOT, ARCHIVE, REVISION, games, sources, rounds
from konten_study import fit_cases, fit_model, sequence_steps, sigmoid
from konten_trial import CASES, STYLES, checked, summary


def read(path):
    return path and Path(path).read_text('utf8')


def once(rows, context):
    sample = {}
    for r in rows:
        key = (r['game'], r['hand'], context(r))
        if key not in sample or r['step'] < sample[key]['step']:
            sample[key] = r
    return list(sample.values())


def split(k, r):
    return context_group(k,r['x'][3],r['threat'],r['depth'],r['turn'])


def percentages(table, who=None):
    out = {}
    for k in KINDS:
        rows = [r for r in table['data'] if r['k'] == k and (not who or r['name'] == who)]
        selected = once(rows, lambda r:split(k,r))
        result = []
        for v in (False, True):
            group = [r for r in selected if split(k,r) == v]
            result.append([sum(r['human'] for r in group), len(group)])
        out[k] = result
    return out


def human(table):
    out = []
    for name in (None, *SEATS):
        outcomes = [r for r in table['games'] if not name or r['name'] == name]
        row = {k:sum(g[k] for g in outcomes) for k in ('hands','win','deal','open','reach')}
        out.append(dict(name=name, games=len(outcomes), patterns=percentages(table,name),
                        opportunities=by_occurrence(table,name),
                        transitions=transitions(table,name), **row))
    return out


def by_occurrence(table, name=None):
    # 各类第一次机会的分母是小局数，重复机会的分母是决策次数。前后条件不同也从同一小局计起。
    counts = {}
    for kind in KINDS:
        rows = [r for r in table['data'] if r['k']==kind and (not name or r['name']==name)]
        first = once(rows,lambda r:kind)
        hits = sum(r['human'] for r in first)
        all_hits = sum(r['human'] for r in rows)
        counts[kind] = [[hits,len(first)], [all_hits-hits,len(rows)-len(first)], [all_hits,len(rows)]]
    return counts


def transitions(table, name=None):
    # 只取同一小局同一类别的前两次，避免把一局连续多巡都当成新的一局。
    pairs = defaultdict(list)
    counts = {k:[[0,0],[0,0]] for k in KINDS}
    for r in table['data']:
        if not name or r['name']==name:
            pairs[r['game'],r['hand'],r['k']].append(r)
    for (_,_,k), group in pairs.items():
        if len(group) >= 2:
            a,b = sorted(group,key=lambda r:r['step'])[:2]
            counts[k][a['human']][b['human']] += 1
    return counts


def calibration(table, base, context):
    result = {}
    bounds = {}
    rng = np.random.default_rng(241226)
    for k, model in load().items():
        rows = [r for r in table['data'] if r['k'] == k]
        observed = np.array([r['human'] for r in rows])
        margins = np.clip([r['gap'] for r in rows], -2., 2.)
        x = np.array([r['x'] for r in rows])
        def logit(params):
            return margins * params['slope'] + x @ params['context']
        raw, common = logit(base[k]), logit(context[k])
        personal = logit(model) + np.array([model['seat'][r['name']] for r in rows])
        losses = [(sigmoid(z) - observed)**2 for z in (raw, common, personal)]
        result[k] = [len(rows), *[round(float(np.mean(z)),6) for z in losses]]
        # 一局里多次遇到相同选择不等于多个独立样本。每次重抽一整场，保留局内相关性。
        groups = defaultdict(lambda: np.zeros(3))
        for r, overall, identity in zip(rows, losses[2]-losses[0], losses[2]-losses[1], strict=True):
            groups[r['game']] += [overall, identity, 1]
        block = np.stack(list(groups.values()))
        sample = block[rng.integers(len(block),size=(10000,len(block)))].sum(axis=1)
        differences = np.quantile(sample[:,:2]/sample[:,2:], [.025,.975], axis=0)
        bounds[k] = [len(block),*differences.T.ravel().tolist()]
    return result, bounds


def paired_forks(path, holdout):
    rows = [json.loads(line) for line in read(path).splitlines()]
    audit = rows.pop()['audit']
    if audit.get('anchors') != len(rows) + sum(n for k,n in audit.items() if k!='anchors'):
        raise ValueError('分叉实验未完整结算')
    expected = {(r['game'],r['hand'],r['k']): r['step']
                for r in once(holdout['data'],lambda r:r['k'])}
    if len(expected) != audit['anchors']:
        raise ValueError('分叉实验未覆盖首次决策')
    groups = defaultdict(lambda: np.zeros(3))
    n = changed = 0
    for r in rows:
        key = (r['game'],r['hand'],r['kind'])
        if expected.pop(key,None) != r['step']:
            raise ValueError('重复或错位的分叉实验')
        if not n:
            n = len(r['diff'])
        if not n or len(r['diff']) != n:
            raise ValueError('分叉实验重复次数不一致')
        pairs = np.asarray(r['diff'], dtype=float)
        if pairs.shape != (n,2) or not np.isfinite(pairs).all():
            raise ValueError('无效的成对得点')
        if r['changed'] != (r['actions']['base'] != r['actions']['style']):
            raise ValueError('首选变化与动作不一致')
        if not r['changed'] and not np.array_equal(pairs[:,0],pairs[:,1]):
            raise ValueError('相同动作的续打得点不一致')
        changed += int(r['changed'])
        groups[r['game']] += [*pairs.mean(axis=0), 1]
    grouped = np.stack(list(groups.values()))
    def estimates(matrix):
        # 一个实战局面无论续打多少次只记一份。相同半庄的局面一起重采样。
        scores = matrix[..., :2]/matrix[..., 2:3]
        return np.concatenate([scores, scores[...,1:2]-scores[...,0:1]],axis=-1)
    rng = np.random.default_rng(61221)
    samples = grouped[rng.integers(len(grouped),size=(10000,len(grouped)))].sum(axis=1)
    return dict(n=len(rows), games=len(grouped), repeats=n, changed=changed,
                gain=estimates(grouped.sum(axis=0)).tolist(),
                bounds=np.quantile(estimates(samples),[.025,.975],axis=0).tolist(), audit=audit)


def card_view(rec):
    from analysis_board import efficiency
    k = rec['k']
    v = rec['view'].copy()
    v.update(kind=k, who=rec['name'], depth=rec['depth'], turn=rec['turn'],
             game=rec['game'], step=rec['step'], answer=rec['action'],
             declaration=rec.get('declaration'), group=int(split(k,rec)) if k in KINDS else None,
             held=rec.get('human'), hand=rec['hand'])
    extra = [*v['dora'], *(t for pile in v['rivers'] for t in pile),
             *(t for sets in v['melds'] for meld in sets for t in meld)]
    if k != 'call':
        v['eff'] = {t:[s,n,draws] for t,s,n,draws in efficiency(v['tiles'],extra)}
        if any(i < 37 and TILES[i] not in v['eff'] for i in v['ids']):
            raise ValueError('无法计算合法弃牌的牌效')
    return v


def cards(table, count=40):
    # 题库分主题、按实战分支均衡抽样；总体统计始终从未重采样的数据计算。
    grouped = defaultdict(list)
    for rec in table['data']:
        grouped[rec['k'],rec['human']].append(rec)
    rng = random.Random(20261221)
    for recs in grouped.values():
        rng.shuffle(recs)
    taken = set()
    deck = []
    for _ in range(count):
        section = []
        for k in ('reach','safe','call','honor'):
            for answer in (_ % 2, 1 - _ % 2):
                rows = grouped[k,answer]
                while rows and (rows[-1]['game'],rows[-1]['hand']) in taken:
                    rows.pop()
                if rows:
                    break
            if not rows:
                raise ValueError('题面不足')
            rec = rows.pop()
            taken.add((rec['game'],rec['hand']))
            section.append(card_view(rec))
        rng.shuffle(section)
        deck.extend(section)
    # 保留示例首题，其余全局打散，避免同一批的答案方向按固定周期重复。
    example = deck.pop(0)
    rng.shuffle(deck)
    return [example,*deck]


def followups(table, deck):
    # 次题固定回到公开实战路径。不能暗示改选以后还能拿到同样的摸牌。
    from bisect import bisect_right
    rows = defaultdict(list)
    for r in sorted(table['data'],key=lambda t:t['step']):
        rows[r['game'],r['hand'],r['k']].append(r)
    extra, seen = [], {}
    for v in deck:
        key = v['game'],v['hand'],v['kind']
        options = rows[key]
        i = bisect_right(options,v['step'],key=lambda r:r['step'])
        if i==len(options):
            continue
        if (key,i) not in seen:
            seen[key,i] = len(extra)
            extra.append(card_view(options[i]))
        v['follow'] = seen[key,i]
    return extra


def public_continuation(events, seat, step, stop=None):
    """只列作答以后的公开动作。其他三家摸到的暗牌及整副起手都不能进入题库。"""
    def relative(i):
        return NAMES[(i-seat)%4]
    log = []
    summary = []
    for e in events[step+1:stop]:
        k = e['type']
        actor = e.get('actor')
        if k == 'tsumo' and actor == seat:
            log.append([relative(seat),'摸入 '+label(from_mjai(e['pai']))])
        elif k == 'dahai':
            move = '摸切' if e['tsumogiri'] else '手切'
            log.append([relative(actor),move+' '+label(from_mjai(e['pai']))])
        elif k == 'reach':
            log.append([relative(actor),'宣告立直'])
        elif k in ('chi','pon','daiminkan','ankan','kakan'):
            call = dict(chi='吃',pon='碰',daiminkan='明杠',ankan='暗杠',kakan='加杠')[k]
            group = [from_mjai(t) for t in e['consumed']]
            if k != 'ankan':
                group.append(from_mjai(e['pai']))
            log.append([relative(actor), call+' '+' '.join(label(t) for t in sorted(group,key=index))])
        elif k == 'dora':
            log.append(['牌桌','翻开指示牌 '+label(from_mjai(e['dora_marker']))])
        elif k == 'hora':
            who = relative(actor)
            summary.append(who+'自摸' if actor == e['target'] else who+'荣和，'+relative(e['target'])+'放铳')
        elif k == 'ryukyoku':
            summary.append('流局')
    if stop is not None:
        if summary or not step+1<stop<=len(events):
            raise ValueError('下一步已越过结算或与本步错位')
        return dict(log=log,end='进入下一次选择')
    if not summary:
        raise ValueError('原局结算信息缺失')
    return dict(log=log, end=' · '.join(summary))


def public_marks(prefix, rivers):
    # 条件题面只接收决策时刻之前的公开事件。立直宣言牌被鸣走后，标记也要一起移除。
    marks, tiles = [[] for _ in range(4)], [[] for _ in range(4)]
    pending = set()
    left, sticks = 70, prefix[0]['kyotaku']
    for e in prefix[1:]:
        kind, who = e['type'], e.get('actor')
        if kind=='tsumo':
            left -= 1
        elif kind=='reach':
            pending.add(who)
        elif kind=='reach_accepted':
            sticks += 1
        elif kind=='dahai':
            tiles[who].append(from_mjai(e['pai']))
            marks[who].append(int(e['tsumogiri']) + 2*int(who in pending))
            pending.discard(who)
        elif kind in ('pon','chi','daiminkan'):
            i = e['target']
            marks[i].pop()
            if tiles[i].pop()!=from_mjai(e['pai']):
                raise ValueError('标记的副露来源与牌河不符')
    if tiles!=rivers or left<0:
        raise ValueError('已恢复的牌河或剩余张数异常')
    return dict(marks=marks,left=left,sticks=sticks)


def ron_examples(v,prefix):
    """仅给已作答的门清立直题列明普通荣和。以四家公开牌扣张，振听须计入被鸣走的弃牌。"""
    from riichienv import HandEvaluator, Conditions
    if v['kind']!='reach' or v['melds'][v['seat']]:
        return []
    candidates = [v['declaration'] if v['answer']==37 else TILES[v['answer']]]
    if 'profiles' in v:
        candidates.extend(v['demoDeclaration'] if i==37 else TILES[i] for i in v['profiles'])
    if 'audit' in v:
        choices = v['audit']
        candidates.extend(choices['declaration'] if i==37 else TILES[i]
                          for i in (choices['base'],choices['style']))
    pool = defaultdict(list)
    for i in range(136):
        pool[code(i)].append(i)
    hand = [pool[t].pop() for t in v['tiles']]
    dora = [pool[t].pop() for t in v['dora']]
    for river in v['rivers']:
        for tile in river:
            pool[tile].pop()
    for groups in v['melds']:
        for group in groups:
            for tile in group:
                pool[tile].pop()
    furiten = {index(from_mjai(e['pai'])) for e in prefix
               if e['type']=='dahai' and e['actor']==v['seat']}
    examples = []
    for tile in dict.fromkeys(candidates):
        shanten,n,options = v['eff'][tile]
        if shanten!=0:
            continue
        rest = hand.copy()
        rest.remove(next(i for i in rest if code(i)==tile))
        evaluator = HandEvaluator(rest)
        waits = set(evaluator.get_waits())
        blocked = sorted(waits & (furiten | {index(tile)}))
        scores = []
        for t,available in pool.items():
            if not available or index(t) not in waits:
                continue
            row = [t,len(available)]
            for riichi in (False,True):
                cond = Conditions(riichi=riichi,player_wind=(v['seat']-v['oya'])%4,
                                  round_wind='ESWN'.index(v['wind']))
                result = evaluator.calc(available[0], dora, cond)
                # 无役时有些计分器仍会返回宝牌番数和名义分，必须看和牌判定。
                row.append(int(result.ron_agari) if result.is_win else None)
            if not row[-1]:
                raise ValueError('立直待牌的荣和计分失败')
            scores.append(row)
        by_kind = Counter()
        for t,count,_,_ in scores:
            by_kind[TILES[index(t)]] += count
        if dict(by_kind)!=dict(options) or sum(by_kind.values())!=n:
            raise ValueError('荣和待牌与可见有效牌不一致')
        examples.append(dict(discard=tile,blocked=[TILES[i] for i in blocked],scores=scores))
    return examples


def add_continuations(deck, archive):
    cpu = None
    todo = defaultdict(list)
    for card in deck:
        todo[card['game']].append(card)
    for meta, events in games(archive,2026,sources(),Counter()):
        if meta['game'] not in todo:
            continue
        hands = list(rounds(events))
        for card in todo.pop(meta['game']):
            if card['seat'] != meta['seat'] or card['who'] != meta['name']:
                raise ValueError('实战题目座位不一致')
            row = hands[card['hand']]
            card.update(public_marks(row[:card['step']+1],card['rivers']))
            card['later'] = public_continuation(row,meta['seat'],card['step'])
            if card['kind']=='reach' and 'audit' in card:
                # 两版的差异若涉及立直，必须继续走到宣言牌。取牌前的观察和动作集合仍与实战核对。
                from konten_branches import Continuation, policy
                from dev.arena_local import CPU
                from engine import Act, action_id, code
                if cpu is None:
                    cpu = CPU(4)
                plan = 'base' if card['audit']['base']==37 else 'style'
                trial = Continuation(dict(view=card,action=card['answer'],name=card['who']),
                                     row[:card['step']+1],row[card['step']+1:card['step']+3],
                                     4711,card['audit']['contextual'])
                policy([trial],cpu)
                trial.check_view()
                if any(action_id(getattr(trial,p))!=card['audit'][p] for p in ('base','style')):
                    raise ValueError('立直首选无法复现')
                if trial.step(plan) is not None:
                    raise ValueError('立直后未进入选牌')
                policy([trial],cpu)
                action = trial.moves[card['seat']]
                if action.action_type!=Act.Discard or code(action.tile) not in card['tiles']:
                    raise ValueError('立直宣言牌无法复原')
                card['audit']['declaration'] = code(action.tile)
            if card['kind']=='reach':
                card['ron'] = ron_examples(card,row[:card['step']+1])
    if todo:
        raise ValueError('实战题面无法与原局对齐')


def walk_through(table,archive,used,exclude=()):
    # 单独挑未出现在单题中的实战小局，按练习内容平衡抽样，不看和牌、放铳或得点结果。
    occupied = {(c['game'],c['hand']) for c in used}
    known = defaultdict(dict)
    pool = defaultdict(list)
    for r in table['data']:
        key = r['game'],r['hand']
        known[key][r['step']] = r
    for key,steps in sorted(known.items()):
        if key not in occupied:
            pool[next(iter(steps.values()))['name']].append(key)
    # 后加的对照题只排除冲突小局，不改变原有题库的抽样顺序和用户跟打进度。
    occupied.update((c['game'],c['hand']) for c in exclude)
    needed = {key[0] for key in known}
    records = {meta['game']:(meta,list(rounds(events)))
               for meta,events in games(archive,2026,sources(),Counter()) if meta['game'] in needed}
    episodes, checked = [], {}
    rng = random.Random(221226)
    for who in SEATS:
        rng.shuffle(pool[who])
        seen = set()
        for category in ('reach','safe','call','honor'):
            for key in sorted(pool[who],key=lambda k:k[0] in seen):
                if key in occupied:
                    continue
                evidence = known[key]
                if not any(r['k']==category and (category!='call' or r['human']) for r in evidence.values()):
                    continue
                game,j = key
                meta,hands = records[game]
                events = hands[j]
                if key not in checked:
                    checked[key] = sequence_steps(meta,j,events)
                rows = checked[key]
                if len(rows)<7 or rows[0]['turn']>1:
                    continue
                decisions = {r['step']:(r['k'],r['action']) for r in rows if r['k'] in KINDS}
                if decisions!={i:(r['k'],r['action']) for i,r in evidence.items()}:
                    raise ValueError('逐巡练习和原始样本有出入')
                cards = []
                for idx,rec in enumerate(rows):
                    v = card_view(rec)
                    i = v['step']
                    v.update(public_marks(events[:i+1],v['rivers']))
                    # 只展示走到下一次选择之前的内容，不把后一道题的实战答案提前揭晓。
                    stop = rows[idx+1]['step']+1 if idx+1<len(rows) else None
                    v['later'] = public_continuation(events,meta['seat'],i,stop)
                    if v['kind']=='reach':
                        v['ron'] = ron_examples(v,events[:i+1])
                    cards.append(v)
                episodes.append(cards)
                seen.add(game)
                occupied.add(key)
                break
            else:
                raise ValueError('所选题库不足以组成完整的逐巡练习')
    rng.shuffle(episodes)
    return episodes


def fork_index(path):
    rows = [json.loads(s) for s in read(path).splitlines()]
    audit = rows.pop()['audit']
    index = {(r['game'],r['hand'],r['step'],r['kind']):r for r in rows}
    if len(index) != len(rows):
        raise ValueError('相同实战机会被重复采样')
    return index, audit


def same_board_profiles(test, archive, forks, deck):
    """固定每题的可见牌和候选顺序，只替换三位基础陪练的偏好。"""
    from itertools import islice
    from dev.arena_local import CPU
    from engine import action_id, visible
    from konten_branches import anchors, Continuation, policy
    from konten_practice import reordered
    original,_ = fork_index(forks)
    split_deck = []
    def prompt(r):
        return r['game'],r['hand'],r['step'],r['k']
    counts = {k:[0,0,0,0,0] for k in KINDS}
    selected = {(v['game'],v['hand'],v['step'],v['kind']):v for v in deck}
    lessons = (p for p in anchors(test,archive,Counter()) if prompt(p[0]) in original)
    cpu = CPU(4)
    while batch := list(islice(lessons,48)):
        trials = [Continuation(r,es,answer,4711) for r,es,answer in batch]
        policy(trials,cpu)
        for trial in trials:
            trial.check_view()
            r, seat = trial.rec,trial.seat
            key = prompt(r)
            base = original.pop(key)['actions']
            history = [visible(e,seat) for e in trial.prefix]
            choices = [action_id(reordered(trial.states[seat],history,trial.initial,who,Counter())[0][0])
                       for who in SEATS]
            if (action_id(trial.base)!=base['base'][0] or choices[SEATS.index(r['name'])]!=base['style'][0]
                    or not set(choices)<={r['yes'],r['no']}):
                raise ValueError('相同实战起点的陪练选择或原生动作未能复现')
            tally = counts[r['k']]
            tally[0] += 1
            tally[1] += int(len(set(choices))>1)
            for i,n in enumerate(choices,2):
                tally[i] += int(n==r['yes'])
            if key in selected:
                selected.pop(key)['audit']['profiles'] = choices
            if len(set(choices))>1:
                v = card_view(r)
                v['profiles'] = choices
                if 37 in choices:
                    # 宣言牌只能由本家在立直后的实际合法动作里选择，不能沿用实战答案。
                    trial.style = next(a for a,_ in trial.initial if action_id(a)==37)
                    if trial.step('style') is not None:
                        raise ValueError('陪练立直后缺少选牌')
                    policy([trial],cpu)
                    discard = trial.moves[seat]
                    if action_id(discard)>=37 or code(discard.tile) not in v['tiles']:
                        raise ValueError('陪练立直宣言牌不合法')
                    v['demoDeclaration'] = code(discard.tile)
                split_deck.append(v)
    if original or selected:
        raise ValueError('相同局面下的陪练复核有缺失')
    random.Random(221230).shuffle(split_deck)
    return counts,split_deck


def cases_audit(first, second, stress, test):
    # 仅比较完全相同的实战起点。两次原生相对实战的得点必须逐次相等。
    original, _ = fork_index(first)
    current, _ = fork_index(second)
    records = {(r['game'],r['hand'],r['step'],r['k']):r for r in test['data']}
    if original.keys()!=current.keys():
        raise ValueError('实战对照缺少局面')
    frequencies = {k:np.zeros(5,dtype=int) for k in KINDS}
    changed = {}
    for key, row in current.items():
        old, rec = original[key], records[key]
        if (not row.get('contextual') or old.get('contextual') or
                any(old['actions'][m]!=row['actions'][m] for m in ('human','base')) or
                not np.array_equal(np.asarray(row['diff'])[:,0],np.asarray(old['diff'])[:,0])):
            raise ValueError('两次实验的首步或原生续打不一致')
        ids = [old['actions']['base'][0],old['actions']['style'][0],row['actions']['style'][0]]
        if (row['name'] != rec['name'] or row['actions']['human'][0]!=rec['action'] or
                any(i not in (rec['yes'],rec['no']) for i in ids)):
            raise ValueError('模拟首选不在同一个实战机会中')
        frequencies[row['kind']] += [1,rec['human'],*[int(i==rec['yes']) for i in ids]]
        if row['changed']:
            changed[key] = row
    result = dict(choices={k:row.tolist() for k,row in frequencies.items()},
                  reused=sum(bool(r.get('reused')) for r in current.values()))
    if not stress:
        return result,[]
    return stress_audit(result,stress,changed,records,True)


def stress_audit(result,stress,changed,records,contextual):
    deck = []
    deep, audit = fork_index(stress)
    if not deep or deep.keys() != changed.keys() or len(deep) != audit.get('stress'):
        raise ValueError('没有完整复核改选局面')
    grouped = defaultdict(lambda:np.zeros(3))
    repeats = len(next(iter(deep.values()))['diff'])
    for key, rec in deep.items():
        base = changed[key]
        count = len(base['diff'])
        if (bool(rec.get('contextual'))!=contextual or bool(base.get('contextual'))!=contextual
                or rec['name']!=base['name'] or not rec['changed'] or rec['actions']!=base['actions']
                or rec['diff'][:count]!=base['diff'] or len(rec['diff'])!=repeats or repeats<=count):
            raise ValueError('加量复核与原始动作、牌山不一致')
        # 保存每种选择相对实战的局均得点。题面不能暴露其他三家的手牌或原始牌山。
        pairs = np.asarray(rec['diff'],dtype=float)
        if pairs.shape!=(repeats,2) or not np.isfinite(pairs).all():
            raise ValueError('复核得点无效')
        means = pairs.mean(axis=0)
        grouped[rec['game']] += [*means,1]
        card = card_view(records[key])
        card['audit'] = dict(base=rec['actions']['base'][0], style=rec['actions']['style'][0],
                             delta=means.tolist(), repeats=repeats, contextual=contextual)
        deck.append(card)
    matrix = np.stack(list(grouped.values()))
    rng = np.random.default_rng(31122)
    samples = matrix[rng.integers(len(matrix),size=(10000,len(matrix)))].sum(axis=1)
    def mean_gain(m):
        diff = m[...,1] - m[...,0]
        return diff / m[...,2]
    result['stress'] = dict(games=len(matrix),n=len(deck),repeats=repeats,
                            gain=float(mean_gain(matrix.sum(axis=0))),
                            bounds=np.quantile(mean_gain(samples),[.025,.975]).tolist())
    random.Random(61221).shuffle(deck)
    impacts = np.array([v['audit']['delta'][1]-v['audit']['delta'][0] for v in deck])
    largest = int(np.argmax(np.abs(impacts)))
    result['stress'].update(median=float(np.median(impacts)),highest=largest,
                            positive=int((impacts>0).sum()),negative=int((impacts<0).sum()),
                            without=float(np.delete(impacts,largest).mean()) if len(impacts)>1 else None)
    return result, deck


def external_table(table, known):
    evidence = sources(ROOT/'konten_external.json')
    ids = {r['game'] for r in table['games']}
    if table['year']!=2026 or len(ids)!=len(table['games']) or set(known)&ids:
        raise ValueError('额外样本缺失或与主样本重合')
    info = []
    for (name,date), meta in evidence.items():
        rows = [g for g in table['games'] if g['name']==name and g['date']==date]
        if not rows or name in SEATS or any(g['source']!=meta['source'] for g in rows):
            raise ValueError('实况账号或日期不一致')
        info.append(dict(**meta, games=len(rows), hands=sum(g['hands'] for g in rows),
                         patterns=percentages(table,name)))
    if sum(a['games'] for a in info)!=len(ids):
        raise ValueError('存在未经复核的账号')
    return info


def trial_pairs(original, candidate):
    # 两版按种子配对。完全重复的原生对照只能算一次有效对照。
    def batches(paths, styles):
        result = {}
        for path in paths:
            for line in read(path).splitlines():
                rows = json.loads(line)['games']
                raw = next(g for g in rows if all(s['name']=='raw' for s in g['seats']))
                if raw['seed'] in result:
                    raise ValueError('对照牌山重复')
                result[raw['seed']] = (raw, checked(rows,styles))
        return result
    old, new = batches(original,STYLES), batches(candidate,CASES)
    if old.keys()!=new.keys() or any(old[s][0]!=new[s][0] for s in old):
        raise ValueError('两轮牌山或原生对照结果不同，无法配对')
    def effect(a):
        rates = a[...,0]/a[...,3]
        return rates[...,1,:]-rates[...,0,:]
    def combined(a):
        # 只汇总单席替换，四座等轮换。用总小局作分母，保持各牌山和两版之间的相关性。
        seats = a[...,1:4,:].sum(axis=-2)
        raw = a[...,0,:]
        gain = seats[...,0]/seats[...,3] - raw[...,0]/raw[...,3]
        return np.concatenate((gain, np.diff(gain,axis=-1)),axis=-1)
    # 与单轮汇总使用同一组重采样下标，使同一个对照在两个表里的区间逐位一致。
    rng = np.random.default_rng(241221)
    samples, pooled = [], []
    blocks = np.array([[old[s][1],new[s][1]] for s in sorted(old)])
    for _ in range(100):
        selected = rng.integers(len(blocks),size=(50,len(blocks)))
        resampled = blocks[selected].sum(axis=1)
        samples.append(effect(resampled))
        pooled.append(combined(resampled))
    return dict(repeated=len(blocks),hands=sum(r[0]['hands'] for r in old.values()),
                gain=effect(blocks.sum(axis=0)).tolist(),
                pooled=combined(blocks.sum(axis=0)).tolist(),
                pooledBounds=np.quantile(np.concatenate(pooled),[.025,.975],axis=0).tolist(),
                bounds=np.quantile(np.concatenate(samples),[.025,.975],axis=0).tolist())


def replication(first, repeat):
    if not first or first['fit']!=repeat['fit']:
        raise ValueError('复核必须使用基础版的同一组参数')
    if not (repeat['first']>first['last'] or first['first']>repeat['last']):
        raise ValueError('独立复核牌山与首轮重叠')
    if repeat['seeds']!=first['seeds'] or any(
            t['last']-t['first']+1!=t['seeds'] for t in (first,repeat)):
        raise ValueError('两轮牌山数量或范围不完整')
    return repeat


def build(train, test, trial, branches, archive=None, *, external=None, second=None,
          stress=None, second_trial=None, repeat=None, core_stress=None):
    if train['year'] != 2024 or test['year'] != 2026 or fit_model(train) != load():
        raise ValueError('数据与训练版本不一致')
    days = Counter((g['name'],g['date'],g['source'],g['level']) for t in (train,test) for g in t['games'])
    counters = Counter(g['game'] for t in (train,test) for g in t['games'])
    # 本研究每场只匹配到一席。将来若有同桌样本，必须单独处理座位相关性。
    if max(counters.values()) != 1 or any(r['game'] not in counters for r in test['data']):
        raise ValueError('实战编号未对齐或重复')
    deck = cards(test)
    extra, details, trial2, fork2, core = [], None, None, None, []
    if second:
        if not branches or fit_cases(train)!=cases():
            raise ValueError('缺少首批实验或情境统计不匹配')
        fork2 = paired_forks(second,test)
        details,extra = cases_audit(branches,second,stress,test)
        if core_stress:
            original,_ = fork_index(branches)
            records = {(r['game'],r['hand'],r['step'],r['k']):r for r in test['data']}
            changed = {key:r for key,r in original.items() if r['changed']}
            basics,core = stress_audit({},core_stress,changed,records,False)
            details['core'] = basics['stress']
            if stress:
                # 两版做出完全相同的选择时，复算的每一副余牌都要产生相同结果。
                deep,_ = fork_index(stress)
                earlier,_ = fork_index(core_stress)
                overlap = [key for key in earlier.keys() & deep.keys()
                           if earlier[key]['actions']==deep[key]['actions']]
                if any(earlier[key]['diff']!=deep[key]['diff'] for key in overlap):
                    raise ValueError('相同改选的两轮重排结果不一致')
                details['overlap'] = len(overlap)
    elif stress or second_trial or core_stress:
        raise ValueError('请补充情境陪练的实战复核')
    contrasts = None
    if second_trial:
        if not trial:
            raise ValueError('不能缺少第一批牌山')
        trial2 = summary(second_trial,CASES)
        contrasts = trial_pairs(trial,second_trial)
    examples = []
    if archive and core:
        details['profiles'],examples = same_board_profiles(test,archive,branches,core)
    single = [*deck,*extra,*core,*examples]
    linked = followups(test,single)
    episodes = []
    if archive:
        add_continuations([*single,*linked],archive)
        episodes = walk_through(test,archive,[*deck,*extra,*core],exclude=[*examples,*linked])
    base, context = fit_model(train,level='gap'),fit_model(train,level='context')
    losses, bounds = calibration(test,base,context)
    firsts = once(test['data'],lambda r:r['k'])
    sensitivity = []
    for who in [None,*SEATS]:
        rows = firsts if who is None else [r for r in test['data'] if r['name']!=who]
        loss, limits = calibration(dict(data=rows),base,context)
        sensitivity.append(dict(excluded=who,loss=loss,bounds=limits))
    initial = summary(trial) if trial else None
    replicate = replication(initial,summary(repeat)) if repeat else None
    return dict(records=len(counters), sessions=[[*key,n] for key,n in sorted(days.items())],
                totals=[human(t) for t in (train,test)], counts=[len(t['data']) for t in (train,test)],
                excluded=sum(t['audit'].get('contested',0) for t in (train,test)),
                calibration=losses, lossBounds=bounds, sensitivity=sensitivity,trial=initial,repeat=replicate,
                branches=paired_forks(branches,test) if branches else None,
                compare=details, advanced=extra, core=core, linked=linked, trial2=trial2, branches2=fork2, contrasts=contrasts,
                external=external_table(json.loads(read(external)),counters) if external else [],
                cards=deck, examples=examples, episodes=episodes, tiles=TILES, archive=ARCHIVE + '/tree/' + REVISION)


def render(data):
    payload = json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False)
    payload = payload.replace('<', r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    return read(ROOT / 'konten_lab.html').replace('<!--STUDY-DATA-->',payload)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('train',type=Path)
    p.add_argument('test',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('--trial',nargs='+',type=Path)
    p.add_argument('--branches',type=Path)
    p.add_argument('--second',type=Path)
    p.add_argument('--second-trial',nargs='+',type=Path)
    p.add_argument('--repeat',nargs='+',type=Path,help='基础版新牌山的独立复核')
    p.add_argument('--core-stress',type=Path,help='基础版首选分歧加量复核')
    p.add_argument('--external',type=Path)
    p.add_argument('--stress',type=Path)
    p.add_argument('--archive',type=Path,help='补充解题后的实际出牌顺序')
    args = p.parse_args()
    result = build(json.loads(read(args.train)),json.loads(read(args.test)),args.trial,args.branches,args.archive,
                   external=args.external,second=args.second,stress=args.stress,
                   second_trial=args.second_trial,repeat=args.repeat,core_stress=args.core_stress)
    html = render(result)
    args.output.write_text(html,'utf8')
    print(result['records'],'场',len(result['cards']),'基础题',len(result['core']),'练习桌题',
          len(result['advanced']),'情境题',len(result['episodes']),'组跟打',len(html),'字符')


if __name__ == '__main__':
    main()
