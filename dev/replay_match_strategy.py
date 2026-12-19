"""仅在本机逐步回放一个日志会话，原记录不改写。"""
from collections import Counter
from html import escape
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dev.replay_reactions import rebuild
from engine import label
from network_round import positions
from network_session import NetworkSession
from table_feed import Feed


def batches(paths):
    previous=None
    for path in paths:
        events=[json.loads(line) for line in path.read_text('utf8').splitlines() if line.strip()]
        rows=[e for e in events if e['事件']=='牌桌']
        if not rows:
            continue
        hints={e['步骤']:e for e in events if e['事件']=='建议' and
               (e.get('操作计划') or e.get('依据',{}).get('合法选项'))}
        end=next((e for e in events if e['事件']=='结算'),None)
        first=rows[0]
        key=tuple(first.get(k) for k in ('局名','人数','本家座位','手牌','点数','宝牌指示'))
        # 中断后同一局从零补录。仅合并公开动作一致的相邻前缀，绝不跨已结算的小局。
        if previous:
            k,old,seen,done=previous
            if not done and k==key and len(old)<=len(rows) and rebuild(old)==rebuild(rows[:len(old)]):
                hints={**seen,**hints}
            else:
                yield old,seen,done
        previous=key,rows,hints,end
    if previous:
        yield previous[1:]


def review(rows,hints,stats):
    actions=rebuild(rows)
    seat=rows[0]['本家座位']
    n=rows[0]['人数']
    left=next((h['依据']['顺位模拟']['剩余常规局'] for h in hints.values()
               if '顺位模拟' in h['依据']),None)
    length=left+actions[0]['dealer']+1+n*actions[0]['wind'] if left is not None else 0
    mode={n:1,2*n:2,1:3}.get(length)
    room=dict(players=n,mode=mode+10 if mode and n==3 else mode)
    agents=[NetworkSession(Feed(),dynamic=True,trace=True,match_strategy=trial) for trial in (False,True)]
    for i,pos in enumerate(positions(actions,seat)):
        if i not in hints:
            continue
        h=hints[i]
        if sorted(pos.names)!=sorted(rows[i]['手牌']) or pos.options!=tuple(rows[i]['可选动作']):
            raise ValueError(f'{pos.title} 第{i}步无法还原')
        answers=[]
        for agent in agents:
            agent.mode='live'
            agent.version=(('offline',1),i)
            agent.record=dict(mode='live',room=room,serial=1,actions=actions[:i+1])
            agent.states=[pos]
            answers.append(agent.decide())
        old,new=answers
        if not old.plan or not new.plan:
            stats['无法生成计划']+=1
            continue
        if set(pos.options)&{8,9}:
            assert old.plan==new.plan and new.plan.op in (8,9)
            stats['和牌优先']+=1
        stats['决策']+=1
        if h.get('操作计划'):
            stats['与原日志一致']+=int(old.plan.title==h['操作计划'])
        if old.plan!=new.plan:
            stats['变化']+=1
        v=new.evidence['整场攻守']
        before=h['依据'].get('模型首选') or h['依据'].get('合法动作核对后','—')
        detail=[]
        if '原选' in v:
            detail.append(f"{v['原选']} 后 {v['原向听']} 向听，进张上限 {v['原进张']} 张")
            if v.get('建议',v['原选'])!=v['原选']:
                detail.append(f"{v['建议']} 后 {v['向听']} 向听，进张上限 {v['进张']} 张")
            alt=v.get('折中')
            if alt:
                detail.append(f"较低风险备选打{alt['打']}，{alt['向听']} 向听，进张上限 {alt['进张']} 张")
            elif v['判定']=='模型退向听' and v.get('备选比较'):
                alt=v['备选比较'][0]
                detail.append(f"保留牌形可打{alt['打']}，{alt['向听']} 向听，进张上限 {alt['进张']} 张")
        if new.plan.tile:
            for side,r in v['对手'].items():
                risk=r['危险度'][new.plan.tile]
                note='现物' if not risk else f'危险分 {risk}'
                detail.append(f"{side}{'庄' if r['庄家'] else ''} {r['威胁']} · {note}")
        yield dict(i=i,before=before,shown=h.get('操作计划') or '未记录',current=new.plan.title,
                   diff=new.plan!=old.plan,summary=new.strategy,view=v,detail=detail)


def render_hand(rows,records,end):
    first=rows[0]
    title=first['局名']
    score=first['点数']['自己']
    result=end['结果'] if end else '未记录结算'
    loss='放铳' in result
    count=sum(r['diff'] for r in records)
    body=[]
    for r in records:
        key=loss and r['i']==rows[-1]['步骤']-1
        kind='loss' if key else 'diff' if r['diff'] else ''
        detail='　／　'.join(r['detail'])
        rivals=[]
        for name,other in r['view']['对手'].items():
            prices=[other[k] for k in ('参考情景','再多两番','满贯情景')]
            values=''.join(f"<td>{x['支付']} → 第{x['放铳后名次']}</td>" for x in prices)
            rivals.append(f"<tr><td>{escape(name)}</td><td>{other['明示役番']} / {other['公开宝牌']}</td>{values}</tr>")
        hand=' '.join(label(t) for t in rows[r['i']]['手牌'])
        body.append(f"""<details class="{kind}" {'open' if key else ''}>
        <summary><b>第 {r['i']} 步</b><span>{escape(r['before'])}</span><span>{escape(r['shown'])}</span>
        <strong>{escape(r['current'])}</strong></summary><section>
        <p>{escape(hand)}</p><b>{escape(r['summary'])}</b><p>{escape(detail)}</p>
        <table><tr><th>对手</th><th>明示役番 / 宝牌</th><th>参考支付 → 名次</th><th>再多两番</th><th>满贯情景</th></tr>
        {''.join(rivals)}</table></section></details>""")
    return f"""<article><details {'open' if loss else ''}><summary>
    <b>{escape(title)}</b><span>{score:,} 点起</span><span>{count} 处变化</span>
    <strong class="{'bad' if loss else ''}">{escape(result)}</strong></summary>
    <header>点击步骤看手牌<span>原始首选</span><span>当时计划</span><span>候选策略</span></header>
    {''.join(body)}</details></article>"""


def trajectory(batches):
    # 逐局只读结算。流局记录可能缺少终局点数，用下一局起手分数展示，不影响候选决策。
    cells=[]
    for idx,(rows,_,end) in enumerate(batches):
        first=rows[0]
        seat=first['本家座位']
        scores=end.get('终局点数') if end else None
        if not scores and end and idx+1<len(batches):
            following=batches[idx+1][0][0]
            if following['本家座位']==seat and following['人数']==first['人数']:
                from round_log import side_names
                sides=side_names(first['人数'])
                scores=[following['点数'][sides[(s-seat)%len(sides)]] for s in range(len(sides))]
        if not scores:
            continue
        rank=1+sum((points,-s)>(scores[seat],-seat) for s,points in enumerate(scores))
        delta=scores[seat]-first['点数']['自己']
        kind='bad' if delta<0 else ''
        cells.append(f"""<div><small>{escape(first['局名'])}　·　第{rank}</small>
        <br><b>{scores[seat]:,}</b>　<strong class="{kind}">{delta:+,}</strong></div>""")
    return '<nav>'+''.join(cells)+'</nav>'


def main(session):
    if not re.fullmatch('[0-9a-f]{8}',session):
        raise ValueError('请指定日志文件名中的八位会话号')
    root=Path(os.environ['LOCALAPPDATA'],'RiichiStudio','logs')
    stats=Counter()
    hands=[]
    rounds=list(batches(sorted(root.glob(f'*_网络_*_{session}_*.jsonl'))))
    for rows,hints,end in rounds:
        records=list(review(rows,hints,stats))
        hands.append(render_hand(rows,records,end))
        print(rows[0]['局名'],len(records),[(r['i'],r['shown'],r['current']) for r in records if r['diff']])
    if not hands:
        raise ValueError('未找到牌桌记录')
    style="""
    body{background:#101821;color:#eff6fa;font:15px/1.65 "Microsoft YaHei",sans-serif;margin:4vw auto;width:min(94%,1040px)}
    article{margin:10px 0;border:1px solid #314055;border-radius:12px;background:#192533;overflow:auto}
    summary,header{display:grid;grid-template-columns:1fr 1fr 1fr 1.5fr;gap:10px;align-items:center;padding:14px 18px;min-width:600px}
    summary{cursor:pointer}summary:hover{background:#294157}strong,h1{color:#7ce3c5}
    header,p{color:#b2c6d9}header{background:#131e2c;font-size:13px}
    .bad,.loss strong{color:#ff977d}.diff strong{color:#ffce77}
    section{padding:6px 20px 18px;background:#101d29;min-width:600px}table{width:100%;text-align:left}
    th,td{padding:6px;border-bottom:1px solid #354659}th{color:#aaccdd;font-weight:400}
    nav{display:grid;grid-template-columns:repeat(auto-fit,minmax(152px,1fr));gap:8px;margin:22px 0}
    nav div{padding:12px;background:#1b2c3b;border-radius:8px}small{color:#b2c6d9}nav b{font-size:19px}
    """
    page=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>雀研室 · 整场复盘</title><style>{style}</style><body><h1>整场复盘</h1>
    <b>{len(hands)} 小局　·　{stats['决策']} 次可比决策　·　{stats['变化']} 处变化　·　{stats['和牌优先']} 次和牌优先</b>
    {trajectory(rounds)}
    <p>点击局名和步骤查看详情。红色标出放铳前的选择，黄色标出两套策略的差异。每一步沿用当时的真实牌局，改打后的结果未知。</p>
    <p>点开步骤后，每行假设你放铳给该家。按公开役牌、立直、宝牌及疑似染手估算，以 30 符作参考，另列加两番和满贯情景。未见暗牌，不代表实际打点或上下限。危险分只用于排序。名次包含本场与供托。</p>
    {''.join(hands)}<p>本地回放只重算有建议记录的步骤。旧日志不完整记录停顿、食替与吃牌分支，未模拟后续牌山或点击。原始首选缺失时列出合法性核对后的动作。</p></body></html>"""
    out=Path(__file__).with_name('match-review.html')
    out.write_text(page,encoding='utf8')
    print(out,dict(stats))


if __name__=='__main__':
    main(sys.argv[1])
