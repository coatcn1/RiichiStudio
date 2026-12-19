// 仅观察本页入站的标准牌桌动作，不替换出牌逻辑，不读请求、登录字段、账号及聊天。
(() => {
  const decode = new TextDecoder();
  const text = bytes => bytes instanceof Uint8Array ? decode.decode(bytes) : "";
  function reader(bytes) {
    if (!(bytes instanceof Uint8Array) || bytes.length>4000000) throw Error();
    let p=0;
    const more = () => p<bytes.length;
    const read = () => {
      let n=0;
      for (let i=0;i<10 && more();i++) {
        const b=bytes[p++];
        // 负数 int32 会扩展成十字节。只累加低 32 位，避免超过 JS 的精确整数范围。
        if (i<5) n+=(b&127)*2**(i*7);
        if (b<128) return n;
      }
      throw Error();
    };
    const take = n => {
      if (n<0 || p+n>bytes.length) throw Error();
      const part=bytes.subarray(p,p+n);
      p+=n;
      return part;
    };
    return {more,read,take};
  }
  function fields(bytes) {
    const {more,read,take}=reader(bytes), out=Object.create(null);
    let count=0;
    while (more()) {
      const v=read(), k=v>>>3, wire=v&7;
      if (!k || ++count>12000) throw Error();
      const field=wire===0 ? read() : take(wire===2 ? read() : wire===1 ? 8 : wire===5 ? 4 : -1);
      (out[k]??=[]).push(field);
    }
    return out;
  }
  const first=(f,k)=>f[k]?.[0];
  const num=(f,k)=>Number.isInteger(first(f,k)) ? first(f,k) : 0;
  const str=(f,k)=>text(first(f,k));
  function nums(f,k) {
    const out=[];
    for (const item of f[k]||[]) {
      if (typeof item==="number") out.push(item|0);
      else {
        const {read,more}=reader(item);
        while(more()) out.push(read()|0);
      }
    }
    return out;
  }
  const tiles=(f,k)=>(f[k]||[]).map(text).filter(t=>/^([0-9][mps]|[1-7]z)$/.test(t));
  function options(f,k) {
    return (f[k]||[]).map(bytes=>{
      const op=fields(bytes);
      const choices=(op[2]||[]).map(x=>fields(x));
      return {seat:num(op,1),types:choices.map(x=>num(x,1)),
        combinations:choices.map(x=>(x[2]||[]).map(text).filter(t=>/^[0-9mpsz|, ]{2,40}$/.test(t))),
        fixed:num(op,5),extra:num(op,4)};
    });
  }
  function action(name,bytes,replay) {
    const f=fields(bytes), actor=num(f,1);
    if (name==="NewRound") {
      const scores=nums(f,replay?5:6);
      const hands=replay ? scores.map((_,i)=>tiles(f,7+i)) : [tiles(f,4)];
      const doras=tiles(f,replay?16:14);
      return {name,wind:num(f,1),dealer:num(f,2),honba:num(f,3),sticks:num(f,replay?6:8),scores,hands,
        remaining:num(f,13),doras:doras.length?doras:tiles(f,replay?4:5),ops:options(f,replay?12:7)};
    }
    if (name==="Hule") return {name:"End",reason:name,scores:nums(f,5),delta:nums(f,3),
      winners:(f[1]||[]).map(x=>{const w=fields(x);return {seat:num(w,4),tsumo:!!num(w,5),tile:tiles(w,3)[0]};})};
    if (name==="NoTile") return {name:"End",reason:name,delta:(f[3]||[]).map(x=>nums(fields(x),3))};
    if (name==="LiuJu") return {name:"End",reason:name,kind:num(f,1)};
    const doras=tiles(f,name==="DiscardTile"?8:6);
    if (name==="ChiPengGang") return {name,actor,kind:num(f,2),tiles:tiles(f,3),from:nums(f,4),ops:options(f,replay?8:6)};
    const ops=options(f,replay?(name==="DiscardTile"?10:name==="DealTile"?8:7):4);
    if (name==="DealTile" || name==="DiscardTile") return {name,actor,tile:tiles(f,2)[0]||"?",doras,ops,
      remaining:name==="DealTile"?num(f,3):undefined,furiten:!!num(f,name==="DealTile"?7:6),
      reach:name==="DiscardTile" && !!(num(f,3)||num(f,9)),drawn:!!num(f,5)};
    if (name==="AnGangAddGang") return {name,actor,kind:num(f,2),tile:tiles(f,3)[0],doras,ops};
    if (name==="BaBei") return {name,actor,doras,ops};
    return null;
  }
  let current=null, serial=0, room=null, gameSocket=null;
  function watchInfo(response) {
    // 仅识别观战详情响应，排除房间列表和普通对局。不传玩家、牌山、分段地址或未播放动作。
    const raw=first(response,3);
    if (response[1] || !(raw instanceof Uint8Array) || !response[4]?.length ||
        !Number.isInteger(first(response,5))) return 0;
    try {
      const head=fields(raw), count=head[4]?.length;
      if (![3,4].includes(count) || !(first(head,1) instanceof Uint8Array) ||
          !num(head,2) || !(first(head,3) instanceof Uint8Array)) return 0;
      const segment=fields(first(response,4));
      return first(segment,2) instanceof Uint8Array ? count : 0;
    } catch { return 0; }
  }
  function roomInfo(f) {
    // 只记录座位是否为空号。账号数值、昵称和房号均不保留。
    if (f[1] || !(first(f,5) instanceof Uint8Array) || !f[3] || !f[2]) return null;
    const seats=nums(f,3);
    if (![3,4].includes(seats.length) || f[2].length>seats.length) return null;
    const config=fields(first(f,5)), mode=fields(first(config,2));
    if (!num(config,1) || !num(mode,1)) return null;
    const meta=fields(first(config,3)||new Uint8Array());
    return {category:num(config,1),mode:num(mode,1),ai:!!num(mode,4),
      friend:!!num(meta,1),ranked:!!num(meta,2),contest:!!num(meta,3),
      players:seats.length,bots:seats.map(x=>x===0)};
  }
  function publish(round) {
    current=round;
    window.postMessage({type:"riichi-local-v1",round},location.origin);
  }
  function live(bytes,restored) {
    const f=fields(bytes), name=str(f,2), step=num(f,1);
    if (!/^Action[A-Za-z]+$/.test(name)) return;
    if (name==="ActionMJStart") { publish(null); return; }
    let body=first(f,3)||new Uint8Array();
    if (!restored) {
      // 雀魂实时消息和重连消息使用不同的载荷格式。
      const table=[132,94,78,66,57,162,31,96,28];
      body=body.map((v,i)=>v^(((23^body.length)+5*i+table[i%9])&255));
    }
    const a=action(name.slice(6),body,false);
    if (!a) { publish(null); return; }
    a.step=step;
    if (a.name==="NewRound") {
      if (![3,4].includes(a.scores.length) || ![13,14].includes(a.hands[0].length)) {publish(null);return;}
      const key=JSON.stringify(a);
      if (!restored && current?.key===key && current.last===step) return;
      current={serial:++serial,mode:"live",actions:[],last:step-1,key,room,restored};
    }
    if (current?.mode!=="live" || current.ended || step<=current.last) return;
    if (step!==current.last+1 || current.actions.length>=512) { publish(null);return; }
    current.actions.push(a);
    if (a.name==="End") current.ended=true;
    current.last=step;
    if (!restored) publish(current);
  }
  function record(bytes) {
    if (!bytes || bytes.length<40 || bytes[0]!==10 || bytes[1]!==21) return false;
    const wrap=fields(bytes);
    if (str(wrap,1)!==".lq.GameDetailRecords") return false;
    const f=fields(first(wrap,2)), actions=[];
    const logs=f[3]?.length ? f[3].map(x=>first(fields(x),3)).filter(Boolean) : f[1]||[];
    for (const entry of logs) {
      const item=fields(entry), name=str(item,1);
      if (!name.startsWith(".lq.Record")) continue;
      const a=action(name.slice(10),first(item,2)||new Uint8Array(),true);
      if (a) actions.push(a);
    }
    if (actions.length && actions[0].name==="NewRound") publish({mode:"replay",serial:++serial,actions});
    return true;
  }
  function incoming(bytes,socket=null) {
    if (bytes.length<5 || bytes.length>4000000) return;
    if (bytes[0]===1) {
      const w=fields(bytes.subarray(1));
      if (str(w,1)===".lq.ActionPrototype") {
        if (socket!==gameSocket) {room=null;gameSocket=socket;publish(null);}
        try { live(first(w,2),false); } catch {publish(null);}
      } else if (str(w,1)===".lq.NotifyGameEndResult") {
        room=null;
        if (!current?.ended) publish(null);
      }
    } else if (bytes[0]===3) {
      const body=first(fields(bytes.subarray(3)),2);
      if (!body) return;
      const response=fields(body);
      const players=watchInfo(response);
      if (players) {
        room=gameSocket=null;
        publish({mode:"watch",serial:++serial,players,actions:[]});
        return;
      }
      const info=roomInfo(response);
      if (info) {
        gameSocket=socket;
        room=info;
        publish(null);
        return;
      }
      const payload=first(response,4);
      if (!(payload instanceof Uint8Array) || record(payload)) return;
      const events=fields(payload)[2];
      if (!events?.length || events.length>512) return;
      const firstAction=str(fields(events[0]),2);
      if (!["ActionNewRound","ActionMJStart"].includes(firstAction)) return;
      if (socket!==gameSocket) {room=null;gameSocket=socket;}
      publish(null);
      try {
        for (const event of events) live(event,true);
        publish(current);
      } catch {publish(null);}
    }
  }
  if (typeof window==="undefined") { module.exports={incoming,record}; return; }
  if (location.origin!=="https://game.maj-soul.com" || window!==window.top) return;
  const native=window.WebSocket;
  window.WebSocket=new Proxy(native,{
    construct(target,args,ctor) {
      const ws=Reflect.construct(target,args,ctor);
      let chain=Promise.resolve();
      ws.addEventListener("message",({data})=>{
        if (!(data instanceof ArrayBuffer || data instanceof Blob)) return;
        chain=chain.then(async()=>{
          const bytes=new Uint8Array(data instanceof Blob ? await data.arrayBuffer() : data);
          if (ws.readyState===native.OPEN) incoming(bytes,ws);
        }).catch(()=>{});
      });
      ws.addEventListener("close",()=>{
        if (gameSocket===ws) {
          room=gameSocket=null;
          if (!current?.ended) publish(null);
        }
      });
      return ws;
    }
  });
  // 部分版本通过单独的二进制响应加载牌谱，只接受明确的牌谱类型头。
  const inspect=buf=>{try{record(new Uint8Array(buf));}catch{}};
  const XHR=window.XMLHttpRequest;
  window.XMLHttpRequest=new Proxy(XHR,{
    construct(target,args,ctor) {
      const xhr=Reflect.construct(target,args,ctor);
      xhr.addEventListener("load",()=>{
        if (xhr.responseType==="arraybuffer" && xhr.response?.byteLength<=4000000) inspect(xhr.response);
      });
      return xhr;
    }
  });
  const getBuffer=Response.prototype.arrayBuffer;
  Response.prototype.arrayBuffer=async function() {
    const buf=await getBuffer.call(this);
    if (buf.byteLength<=4000000) inspect(buf);
    return buf;
  };
})();
