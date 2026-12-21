// 仅在内存里验证题面、合法作答、重做和首次记录，不读取浏览器或用户档案。
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const report = fs.readFileSync(process.argv[2] || path.join(__dirname,'dev','konten-lab.html'),'utf8');
const payload = report.match(/id="payload">([^<]+)<\/script>/)[1];
const logic = report.split('<script>')[1].split('</script>')[0];
const elements = new Map();
const saved = new Map();
const active = new Map();
const document = {
  getElementById(id) {
    if(!elements.has(id)) {
      const value = id==='pack'?'main':id==='kind' ? 'all' : id==='year' ? '1' : '0';
      elements.set(id,{value,innerHTML:'',textContent:id==='payload'?payload:''});
    }
    return elements.get(id);
  },
  querySelectorAll(selector) {
    if(selector==='nav button')return [];
    assert.equal(selector,'[data-pick]:not([disabled])');
    active.clear();
    const markup = elements.get('detail').innerHTML + elements.get('board').innerHTML;
    for(const match of markup.matchAll(/<button [^>]*data-pick="(\d+)"[^>]*>/g)) {
      if(!match[0].includes('disabled'))active.set(Number(match[1]),{dataset:{pick:match[1]}});
    }
    return [...active.values()];
  }
};
const localStorage = {
  getItem(k){return saved.get(k)},
  setItem(k,v){saved.set(k,v)}
};
const run = (source,storage=localStorage) => vm.runInNewContext(logic+'\n'+source,
  {assert, document, active, localStorage:storage, console,window:{scrollTo(){}}}, {timeout:30000});
run(`
  assert.equal(new Set(D.cards.map(key)).size,D.cards.length);
  const found = new Set();
  const packs={main:D.cards,core:D.core,audit:D.advanced,duel:D.examples};
  for(const [name,bank] of Object.entries(packs)){
    if(!bank?.length)continue;
    $('pack').value=name;refilter();
    assert.equal(stack.length,bank.length);
    for(pos=0;pos<stack.length;pos++){
      const v=stack[pos];
      render();
      const previous=first[key(v)];
      if(!active.size)$('again').onclick();
      assert.equal($('detail').innerHTML.includes('看这局后续'),false);
      assert.doesNotMatch($('detail').innerHTML,/情境陪练|基础陪练|普通荣和点数|三位玩家在这类局面下怎么选|三位练习桌对手怎么选/);
      assert.equal($('detail').innerHTML.includes(v.game),false);
      assert.ok(active.size>=2);
      assert.equal([...active.keys()].sort().join(),choices(v).sort().join());
      const real=v.kind==='reach' && v.answer!==37 ? 45 : v.answer;
      assert.ok(active.has(real));
      assert.equal(firstChoice(v,real),Boolean(v.held));
      const variants=choices(v);
      for(const id of variants) {
        if(!active.has(id))$('again').onclick();
        active.get(id).onclick();
        assert.equal(first[key(v)],previous??variants[0]);
        assert.equal(answered[key(v)],id);
        assert.equal(active.size,0);
        assert.doesNotMatch($('board').innerHTML+$('detail').innerHTML,/undefined|NaN|Infinity/);
        assert.ok($('detail').innerHTML.includes(v.game));
        if(v.later)assert.ok($('detail').innerHTML.includes(v.later.end));
        assert.match($('detail').innerHTML,/三位玩家在这类局面下怎么选/);
        if(v.ron?.length){
          assert.match($('detail').innerHTML,/普通荣和点数/);
          if(v.ron.some(r=>r.blocked.length))assert.match($('detail').innerHTML,/自弃振听/);
        }
        if(v.audit)assert.ok($('detail').innerHTML.includes(name==='core'?'基础陪练':'情境陪练'));
        if(v.profiles||v.audit?.profiles){
          assert.match($('detail').innerHTML,/三位练习桌对手怎么选/);
          const group=v.profiles||v.audit.profiles;
          assert.equal(group.length,3);
          assert.ok(group.every(i=>v.ids.includes(i)));
          if(name==='duel')assert.equal(new Set(group).size,2);
        }
      }
      if(v.follow!==undefined){
        $('follow').onclick();
        const z=D.linked[v.follow];
        assert.ok(linked&&z.step>v.step&&z.hand===v.hand&&z.game===v.game&&z.kind===v.kind);
        assert.ok($('detail').innerHTML.includes('沿用实战原局'));
        const old=first[key(z)];
        for(const id of choices(z)){
          if(!active.size)$('again').onclick();
          active.get(id).onclick();
          assert.equal(first[key(z)],old??choices(z)[0]);
          assert.ok($('detail').innerHTML.includes(z.game));
          assert.doesNotMatch($('detail').innerHTML,/undefined|NaN|Infinity/);
        }
        $('backToFirst').onclick();
        assert.equal(linked,false);
      }
      found.add(v.kind);
    }
  }
  assert.equal(found.size,4);
  const separate=new Set([...D.cards,...(D.core||[]),...(D.advanced||[]),...(D.examples||[]),...D.linked].map(v=>v.game+'/'+v.hand));
  const viewed=new Set();
  if(D.episodes?.length){
    $('pack').value='walk';
    for(let i=0;i<D.episodes.length;i++){
      $('episode').value=String(i);refilter();
      const episode=D.episodes[i];
      const token=episode[0].game+'/'+episode[0].hand;
      assert.ok(!separate.has(token));separate.add(token);
      assert.ok($('kind').hidden&&$('owner').hidden&&!$('episode').hidden);
      for(let j=0;j<episode.length;j++){
        assert.equal(pos,j);
        const v=episode[j];
        assert.equal(v.game+'/'+v.hand,token);
        if(j>0)assert.ok(v.step>episode[j-1].step);
        assert.equal(viewed.has(key(v)),false);
        viewed.add(key(v));
        assert.doesNotMatch($('detail').innerHTML,/undefined|NaN|走到下一次选择|本局结算|实战选择可/);
        assert.equal(active.size,choices(v).length);
        $('next').onclick();assert.equal(pos,j);
        const id=v.kind==='reach'&&v.answer!==37?45:v.answer;
        assert.ok(active.has(id));active.get(id).onclick();
        assert.ok($('detail').innerHTML.includes(v.later.end));
        assert.doesNotMatch($('board').innerHTML+$('detail').innerHTML,/undefined|NaN|Infinity/);
        assert.equal(v.later.end==='进入下一次选择',j<episode.length-1);
        if(v.meldTurn)assert.doesNotMatch($('board').innerHTML,/本巡摸到/);
        $('next').onclick();
      }
    }
    console.log(D.episodes.length+' 组跟打、'+viewed.size+' 个连续选择已通过');
  }
  for(const [pack,bank] of Object.entries(packs)){
    if(!bank?.length)continue;
    for(const kind of Object.keys(captions))for(const who of people){
      $('pack').value=pack;$('kind').value=kind;$('owner').value=String(people.indexOf(who)+1);refilter();
      const size=bank.filter(x=>x.kind===kind&&x.who===who).length;
      assert.equal(stack.length,size);
      if(!size){
        assert.equal($('shuffle').disabled,true);
        assert.match($('detail').innerHTML,/没有符合条件/);
        $('clearFilters').onclick();
        assert.equal(stack.length,bank.length);
      }
    }
  }
  for(const y of ['0','1'])for(const n of ['0','1','2','3']){
    $('year').value=y;$('person').value=n;patterns();
    assert.doesNotMatch($('patterns').innerHTML+$('totals').innerHTML+$('againTable').innerHTML+$('byOccurrence').innerHTML,/undefined|NaN|Infinity/);
    assert.match($('byOccurrence').innerHTML,/每局首次/);
    const data=D.totals[+y][+n].opportunities;
    for(const [[a,b],[c,d],[e,f]] of Object.values(data)){
      assert.equal(a+c,e);assert.equal(b+d,f);assert.ok(a<=b&&c<=d);
    }
  }
  assert.doesNotMatch($('proof').innerHTML+$('myChoices').innerHTML,/undefined|NaN|Infinity/);
  if(D.repeat){
    assert.match($('proof').innerHTML,/新牌山复核/);
    assert.ok($('proof').innerHTML.includes(digits(D.trial.games+D.trial2.games-D.contrasts.repeated+D.repeat.games)));
  }
  if(D.examples?.length){
    assert.equal(D.examples.length,Object.values(D.compare.profiles).reduce((n,r)=>n+r[1],0));
    console.log(D.examples.length+' 道三家对照的选择均可复现');
  }
  console.log(D.cards.length+' 道基础题、'+(D.core?.length||0)+' 道练习桌题、'+(D.advanced?.length||0)+' 道情境题、'+D.linked.length+' 道同局续题的合法作答、首次记录及复核表已通过');
`);
run(`assert.equal(Object.keys(first).length,new Set([...D.cards,...(D.core||[]),...(D.advanced||[]),...(D.examples||[]),...D.linked,...(D.episodes||[]).flat()].map(key)).size);assert.equal(active.size,0);`);
run(`assert.equal(save,false);assert.ok(active.size>=2);`,{getItem(){throw Error('禁止持久化')}});
