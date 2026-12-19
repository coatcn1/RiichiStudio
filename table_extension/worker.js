// 只向本机的固定端口转发当前雀魂标签的结构化牌局，不传输网页来源的任意请求。
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  // 同一窗口的两个分栏可同时可见。可见性来自隔离脚本，标签编号只取浏览器给出的值。
  if (sender.origin !== "https://game.maj-soul.com" || sender.frameId !== 0 ||
      !Number.isInteger(sender.tab?.id) || message?.visible !== true) return;
  const body = JSON.stringify({...message, tab:sender.tab.id});
  if (body.length > 2000000) return;
  fetch("http://127.0.0.1:38647/round", {
    method:"POST", headers:{"Content-Type":"application/json"}, body,
    credentials:"omit", redirect:"error", signal:AbortSignal.timeout(1200)
  }).then(async res => {
    if (res.status === 204) return reply(true);
    if (res.status !== 200 || Number(res.headers.get("Content-Length")) > 512) return reply(false);
    reply(await res.json());
  }).catch(() => reply(false));
  return true;
});
