// 本地模拟三种入站数据，核对扩展的事件去重、恢复和真实模型输入。
const assert=require("assert/strict");
const {incoming,record}=require("./table_extension/table.js");
let result;
global.window={postMessage:msg=>{result=structuredClone(msg.round);}};
global.location={origin:"https://game.maj-soul.com"};
function n(v) {
  const out=[];
  while(v>=128){out.push((v&127)|128);v>>>=7;}
  return [...out,v];
}
function f(id,val) {
  if(typeof val==="number")return [...n(id*8),...n(val)];
  if(typeof val==="string") val=[...Buffer.from(val)];
  return [...n(id*8+2),...n(val.length),...val];
}
const tileSet="1m 2m 3m 6m 6m 7m 1s 2s 3s 4s 5s 9s 1z 2z".split(" ");
const scores=Array(4).fill(n(25000)).flat();
const first=[...tileSet.flatMap(x=>f(4,x)),...f(6,scores),...f(14,"4z")];
function frame(step,type,body,live=true) {
  const key=[132,94,78,66,57,162,31,96,28];
  const bytes=live?body.map((v,i)=>v^((23^body.length)+5*i+key[i%9])&255):body;
  return [...f(1,step),...f(2,"Action"+type),...f(3,bytes)];
}
function notify(...args) {
  incoming(Uint8Array.from([1,...f(1,".lq.ActionPrototype"),...f(2,frame(...args))]));
}
const discard=[...f(2,"2z"),...f(5,1)];
notify(1,"NewRound",first);
assert.equal(result.actions[0].hands[0].length,14);
notify(2,"DiscardTile",discard);
notify(2,"DiscardTile",discard);
assert.equal(result.actions.length,2);
notify(5,"DealTile",f(1,1));
assert.equal(result,null);
const actions=[...f(2,frame(1,"NewRound",first,false)),...f(2,frame(2,"DiscardTile",discard,false))];
incoming(Uint8Array.from([3,1,0,...f(2,f(4,actions))]));
assert.equal(result.actions.length,2);
assert.equal(result.actions[1].tile,"2z");
const replay=[...f(5,scores),...f(16,"4z"),...[0,1,2,3].flatMap(i=>tileSet.slice(0,i===0?14:13).flatMap(t=>f(i+7,t)))];
const round=[...f(1,".lq.RecordNewRound"),...f(2,replay)];
record(Uint8Array.from([...f(1,".lq.GameDetailRecords"),...f(2,f(3,f(3,round)))]));
assert.equal(result.mode,"replay");
assert.equal(result.actions[0].hands.length,4);
console.log("PASS live / duplicate / gap / restore / replay");
for(const count of [3,4]) {
  const head=[...f(1,'private-room'),...f(2,12345),...f(3,f(1,2)),...Array(count).fill(f(4,f(1,1234567))).flat()];
  const segment=[...f(1,1),...f(2,'private-segment')];
  const info=[...f(3,head),...f(4,segment),...f(5,5000)];
  incoming(Uint8Array.from([3,12,0,...f(2,info)]));
  assert.deepEqual(result,{mode:'watch',players:count,actions:[],serial:result.serial});
  const saved=result;
  incoming(Uint8Array.from([3,13,0,...f(2,f(2,head))]));
  assert.equal(result,saved);
}
console.log("PASS watch / no player info / no segment data");
const config=[...f(1,1),...f(2,[...f(1,2),...f(4,1)]),...f(3,f(1,83171))];
const auth=[...f(2,f(1,123456789)),...f(3,[...n(123456789),0,0,0]),...f(5,config)];
incoming(Uint8Array.from([3,10,0,...f(2,auth)]));
notify(0,"MJStart",[]);
notify(1,"NewRound",first);
assert.deepEqual(result.room.bots,[false,true,true,true]);
assert.equal(result.room.friend,true);
assert.equal(result.room.ai,true);
assert(!JSON.stringify(result).includes("123456789"));
assert(!JSON.stringify(result).includes("83171"));
incoming(Uint8Array.from([3,11,0,...f(2,f(4,actions))]));
assert.equal(result.restored,true);
assert.equal(result.room.players,4);
notify(3,"DealTile",[...f(1,1),...f(3,65)]);
notify(4,"DiscardTile",[...f(1,1),...f(2,"4m"),...f(4,f(2,[...f(1,3),...f(2,"4m|4m")]))]);
assert.deepEqual(result.actions.at(-1).ops[0].combinations,[["4m|4m"]]);
const negative=[176,215,255,255,255,255,255,255,255,1];
notify(5,"Hule",[...f(1,[...f(4,2),...f(3,"4m")]),...f(3,[...negative,0,0,...n(7200)])]);
assert.equal(result.ended,true);
assert.deepEqual(result.actions.at(-1).delta,[-5200,0,0,7200]);
assert.deepEqual(result.actions.at(-1).winners,[{seat:2,tsumo:false,tile:"4m"}]);
notify(6,"NewRound",[...first,...f(2,1)]);
assert.equal(result.actions.length,1);
assert.equal(result.room.players,4);
console.log("PASS room / privacy / combo / settlement / new round");

