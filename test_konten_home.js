// 用内存元素测试交互逻辑，不启动用户浏览器，也不访问外站。
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function fixture() {
  const score = {n:120,games:4,means:[[8,2,16,4,-113],[2,5,11,3,-117]],
    bands:[[[-20,-17,-3,-100,-300],[-22,-18,-15,-80,-350]],[[30,26,36,90,-45],[28,25,22,80,-24]]]};
  const sim = {rates:[[1,.211,.13],[3,.221,.13],[4,.229,.131]],totals:[[1,2,3,110],[2,3,4,103],[3,4,5,105]],
    effect:[[3,.018,.001],[1,.008,.001]],interval:score.bands,seeds:128,hands:12441,
    games:1152,activity:{different:230,style:407,call_changes:70}};
  const uid = '240112-abcd';
  const sample = {usedGames:5,players:[{name:'牌手',games:5}],games:5,continuations:4200,
    groups:{all:score,external:score,control:score,changed:score},
    links:[{name:'牌手',date:'240112',source:'ABCDEFGHIJK'}],
    runs:[{year:2024,options:160,drawn:42,valid:37}],
    index:[{game:uid,date:'240112',seat:2,name:'牌手'}],
    activity:{counts:{call:{n:12},reach:{n:40},safe:{n:39},honor:{n:64}},examples:{call:{
      table:'东一局',marker:['西'],tiles:['1万','白','发'],event:'上家打出',name:'牌手',
      step:1,seat:2,hand:4,game:uid,melds:[],actions:{human:'过',planned:'过',style:'碰',base:'过'}}}}};
  const names=['reach','call','honor','safe','enter','skip'], mapped=x=>Object.fromEntries(names.map(k=>[k,x]));
  sample.groups.topics=mapped({changed:score});
  const changed={all:score,topics:{call:score,reach:null,safe:null,honor:score}};
  const recheck={repeats:256,offset:16,history:changed,evidence:changed};
  const reference={minimum:20,games:112,hands:1230,players:5,
    metrics:{win:[.2,.22,.24],deal:[.1,.11,.12],open:[.2,.33,.36],reach:[.15,.18,.21]}};
  const catalog={all:130,hands:1355,old:121,modern:9,tested:10,reference};
  const components={seeds:33,checked:297,extra:528,active:mapped(11),
    effect:mapped([4,.01,.003]),bands:mapped([[-8,-.02,-.01],[12,.04,.01]])};
  const rooms={games:120,choices:4112,post:[12,10],control:[24,16],gap:[12,6],bands:[[-3,-18],[26,25]]};
  const v={n:100,chosen:41,players:5,spread:[.31,.44,.48]};
  const x={n:420,actual:8,bands:[[-.01,.02],[.03,.06]],total:Object.fromEntries(
    ['human','base','planned','style'].map(k=>[k,{ron:8,tenpai:15,new:3,avoided:3}]))};
  sample.activity.risk={all:x,changed:x,threat:x,checked:422,real:8,excluded:2,missed:0};
  const rates=Object.fromEntries(['human','base','planned','style'].map(k=>[k,[.006,.13]]));
  const w={n:1000,people:16,rates,bands:x.bands},sampled={weighted:w,equal:{...w,people:8}};
  const direct={minimum:20,audit:{games:111,hands:1102},summary:{checked:1000,excluded:1,verified:999,real:6,missed:0},
    all:sampled,threat:sampled,changed:{weighted:w,equal:null}};
  sample.activity.contexts=mapped([{n:12,human:4},{}]);
  const context={minimum:20,players:7,audit:{games:442,hands:4511},counts:mapped([v,v])};
  return {history:sample,evidence:sample,earlier:sample,catalog,components,rooms,context,direct,recheck,calls:{...components,main:sim},calibration:{players:7,before:score.means,
    after:score.means,means:score.means,bands:score.bands},simulation:{combined:sim,batches:[sim,sim]},fit:'test'};
}

function verify(html, expected) {
  const els = new Map();
  for(const m of html.matchAll(/\bid="([^"]+)"/g)) {
    assert(!els.has(m[1]));
    els.set(m[1], element());
  }
  function element(){
    return {value:'',textContent:'',focus(){},buttons:[],get innerHTML(){return this.html||''},
      set innerHTML(value) {
        assert(!/undefined|NaN|Infinity|@@DATA@@/.test(value),value.slice(0,140));
        this.html=value;
        this.buttons=[...value.matchAll(/<button /g)].map(element);
        if(value.includes('id="example-tabs"'))els.set('example-tabs',element());
      },querySelectorAll(){return this.buttons}};
  }
  const get=id=>{assert(els.has(id),'缺少 '+id);return els.get(id)};
  get('data').textContent=JSON.stringify(expected);
  const js=html.match(/<script>\s*([\s\S]+?)<\/script>/)[1];
  vm.runInNewContext(js,{document:{getElementById:get}},{timeout:4000});
  assert(get('overview').innerHTML.includes('整场模拟半庄'));
  assert(get('headline').textContent.includes('魂天'));
  if(expected.history.activity.risk?.all){
    for(const b of get('risk-scope').buttons){
      b.onclick();
      assert(get('risk-table').innerHTML.includes('对手能荣和'));
      assert(get('risk-diff').textContent.includes('听牌比例'));
    }
  }
  if(expected.rooms){
    assert(get('rooms-table').innerHTML.includes('玉之间减名册'));
    assert(!get('rooms').hidden);
  }
  if(expected.direct){
    assert(!get('wide').hidden);
    for(const b of get('weight').buttons){
      b.onclick();
      assert(get('wide-table').innerHTML.includes('对手已立直'));
      assert(get('wide-table').innerHTML.includes('牌形听牌'));
    }
  }
  if(expected.components){
    assert(get('component-table').innerHTML.includes('放铳率差'));
    assert(!get('components').hidden);
    if(expected.calls){
      assert(get('call-table').innerHTML.includes('原先跳过'));
      assert(get('call-table').innerHTML.includes('改为跳过'));
      const statement=get('call-replication').textContent;
      for(const sample of [expected.components,expected.calls]){
        assert(statement.includes((sample.effect.call[2]*100).toFixed(3)+' 个百分点'));
      }
      const bounds=expected.calls.bands.call;
      if(bounds[0][2]<=0&&bounds[1][2]>=0)assert(statement.includes('尚不能说明'));
      assert.equal(get('seeds').buttons.length,4);
      assert(!get('calls').hidden);
    }else assert(get('calls').hidden);
  }
  if(expected.catalog?.reference?.metrics.win){
    assert(get('reference-table').innerHTML.includes('副露率'));
    assert(get('catalog').innerHTML.includes('konten-games.csv'));
  }
  for(const block of ['cohorts','judges','seeds']){
    for(let j=0;j<get(block).buttons.length;j++) {
      get(block).buttons[j].onclick();
      assert(get('results').innerHTML.includes('自家基础牌风'));
      assert(get('simulation').innerHTML.includes('原生 Mortal'));
      assert(get('detail-cost').innerHTML.includes('相对原策略'));
    }
  }
  for (const id of ['history','earlier','evidence']){
    get('cohort').value=id;
    get('cohort').onchange();
    const repeat=expected.recheck?.[id];
    assert.equal(get('recheck').hidden,!repeat);
    if(repeat){
      assert(get('recheck-note').textContent.includes('另换 '+expected.recheck.repeats+' 组'));
      for(let j=0;j<2;j++){
        get('judges').buttons[j].onclick();
        const table=get('recheck-table').innerHTML;
        assert(table.includes('所有改选'));
        assert(table.includes(repeat.all.means[j][3].toFixed(1)+' 点'));
      }
    }
    if(expected.context){
      assert.equal(get('contexts').hidden,id!=='history');
      if(id==='history')assert(get('context-table').innerHTML.includes('追立直'));
    }
    assert(get('games').innerHTML.includes('paipu='));
    if(id==='evidence')assert(get('games').innerHTML.includes('youtube.com'));
    get('person').value=expected[id].players[0].name;
    get('person').onchange();
    assert(get('games').innerHTML.includes('paipu='));
    const n=Object.keys(expected[id].activity.examples).length;
    for(let j=0;j<n;j++){
      get('example-tabs').buttons[j].onclick();
      assert(get('example').innerHTML.includes('实战改选示例'));
      assert(get('example').innerHTML.includes('paipu='));
      assert(get('example').innerHTML.includes('个局内事件'));
    }
  }
  for(const e of els.values())assert(!/NaN|undefined|Infinity/.test(e.textContent));
  assert(!/<script\s+src|<iframe|<img|fetch\s*\(|localStorage|XMLHttpRequest/.test(html));
}
verify(fs.readFileSync(path.join(__dirname,'konten_home.html'),'utf8'),fixture());
verify(fs.readFileSync(path.join(__dirname,'konten_home.html'),'utf8'),{...fixture(),calls:null});
const report=path.join(__dirname,'dev','konten-home.html');
if(fs.existsSync(report)){
  const html=fs.readFileSync(report,'utf8');
  const data=JSON.parse(html.match(/id="data" type="application\/json">([\s\S]+?)<\/script>/)[1]);
  assert.deepEqual(data,JSON.parse(fs.readFileSync(path.join(__dirname,'dev','konten-home.json'),'utf8')));
  verify(html,data);
  console.log('实测数据与本地报告一致');
}
console.log('自家四麻报告交互通过');
