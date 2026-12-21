"""复核自家偏好的实际作用。先确定同一个决策机会，再分别统计实战和各策略的处理。"""
from collections import Counter
import hashlib
import json

from engine import PlayerState, TILES, code, from_mjai, label, visible
from konten_exam import NAMES, fresh, positions
from konten_history import sampled
from konten_home import KINDS
from konten_practice import tiles
from konten_records import rounds
import konten_risk
from konten_study import snapshot


def text_action(move):
    index = move[0]
    if index<37:
        return '打'+label(TILES[index])
    if index==37:
        return '立直打'+label(from_mjai(move[3]))
    if index==45:
        return '跳过'
    # 用实体编号排成顺子，直接对字符串排序会把中间的赤五排到最左。
    called = [code(i) for i in sorted([move[1],*move[2]])]
    return ('碰' if index==41 else '吃')+' '.join(label(t) for t in called)


def preview(rec,prefix,row):
    seat = rec['view']['seat']
    events = [visible(e,seat) for e in prefix]
    view = snapshot(events,seat)
    state = PlayerState(seat)
    for e in events:
        state.update(json.dumps(e))
    title = '东南西北'['ESWN'.index(view['wind'])]+str(view['kyoku'])+'局'
    wind = '东南西北'[(seat-view['oya'])%4]
    action = '摸入'
    if rec['k']=='call':
        action = ('自家','下家','对家','上家')[(view['last']-seat)%4]+'打出'
    return dict(game=rec['game'],seat=seat,name=rec['name'],hand=rec['hand'],step=rec['step'],
                table=f"{title} {view['honba']}本场 · 自风{wind} · {view['scores'][seat]} 点",
                tiles=list(map(label,tiles(state))),melds=[[label(t) for t in meld]
                for meld in view['melds'][seat]],event=action+label(view['tile']),
                marker=[label(t) for t in view['dora']],
                actions={k:text_action(row['plans'][k]) for k in NAMES})


def review(root,years,rows):
    # 首步重建时已逐一核对合法动作和可见编码。这里再由原牌谱核定每个分母与实战答案。
    lookup = {(r['game'],r['hand'],r['step']):r for r in rows}
    direct=[]
    counts = {k:Counter() for k in KINDS}
    contexts = {k:[Counter(),Counter()] for k in KINDS}
    picks,examples = {},{}
    for year in years:
        if year in ('history','earlier'):
            stream = sampled(root,Counter(),before=year=='earlier')
        else:
            stream = fresh(root/f'konten-study-{year}.tar',year,Counter())
        for meta,events in stream:
            hands=list(rounds(events))
            for rec,prefix,_ in positions(meta,events,Counter()):
                loc = rec['game'],rec['hand'],rec['step']
                if loc not in lookup:
                    continue
                row = lookup.pop(loc)
                kind = row['kind']
                if (kind!=rec['k'] or row['plans']['human'][0]!=rec['action']
                        or any(move[0] not in rec['view']['ids'] for move in row['plans'].values())):
                    raise ValueError('公开实战与续打首步不对应')
                if kind!='call':
                    tail=hands[rec['hand']][rec['step']+1:]
                    direct.append(konten_risk.check(rec,prefix,tail,row))
                if kind not in KINDS:
                    continue
                if not rec['yes']:
                    raise ValueError('牌风动作分组丢失')
                counts[kind]['n']+=1
                counts[kind]['changed']+=int(row['change'])
                bucket=contexts[kind][rec['context']]
                bucket['n']+=1
                for name in NAMES:
                    counts[kind][name]+=int(row['plans'][name][0] in rec['yes'])
                    bucket[name]+=int(row['plans'][name][0] in rec['yes'])
                if row['change']:
                    was=row['plans']['planned'][0] in rec['yes']
                    now=row['plans']['style'][0] in rec['yes']
                    if was==now:
                        raise ValueError('改选没有改变对应类别的实际选择')
                    counts[kind]['added' if now else 'removed']+=1
                # 例子按公开编号的散列排序。不能由输赢或模型对错来决定哪一手展示。
                token = hashlib.sha256(repr(loc).encode()).digest()
                if row['change'] and (kind not in picks or token<picks[kind]):
                    picks[kind]=token
                    examples[kind]=preview(rec,prefix,row)
    if lookup or len(direct)+counts['call']['n']!=len(rows):
        raise ValueError('有实战决策未完成复核')
    return dict(counts=counts,contexts=contexts,examples=examples,risk=konten_risk.results(direct))
