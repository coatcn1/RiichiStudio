"""从已校验的公开四麻文件构建离线练习统计。训练、复核按年份拆分。"""
from collections import Counter
from pathlib import Path
import argparse
import json
import sys

import numpy as np

from engine import PlayerState, TILES, visible, from_mjai, index
from konten_records import ROOT, games, outcome, rounds, sources
from konten_practice import CASE_GAP, SEATS, KINDS, context_group, tiles, question, depth, riichi_safe


def observed(events, pos, seat, kind):
    # 只在特征冻结后读取下一步作为标签。别人抢碰、荣和、流局等都不能推断为主动跳过。
    for e in events[pos+1:]:
        if e['type'] not in ('reach_accepted', 'dora'):
            break
    else:
        return None
    if kind == 'call' and e['type'] == 'tsumo':
        return 45
    if e.get('actor') != seat:
        return None
    if e['type'] == 'pon':
        return 41
    if e['type'] == 'chi':
        x = index(from_mjai(e['pai']))
        return 38 + sum(index(from_mjai(t)) < x for t in e['consumed'])
    if e['type'] == 'reach':
        return 37
    if e['type'] == 'dahai':
        return TILES.index(from_mjai(e['pai']))
    return None


def snapshot(events, seat):
    """练习题只展示自家视角。副露从河中拿走的牌只记一次。"""
    start = events[0]
    rivers = [[] for _ in range(4)]
    melds = [[] for _ in range(4)]
    dora = [from_mjai(start['dora_marker'])]
    reached = []
    scores = start['scores'].copy()
    for e in events[1:]:
        a = e.get('actor')
        k = e['type']
        if k == 'dahai':
            rivers[a].append(from_mjai(e['pai']))
        if k in ('pon', 'chi', 'daiminkan', 'ankan'):
            meld = list(map(from_mjai, e['consumed']))
            if k != 'ankan':
                tile = from_mjai(e['pai'])
                if rivers[e['target']].pop() != tile:
                    raise ValueError('副露与可见牌河不一致')
                meld.append(tile)
            melds[a].append(sorted(meld, key=index))
        if k == 'kakan':
            tile = from_mjai(e['pai'])
            group = next(g for g in melds[a] if all(index(t) == index(tile) for t in g))
            group.append(tile)
        if k == 'dora':
            dora.append(from_mjai(e['dora_marker']))
        if k == 'reach':
            reached.append(a)
        if k == 'reach_accepted':
            scores[a] -= 1000
    return dict(scores=scores, seat=seat, oya=start['oya'], wind=start['bakaze'],
                kyoku=start['kyoku'], honba=start['honba'], reaches=reached,
                rivers=rivers, melds=melds, dora=dora, last=events[-1]['actor'],
                tile=from_mjai(events[-1]['pai']))


def opportunities(meta, events, audit, cards=False):
    seat = meta['seat']
    for j, row in enumerate(rounds(events)):
        state = PlayerState(seat)
        history = []
        for i, event in enumerate(row):
            if event['type'] in ('hora', 'ryukyoku'):
                continue
            current = visible(event, seat)
            history.append(current)
            act = state.update(json.dumps(current, separators=(',', ':')))
            if not act.can_act or current['type'] not in ('dahai', 'tsumo'):
                continue
            if state.self_riichi_declared or act.can_agari or act.can_kan or act.can_ryukyoku:
                continue
            tensor, mask = state.encode_obs(4, False)
            ids = tuple(int(k) for k in np.flatnonzero(mask))
            q = question(state, history, ids)
            if q is None:
                continue
            actual = observed(row, i, seat, q.kind)
            if actual is None:
                audit['contested' if q.kind == 'call' else 'unknown'] += 1
                continue
            if actual not in ids:
                audit['illegal'] += 1
                continue
            rec = dict(game=meta['game'], name=meta['name'], hand=j, step=i, k=q.kind,
                       x=list(q.features), turn=q.turn, depth=q.shanten, threat=q.threat,
                       human=int(actual in q.yes), action=actual)
            if q.kind == 'reach' and actual != 37:
                rest = tiles(state)
                rest.remove(TILES[actual])
                rec['breaks'] = depth(rest) > 0
            if cards:
                view = dict(snapshot(history, seat), tiles=tiles(state), ids=ids,
                            source=meta['source'], level=meta['level'])
                if q.kind == 'safe':
                    view['safe'] = sorted(riichi_safe(history, view['reaches'][0]))
                if actual == 37:
                    # 宣言后的打牌只进入复盘答案，绝不进入模型观察。
                    rec['declaration'] = from_mjai(next(e['pai'] for e in row[i+1:]
                                                        if e['type'] == 'dahai' and e['actor'] == seat))
                rec['view'] = view
            yield rec, (tensor, mask), q


def sequence_steps(meta, hand, events):
    """按本家实际视角串起普通弃牌和鸣牌后的选择。不能确定动作的整局不入选。"""
    seat = meta['seat']
    state = PlayerState(seat)
    history, steps = [], []
    for i,event in enumerate(events):
        kind = event['type']
        if kind in ('hora','ryukyoku'):
            break
        current = visible(event,seat)
        history.append(current)
        act = state.update(json.dumps(current,separators=(',',':')))
        if not act.can_act or state.self_riichi_declared:
            continue
        if act.can_agari:
            # 只把实际和牌作为结局。放弃和牌、选杠、九种九牌暂不编作该类练习。
            if not any(e['type']=='hora' and e.get('actor')==seat for e in events[i+1:i+4]):
                return []
            break
        if act.can_kan or act.can_ryukyoku or kind not in ('dahai','tsumo','chi','pon'):
            return []
        ids = tuple(int(v) for v in np.flatnonzero(state.encode_obs(4,False)[1]))
        if len(ids)<2:
            continue
        q = question(state,history,ids)
        k = q.kind if q else 'discard'
        if (kind=='dahai' and k!='call') or (k=='discard' and any(n>=37 for n in ids)):
            return []
        # 先保存可见信息，再单独读取实战选择作为揭晓答案。
        tiles_now = tiles(state)
        view = dict(snapshot(history,seat),tiles=tiles_now,ids=ids,source=meta['source'],
                    level=meta['level'],meldTurn=kind in ('chi','pon'))
        if k=='safe':
            view['safe'] = sorted(riichi_safe(history,view['reaches'][0]))
        actual = observed(events,i,seat,k)
        if actual not in ids:
            return []
        row = dict(game=meta['game'],name=meta['name'],hand=hand,step=i,k=k,view=view,
                   action=actual,turn=state.at_turn,depth=depth(tiles_now))
        if q:
            row.update(human=int(actual in q.yes),threat=q.threat,x=q.features)
        if actual==37:
            declaration = events[i+2] if i+2<len(events) else {}
            if declaration.get('type')!='dahai' or declaration.get('actor')!=seat:
                return []
            row['declaration'] = from_mjai(declaration['pai'])
        steps.append(row)
    return steps


def extract(year, path, dest, model, size, index=None):
    audit, outcomes, decisions = Counter(), [], []
    batch = []

    def flush():
        if not batch:
            return
        for (record, _, q), scores in zip(batch, model([b[1] for b in batch]), strict=True):
            yes = max(q.yes, key=scores.__getitem__)
            no = max(q.no, key=scores.__getitem__)
            record.update(gap=float(scores[yes]-scores[no]), yes=yes, no=no)
            decisions.append(record)
        batch.clear()

    for meta, events in games(path, year, sources() if index is None else index, audit):
        outcomes.append(dict(meta, **outcome(events, meta['seat'])))
        for item in opportunities(meta, events, audit, cards=year == 2026):
            batch.append(item)
            if len(batch) == size:
                flush()
    flush()
    if not outcomes or not decisions:
        raise ValueError('实况日期与档案不匹配')
    dest.write_text(json.dumps(dict(year=year, audit=audit, games=outcomes, data=decisions),
                               ensure_ascii=False, separators=(',', ':'), allow_nan=False), 'utf8')
    print(year, audit, Counter(r['name'] for r in outcomes), Counter(r['k'] for r in decisions),
          '局数', sum(r['hands'] for r in outcomes), flush=True)


def sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -35, 35)))


def fit_model(table, *, level='personal'):
    if table['year'] != 2024 or any(not rec['game'].startswith('24') for rec in table['data']):
        raise ValueError('禁止使用留出数据拟合')
    if level not in ('gap','context','personal'):
        raise ValueError('未知的拟合条件')
    fit = {}
    for kind in KINDS:
        rows = [rec for rec in table['data'] if rec['k'] == kind]
        if not rows:
            raise ValueError('训练集中缺少对应机会')
        matrix = np.array([[np.clip(r['gap'], -2., 2.), *r['x'],
                            *[int(r['name'] == who) for who in SEATS]] for r in rows])
        # 对照模型在同一批实战上重新拟合，均保留截距。消去的列在正则约束下系数始终为零。
        if level=='gap':
            matrix[:,2:] = 0
        elif level=='context':
            matrix[:,-len(SEATS):] = 0
        labels = np.array([r['human'] for r in rows])
        # 小样本向全体均值收缩。截距、局面和个人项分别正则，禁止在复核集上选择权重。
        penalty = np.array([.5, 2., *([10.] * (len(rows[0]['x']) - 1)), *([8.] * len(SEATS))])
        w = np.zeros(len(penalty))
        for _ in range(40):
            p = sigmoid(matrix @ w)
            grad = matrix.T @ (p - labels) + w * penalty
            hessian = (matrix.T * (p * (1-p))) @ matrix + np.diag(penalty)
            step = np.linalg.solve(hessian, grad)
            w -= step
            if np.max(np.abs(step)) < 1e-8:
                break
        if not np.all(np.isfinite(w)) or w[0] <= 0:
            raise ValueError('训练异常，保留原参数')
        fit[kind] = dict(slope=round(w[0], 7), context=w[1:-3].round(7).tolist(),
                         seat=dict(zip(SEATS, w[-3:].round(7).tolist(), strict=True)), count=len(rows))
    return fit


def fit_cases(table):
    if table['year'] != 2024 or any(not rec['game'].startswith('24') for rec in table['data']):
        raise ValueError('禁止使用留出数据拟合')
    cases = {k:[{who:[[0,0],[0,0]] for who in ('all',*SEATS)} for _ in range(2)]
             for k in ('call','reach','safe')}
    taken = set()
    for r in sorted(table['data'],key=lambda v:v['step']):
        k = r['k']
        if k not in cases or abs(r['gap']) > CASE_GAP:
            continue
        g = context_group(k,r['x'][3],r['threat'],r['depth'],r['turn'])
        key = r['game'], r['hand'], k, g
        if key in taken:
            continue
        taken.add(key)
        for who in ('all',r['name']):
            entry = cases[k][g][who][int(r['gap'] > 0)]
            entry[0] += r['human']
            entry[1] += 1
    return cases


def main():
    p = argparse.ArgumentParser(description='离线四麻实况研究，仅使用本地文件')
    p.add_argument('--archive', type=Path)
    p.add_argument('--year', type=int, choices=(2024, 2026))
    p.add_argument('--gpu', action='store_true')
    p.add_argument('--external',action='store_true',help='核对未参与拟合的两个公开账号，数据独立保存')
    p.add_argument('--fit', type=Path)
    p.add_argument('--cases',action='store_true',help='配合 --fit 生成相近局面统计')
    p.add_argument('output', type=Path)
    args = p.parse_args()
    if args.external and (args.year != 2026 or args.fit):
        p.error('外部复核只读取 2026 年的独立账号')
    if args.fit:
        fit = fit_cases if args.cases else fit_model
        result = fit(json.loads(args.fit.read_text('utf8')))
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', 'utf8')
        return
    if not args.year or not args.archive:
        p.error('需要同时指定 --year 和 --archive')
    if args.gpu:
        sys.path.insert(0, str(ROOT / 'dev'))
        from arena_gpu import GPU
        model = GPU(32)
    else:
        from engine import session
        def model(batch):
            x, mask = zip(*batch)
            return session('Mortal-S42-onnx').run(None, {'obs':np.stack(x), 'mask':np.stack(mask)})[0]
    index = sources(ROOT/'konten_external.json') if args.external else None
    extract(args.year, args.archive, args.output, model, 32,index)


if __name__ == '__main__':
    main()
