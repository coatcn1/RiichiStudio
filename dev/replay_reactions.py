"""按本机日志逐步对比停顿策略。旧日志只能近似还原时间，不包含扩展心跳。"""
import json
import os
import re
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from engine import normal
from network_round import positions
from network_session import NetworkSession
from reaction import analyze,own_response
from seat_activity import SeatMemory
from round_log import side_names
from table_feed import Feed


def rebuild(rows):
    first=rows[0]
    seat=first['本家座位']
    n=first['人数']
    sides=side_names(n)
    def who(side):
        return (seat+sides.index(side))%n
    scores=[first['点数'][sides[(i-seat)%n]] for i in range(n)]
    wind,dealer,honba=re.fullmatch(r'([东南西北])(\d)局(?: (\d+)本场)?',first['局名']).groups()
    actions=[]
    for i,row in enumerate(rows):
        assert row['步骤']==i
        kind=row['动作']
        if i==0:
            a=dict(name='NewRound',dealer=int(dealer)-1,wind='东南西北'.index(wind),honba=int(honba or 0),
                   scores=scores,hands=[row['手牌']],doras=row['宝牌指示'],
                   sticks=max(0,((100000 if n==4 else 105000)-sum(scores))//1000))
        else:
            prev=rows[i-1]
            side=row['动作方']
            a=dict(name=kind,actor=who(side))
            if row['宝牌指示']!=prev['宝牌指示']:
                a['doras']=row['宝牌指示']
            if kind=='DealTile':
                a['tile']=row['摸牌'] or '?'
            elif kind=='DiscardTile':
                a.update(tile=row['弃牌'],drawn=row['摸切'],reach=side in row['立直'] and side not in prev['立直'])
            elif kind=='ChiPengGang':
                group=row['副露'][side][-1]
                a.update(tiles=group,kind=2 if len(group)==4 else int(len(set(map(normal,group)))==1))
                a['from']=[a['actor']]*len(group)
                a['from'][group.index(prev['弃牌'])]=who(prev['动作方'])
            elif kind=='AnGangAddGang':
                group=next(g for g in row['副露'][side] if len(g)==4 and g not in prev['副露'][side])
                a.update(kind=3 if len(row['副露'][side])>len(prev['副露'][side]) else 2,tile=group[-1])
            else:
                assert kind=='BaBei'
        if ops:=row['可选动作']:
            groups=[['|'.join(g) for g in row.get('立直组合',[])] if op==7 else [] for op in ops]
            a['ops']=[dict(seat=seat,types=ops,combinations=groups)]
        actions.append(a)
    return actions


def play(path,stats,memory,serial):
    events=[json.loads(line) for line in path.read_text('utf8').splitlines()]
    rows=[r for r in events if r['事件']=='牌桌']
    if not rows or all(r['补录'] for r in rows):
        return
    seat=rows[0]['本家座位']
    actions=rebuild(rows)
    # 旧日志房型缺失时不猜。根据已记录的顺位模拟还原剩余常规局数。
    n=rows[0]['人数']
    left=next((x['依据']['顺位模拟']['剩余常规局'] for x in events if
               x['事件']=='建议' and '顺位模拟' in x['依据']),None)
    first=actions[0]
    length=left+first['dealer']+1+n*first['wind'] if left is not None else 0
    mode={n:1,2*n:2,1:3}.get(length)
    room=dict(players=n,mode=mode+10 if mode and n==3 else mode)
    if '电脑座位' in rows[0]:
        room['bots']=[i in rows[0]['电脑座位'] for i in range(n)]
    if rows[0].get('纯人机'):
        room['ai']=True
    states=[]
    gaps={}
    draw_ms={}
    previous_idle=frozenset()
    previous_pending=frozenset()
    # 老日志没有扩展页面随机标识和局序。按文件顺序模拟同页，仍核对人数、座位、时间、局序和结算。
    def update(sequence,row):
        return memory.update('offline',dict(actions=sequence,serial=serial,room=room,_draw_ms=draw_ms),
                             seat,datetime.fromisoformat(row['时间']).timestamp())
    stats['局数']+=1
    agents=[NetworkSession(Feed(),dynamic=True,trace=True) for _ in range(3)]
    for i,pos in enumerate(positions(actions,seat)):
        states.append(pos)
        r=rows[i]
        assert list(pos.names)==r['手牌'] and pos.options==tuple(r['可选动作']),(path.name,i)
        if r['补录']:
            gaps.clear()
            draw_ms.clear()
        else:
            stats['步骤']+=1
        if (i and r['动作']=='DiscardTile' and rows[i-1]['动作']=='DealTile'
                and not r['补录'] and not rows[i-1]['补录'] and r['动作方']==rows[i-1]['动作方']):
            if r.get('摸牌到弃牌毫秒') is not None:
                draw_ms[i]=r['摸牌到弃牌毫秒']
            elif '摸牌到弃牌毫秒' not in r:
                delta=datetime.fromisoformat(r['时间'])-datetime.fromisoformat(rows[i-1]['时间'])
                draw_ms[i]=round(delta.total_seconds()*1000)
        if i and r['动作']=='DealTile' and rows[i-1]['动作']=='DiscardTile' and not r['补录'] and not rows[i-1]['补录']:
            if '上次弃牌到摸牌毫秒' in r:
                gaps[i-1]=r['上次弃牌到摸牌毫秒']
            elif '计时版本' not in r:
                delta=datetime.fromisoformat(r['时间'])-datetime.fromisoformat(rows[i-1]['时间'])
                gaps[i-1]=round(delta.total_seconds()*1000)
        activity=update(actions[:i+1],r)
        if activity.pending!=previous_pending:
            if activity.pending:
                print(path.name[11:17],pos.title,i,'超时观察',[side_names(n)[(v-seat)%n] for v in activity.pending])
            stats['观察后解除']+=len(previous_pending-activity.pending-activity.idle)
            previous_pending=activity.pending
        if activity.idle!=previous_idle:
            print(path.name[11:17],pos.title,i,'沿用' if activity.carried else '疑似挂机' if activity.idle else '恢复',
                  [side_names(n)[(v-seat)%n] for v in activity.idle])
            stats['挂机识别']+=len(activity.idle-previous_idle-activity.carried)
            stats['同场沿用']+=len(activity.carried-previous_idle)
            stats['挂机后解除']+=len(previous_idle-activity.idle)
            previous_idle=activity.idle
        if r['补录']:
            continue
        if r['动作']=='DiscardTile' and pos.options:
            stats['本家提示']+=1
            if 9 in pos.options:
                stats['本家荣和机会']+=1
            if set(pos.options)&{2,3,5}:
                hidden=replace(pos,options=())
                stats['模拟隐藏鸣牌']+=1
                stats['模拟漏排']+=not own_response(hidden,actions[i]['actor'],normal(actions[i]['tile']))
        timing=analyze(states,actions,gaps,draw_ms,room,activity)
        assert not any(who in timing.idle for who,_ in timing.risk)
        assert not timing.pending & timing.idle
        if timing.audit:
            stats[timing.audit['判断']]+=1
            if timing.audit['判断']=='弱线索':
                stats['本家误入']+=bool(states[i-1].options)
        if not timing.steps and not timing.idle:
            continue
        stats['线索生效步骤']+=bool(timing.steps)
        stats['挂机生效步骤']+=bool(timing.idle)
        results=[]
        for j,agent in enumerate(agents):
            if j==1 and not timing.idle:
                results.append(results[0])
                continue
            agent.mode='live'
            agent.version=(('offline',1),i)
            agent.record=dict(mode='live',room=room,serial=1,actions=actions[:i+1])
            agent.states=[replace(pos,timing=(None,type(timing)(idle=timing.idle),timing)[j])]
            results.append(agent.decide())
        raw,old,new=results
        if raw.plan!=old.plan:
            stats['挂机改选']+=1
            print(path.name[11:17],pos.title,i,'挂机改选',raw.plan,old.plan)
        stats['挂机风险变化步骤']+=raw.risks!=old.risks
        assert old.river==new.river==raw.river and raw.evidence['当前向听']==old.evidence['当前向听']
        if timing.idle:
            assert '疑似挂机' in new.river_note
        assert old.evidence['当前向听']==new.evidence['当前向听']
        diffs=[b.score-a.score for a,b in zip(old.risks,new.risks)]
        assert all(0<=v<=2 for v in diffs)
        assert all(a.level==b.level and (a.score or not b.score) for a,b in zip(old.risks,new.risks))
        stats['危险分变化步骤']+=any(diffs)
        stats['进张折减步骤']+=bool(new.evidence.get('停顿进张折减'))
        stats['本家决策']+=bool(pos.options and timing.steps)
        if old.plan!=new.plan:
            stats['改选']+=1
            print(path.name[11:17],pos.title,i,old.plan,new.plan)
            assert old.plan and new.plan and old.plan.op==new.plan.op==1
        if set(pos.options)&{8,9}:
            assert old.plan==raw.plan==new.plan and new.plan.op in (8,9)
    end=next((e for e in events if e['事件']=='结算'),None)
    if end:
        update(actions+[dict(name='End',scores=end.get('终局点数',[]))],end)


if __name__=='__main__':
    root=Path(os.environ['LOCALAPPDATA'],'RiichiStudio','logs')
    totals={3:Counter(),4:Counter()}
    memory=SeatMemory()
    session=None
    for serial,path in enumerate(sorted(root.glob('*网络*.jsonl')),1):
        if sys.argv[1:] and not any(arg in path.name for arg in sys.argv[1:]):
            continue
        first=next((json.loads(x) for x in path.read_text('utf8').splitlines() if '"事件":"牌桌"' in x),None)
        if first:
            key=path.stem.split('_')[-2]
            if session!=key:
                memory=SeatMemory(memory.last)
                session=key
            play(path,totals[first['人数']],memory,serial)
    for n,stats in totals.items():
        print(n,dict(stats))
