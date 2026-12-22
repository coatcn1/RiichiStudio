"""四麻离线实战牌风。自家采用三个基础模型的多数选择，对手可分别使用各自的统计偏好。"""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import hashlib
import math
import json

from riichienv import calculate_shanten
from engine import TILES, action_id, from_mjai, index, normal

# 下标与分析报告和练习设置的座位顺序一致。
SEATS = ('千羽黒乃', '鴨神にゅう', 'mark_ver2')
CASE_GAP = .60
KINDS = {'call': '吃碰', 'reach': '立直', 'safe': '打现物', 'honor': '留孤张役牌'}
CHOICES = {'call': ('保留跳过', '选择吃碰'), 'reach': ('先不立直', '宣告立直'),
           'safe': ('选择非现物', '选择现物'), 'honor': ('先切孤张役牌', '保留孤张役牌')}


def tiles(state):
    hand = [TILES[i] for i, n in enumerate(state.tehai) for _ in range(n)]
    for red, suit in zip(state.akas_in_hand, 'mps', strict=True):
        if red:
            hand[hand.index('5' + suit)] = '0' + suit
    return hand


def depth(hand):
    return calculate_shanten([4 * index(x) for x in hand])


def riichi_safe(events, who):
    # 立直者本人的牌河及其宣言后已经通过的牌。这里的现物只针对这一家。
    safe = set()
    reached = False
    for e in events:
        if e['type'] == 'reach' and e['actor'] == who:
            reached = True
        if e['type'] == 'dahai' and (reached or e['actor'] == who):
            safe.add(normal(from_mjai(e['pai'])))
    return safe


@dataclass(frozen=True)
class Choice:
    kind: str
    yes: tuple
    no: tuple
    features: tuple
    shanten: int
    turn: int
    threat: bool


def question(state, events, ids):
    """一组动作只记一条机会。立直、吃碰、现物与早巡役牌互斥。"""
    seat = state.player_id
    if (not events or events[0]['type'] != 'start_kyoku' or state.self_riichi_declared
            or len(ids) < 2 or any(i in ids for i in (42, 43, 44))):
        return None
    last = events[-1]
    if last['type'] == 'dahai' and 45 in ids and any(i in ids for i in (38, 39, 40, 41)):
        kind = 'call'
        yes = tuple(i for i in ids if i in (38, 39, 40, 41))
    elif last['type'] == 'tsumo' and last['actor'] == seat:
        kind = 'reach' if 37 in ids else 'discard'
        yes = (37,)
    else:
        return None
    start = events[0]
    rivals = [e['actor'] for e in events if e['type'] == 'reach' and e['actor'] != seat]
    turn = state.at_turn
    if kind == 'discard':
        if len(rivals) == 1:
            kind = 'safe'
            safe = riichi_safe(events, rivals[0])
            yes = tuple(i for i in ids if i < 37 and normal(TILES[i]) in safe)
        elif not rivals and turn <= 7:
            # 比较选择留孤张役牌与打掉它。对子、连风的重复定义均不能放大样本量。
            kind = 'honor'
            roles = {31, 32, 33, 27 + 'ESWN'.index(start['bakaze']), 27 + (seat - start['oya']) % 4}
            counts = state.tehai
            yes = tuple(i for i in ids if i < 37 and not (i in roles and counts[i] == 1))
        else:
            return None
    no = tuple(i for i in ids if i not in yes)
    if not yes or not no:
        return None
    hand = tiles(state)
    dist = depth(hand)
    pon = kind == 'call' and 41 in yes
    opened = any(e['type'] in ('pon','chi','daiminkan') and e['actor'] == seat for e in events)
    # 只采用当时能看见的状态。省略起手牌以外的未知牌、后续摸牌、最终得分和段位。
    context = (1, int(dist <= 1), int(turn >= 9), int(opened), int(bool(rivals)),
               int(start['oya'] == seat), int(pon), int(start['bakaze'] != 'E'))
    return Choice(kind, yes, no, context, dist, turn, bool(rivals))


@lru_cache(maxsize=1)
def load():
    return json.loads(Path(__file__).with_name('konten_fit.json').read_text('utf8'))


def decide(choice, values, identity, fit):
    # 只在相同类别的合法动作中取原模型首选。选择立直后仍由原模型选宣言牌。
    positive = max(choice.yes, key=values.__getitem__)
    negative = max(choice.no, key=values.__getitem__)
    margin = float(values[positive] - values[negative])
    model = fit[choice.kind]
    weights = model['context']
    bias = sum(a*b for a,b in zip(choice.features, weights, strict=True))
    common = model['slope'] * margin + bias
    personal = common + model['seat'][identity]
    return positive, negative, margin, common, personal


def context_group(kind, opened, threat, shanten, turn):
    if kind == 'call':
        return int(opened)
    if kind == 'reach':
        return int(threat)
    if kind == 'safe':
        return int(shanten >= 2)
    return int(turn >= 4)


@lru_cache(maxsize=1)
def cases():
    return json.loads(Path(__file__).with_name('konten_cases.json').read_text('utf8'))


def propensity(kind, group, gap, prediction, identity, model):
    """相近选择按真实样本的人次平滑。样本量少时回到全体与带正则的预测。"""
    cohort = model[kind][group]
    sign = int(gap > 0)
    hits, total = cohort['all'][sign]
    own, count = cohort[identity][sign]
    prior = 1 / (1 + math.exp(-prediction))
    # 对同座位的实战给额外权重。一次机会只能向一个分支提供证据。
    return (hits + 2*own + 24*prior) / (total + 2*count + 24)


def disposition(start, seat, identity, kind):
    # 在离线练习中按本家起手确定小局内的一贯倾向。只用本座可见信息，读档后也能复现。
    key = [identity,seat,start['bakaze'],start['kyoku'],start['honba'],sorted(start['tehais'][seat])]
    token = hashlib.sha256(json.dumps(key,separators=(',',':')).encode()).digest()
    level = int.from_bytes(token[:8],'big') / (1 << 64)
    # 低分位偏向吃碰和立直，高分位偏向留足防守空间。
    return 1-level if kind=='safe' else level


def reordered(state, events, ranking, identity, metrics, *, contextual=False, audit=None, key=None):
    """重排候选。key 用于没有引擎动作对象的调用方，返回策略动作编号。"""
    if len(ranking) < 2 or ranking[0][1] is None:
        return ranking
    identify = action_id if key is None else key
    values = {identify(a): q for a, q in ranking}
    trial = question(state, events, tuple(values))
    if trial is None:
        return ranking
    k = trial.kind
    metrics[k + '_opportunity'] += 1
    fit = load()
    if identity is None:
        # 自家只用冻结的基础版。中位数越过阈值等价于至少两份基础版在同一方向达到阈值。
        if contextual:
            raise ValueError('自家基础牌风不使用情境试验')
        yes, no, gap, common, _ = decide(trial, values, SEATS[0], fit)
        votes = [common + fit[k]['seat'][seat] for seat in SEATS]
        prediction = sorted(votes)[1]
    else:
        yes, no, gap, _, prediction = decide(trial, values, identity, fit)
    original = identify(ranking[0][0])
    target = yes if prediction > 0 else no
    eligible = abs(gap) <= .20 and abs(prediction) >= .12
    if contextual and k != 'honor':
        eligible = abs(gap) <= CASE_GAP
        if eligible:
            group = context_group(k,trial.features[3],trial.threat,trial.shanten,trial.turn)
            p = propensity(k, group, gap, prediction, identity, cases())
            target = yes if disposition(events[0], state.player_id, identity, k) < p else no
    # 和牌、杠、九种九牌、立直后强制动作不会进入此处。大分差不改，避免把习惯当作牌力。
    blocked = False
    if original != target and eligible:
        # 从立直改默听须维持听牌，普通牌型偏好也不能增加向听数。
        if k in ('honor','safe') or (k == 'reach' and target != 37):
            def after(tile):
                hand = tiles(state)
                hand.remove(TILES[tile])
                return depth(hand)
            base = 0 if k == 'reach' else after(original)
            if after(target) > base:
                target = original
                blocked = True
        if target != original:
            pos = next(i for i,(a,_) in enumerate(ranking) if identify(a) == target)
            ranking = [ranking[pos], *ranking[:pos], *ranking[pos+1:]]
            metrics['styleChanges'] += 1
            metrics[k + '_changes'] += 1
    metrics[k + '_yes'] += int(identify(ranking[0][0]) in trial.yes)
    if audit is not None:
        topic = {'call':'吃碰', 'reach':'立直', 'safe':'现物', 'honor':'孤张役牌'}[k]
        audit.update(类别=topic, 模型分差=round(abs(gap), 5), 改选=identify(ranking[0][0]) != original)
        if identity is None:
            audit['取舍'] = CHOICES[k][int(identify(ranking[0][0]) in trial.yes)]
            audit['理由'] = ('原生候选差距较大' if abs(gap)>.20 else
                             '没有两份牌风明确支持同一方向' if not eligible else
                             '另一选择会增加向听数' if blocked else
                             '至少两份牌风支持改选' if audit['改选'] else '多数意见与原生相同')
    return ranking


def network_state(pos):
    """只使用该座位已收到的可见事件重建四麻 Mortal 状态。"""
    from engine import PlayerState
    state = PlayerState(pos.seat)
    for event in pos.events:
        state.update(json.dumps(event, separators=(',', ':')))
    return state


def _own(state, events, ranking, metrics, audit, key):
    if (events and len(ranking)>1 and ranking[0][1] is not None
            and events[-1]['type']=='tsumo' and all(key(a)<37 for a,_ in ranking)):
        from four_risk import safer
        values = {key(a):q for a,q in ranking}
        original = key(ranking[0][0])
        target = safer(state, events, values, original, lambda:tiles(state), audit)
        if target != original:
            metrics['styleChanges'] += 1
            metrics['risk_changes'] += 1
            pos = next(i for i,(a,_) in enumerate(ranking) if key(a)==target)
            return [ranking[pos], *ranking[:pos], *ranking[pos+1:]]
    return reordered(state,events,ranking,None,metrics,audit=audit,key=key)


def own_ranking(state, events, ranking, metrics, *, audit=None):
    """网络等没有引擎动作对象的调用方使用。(动作编号, 分数) 按降序排列。"""
    return _own(state,events,ranking,metrics,audit,lambda item:item)


def own_order(state, events, original, planned, metrics, *, audit=None):
    """练习自家和离线评测共用。始终从原生候选计算分差，整场攻守已改选时优先保留。"""
    if not original or not planned:
        return planned
    if original[0][0] != planned[0][0]:
        metrics['matchChanges'] += 1
        if audit is not None:
            audit.update(类别='沿用整场攻守', 改选=False)
        return planned
    return _own(state,events,original,metrics,audit,action_id)


def own_turn(game):
    """只更新本机练习桌的零号座位，调用前由练习桌重建当步的原生候选和攻守排序。"""
    from collections import Counter
    from engine import Game, describe, visible
    if not isinstance(game, Game) or game.players != 4 or game.mode not in (0, 1, 2):
        return
    if not game.choices.get(0) or not game.original:
        return
    start = next(i for i in range(len(game.log)-1, -1, -1) if game.log[i]['type'] == 'start_kyoku')
    events = [visible(e, 0) for e in game.log[start:]]
    audit = dict(类别='沿用原生', 改选=False)
    result = own_order(game.states[0], events, game.original, game.choices[0], Counter(), audit=audit)
    game.choices[0] = result
    audit.update(原生=describe(game.original[0][0]).strip(), 最终=describe(result[0][0]).strip())
    return audit


def sparring(game):
    from collections import Counter
    from engine import Game, visible
    if not isinstance(game, Game) or game.players != 4 or game.mode not in (0, 1, 2):
        return
    start = next(i for i in range(len(game.log)-1, -1, -1) if game.log[i]['type'] == 'start_kyoku')
    for seat, name in enumerate(SEATS, 1):
        if seat not in game.choices:
            continue
        events = [visible(e, seat) for e in game.log[start:]]
        game.choices[seat] = reordered(game.states[seat], events, game.choices[seat], name, Counter())
