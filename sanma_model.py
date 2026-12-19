"""三麻弃牌小模型。预测两次摸牌内的平均向听改善，和牌、拔北等仍由合法动作层决定。"""
from functools import lru_cache
import json
from pathlib import Path
import numpy as np

FILE=Path(__file__).resolve().parent/'assets'/'sanma-v1.json'
KINDS=(0,*range(8,34))


@lru_cache(maxsize=8192)
def ordinary(counts):
    from mahjong.shanten import Shanten
    return Shanten.calculate_shanten(counts,use_kokushi=False,is_three_player=True)


def opening_value(names,moves,dora,exposed,threats):
    """三麻开局对远距离国士专属进张降权，不改变牌效表中的真实向听和进张。"""
    if len(names)!=14 or exposed>9 or threats or not moves or not moves[0][0]:
        return {}
    from engine import index
    from mahjong.shanten import Shanten
    counts=[0]*34
    for t in names:
        counts[index(t)]+=1
    isolated={t for t in ('1m','9m') if counts[index(t)]==1 and t not in dora}
    values={}
    alternative=False
    for tile,depth,n,draws in moves:
        if depth!=moves[0][1]:
            continue
        i=index(tile)
        counts[i]-=1
        kokushi=Shanten.calculate_shanten_for_kokushi_hand(counts)
        # 国士已经领先或接近听牌时，按原始进张评估，不能为了切万子而退向听。
        if kokushi==depth and depth<=3:
            return {}
        if ordinary(tuple(counts))==depth:
            alternative=True
        value=2 if tile in isolated else 0
        if kokushi==depth:
            for draw,left in draws:
                if draw[1]!='z' and draw[0] not in '19':
                    continue
                k=index(draw)
                counts[k]+=1
                if ordinary(tuple(counts))>=depth:
                    value-=left
                counts[k]-=1
        values[tile]=value
        counts[i]+=1
    return values if alternative else {}


def sanma_values(names,visible,moves,dora,threats,trace=None):
    adjustments=opening_value(names,moves,dora,len(visible),threats)
    # 小模型也把进张数当作输入。两条评分路径要扣掉同一批只改善远距离国士的牌。
    projected=[(t,s,n+min(0,adjustments.get(t,0)),ds) for t,s,n,ds in moves]
    future=bonuses(names,visible,projected)
    if trace is not None and adjustments:
        trace['开局修正']=adjustments
        trace['开局修正依据']='正值优先切非宝牌孤张一九万，负值扣除只改善远距离国士的进张'
    return {t:future.get(t,0)+adjustments.get(t,0) for t,_,_,_ in moves}


def opening_reason(names,move):
    if len(names)!=14:
        return ''
    from engine import index
    from mahjong.shanten import Shanten
    tile,depth,_,_=move
    counts=[0]*34
    for t in names:
        counts[index(t)]+=1
    counts[index(tile)]-=1
    if Shanten.calculate_shanten_for_kokushi_hand(counts)==depth and ordinary(tuple(counts))>depth:
        return '国士无双方向'
    if tile in ('1m','9m') and not counts[index(tile)]:
        return '孤张万子不能搭顺子'
    return ''


def features(hand,unseen,depth,ukeire):
    pairs=sum(x>=2 for x in hand)
    isolated=adjacent=gaps=edges=loose=triples=0
    for i in KINDS:
        x=hand[i]
        if not x:
            continue
        triples+=x>=3
        if 9<=i<27:
            r=i%9
            adjacent+=int(r<8 and hand[i+1]>0)
            gaps+=int(r<7 and hand[i+2]>0)
            edges+=int(r in (0,8))
            if any(hand[i+j] for j in (-2,-1,1,2) if 0<=r+j<=8):
                continue
        if x==1:
            isolated+=1
            loose+=unseen[i]
    return [sum(hand)/13,depth/5,ukeire/max(1,sum(unseen)),pairs/5,triples/3,
            adjacent/6,gaps/6,edges/4,isolated/6,loose/18,
            sum(hand[i] for i in (*range(27,34),0,8))/7,
            sum(unseen[i] for i in KINDS if hand[i]==2)/8,
            sum(hand[i] for i in range(9,18))/13,
            sum(hand[i] for i in range(18,27))/13]


@lru_cache(maxsize=1)
def weights():
    try:
        obj=json.loads(FILE.read_text(encoding='utf8'))
        if obj['version']!=1:
            return None
        params=[np.asarray(obj[k],float) for k in ('w','b','v','c')]
        for a,shape in zip(params,[(14,32),(32,),(32,1),(1,)]):
            if a.shape!=shape or not np.isfinite(a).all() or (abs(a)>100).any():
                return None
        return params
    except (ValueError,KeyError,TypeError,OSError,OverflowError):
        return None


def model_name():
    return '三麻弃牌模型' if weights() is not None else '三麻牌效回退'


def predict(rows,params):
    w,b,v,c=params
    return (np.tanh(np.asarray(rows)@w+b)@v+c).ravel()


def bonuses(names,visible,moves):
    from engine import index
    params=weights()
    if params is None or not moves or not moves[0][0]:
        return {}
    hand=[0]*34
    unseen=[4 if i in KINDS else 0 for i in range(34)]
    for t in names:
        hand[index(t)]+=1
    for t in (*names,*visible):
        unseen[index(t)]-=1
    rows=[]
    for tile,depth,n,_ in moves:
        k=index(tile)
        hand[k]-=1
        rows.append(features(hand,unseen,depth,n))
        hand[k]+=1
    # 只给同向听的后续改良留有限权重，保留已有的现物、赤牌和宝牌保护。
    values=predict(rows,params)
    return {m[0]:float(x)*sum(unseen)*0.6 for m,x in zip(moves,values)}
