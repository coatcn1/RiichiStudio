"""四麻基础牌风的副露风险模型。只从公开事件提取特征，训练标签由离线引擎提供。"""
from collections import Counter
from functools import lru_cache
import json
import math
from pathlib import Path

from engine import TILES, from_mjai, normal

FEATURES = ('常数', '巡目', '三副露', '四副露', '庄家', '明示役牌', '刻子数', '公开宝牌',
            '字牌', '役牌', '幺九数牌', '中张', '筋数', '已见一张', '已见两张以上',
            '字牌已见', '宝牌', '宝牌邻张', '最近通过', '同色副露', '异色副露', '全刻字牌')
MELDS = ('chi','pon','daiminkan','ankan')


class Public:
    def __init__(self, events):
        from analysis_board import dora_of
        self.start = events[0]
        self.rivers = [set() for _ in range(4)]
        self.calls = [[] for _ in range(4)]
        self.discards = []
        self.extra = []
        self.bonus = Counter()
        for e in events:
            kind = e['type']
            if kind in ('start_kyoku','dora'):
                marker = from_mjai(e['dora_marker'])
                self.extra.append(marker)
                self.bonus[dora_of(marker)] += 1
            elif kind == 'dahai':
                t = from_mjai(e['pai'])
                self.extra.append(t)
                self.rivers[e['actor']].add(normal(t))
                self.discards.append(normal(t))
            elif kind in MELDS:
                group = list(map(from_mjai,e['consumed']))
                # 被鸣的牌已经在弃牌事件里统计，不能从剩余进张再扣一次。
                self.extra.extend(group)
                if kind != 'ankan':
                    group.append(from_mjai(e['pai']))
                self.calls[e['actor']].append(group)
            elif kind == 'kakan':
                t = from_mjai(e['pai'])
                self.extra.append(t)
                for g in self.calls[e['actor']]:
                    if len(g)==3 and all(normal(x)==normal(t) for x in g):
                        g.append(t)
                        break
        self.seen = Counter(map(normal,self.extra))

    def opponent(self, who):
        start = self.start
        groups = self.calls[who]
        roles = ['5z','6z','7z',from_mjai(start['bakaze']),str((who-start['oya'])%4+1)+'z']
        sets = [normal(g[0]) for g in groups if normal(g[0])==normal(g[1])==normal(g[2])]
        fans = sum(roles.count(t) for t in sets)
        bonus = sum(self.bonus[normal(t)]+int(t[0]=='0') for g in groups for t in g)
        suits = {g[0][1] for g in groups if g[0][1]!='z'}
        fixed = (1,len(self.discards)/40,len(groups)==3,len(groups)>=4,who==start['oya'],
                 fans,len(sets),bonus)

        def features(tile):
            t = normal(tile)
            if t in self.rivers[who] or self.seen[t]>=3 and t.endswith('z'):
                return None
            n,s = int(t[0]),t[1]
            honor = s=='z'
            suji = sum(str(k)+s in self.rivers[who] for k in (n-3,n+3) if 1<=k<=9) if not honor else 0
            adjacent = not honor and any(str(k)+s in self.bonus for k in (n-1,n+1))
            return fixed+(honor,t in roles,not honor and n in (1,9),not honor and 4<=n<=6,
                          suji,self.seen[t]==1,self.seen[t]>=2,honor and self.seen[t]>0,
                          self.bonus[t]>0,adjacent,t in self.discards[-4:],
                          suits=={s},len(suits)==1 and s not in suits and not honor,
                          len(sets)==len(groups) and honor)
        return fixed,features


@lru_cache(maxsize=1)
def weights():
    model = json.loads(Path(__file__).with_name('four_risk_fit.json').read_text('utf8'))
    w = model['weights']
    if tuple(model['features']) != FEATURES or len(w)!=len(FEATURES) or not all(map(math.isfinite,w)):
        raise ValueError('四麻副露风险参数无效')
    return w


def probability(features):
    if features is None:
        return 0.
    z = sum(x*w for x,w in zip(features,weights(),strict=True))
    return 1/(1+math.exp(-z))


def safer(state,events,values,base,hand,audit):
    """只比较摸牌后的普通弃牌，不能用降低向听效率硬换安全。"""
    seat = state.player_id
    if (state.self_riichi_declared or events[-1]['type']!='tsumo' or events[-1]['actor']!=seat
            or any(e['type']=='reach' for e in events) or any(k>=37 for k in values)):
        return base
    calls = Counter(e['actor'] for e in events if e['type'] in MELDS and e['actor']!=seat)
    if max(calls.values(),default=0)<2:
        return base
    table = Public(events)
    threats = [table.opponent(j) for j,n in calls.items() if n>=2]
    def cost(tile):
        # 这是带打点权重的比较值，不是实际放铳概率。宝牌对和牌价值的影响单独计入。
        return max(probability(fn(tile))*(1+.45*f[4]+.45*min(3,f[5]+f[7]))
                   for f,fn in threats)*(1+.65*table.bonus[normal(tile)]+.65*(tile[0]=='0'))
    risk = cost(TILES[base])
    crowded = max(calls.values())>=3
    if risk < (.025 if crowded else .045):
        return base
    from analysis_board import efficiency
    moves = {t:(d,n) for t,d,n,_ in efficiency(hand(),table.extra)}
    if TILES[base] not in moves:
        return base
    depth,outs = moves[TILES[base]]
    if depth<=0 or not outs:
        return base
    # 一向听仅在原生近分时干预。生张宝牌面对已有两番的副露才允许牺牲部分进张。
    high = (TILES[base].endswith('z') and table.bonus[TILES[base]] and not table.seen[TILES[base]]
            and any(f[5]>=2 for f,_ in threats))
    limit = .5 if high else 1.6 if depth>=2 else .25
    picked,gain = base,0.
    for k,q in values.items():
        tile = TILES[k]
        gap = max(values.values())-q
        if k==base or gap>limit or tile not in moves or tile[0]=='0' or table.bonus[normal(tile)]:
            continue
        d,n = moves[tile]
        if d!=depth or not n or n<outs*(.5 if high else 1):
            continue
        other = cost(tile)
        benefit = risk-other-.035-.025*gap
        # 三副露下，远离听牌且现物还能明显增加进张时，不为追分继续强推。
        if crowded and depth>=3 and n>=outs*1.25 and other==0:
            benefit = risk-.01*gap
        if benefit>gain and other<=risk*.45:
            picked,gain = k,benefit
    if picked!=base and audit is not None:
        audit.update(类别='副露避险',改选=True,理由='保持向听，降低副露放铳风险',
                     原进张=outs,新进张=moves[TILES[picked]][1],原风险分=round(100*risk,2),
                     新风险分=round(100*cost(TILES[picked]),2),模型分差=round(max(values.values())-values[picked],5))
    return picked
