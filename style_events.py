"""练习与历史牌谱共用的机会统计。只比较当时可选的动作和可见信息。"""
from collections import Counter
from dataclasses import dataclass,field
from engine import Act,code,normal,index

CALL={Act.Chi:'chi',Act.Pon:'pon',Act.Daiminkan:'kan',Act.Ankan:'kan',Act.Kakan:'kan',Act.Riichi:'reach'}
NAMES={'chi':'吃','pon':'碰','kan':'杠','reach':'立直','suit':'集中一门时打旁门',
       'pairs':'多对子时保留对子','simple':'中张多时打幺九字牌','safe':'对手立直时打现物',
       'push':'有现物时冒险保听'}


@dataclass
class Decision:
    sample:tuple|None=None
    events:dict=field(default_factory=dict)


def vector(names,t,drawn):
    suit=t[1]
    return (drawn,suit=='z',suit!='z' and t[0] in '19',suit!='z' and t[0] not in '19',
            sum(normal(other)==normal(t) for other in names)>=2,t[0]=='0',suit=='m',suit=='p',suit=='s')


def context(names,threats,opened=False):
    """返回当前手形符合的可观测指标，不推断玩家主观想做的役种。"""
    rule={}
    counts=Counter(map(normal,names))
    suits=Counter(t[1] for t in names if t[1]!='z')
    if suits:
        major,n=suits.most_common(1)[0]
        if n>=6 and 2*n>=len(names):
            rule['suit']=lambda t:t[1] not in (major,'z')
    if not opened and sum(n>=2 for n in counts.values())>=3:
        rule['pairs']=lambda t:counts[normal(t)]==1
    if sum(t[1]!='z' and t[0] not in '19' for t in names)>=8:
        rule['simple']=lambda t:t[1]=='z' or t[0] in '19'
    if threats:
        safe=set.intersection(*(set(map(normal,pile)) for pile in threats))
        rule['safe']=lambda t:normal(t) in safe
        # 仅当所有现物都要拆听时，保听与防守才构成明确取舍。
        from analysis_board import depth
        hand=[0]*34
        for tile in names:
            hand[index(tile)]+=1
        tenpai=set()
        for t in counts:
            hand[index(t)]-=1
            if depth(tuple(hand))==0:
                tenpai.add(t)
            hand[index(t)]+=1
        if tenpai and not safe.intersection(tenpai) and safe.intersection(counts):
            rule['push']=lambda t:normal(t) in tenpai
    return rule


def indicators(rules,allowed,tile):
    seen={k:f(tile) for k,f in rules.items() if len({f(t) for t in allowed})>1}
    if 'safe' not in seen or not (seen.get('safe') or seen.get('push')):
        seen.pop('push',None)
    return seen


def practice_context(obs):
    threats=[[code(t) for t in obs.discards[i]] for i,r in enumerate(obs.riichi_declared)
             if i!=obs.player_id and r]
    return context([code(t) for t in obs.hand],threats,bool(obs.melds[obs.player_id]))


def manual_decision(obs,action,ranking):
    from practice_style import example
    legal=obs.legal_actions()
    if len(legal)<2 or any(a.action_type in (Act.Tsumo,Act.Ron) for a in legal):
        return Decision()
    offered={CALL[a.action_type] for a in legal if a.action_type in CALL}
    events={k:k==CALL.get(action.action_type) for k in offered}
    sample=example(obs,action,ranking)
    if sample:
        allowed=[code(a.tile) for a in legal if a.action_type==Act.Discard]
        events.update(indicators(practice_context(obs),allowed,code(action.tile)))
    return Decision(sample,events)


def prefer_actions(ranking,stats):
    """已多次观察的明确偏好才调整特殊动作，绝不替换和牌。"""
    if (not ranking or ranking[0][0].action_type in (Act.Kita,Act.KyushuKyuhai)
            or any(a.action_type in (Act.Ron,Act.Tsumo) for a,_ in ranking)):
        return ranking
    def bias(pair):
        key=CALL.get(pair[0].action_type)
        yes,total=stats.get(key,(0,0))
        if total<5:
            return 0
        return 1 if yes/total>=.7 else -1 if yes/total<=.3 else 0
    return sorted(ranking,key=bias,reverse=True)
