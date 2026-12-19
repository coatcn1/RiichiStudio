// 用假的画布和鼠标事件核验标签、牌局版本和点击范围，不能触及真实网页。
const assert=require("node:assert/strict");
const send=require("./table_extension/page_input.js");
const events=[];
global.HTMLCanvasElement=class {
  getBoundingClientRect(){return {width:1920,height:1080};}
  dispatchEvent(e){events.push(e);}
};
global.MouseEvent=class {constructor(type,init){Object.assign(this,init,{type});}};
global.window=global;
global.top=global;
global.location={origin:"https://game.maj-soul.com"};
global.innerWidth=2160;
global.innerHeight=1080;
const canvas=new HTMLCanvasElement();
global.document={hidden:false,elementFromPoint:()=>canvas};
const cmd={page:"tab",revision:8,serial:1,point:[.3,.9]};
const round={mode:"live",serial:1,actions:[{ops:[{types:[1]}]}]};
async function verify(){
for(const patch of [{revision:7},{serial:2},{page:"other"},{point:[.5,.2]},{point:[NaN,.9]}]){
  assert.equal(await send({...cmd,...patch},"tab",8,round),false);
}
for(const patch of [{mode:"replay"},{mode:"watch"},{ended:true},{actions:[]}]){
  assert.equal(await send(cmd,"tab",8,{...round,...patch}),false);
}
assert.equal(events.length,0);
const first=send(cmd,"tab",8,round);
assert.deepEqual(events.map(e=>e.type),["mousemove"]);
assert.equal(await first,true);
assert.deepEqual(events.map(e=>e.type),["mousemove","mousedown","mouseup","click"]);
assert.equal(events[1].clientX,696);
assert.equal(events[1].clientY,972);
global.innerWidth=1314;
global.innerHeight=925;
assert.equal(await send(cmd,"tab",8,round),true);
assert.equal(events[5].clientX,394);
assert.equal(events[5].clientY,758);
document.hidden=true;
assert.equal(await send(cmd,"tab",8,round),false);
document.hidden=false;
let current=true;
const stale=send(cmd,"tab",8,round,()=>current);
current=false;
assert.equal(await stale,false);
assert.equal(events.at(-1).type,"mousemove");
assert.equal(await send(cmd,"tab",8,round,()=>true,async()=>false),false);
assert.equal(events.at(-1).type,"mousemove");
const resize=send(cmd,"tab",8,round);
global.innerWidth=1230;
assert.equal(await resize,false);
assert.equal(events.at(-1).type,"mousemove");
const covered=send(cmd,"tab",8,round);
document.elementFromPoint=()=>new HTMLCanvasElement();
assert.equal(await covered,false);
assert.equal(events.at(-1).type,"mousemove");
document.elementFromPoint=()=>canvas;
const count=events.length;
const stop=send(cmd,"tab",8,round,()=>events.length<count+2);
assert.equal(await stop,false);
assert.deepEqual(events.slice(count).map(e=>e.type),["mousemove","mousedown","mouseup"]);
assert.equal(events.at(-1).clientX,-1);
document.elementFromPoint=()=>({});
assert.equal(await send(cmd,"tab",8,round),false);
console.log("PASS canvas / viewport / stale / replay / non-canvas / interrupted release");
}
verify().catch(e=>{console.error(e);process.exitCode=1;});
