// 在独立环境模拟 Edge 的可见分栏，不创建浏览器、不访问本机服务。
const assert=require("node:assert/strict");
const vm=require("node:vm");
const fs=require("node:fs");
const path=require("node:path");
const source=name=>fs.readFileSync(path.join(__dirname,"table_extension",name),"utf8");
const origin="https://game.maj-soul.com";
let worker;
const posts=[];
vm.runInNewContext(source("worker.js"),{
  chrome:{runtime:{onMessage:{addListener:fn=>{worker=fn;}}}},
  AbortSignal, fetch:async (url,opt)=>{posts.push(JSON.parse(opt.body));return {status:204};}
});
const sender={origin,frameId:0,tab:{id:12,active:false}};
const message={visible:true,tab:999,page:"a"};
const ignore=()=>{};
worker(message,{...sender,origin:"https://example.org"},ignore);
worker(message,{...sender,frameId:2},ignore);
worker({...message,visible:false},sender,ignore);
assert.equal(posts.length,0);
assert.equal(worker(message,sender,ignore),true);
assert.equal(posts.length,1);
assert.equal(posts[0].tab,12);

const sent=[],clicks=[],pending=[],listeners={},intervals=[];
const on=(name,fn)=>listeners[name]=fn;
const win={addEventListener:on};
const doc={hidden:false,addEventListener:on};
let settle;
const context={window:win,document:doc,location:{origin},innerWidth:1051,innerHeight:740,outerWidth:2048,
  devicePixelRatio:1.25,performance:{now:()=>10},crypto:{randomUUID:()=>"a"},
  requestAnimationFrame:fn=>fn(),HTMLCanvasElement:class {},
  chrome:{runtime:{id:"test",sendMessage:msg=>new Promise(resolve=>{
    sent.push(structuredClone(msg));
    pending.push(resolve);
  })}},
  setInterval:fn=>intervals.push(fn),setTimeout:fn=>{settle=fn;},clearTimeout:ignore,
  riichiCanvasClick:cmd=>{clicks.push(cmd);return true;}
};
vm.runInNewContext(source("relay.js"),context);
const answer=async value=>{pending.shift()(value);await new Promise(setImmediate);};
async function stagedRelay(allow) {
  // 把实际画布函数和隔离脚本一起加载，验证悬停后的确认不会成为第二次点击。
  const seen=[],calls=[],events={};
  const root={addEventListener:(key,fn)=>events[key]=fn};
  root.top=root;
  class Canvas {
    getBoundingClientRect(){return {width:1920,height:1080};}
    dispatchEvent(e){seen.push(e.type);}
  }
  const canvas=new Canvas();
  const env={
    window:root,location:{origin},HTMLCanvasElement:Canvas,MouseEvent:class {constructor(type){this.type=type;}},
    document:{hidden:false,addEventListener:ignore,elementFromPoint:()=>canvas},
    performance,innerWidth:1920,innerHeight:1080,outerWidth:1920,devicePixelRatio:1,
    setTimeout,clearTimeout,requestAnimationFrame:fn=>setTimeout(fn,10),setInterval:ignore,
    crypto:{randomUUID:()=>"p"},
    chrome:{runtime:{id:"test",sendMessage:async msg=>{
      calls.push(msg);
      if (msg.check) return allow?{allow:msg.check}:true;
      if (msg.canvas) return true;
      return {page:"p",revision:1,serial:1,id:"once",point:[.8,.9],recheck:true};
    }}}
  };
  vm.runInNewContext(source("page_input.js")+"\n"+source("relay.js"),env);
  events.message({source:root,origin,data:{type:"riichi-local-v1",
    round:{serial:1,mode:"live",actions:[{ops:[{types:[1]}]}]}}});
  for (let i=0;i<50 && !calls.at(-1).canvas;i++) await new Promise(resolve=>setTimeout(resolve,10));
  assert.equal(calls.length,3);
  assert.equal(calls[1].check,"once");
  assert.equal(calls[2].canvas.state,allow?"sent":"blocked");
  assert.deepEqual(seen,allow?["mousemove","mousedown","mouseup","click"]:["mousemove"]);
}
async function verify(){
  listeners.message({source:win,origin,data:{type:"riichi-local-v1",round:{actions:[],mode:"live"}}});
  assert.deepEqual(sent[0].view,{layout:0,width:1314,height:925,x:null,staged:true});
  context.innerWidth=1000;
  listeners.resize();
  await answer({id:"1"});
  assert.equal(clicks.length,0);
  assert.equal(sent[1].canvas.state,"stale");
  assert.equal(sent[1].view.width,1250);
  await answer(true);
  listeners.pointermove({clientX:500,isTrusted:false});
  assert.equal(settle,undefined);
  listeners.pointermove({clientX:500,isTrusted:true});
  settle();
  assert.equal(sent.at(-1).view.x,500);
  await answer({id:"2"});
  assert.equal(clicks.length,1);
  assert.deepEqual(sent.at(-1).canvas,{id:"2",state:"sent"});
  await answer(true);
  intervals[0]();
  doc.hidden=true;
  listeners.visibilitychange();
  await answer({id:"3"});
  intervals[0]();
  assert.equal(pending.length,0);
  assert.equal(clicks.length,1);
  doc.hidden=false;
  listeners.visibilitychange();
  assert.equal(sent.at(-1).canvas.state,"stale");
  assert.equal(sent.at(-1).view.x,null);
  await answer(true);
  intervals[0]();
  listeners.pointerdown({isTrusted:true,target:new context.HTMLCanvasElement()});
  await answer({id:"4"});
  assert.equal(clicks.length,1);
  assert.equal(sent.at(-1).canvas.state,"manual");
  await answer(true);
  context.requestAnimationFrame=ignore;
  intervals[0]();
  await answer({id:"5"});
  assert.equal(sent.at(-1).canvas.state,"noFrame");
  await answer(true);
  await stagedRelay(true);
  await stagedRelay(false);
  console.log("PASS visible split / zoom / resize / hover / hidden / canvas feedback / recheck");
}
verify().catch(e=>{console.error(e);process.exitCode=1;});
