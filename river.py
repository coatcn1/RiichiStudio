"""在标准化牌桌上识别可核对的弃牌，不推断未出现的对局历史。"""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from analysis_board import allowed,classify,split
from engine import TILES,normal
import reader


@dataclass(frozen=True)
class RiverTile:
    seat: str
    name: str
    box: tuple
    style: str=''


@lru_cache(maxsize=1)
def _templates():
    return reader.load_templates()[0]


def _quad(raw):
    if len(raw)==4:
        x,y,r,b=raw
        raw=(x,y,r,y,r,b,x,b)
    return np.asarray(raw,np.float32).reshape(4,2)


def _box(quad):
    l,t=quad.min(0)
    r,b=quad.max(0)
    return int(l),int(t),int(r),int(b)


def ordinary_five_pin(face):
    # 侧家透视矫正后，普通五筒的四角应有深色筒纹，且红色集中在中央。
    # 只生成待复核候选，仍须模型同意，避免误把白板或赤五计入。
    if face.shape!=(125,74,3):
        return False
    r,g,b=face.astype(np.int16).transpose(2,0,1)
    dark=(r<115)&(g<115)&(b<115)
    red=(r>g+35)&(r>b+35)
    count=red.sum()
    return (250<count<850 and red[42:87,12:62].sum()>.90*count and dark[49:86].sum()<250
            and all(dark[y:y+31,x:x+30].sum()>300 for y in (15,87) for x in (2,34)))


def _overlap(a,b):
    x,y,r,d=a
    l,t,u,v=b
    return (max(0,min(r,u)-max(x,l))*max(0,min(d,v)-max(y,t))
            >.35*min((r-x)*(d-y),(u-l)*(v-t)))


def consistent(marks,hand,players,allow_white=False):
    # 同一位置被重复切分，或者与手牌合计超过四张时，该位置或该牌种一律不扣。
    marks=[m for m in marks if m.name in TILES and allowed(m.name,players)
           and (allow_white or m.name!='5z') and m.seat in ('own','left','right','across')
           and not (players==3 and m.seat=='across')]
    faces=list(hand)+[m.name for m in marks]
    counts=Counter(map(normal,faces))
    reds=Counter(t for t in faces if t.startswith('0'))
    return tuple(m for i,m in enumerate(marks)
                 if counts[normal(m.name)]<=4 and reds[m.name]<=1
                 and not any(i!=j and _overlap(m.box,n.box) for j,n in enumerate(marks)))


class RiverReader:
    def __init__(self):
        self.cache={}
        self.pending=False

    def read(self,rgb,players,hand,moves):
        self.pending=False
        if not moves:
            self.cache.clear()
            return ()
        wanted={tile for _,depth,_,draws in moves if depth==moves[0][1] for tile,_ in draws}
        # 每帧重新切分，只缓存上一帧中同一位置、朝向且像素完全相同的识别结果。
        split._FRAME_CACHE.clear()
        seats,_=split.split(cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR))
        active={}
        marks=[]
        candidates=[]
        for seat in ('own','left','right','across'):
            if seat=='across' and players==3:
                continue
            for raw in seats.get(seat,()):
                quad=_quad(raw)
                box=_box(quad)
                x,y,r,b=box
                if not (400<=x<r<=1520 and 100<=y<b<=865
                        and 23<=r-x<=100 and 22<=b-y<=103):
                    continue
                patch=rgb[y-2:b+3,x-2:r+3]
                key=(seat,tuple(raw),patch.tobytes())
                if key in self.cache:
                    name,score,rotation,accepted=self.cache[key]
                else:
                    name,score,_,rotation,iou,ncc,_=reader.read_quad(
                        rgb,quad,seat,reader.quad_ar(quad),_templates(),use_kan=False)
                    # 桌布或反光被切成空白区域时，白板也会得到满分，不能作为扣牌依据。
                    if (name in ('0p','5z') and score<.78
                            and ordinary_five_pin(reader.face_of(rgb,quad,seat,rotation))):
                        name='5p'
                    elif score<.43 or name=='5z':
                        name=None
                    accepted=bool(name and score>=.78 and iou>=.57 and ncc>=.65) or None
                active[key]=(name,score,rotation,accepted)
                if name:
                    mark=RiverTile(seat,name,box)
                    if accepted:
                        marks.append(mark)
                    elif accepted is None and normal(name) in wanted:
                        candidates.append((key,mark,quad))
        # 每帧至多复核四张可能改变进张的牌，避免中途接入时把整桌牌送入大模型。
        candidates.sort(key=lambda c:-active[c[0]][1])
        chosen=candidates[:4]
        self.pending=len(candidates)>len(chosen)
        if chosen:
            crops=[Image.fromarray(reader.face_of(rgb,q,m.seat,active[k][2])) for k,m,q in chosen]
            for (key,mark,_),(guess,prob) in zip(chosen,classify(crops),strict=True):
                match=guess==mark.name and prob>=.90
                active[key]=(*active[key][:3],match)
                if match:
                    marks.append(mark)
        self.cache=active
        return consistent(sorted(marks,key=lambda m:(m.seat,m.box)),hand,players)


def river_stamp(frame,view):
    # 不看中央点数和局数的动画，只保留四侧牌河，用于点击前拒绝已经变化的画面。
    x,y,r,b=view
    patch=cv2.resize(frame[y:b,x:r,:3],(480,270),interpolation=cv2.INTER_AREA)
    patch[70:133,201:280]=0
    return patch[25:217,100:380].copy()


def river_matches(frame,reading):
    if reading.river_stamp is None:
        return True
    diff=cv2.absdiff(reading.river_stamp,river_stamp(frame,reading.view))
    return np.count_nonzero(diff.max(2)>35)<30

