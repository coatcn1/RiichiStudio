// 只允许在实时牌桌下方的画布操作，不移动系统鼠标，不获取窗口焦点。
async function riichiCanvasClick(cmd, page, revision, round, current=()=>true, confirm=()=>true) {
  if (location.origin!=="https://game.maj-soul.com" || window!==window.top ||
      document.hidden || !round || round.mode!=="live" || round.ended ||
      !cmd || cmd.page!==page || cmd.revision!==revision || cmd.serial!==round.serial ||
      !round.actions.at(-1)?.ops?.some(op=>op.types?.length) ||
      !Array.isArray(cmd.point) || cmd.point.length!==2) return false;
  const [x,y]=cmd.point;
  if (!Number.isFinite(x) || !Number.isFinite(y) || x<0.04 || x>0.95 || y<0.46 || y>=1) return false;
  return riichiDispatchCanvas(x,y,current,confirm);
}
async function riichiDispatchCanvas(x,y,current=()=>true,confirm=()=>true) {
  const width=innerWidth, height=innerHeight, started=performance.now();
  const scale=Math.min(innerWidth/1920,innerHeight/1080);
  const clientX=Math.round(innerWidth/2+(x-.5)*1920*scale);
  const clientY=Math.round(innerHeight/2+(y-.5)*1080*scale);
  const canvas=document.elementFromPoint(clientX,clientY);
  if (!(canvas instanceof HTMLCanvasElement)) return false;
  const rect=canvas.getBoundingClientRect();
  if (rect.width<1800*scale || rect.height<1000*scale) return false;
  function ready() {
    return current() && !document.hidden && width===innerWidth && height===innerHeight &&
      performance.now()-started<500 && document.elementFromPoint(clientX,clientY)===canvas;
  }
  function fire(type,inside=true) {
    canvas.dispatchEvent(new MouseEvent(type,{view:window,clientX:inside?clientX:-1,clientY:inside?clientY:-1,
      bubbles:true,composed:true,cancelable:true,button:0,buttons:type==="mousedown"?1:0,
      detail:type==="mousemove"?0:1}));
  }
  function pause(minimum,limit) {
    // 画布刚恢复时，首帧可能晚于悬停时间。完全遮挡导致浏览器停帧时不能无限挂起。
    const delay=new Promise(resolve=>setTimeout(resolve,minimum));
    if (typeof requestAnimationFrame!=="function") return delay;
    const frame=new Promise(resolve=>{
      const timeout=setTimeout(resolve,limit);
      requestAnimationFrame(()=>{clearTimeout(timeout);resolve();});
    });
    return Promise.all([delay,frame]);
  }
  // 给画布时间处理悬停和按下，避免同一次事件循环内只观察到松开状态。
  if (!ready()) return false;
  fire("mousemove");
  await pause(85,220);
  if (!ready() || !await confirm() || !ready()) return false;
  fire("mousedown");
  await pause(55,125);
  if (!ready()) {
    // 切页、拖动分隔线或玩家接管时只释放旧画布，不能再向新页面发点击。
    fire("mouseup",false);
    return false;
  }
  fire("mouseup");
  if (ready()) fire("click");
  return true;
}
if (typeof module!=="undefined") module.exports=riichiCanvasClick;
