// 隔离环境只保留本页最新的局记录。助手晚于对局启动时，也可以获得之前的动作。
(() => {
  const page = crypto.randomUUID();
  let round = null, revision = 0, busy = false, sent = -1;
  let layout = 0, dirty = false, hover = null, settled, canvas = null;
  let presses = 0;
  function viewport() {
    // 仅报告本页物理尺寸。等宽分屏时，用短时的页内横向比例核对所在栏，不传桌面坐标。
    const width = Math.round(innerWidth * devicePixelRatio);
    const height = Math.round(innerHeight * devicePixelRatio);
    const x = hover && performance.now()-hover.at < 240 ? hover.x : null;
    return {width,height,layout,x,staged:true};
  }
  async function push(force=false) {
    if (busy || !chrome.runtime?.id || (!force && sent === revision) || document.hidden) return;
    busy = true;
    const current = revision, view = viewport(), before = presses;
    try {
      const start=performance.now();
      const ok = await chrome.runtime.sendMessage({page,revision:current,round,protocol:3,visible:true,view,canvas});
      if (ok) canvas = null;
      if (ok && typeof ok==="object") {
        const valid=()=>current===revision && view.layout===layout && before===presses &&
          !document.hidden && !!chrome.runtime?.id;
        const fresh = valid() && performance.now()-start<300;
        let painted = false;
        if (fresh) requestAnimationFrame(()=>{painted=true;});
        // 悬停后再向本机确认。期间 F8、隐藏标注或改为手动都能撤销尚未按下的指令。
        const confirm=async()=>{
          if (!ok.recheck) return true;
          const allow=await chrome.runtime.sendMessage({page,revision:current,protocol:3,visible:true,check:ok.id});
          return allow?.allow===ok.id;
        };
        const dispatched = fresh && await riichiCanvasClick(ok,page,revision,round,valid,confirm);
        const state = before!==presses ? "manual" : dispatched ? (painted ? "sent" : "noFrame") :
          (fresh && valid() ? "blocked" : "stale");
        canvas = {id:ok.id,state};
        dirty = true;
      }
      if (ok) sent = current;
    } catch {} finally {
      busy = false;
      if (dirty) {
        dirty = false;
        push(true);
      }
    }
  }
  function layoutChanged() {
    hover = null;
    layout++;
    if (busy) dirty = true;
    else push(true);
  }
  window.addEventListener("resize", layoutChanged);
  document.addEventListener("visibilitychange", layoutChanged);
  window.addEventListener("pointerdown", e => {
    if (e.isTrusted && e.target instanceof HTMLCanvasElement) presses++;
  }, {capture:true,passive:true});
  window.addEventListener("pointermove", e => {
    if (!e.isTrusted || document.hidden || !innerWidth) return;
    const now = performance.now();
    hover = {at:now,x:Math.round(1000*e.clientX/innerWidth)};
    if (innerWidth < outerWidth*.85) {
      clearTimeout(settled);
      settled=setTimeout(() => {
        if (hover && !document.hidden) push(true);
      }, 70);
    }
  }, {passive:true});
  window.addEventListener("pointerout", e => {
    if (e.isTrusted && !e.relatedTarget) hover = null;
  }, {passive:true});
  window.addEventListener("message", e => {
    if (e.source !== window || e.origin !== location.origin || e.data?.type !== "riichi-local-v1") return;
    const data = e.data.round;
    if (data && (!Array.isArray(data.actions) || data.actions.length > 4096)) return;
    round = data;
    revision++;
    push();
  });
  setInterval(() => push(true), 950);
  setInterval(() => {
    if (round?.mode==="live" && !round.ended && round.actions.at(-1)?.ops?.length) push(true);
    else if (revision !== sent) push();
  }, 180);
})();
