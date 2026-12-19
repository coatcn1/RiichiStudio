"""四麻门清摸牌的离线复核。只使用指定步骤及以前的公开信息，不写回牌局。"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from analysis_board import dora_of,efficiency
from dev.replay_reactions import rebuild
from engine import TILES,label,normal
from network_round import mortal,move_text,positions
from placement import hand_cost,network_table
from sanma_policy import public_tiles


def indicator_test(actions,seat):
    # 保持其他公开事件不变。先移走原指示牌，再逐种放入仍有实体可用的普通牌。
    def last(seq):
        return list(positions(seq,seat))[-1]
    p=last(actions)
    if len(p.doras)!=1 or p.players!=4:
        raise ValueError('仅适用于四麻单指示牌')
    visible=Counter((*p.names,*public_tiles(p)))
    visible.subtract(p.doras)
    hand=set(map(normal,p.names))
    results={}
    for tile in TILES[:34]:
        if sum(count for t,count in visible.items() if normal(t)==tile)>=4:
            continue
        indicator=tile
        if tile[0]=='5' and tile[1]!='z' and visible[tile]==3:
            indicator='0'+tile[1]
        state=last([dict(actions[0],doras=[indicator]),*actions[1:]])
        assert state.doras==(indicator,) and state.names==p.names
        results[tile]=move_text(mortal(state))
    neutral=Counter(choice for ind,choice in results.items() if dora_of(ind,4) not in hand)
    return results,neutral


def draw_test(p,cut,table=None):
    # 均匀不放回地枚举两个本家摸牌位置。未见牌包含他家手牌和王牌，不能当作实际牌山。
    if p.players!=4 or p.melds[p.seat] or len(p.names)!=14 or cut not in p.names:
        raise ValueError('需要四麻门清十四张和有效弃牌')
    public=public_tiles(p)
    pool=Counter({t:3 if t[0]=='5' and t[1]!='z' else 4 for t in TILES[:34]})
    pool.update(TILES[34:])
    pool.subtract((*public,*p.names))
    if min(pool.values())<0:
        raise ValueError('可见牌张数冲突')
    total=sum(pool.values())
    if total<2:
        raise ValueError('未见牌不足')
    held=list(p.names)
    held.remove(cut)
    known=[*public,cut]
    _,depth,outs,waits=efficiency(held,known)[0]
    if depth not in (1,2):
        raise ValueError('两摸对照只适用于弃牌后一向听或两向听')
    one=two=wins=0
    points=0
    for first,count in pool.items():
        if not count:
            continue
        # 第一摸后只按最低向听、最大进张选牌，不能偷看第二摸后再倒选。
        next_hand=[*held,first]
        out,d,n,winning=efficiency(next_hand,known)[0]
        if d==0:
            one+=count
            two+=count*(total-1)
            wins+=count*n
            if table:
                # 两条路线统一按不立直自摸估算，分开处理赤五，按实体张数加权。
                next_hand.remove(out)
                waits=dict(winning)
                for win,left in pool.items():
                    copies=left-int(win==first)
                    if normal(win) not in waits or copies<=0:
                        continue
                    cost=hand_cost(table,tuple(next_hand),(),p.doras,win,False,True)
                    points+=count*copies*table.outcome(cost,None)[1]
        elif d==1:
            two+=count*n
    assert one==(outs if depth==1 else 0)
    return dict(弃牌=label(cut),向听=depth,进张上限=outs,未见总数=total,
                一摸听牌=one,两摸内听牌=two,两摸自摸成形=wins,有序组合=total*(total-1),
                不立直自摸时平均得点=round(points/wins) if table and wins else None)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    parser.add_argument('step',type=int)
    parser.add_argument('cuts',nargs='*')
    args=parser.parse_args()
    rows=[]
    with args.path.open(encoding='utf8') as f:
        for line in f:
            item=json.loads(line)
            if item['事件']=='牌桌':
                rows.append(item)
                if item['步骤']==args.step:
                    break
    if not rows or rows[-1]['步骤']!=args.step or 1 not in rows[-1]['可选动作']:
        parser.error('没有该步的本家弃牌记录')
    actions=rebuild(rows)
    seat=rows[0]['本家座位']
    p=list(positions(actions,seat))[-1]
    assert sorted(p.names)==sorted(rows[-1]['手牌'])
    results,neutral=indicator_test(actions,seat)
    print(p.title,p.step,'原选',move_text(mortal(p)),'指示牌对照',dict(Counter(results.values())),
          '宝牌不在手中',dict(neutral))
    for cut in args.cuts:
        print(draw_test(p,cut,network_table(p,{})))


if __name__=='__main__':
    main()
