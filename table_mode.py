"""按雀魂牌桌中的可见区域识别三人、四人和操作提示。"""
import cv2
import numpy as np


def viewport(frame):
    # 仅使用窗口内的黑边，不把标题栏高度写死。全屏和带标签栏的窗口共用下面的坐标。
    h,w=frame.shape[:2]
    if w<800 or h<450:
        raise ValueError('请放大窗口，建议牌桌至少 1280 × 720')
    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY)
    cols=gray[h//3:4*h//5:5].mean(0)
    dark=cols<24
    step=w//40
    left=right=0
    if dark[step] and dark[-step]:
        left=step+int(np.argmax(~dark[step:]))
        right=step+int(np.argmax(~dark[::-1][step:]))
        if abs(left-right)>w*.025 or left+right>w*.48:
            left=right=0
    # 窄窗口的上下留白有深色纹理，最外侧还有明亮的系统边框。
    # 从中央向上下找大面积暗带，再用可见区高度还原 16:9 牌桌的水平边界。
    rows=gray[:,w//6:5*w//6:4].mean(1)
    above=np.flatnonzero(rows[h//12:h//2]<22)
    below=np.flatnonzero(rows[h//2:h-12]<22)
    if len(above)>18 and len(below)>18:
        start=h//12+int(above[-1])+1
        end=h//2+int(below[0])
        span=round((end-start)*16/9)
        if .94*w<=span<=w+3:
            margin=max(0,(w-span)//2)
            return margin,start,w-margin,end
    if not (left or right) and abs(w-h*16/9)<=2:
        return 0,0,w,h
    width=w-left-right
    height=round(width*9/16)
    bottom=h-4
    if rows[h-8]<22:
        found=np.flatnonzero(rows[:h-12]>22)
        if len(found):
            bottom=int(found[-1])+1
    top=bottom-height
    if top<-.025*h or top>.43*h:
        raise ValueError('未找到完整的 16∶9 牌桌，请调整窗口或按 F11')
    return left,max(0,top),w-right,bottom


def mode_name(players):
    return {3:'三麻',4:'四麻'}.get(players,'人数未确认')


def _gold(region):
    r,g,b=region.astype(np.int16).transpose(2,0,1)
    return (r>90)&(r>g+12)&(g>b+28)&(r>b+48)


def _badge(rgb):
    # 友人房的“三”有分离的下横，“四”有两侧竖边。只在标题区能看到多组金字时使用。
    mask=_gold(rgb[188:231,14:302])
    if mask[:,:130].sum()<370 or mask[:,190:245].sum()<165:
        return None
    glyph=mask[:,151:185]
    if not 110<glyph.sum()<385:
        return None
    rows=glyph.sum(1)
    if rows[27:35].max()>14 and rows[22:28].min()<=4 and glyph.sum(0).max()<=16:
        return 3
    if rows[11:24].max()>=15 and rows[31:36].max()<=4 and rows[15:25].min()>=5:
        return 4
    return None


def has_dialog(rgb):
    # 账号提示和离开提示会覆盖中央，但手牌、倒计时可能仍在原位。
    r,g,b=rgb[350:688:4,580:1340:4].astype(np.int16).transpose(2,0,1)
    panel=(b>r+18)&(b>g+9)&(g>r+3)&(r<56)&(b<108)
    return panel.mean()>.72


def score_ink(rgb):
    return [int(_gold(rgb[y:v,x:u]).sum()) for x,y,u,v in
            ((854,389,894,460),(1026,389,1067,460),(893,465,1020,496),(907,350,1010,377))]


def top_side(rgb,players):
    # 三麻空席位置会随布局变化。始终保留上、下家逻辑身份，只移动物理采样区。
    if players==3:
        left,right,own,top=score_ink(rgb)
        if 95<top<1560 and 95<own<1560:
            if left<30 and 95<right<1560:
                return 'left'
            if right<30 and 95<left<1560:
                return 'right'
    return None


def detect_mode(rgb):
    """读取标准化画面。空白、遮挡或两个信号冲突时不给出自动操作许可。"""
    if rgb.shape[:2]!=(1080,1920):
        raise ValueError('人数检测需要标准化牌桌')
    scores=score_ink(rgb)
    r,g,b=rgb[391:455,913:1009].astype(np.int16).transpose(2,0,1)
    center=((g>r+37)&(b>r+38)).sum()
    # 三麻中央顶端没有对家点数，右上角的风位也是空的。单凭“没看见”不能判三麻。
    corner=rgb[321:347,1068:1110].std()
    board=None
    if 350<center<3600 and all(95<n<1560 for n in scores[:3]):
        if scores[3]<30 and corner<17:
            board=3
        elif 95<scores[3]<1450 and corner>24:
            board=4
    badge=_badge(rgb)
    if board and badge and board!=badge:
        return None,False
    return board or badge,board is not None


def kita_button(rgb):
    # 仅在拔北与跳过并列的标准布局中接受，避免把红色桌布、碰或和牌算作拔北。
    pink=rgb[768:870,867:1150].astype(np.int16)
    r,g,b=pink.transpose(2,0,1)
    fill=(r>135)&(r>g+56)&(b>g+14)
    if not 4500<fill.sum()<13000:
        return None
    ink=(rgb[780:850,925:1081].min(2)>150).astype(np.float32)
    small=cv2.resize(ink,(24,12),interpolation=cv2.INTER_AREA)
    # 两个字的笔画分布。图形不完整时留给用户操作。
    sample=np.array([[int(bit) for bit in row] for row in (
        '000100000000001100000000','001100100000001111100000',
        '000110101000000110100000','000111011000001111100000',
        '001101111000011110100000','011101111000011110111100',
        '000110000100000110011100')],dtype=np.float32)
    skip=rgb[772:850,1220:1380].min(2)
    if ((skip>120).sum()>1000 and (skip<72).sum()>1100
            and cv2.matchTemplate(small,sample,cv2.TM_CCOEFF_NORMED).max()>.58):
        return (900,778,1115,862)
    return None


