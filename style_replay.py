"""从本机扩展的完整历史牌谱还原指定座位的决策，拒绝实时流和跨局残片。"""
import hashlib
import json
import re
from engine import TILES,label,index
from network_round import positions
from style_events import Decision,context,indicators,vector

OPERATIONS={2:'chi',3:'pon',4:'kan',5:'kan',6:'kan',7:'reach'}


def replay_url(text):
    # 支持客户端复制的前缀与转义冒号。只重建已知站点的牌谱地址，不把剪贴板内容当作命令。
    match=re.fullmatch(
        r'(?:雀魂牌[谱譜]\s*[:：]\s*)?https://game\.maj-soul\.com/1/\?paipu='
        r'([0-9]{6}-[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?:_a[0-9]{1,20})?)',
        text.strip().replace(r'\:',':'),re.IGNORECASE|re.ASCII)
    if not match:
        raise ValueError('请粘贴雀魂国服分享的完整牌谱链接。')
    return 'https://game.maj-soul.com/1/?paipu='+match[1]


def check(ok):
    if not ok:
        raise ValueError('牌谱内容不完整或座位不匹配，未写入。')


def inspect_record(record):
    check(record['mode']=='replay' and 1<=len(record['actions'])<=4096)
    groups=[]
    for a in record['actions']:
        if a['name']=='NewRound':
            check(not groups or groups[-1][-1]['name']=='End')
            groups.append([])
        check(groups and (not groups[-1] or groups[-1][-1]['name']!='End'))
        groups[-1].append(a)
    check(1<=len(groups)<=64 and groups[-1][-1]['name']=='End')
    n=len(groups[0][0]['scores'])
    check(n in (3,4))
    for group in groups:
        first=group[0]
        check(2<=len(group)<=512 and len(first['scores'])==len(first['hands'])==n
              and 0<=first['dealer']<n)
        for i,hand in enumerate(first['hands']):
            check(len(hand)==13+(i==first['dealer']) and all(t in TILES for t in hand))
    # 只对起手和牌序取摘要。重复打开、不同扩展版本、换视角均不产生额外样本。
    identity=[(sorted(map(sorted,g[0]['hands'])),[(a['actor'],a['tile']) for a in g if a['name']=='DiscardTile']) for g in groups]
    digest=hashlib.sha256(json.dumps(identity,separators=(',',':')).encode()).hexdigest()
    return n,groups,digest


def seat_labels(first):
    n=len(first['scores'])
    for i,hand in enumerate(first['hands']):
        wind='东南西北'[(i-first['dealer'])%n]
        yield '首局'+wind+'家   '+' '.join(map(label,sorted(hand,key=index)))


def action_stats(pos,after):
    offered={OPERATIONS[op] for op in pos.options if op in OPERATIONS}
    if not offered or 8 in pos.options or 9 in pos.options:
        return {}
    name=after['name']
    if name=='End':
        return {}
    if after.get('actor')!=pos.seat:
        # 别人的碰杠可能抢在吃牌之前，无法从结果确认本家是否点过。
        if name!='DealTile':
            return {}
        chosen=None
    elif name=='ChiPengGang':
        chosen=('chi','pon','kan')[after['kind']]
    elif name=='AnGangAddGang':
        chosen='kan'
    elif name=='DiscardTile':
        chosen='reach' if after.get('reach') else None
    elif name in ('DealTile','BaBei'):
        chosen=None
    else:
        return {}
    return {k:k==chosen for k in offered}


def discard(pos,prev,after,events):
    names=pos.names
    tile=after['tile']
    check(tile in names)
    # 立直后强制摸切不反映喜好。鸣牌后的食替限制在旧版牌谱中不一定完整。
    if pos.seat in pos.riichi or prev['name']=='ChiPengGang' or 8 in pos.options:
        return None
    if len(set(names))<2:
        return None
    threats=[pos.rivers[i] for i in pos.riichi if i!=pos.seat]
    opened=any(len(g)>1 for g in pos.melds[pos.seat])
    rules=context(names,threats,opened)
    events.update(indicators(rules,names,tile))
    # 起手庄家 14 张顺序不代表最后摸牌。牌谱没有当时的练习模型排名，次选率不计。
    has_draw=pos.drawn is not None and pos.step>0
    drawn=has_draw and bool(after.get('drawn'))
    if drawn:
        check(tile==pos.drawn)
    return (vector(names,tile,drawn),
            [vector(names,t,has_draw and i==len(names)-1) for i,t in enumerate(names)],None)


def decisions(groups,seat):
    check(type(seat)==int and 0<=seat<len(groups[0][0]['scores']))
    samples=[]
    for number,group in enumerate(groups,1):
        for p in positions(group,seat,number,True):
            after=group[p.step+1]
            events=action_stats(p,after)
            sample=None
            if after['name']=='DiscardTile' and after['actor']==seat:
                sample=discard(p,group[p.step],after,events)
            if sample or events:
                samples.append(Decision(sample,events))
    return samples
