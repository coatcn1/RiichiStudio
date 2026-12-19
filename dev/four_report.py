"""本次四麻试验单独汇总，探索种子不进入正式比较。"""
from html import escape
import json
import sys
from types import SimpleNamespace

from arena_report import ROOT,NAMES,stats,hand_intervals

sys.path.insert(0,str(ROOT.parent))
from analysis_board import parse,efficiency
from engine import label as tile_label
from four_route import adaptive_goal
from placement import Table,forecast

NAMES.update(adapt='主测 · 看分差与手牌',route='小幅调整',routewide='放宽改选',pace='上一版')
TESTS=(121000,131000,141000)


def load_batch(start):
    probe=start==113000
    stem='dev' if probe else str(start)
    rows=[json.loads(line) for line in (ROOT/f'quad-route-{stem}.jsonl').read_text('utf8').splitlines()]
    count=100 if probe else 256
    expected={'raw','pace','routewide','route' if probe else 'adapt'}
    if len(rows)!=4*count or {r['seed'] for r in rows}!=set(range(start,start+count)):
        raise ValueError(f'{stem} 的座位轮换未收齐')
    for row in rows:
        assert row['hands']>0 and {x['name'] for x in row['seats']}==expected
        assert len({x.get('south_hands',0) for x in row['seats']})==1
        for c in row['seats']:
            assert 0<=c.get('south_hands',0)<=row['hands']
            for k in ('win','deal'):
                assert c.get('south_'+k,0)<=min(c.get(k,0),c.get('south_hands',0))
            if c['name'] in ('adapt','route','routewide'):
                assert sum(c.get('改选'+s,0) for s in ('速和','打点','均衡'))+c.get('defensive',0)==c.get('change',0)
    return rows


def table(head,values):
    return ('<div class="scroll"><table><thead><tr>'+''.join(f'<th>{s}</th>' for s in head)+'</tr></thead><tbody>'+
            ''.join('<tr>'+''.join('<td>'+escape(str(cell))+'</td>' for cell in line)+'</tr>' for line in values)+
            '</tbody></table></div>')


def scores(rows,ref):
    seats,diff,(lo,hi)=stats(rows,ref)
    body=[]
    for name in (ref,'raw','pace','routewide'):
        c=seats[name]
        g,h,s=c['games'],c['hands'],c['south_hands']
        vals=[NAMES[name],f"{c['rank']/g:.4f}",f"{c['first']/g:.2%}",f"{c['last']/g:.2%}",
              f"{c['win']/h:.2%}",f"{c['deal']/h:.2%}",f"{c['net']/g:+,.0f}",f"{c['change']/c['moves']:.2%}",
              f"{c['south_win']/s:.2%}",f"{c['south_deal']/s:.2%}"]
        body.append(vals)
        print(*vals)
    html=table(['策略','平均顺位 ↓','首位率','末位率','和牌率','放铳率','场均净点','改选率','南场和牌','南场放铳'],body)
    print('相对原生',diff,lo,hi)
    return html,seats,diff,lo,hi


def examples():
    # 只修改点数和局面，同一套判断代码生成演示。
    cards=[]
    for label,points,seat,dealer,turn,tiles in [
        ('落后较少',(23000,24000,28000,25000),0,3,4,'1256688p5678899s'),
        ('落后较多',(15000,24000,36000,25000),0,3,4,'1256688p5678899s'),
        ('末局庄家',(24000,25000,36000,15000),3,3,4,'1256688p5678899s'),
        ('守住第二',(24000,22000,40000,14000),0,3,4,'1256688p5678899s'),
        ('已有役牌和宝牌',(18000,21500,35500,25000),0,3,4,'555p124m3689s5556z'),
        ('余巡不多',(15000,24000,36000,25000),0,2,12,'1256688p5678899s')]:
        t=Table(points,seat,dealer,1,0,0,8)
        p=SimpleNamespace(melds=((),)*4,names=tuple(parse(tiles)),doras=('4p',))
        depth=efficiency(p.names,p.doras)[0][1]
        assert depth==2
        route=adaptive_goal(t,p,[None]*turn,depth)
        f=forecast(t)
        detail=f"直击上位 {f['直击上位档']} 点档　·　不挑放铳家 {f['任意荣和升位档']} 点档"
        cards.append(f"""<button type="button">{label}</button><div class="case">
        <h3>{route.mode}　{route.reason}</h3>
        <p>南{dealer+1}局，第 {f['名次']} 名，自己 {points[seat]:,} 点，距上位 {f['分差']:,} 点，已打 {turn} 张。</p>
        <p>{detail}</p><p>手牌 {' '.join(map(tile_label,p.names))}　·　宝牌 5 筒　·　无本场和供托</p></div>""")
    return ''.join(cards)


def main():
    blocks=[]
    rankings=[]
    allrows=[]
    diffs=[]
    for i,start in enumerate(TESTS,1):
        rows=load_batch(start)
        allrows.extend(rows)
        print('独立批次',i)
        html,c,d,lo,hi=scores(rows,'adapt')
        diffs.append(d)
        rankings.append([f'第 {i} 批',f'{start}–{start+255}',c['adapt']['hands'],
                         f"{c['adapt']['rank']/len(rows):.4f}",f"{c['raw']['rank']/len(rows):.4f}",
                         f'{d:+.4f}',f'[{lo:+.4f}, {hi:+.4f}]'])
        blocks.append(f'<details><summary>第 {i} 批　1,024 场</summary>{html}</details>')
    print('合并验证')
    main_table,seats,d,lo,hi=scores(allrows,'adapt')
    ok=all(x<0 for x in diffs) and hi<0
    result='三批均领先，合并区间支持本次优势' if ok else '尚未证明稳定超过原生 Mortal'
    c=seats['adapt']
    _,pd,(pl,ph)=stats(allrows,'adapt','pace')
    print(result,'总局',c['hands'],'南场',c['south_hands'],'与上版',pd,pl,ph)
    win=hand_intervals(allrows,'adapt','raw')
    south=hand_intervals(allrows,'adapt','raw',True)
    print(win,south)
    intent=[[s,c[s],c['改选'+s],f"{c['改选'+s]/max(c[s],1):.2%}"] for s in ('速和','打点','均衡')]
    print(intent,'防守改选',c['defensive'])
    print('探索')
    dev=load_batch(113000)
    exploration,_,_,_,_=scores(dev,'route')
    total=c['hands']+sum(r['hands'] for r in dev)
    html=f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>雀研室 · 四麻半庄的速和与打点</title>
    <style>
    body{{background:#101923;color:#deebf4;font:16px/1.7 "Microsoft YaHei",sans-serif;max-width:1120px;margin:36px auto;padding:0 16px}}
    h1,h3,b,summary{{color:#74e1be}}h1,h2,h3{{margin:0 0 10px}}h1{{font-size:28px}}h2{{font-size:20px}}
    section{{background:#192633;padding:20px 24px;margin:18px 0;border-radius:12px;border:1px solid #2e4356}}
    p{{color:#bccfdd;margin:8px 0}}.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}}
    td,th{{padding:9px 7px;border-bottom:1px solid #314354;text-align:right}}td:first-child,th:first-child{{text-align:left}}
    th{{color:#9cbacf}}.main tbody tr:first-child{{color:#80f2ce;background:#163a38}}
    summary,button{{cursor:pointer}}details{{margin-top:14px}}button{{font:inherit;border:1px solid #38526b;border-radius:8px;padding:4px 12px;margin:3px 3px 8px 0;color:#d3e2ee;background:#1f3447}}
    button[aria-pressed=true]{{background:#70dcc0;color:#10202e}}#cases{{display:flex;flex-wrap:wrap}}
    .case{{order:1;flex-basis:100%;padding:10px 0}}a{{color:#8dd3ff}}
    </style><body><h1>四麻半庄　速和与打点</h1>
    <p>本轮 3,472 场、{total:,} 小局　·　400 场探索　·　3,072 场独立验证　·　全部离线</p>
    <section><h2>{result}</h2>
    <p>平均顺位越小越好。主测策略减去原生为 <b>{d:+.4f}</b>，95% 区间 [{lo:+.4f}, {hi:+.4f}]。相对上一版 {pd:+.4f}，区间 [{pl:+.4f}, {ph:+.4f}]。</p>
    <div class="main">{main_table}</div>
    <p>正式验证 {c['hands']:,} 小局。相对原生的差值与 95% 区间，单位为百分点。</p><p>全部　{win}<br>南场 {c['south_hands']:,} 局　{south}</p></section>
    <section><h2>每批都能领先吗</h2>
    {table(['批次','种子','小局','主测','原生','顺位差','95% 区间'],rankings)}
    <p>预先指定的标准是三批平均顺位均优于原生，且合并区间上界小于零。只对主测策略与原生的平均顺位作该项判断，其他指标用于解释。</p>
    {''.join(blocks)}</section>
    <section><h2>什么情况下改选</h2>{table(['局面目标','可选择弃牌的次数','实际改选','占比'],intent)}
    <p>上述统计限于没有进入避险判断的普通弃牌。另有 {c['defensive']} 次防守改选。目标并不要求每次都改掉原生首选。分数接近时才比较同向听的进张、役牌、宝牌和升位机会。</p>
    <h3>切换局面看判断</h3><div id="cases">{examples()}</div>
    <p>示例由本地程序按两向听、无明确威胁计算。所需点数为模拟档位，无法预测对手暗牌、未来连庄及里宝牌。</p></section>
    <section><h2>对照方法</h2><p>本地 Mortal-S42 在合法动作中的首选为原生基准。同一引擎内四种策略轮换各座位，每批 256 组种子。每组四场相关，使用完整种子组做 10,000 次配对重采样。行动相同时共用计算，首次选择不同后独立推进，未将同种子的四个座次当成四个独立样本。</p>
    <p>上一版是按局势限制改选。放宽改选是探索阶段的另一套候选。所有策略使用相同权重，不含随机次选或个人偏好。顺位与末位率按半庄，和牌率与放铳率按小局。改选率以存在多个合法动作的选择为分母。只代表该离线阵容。</p>
    <details><summary>查看 400 场探索赛（不计入独立验证）</summary>{exploration}</details>
    <p><a href="arena-report.html">上轮报告和单步分歧复盘</a></p></section>
    <script>
    const buttons=[...document.querySelectorAll('#cases button')];
    const choose=b=>buttons.forEach(x=>{{x.setAttribute('aria-pressed',x===b);x.nextElementSibling.hidden=x!==b}});
    buttons.forEach(x=>x.onclick=()=>choose(x));choose(buttons[0]);
    </script></body></html>"""
    (ROOT/'four-report.html').write_text(html,encoding='utf8')


if __name__=='__main__':
    main()
