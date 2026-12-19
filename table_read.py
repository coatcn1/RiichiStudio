"""标准牌桌透视采样。四个方向分别按出牌顺序读取，位置均相对 1920×1080。"""
from functools import lru_cache

import cv2
import numpy as np
from engine import ROOT,TILES,normal
from river import RiverTile,consistent
from analysis_board import allowed
from table_mode import top_side


def grid(seat,row,i):
    # 左右两边的牌越靠下越宽，逐行投影，保留出牌顺序。
    if seat in ('left','right'):
        j=i if seat=='left' else 5-i
        t,b=(291,327,365,404,445,488,532)[j:j+2]
        def xx(y,k):
            x=777-.101*(y-291)-k*(71+.036*(y-291))
            return x if seat=='left' else 1914-x
        a,c=(row+1,row) if seat=='left' else (row,row+1)
        return [(xx(t,a),t),(xx(t,c),t),(xx(b,c),b),(xx(b,a),b)]
    if seat=='own':
        t,b=(542,602,667,736)[row:row+2]
        def xx(y,k):
            return 957+(k-3)*(61.5+.028*(y-542))
    else:
        t,b=((242,286),(196,241),(153,195))[row]
        i=5-i
        def xx(y,k):
            return 957+(k-3)*(53.1+.023*(y-242))
    return [(xx(t,i),t),(xx(t,i+1),t),(xx(b,i+1),b),(xx(b,i),b)]


def warp(img,points,seat):
    q=np.roll(np.float32(points),-{'own':0,'left':1,'right':3,'across':2}[seat],axis=0)
    matrix=cv2.getPerspectiveTransform(q,np.float32([[0,0],[74,0],[74,106],[0,106]]))
    return cv2.warpPerspective(img,matrix,(74,106))


def pattern(face):
    gray=cv2.cvtColor(face,cv2.COLOR_RGB2GRAY)
    small=cv2.resize(gray,(30,42),interpolation=cv2.INTER_AREA)
    return cv2.GaussianBlur(small,(3,3),.65)


@lru_cache(maxsize=1)
def patterns():
    result={}
    for name in TILES:
        if name=='5z':
            continue
        path=ROOT/'third_party'/'vision'/'templates'/(name+'.face.png')
        img=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_COLOR)
        result[name]=pattern(cv2.cvtColor(img,cv2.COLOR_BGR2RGB))
    return result


def identify(face):
    # 过滤桌布和背面。手牌悬停时同牌会被染成蓝灰色，仍要保留深色笔画。
    core=face[8:-8,7:-7].astype(np.int16)
    r,g,b=core.transpose(2,0,1)
    neutral=(np.ptp(core,axis=2)<21)&(g>130)
    blue=(b>166)&(b>r+44)&(b>g+18)&(g>r+19)&(b<g+64)
    if neutral.mean()<.33 and blue.mean()<.36 and ((r>188)&(g>190)&(b>178)).mean()<.22:
        return None,0.,0.
    if neutral.mean()>.89 and g.mean()>186 and (g<125).mean()<.004:
        return '5z',1.,1.
    small=pattern(face)
    scores={}
    for name,template in patterns().items():
        v=cv2.matchTemplate(small,template[4:-4,4:-4],cv2.TM_CCOEFF_NORMED)
        best=float(v.max())
        if best>scores.get(normal(name),(-2,None))[0]:
            scores[normal(name)]=(best,name)
    ordered=sorted(scores.values(),reverse=True)
    score,name=ordered[0]
    # 一筒的红色圆心周围有一圈黑纹。低分辨率时仅靠灰度相关容易误作字牌。
    red=(r>g+36)&(r>b+36)
    if scores['1p'][0]>.48 and red[26:65,12:49].sum()>295 and red[:18].sum()+red[-18:].sum()<45 and (g[8:-8]<110).sum()>600:
        return '1p',scores['1p'][0],.15
    if name in ('9s','6s') and score>.50 and (g>r+25).sum()>1450 and red.sum()<28:
        return '6s',scores['6s'][0],.1
    if normal(name) in ('5s','5p','5m'):
        top=36 if name[1]=='m' else 90
        ink=(g[:top]<140)|(b[:top]<125)
        name=('0' if red[:top].sum()>.65*max(1,ink.sum()) else '5')+name[1]
    return name,score,score-ordered[1][0]


def accepted(result):
    name,score,margin=result
    if score>=.51 and margin>.026:
        return name
    if name in ('0s','5p','6s') and score>.45 and margin>.008:
        return name
    return None


def sticks(rgb):
    result=[]
    for seat,x,y in [('left',820,412),('right',1096,412),('across',958,344)]:
        dx,dy=(40,8) if seat=='across' else (8,40)
        r,g,b=rgb[y-dy:y+dy,x-dx:x+dx].astype('int16').transpose(2,0,1)
        if ((r>205)&(g>205)&(b>205)).mean()>.36 and ((r>182)&(g<95)&(b<95)).sum()>15:
            result.append(seat)
    return tuple(result)


def option_pair(rgb):
    # 操作键和旁边的跳过键需同时出现，桌布颜色本身不能触发。
    p=rgb[792:851,913:1087]
    q=rgb[780:855,1180:1396]
    return ((q.max(2)<65).mean()>=.11 and (q.min(2)>130).mean()>=.18
            and (p.min(2)>155).mean()>=.025)


def call_prompt(rgb):
    if not option_pair(rgb):
        return ''
    p=rgb[792:851,913:1087]
    r,g,b=p.astype('int16').transpose(2,0,1)
    if ((g>r+25)&(g>b+6)&(g>68)).mean()>.43:
        return '吃'
    if ((b>r+50)&(b>g+18)&(g>65)).mean()>.22:
        return '碰'
    return ''


SEATS={'own':'自己','left':'上家','across':'对家','right':'下家'}


class TableReader:
    def __init__(self):
        self.cache={}

    def read(self,rgb,players,hand):
        marks=[]
        current={}
        riichi=sticks(rgb)
        upper=top_side(rgb,players)
        for side in SEATS:
            if players==3 and side=='across':
                continue
            seat='across' if side==upper else side
            for pos in range(18):
                points=grid(seat,*divmod(pos,6))
                face=warp(rgb,points,seat)
                small=cv2.resize(face,(22,30),interpolation=cv2.INTER_AREA)
                key=(seat,pos)
                last=self.cache.get(key)
                if last and cv2.absdiff(small,last[0]).mean()<2.0:
                    small,result=last
                else:
                    result=identify(face)
                current[key]=(small,result)
                if result[0] is None:
                    break
                name=accepted(result)
                if not name and seat in riichi and seat in ('left','right') and result[1]<.46:
                    # 横放的立直牌宽度与普通牌不同，须重新投影，不能直接旋转裁剪好的牌面。
                    l,t=points[0]
                    r,b=points[2]
                    width=(r-l)*.78
                    l=l if seat=='left' else r-width
                    t=t if seat=='left' else b-(b-t)*1.3
                    h=(points[2][1]-points[0][1])*1.3
                    skew=-5 if seat=='left' else 5
                    rotated=[(l,t),(l+width,t),(l+width+skew,t+h),(l+skew,t+h)]
                    alt=identify(warp(rgb,rotated,'own' if seat=='left' else 'across'))
                    if alt[1]>.70 and alt[2]>.06:
                        name,points=alt[0],rotated
                    else:
                        break
                if not name:
                    continue
                x,y=np.min(points,axis=0)
                u,v=np.max(points,axis=0)
                marks.append(RiverTile(side,name,tuple(map(round,(x,y,u,v)))))
        self.cache=current
        indicators=[]
        for i in range(5):
            x=round(29+i*56)
            face=cv2.resize(rgb[52:124,x:x+52],(74,106))
            if (face.min(2)>180).mean()<.29:
                break
            name,score,margin=identify(face)
            if not name or score<.73 or margin<.055 or not allowed(name,players):
                break
            if sum(normal(t)==normal(name) for t in list(hand)+indicators)>=4 or name.startswith('0') and name in list(hand)+indicators:
                break
            indicators.append(name)
        return consistent(marks,list(hand)+indicators,players,allow_white=True),indicators

