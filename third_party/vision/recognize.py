""" 桥接 CLI：给 Swift/App 层调用的「切分 + 识别」入口

用途
----
App 只负责「选窗口 / 截图 / 画图层」，算法全在这里。
把 Python 侧的成果（端到端 98.5%）原样搬进 App，不重复实现。

用法
----
    python tools/overlay_cli.py <图片路径> [选项]

输出（一行 JSON，写到 stdout；日志走 stderr）：

    {
      "ok": true,
      "elapsed_ms": 1234,
      "canvas": [bx0, by0, bx1, by1],     # 游戏画面在原图里的范围
      "image":  [w, h],# 原图像素尺寸
      "seats": {
        "own":     {"name": "自家", "tiles": [ {...}, ... ]},
        "across":  {...}, "left": {...}, "right": {...}
      },
      "summary": {"total": 69, "recognized": 69, "blank": 4, "none": 0,
                  "low_score": 12}
    }

    每个 tile：
      {"id": 3, "quad": [[x,y]×4], "name": "8m", "score": 0.75,
       "iou": 0.72, "ncc": 0.79, "blank": false, "kan_top1": false}

 坐标一律**原图像素坐标、原点左上**（与 CGWindow / CGImage 一致）
  —— 这样 Swift 侧不用做任何翻轴，只需除以缩放比。
 quad 顶点顺序固定 **TL, TR, BR, BL**（顺时针）。

选项
----
    --seats own,right      只处理这几家（默认全部四家）
    --low-score 0.70       低于此分数标记 low（不改变识别结果）
    --pretty               缩进输出（调试用）
    --no-recog只切分不识别（量切分质量时用）
    --export DIR           导出调试包：原图副本 + result.json + overlay.png
                           （渲染了全部切分框与识别名）。实机结果异常时
                           把整个目录发来即可定位问题。
"""
import argparse
import json
import os
import sys
import time

SEAT_CN = {'own': '自家', 'across': '对家', 'left': '上家', 'right': '下家'}


def _log(msg):
    """日志走 stderr —— stdout 只放 JSON，否则 Swift 侧解析会失败。"""
    if sys.stderr is not None: print(msg, file=sys.stderr, flush=True)


def _quad_of(t):
    """river_split 的单个元素 → 4×2 顶点（TL,TR,BR,BL）。

     侧家是 8 元（斜四边形），自家/对家是 4 元矩形。
      顶点顺序必须统一成顺时针，否则 Swift 侧画线会交叉。
    """
    import numpy as np
    if len(t) == 8:
        v = np.asarray(t, np.float32).reshape(4, 2)
        return [[int(round(x)), int(round(y))] for x, y in v]
    x0, y0, x1, y1 = t
    return [[int(x0), int(y0)], [int(x1), int(y0)],
            [int(x1), int(y1)], [int(x0), int(y1)]]


def read(image, seats=None, low_score=0.70, recognize=True):
    """识别一张雀魂对局截图。

    Parameters
    ----------
    image : str | numpy.ndarray
        图片路径，或 BGR ndarray（cv2.imread 的结果）。
    seats : list[str] | None
        只识别指定座位（'own' / 'across' / 'left' / 'right'），None = 全家。
    low_score : float
        低于此分数的牌标记 low=True（建议人工核对）。
    recognize : bool
        False 时只做切分，不识别牌名。

    Returns
    -------
    dict
        结构见 README「输出格式」。
    """
    return run(image, seats, low_score, recognize)


def run(img_path, seats=None, low_score=0.70, do_recog=True):
    import cv2
    import numpy as np
    import split as RS

    t0 = time.time()
    im = img_path if isinstance(img_path, np.ndarray) else cv2.imread(img_path)
    if im is None:
        raise SystemExit(f'读不到图片: {img_path}')
    rgb = cv2.cvtColor(im, cv2.COLOR_BGR2RGB)
    h, w = im.shape[:2]
    _log(f'[overlay_cli] {w}×{h}')

    seats_map, box = RS.split(im)
    bx0, by0, bx1, by1 = box
    _log(f'[overlay_cli] canvas={box}')

    out = {'ok': True, 'image': [w, h], 'canvas': [bx0, by0, bx1, by1],
           'seats': {}, 'elapsed_ms': 0,
           'summary': {'total': 0, 'recognized': 0, 'blank': 0,
                       'none': 0, 'low_score': 0}}

    # ── 自家手牌 + 副露区──
    #   Swift 侧 TileSegmenter 的绝对阈值在「萬子红字/绿沿」上失效
    #   （live_chi 只切出 1 张暗牌），迁移到 Python 与牌河同源。
    hand = None
    try:
        import hand as HS
        hand = HS.read_hand(im)
        _log(f'[overlay_cli] hand={len(hand["tiles"])}张 '
             f'暗牌{sum(1 for t in hand["tiles"] if not t["drawn"])}'
             f'+摸牌{sum(1 for t in hand["tiles"] if t["drawn"])}'
             f' 副露{hand["meld_tiles"]}张')
    except Exception as e:
        import traceback
        traceback.print_exc(file=sys.stderr)
        hand = {'tiles': [], 'meld_rect': None, 'meld_tiles': 0,
                'band': None, 'pitch': 0}
    out['hand'] = hand

    # ── 宝牌指示牌（左上角面板，移植 Swift DoraReader）──
    dora = None
    try:
        import hand as HS
        dora = HS.read_dora(im, (hand.get('pitch') if hand else 0) or 0)
        if dora['indicators']:
            _log(f'[overlay_cli] dora: {" ".join(dora["indicators"])}')
    except Exception as e:
        import traceback
        traceback.print_exc(file=sys.stderr)
        dora = {'indicators': [], 'dora_rects': [], 'green_slots': [],
                'note': str(e)}
    out['dora'] = dora

    # ── 各家副露──
    melds = None
    try:
        import meld as MS
        melds = MS.read_all(im, box)
        #  自家副露约束：hand 检出的副露区是「自家有没有鸣牌」
        #   的权威判据。hand.meld_tiles==0 时自家不可能有副露——而 own 的
        #   起点窗口与手牌行重叠，没副露时会把手牌右侧几张误报成副露组
        #   （）。
        if not hand or not hand.get('meld_tiles'):
            melds['own'] = dict(groups=[], note='', confidence=0.0)
    except Exception as e:
        import traceback
        traceback.print_exc(file=sys.stderr)
        melds = {}
    out['melds'] = melds


    T = None
    if do_recog:
        import reader as V
        T, _ = V.load_templates()

    want = seats or ['own', 'across', 'left', 'right']
    for seat in want:
        raw = seats_map.get(seat, [])
        tiles = []
        for i, t in enumerate(raw):
            q = _quad_of(t)
            item = {'id': i, 'quad': q, 'name': None, 'score': 0.0,
                    'iou': 0.0, 'ncc': 0.0, 'blank': False, 'kan_top1': False,
                    'rot': 0}
            if do_recog:
                import reader as V
                items = [dict(id=i, quad=np.asarray(q, np.float32), name=None)]
                r = V.read_group(rgb, items, seat, T)[0]
                item['name'] = r['name']
                item['score'] = round(float(r['score']), 4)
                item['iou'] = round(float(r['iou']), 4)
                item['ncc'] = round(float(r['ncc']), 4)
                item['kan_top1'] = (float(r['score']) == 9.0)
                #  立直牌：相对该家方向躺倒 90°（extra_rot != 0）
                item['rot'] = int(r.get('rot', 0) or 0)
                #  判白板要重跑 extract_pattern 才能知道（None 才是真失败）
                pat, _ = V.extract_pattern(V.face_of(rgb, items[0]['quad'], seat))
                item['blank'] = isinstance(pat, str)
                s = float(r['score'])
                item['low'] = bool(item['name'] and s < low_score and s != 9.0)
            tiles.append(item)

        s = out['summary']
        s['total'] += len(tiles)
        for it in tiles:
            if it['name'] is None:
                s['none'] += 1
            elif it['blank']:
                s['blank'] += 1
            else:
                s['recognized'] += 1
                if it.get('low'):
                    s['low_score'] += 1
        out['seats'][seat] = {'name': SEAT_CN.get(seat, seat), 'tiles': tiles}

    out['elapsed_ms'] = int((time.time()-t0)*1000)
    return out


def export_pkg(img_path, out, export_dir):
    """导出调试包：原图副本 + result.json + overlay.png（切分框+识别名）。

     目的：实机结果异常时，用户把整个目录发回来就能离线复现/定位，
      不需要描述「框歪了」「张数不对」—— 图里全都有。
     输出只写用户指定目录；没有指定就不写任何文件。
    """
    import cv2
    import numpy as np
    import shutil
    os.makedirs(export_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(img_path))[0]

    # 1) 原图副本（保留原扩展名，jpg/png 都不重编码）
    ext = os.path.splitext(img_path)[1] or '.png'
    shutil.copyfile(img_path, os.path.join(export_dir, 'input' + ext))

    # 2) JSON（缩进版，方便人看）
    with open(os.path.join(export_dir, 'result.json'), 'w') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    # 3) 渲染图：四家不同色，框 + 序号:牌名
    im = img_path if isinstance(img_path, np.ndarray) else cv2.imread(img_path)
    COLORS = {'own': (0, 255, 0), 'across': (0, 200, 255),
              'left': (255, 200, 0), 'right': (255, 0, 255)}
    for seat, v in out['seats'].items():
        c = COLORS.get(seat, (255, 255, 255))
        for i, t in enumerate(v['tiles']):
            q = np.asarray(t['quad'], np.int32).reshape(4, 2)
            cv2.polylines(im, [q.reshape(-1, 1, 2)], True, c, 2)
            x, y = int(q[:, 0].min()), int(q[:, 1].min())
            name = t.get('name') or ('BLANK' if t.get('blank') else 'None')
            tag = f'{i}:{name}'
            cv2.putText(im, tag, (x, y - 4), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, (0, 0, 0), 3)
            cv2.putText(im, tag, (x, y - 4), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, c, 1)
    # 自家手牌：青色框 + 牌名，摸牌加粗 + 「·摸」；
    # 副露区紫色虚线。 之前漏了这段 → 排查包的 overlay 看不到手牌结果
    hd = out.get('hand')
    if hd and hd.get('tiles'):
        CYAN = (255, 255, 0)          # BGR
        for t in hd['tiles']:
            x0, y0, x1, y1 = t['quad']
            cv2.rectangle(im, (x0, y0), (x1, y1), CYAN,
                          3 if t.get('drawn') else 1)
            tag = (t.get('name') or '?') + ('·摸' if t.get('drawn') else '')
            cv2.putText(im, tag, (x0, y0 - 4), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, (0, 0, 0), 3)
            cv2.putText(im, tag, (x0, y0 - 4), cv2.FONT_HERSHEY_SIMPLEX,
                        0.5, CYAN, 1)
        mr = hd.get('meld_rect')
        if mr and mr[2] > mr[0]:
            cv2.rectangle(im, (mr[0], mr[1]), (mr[2], mr[3]), (255, 0, 255), 1)
    bx = out.get('canvas')
    if bx and bx[2] > bx[0]:
        cv2.rectangle(im, (bx[0], bx[1]), (bx[2], bx[3]), (0, 0, 255), 2)
    png = os.path.join(export_dir, 'overlay.png')
    cv2.imwrite(png, im)
    _log(f'[overlay_cli] 导出调试包 → {export_dir} (input{ext}, result.json, overlay.png)')


def serve_loop(default_low=0.70):
    """常驻模式：stdin 每行一个请求，stdout 每行一个响应（单行 JSON）。

    请求：{"image": "/path/to.jpg", "low_score": 0.7, "export": "/dir"|null}
    响  应：与命令行模式相同的 JSON（单行）

    进程常驻的意义：免掉每帧一次的 Python 冷启动（~150ms）和模板加载，
    并且 canvas/纸掩膜缓存可以跨帧命中。日志一律走 stderr，stdout 只写协议。
    """
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        if line in ('quit', 'exit'):
            break
        try:
            req = json.loads(line)
            out = read(req['image'], req.get('seats'), req.get('low_score', default_low), True)
            if req.get('export'):
                export_pkg(req['image'], out, req['export'])
        except SystemExit:
            continue
        except Exception as e:
            import traceback
            traceback.print_exc(file=sys.stderr)
            out = {'ok': False, 'error': str(e), 'elapsed_ms': 0,
                   'image': [0, 0], 'canvas': [0, 0, 0, 0],
                   'seats': {}, 'summary': {'total': 0, 'recognized': 0,
                                            'blank': 0, 'none': 0,
                                            'low_score': 0}}
        sys.stdout.write(json.dumps(out, ensure_ascii=False,
                                    separators=(',', ':')) + '\n')
        sys.stdout.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('image', nargs='?')
    ap.add_argument('--seats', default='')
    ap.add_argument('--low-score', type=float, default=0.70)
    ap.add_argument('--no-recog', action='store_true')
    ap.add_argument('--pretty', action='store_true')
    ap.add_argument('-o', '--output', default='')
    ap.add_argument('--export', default='', metavar='DIR')
    ap.add_argument('--serve', action='store_true',
                    help='常驻模式：从 stdin 逐行读 JSON 请求')
    a = ap.parse_args()

    if a.serve:
        serve_loop(a.low_score)
        return
    if not a.image:
        ap.error('缺少 image')

    seats = [s.strip() for s in a.seats.split(',') if s.strip()] or None
    try:
        out = read(a.image, seats, a.low_score, not a.no_recog)
        if a.export:
            export_pkg(a.image, out, a.export)
    except SystemExit:
        raise
    except Exception as e:                      # 任何异常都要输出合法 JSON
        import traceback
        traceback.print_exc(file=sys.stderr)
        out = {'ok': False, 'error': str(e), 'elapsed_ms': 0,
               'image': [0, 0], 'canvas': [0, 0, 0, 0],
               'seats': {}, 'summary': {'total': 0, 'recognized': 0,
                                        'blank': 0, 'none': 0,
                                        'low_score': 0}}
    txt = json.dumps(out, ensure_ascii=False,
                     indent=2 if a.pretty else None, separators=None
                     if a.pretty else (',', ':'))
    if a.output:
        with open(a.output, 'w') as f:
            f.write(txt)
        _log(f'[overlay_cli] → {a.output}')
    else:
        print(txt)


if __name__ == '__main__':
    main()
