"""按牌局维护每家的弃牌位置，不保存截图或账号信息。"""
from collections import deque
import cv2
import numpy as np
from river import consistent
from table_read import SEATS


def signatures(rgb):
    # 局名、庄家标记、本场数和余牌数分开比较。立直棒数和各家点数在同一局内也会变。
    name=rgb[390:421,913:1003].astype('int16')
    wall=rgb[430:456,944:998].astype('int16')
    cyan=lambda p:cv2.resize(((p[:,:,1]>p[:,:,0]+42)&(p[:,:,2]>p[:,:,0]+40)).astype('float32'),(40,16))
    def red_badge(x,y):
        r,g,b=rgb[y:y+23,x:x+36].astype('int16').transpose(2,0,1)
        return ((r>110)&(r>g+55)&(r>b+40)).mean()>.23
    dealer=tuple(red_badge(x,y) for x,y in [(819,325),(1070,325),(805,503),(1079,503)])
    honba=cv2.resize((rgb[139:175,252:282].min(2)>160).astype('float32'),(18,20))
    return cyan(name),dealer,honba,cyan(wall)


def different(a,b):
    return np.abs(a-b).mean()


class RoundMemory:
    def __init__(self):
        self.reference=None
        self.round=0
        self.slots={}
        self.threats=()
        self.history=deque(maxlen=12)
        self.missing={}
        self.uncertain=False

    def update(self,rgb,players,hand,marks,indicators,threats):
        sig=signatures(rgb)
        now={(m.seat,m.box):m for m in marks}
        first=indicators[:1]
        reset=self.reference is None
        if not reset:
            a,b,c,wall=self.reference
            # 即便上局与本局庄家相同，也要检查本场数、首张指示牌和各家首弃的变化。
            changed=sum(self.slots[k].name!=now[k].name for k in self.slots.keys() & now.keys())
            same=len(self.slots.keys() & now.keys())-changed
            # 牌谱悬浮工具会盖住本场数，若大量原有位置相同，不能因此虚增局数。
            boundary=(b!=sig[1] or different(a,sig[0])>.033 or different(c,sig[2])>.13
                      or bool(first and self.first and first!=self.first))
            reset=self.players!=players or (same<4 and (boundary or changed>=2))
            rewind=len(now)<len(self.slots) and different(wall,sig[3])>.07
            if rewind or changed:
                # 牌谱跳步、被鸣走的牌或新识别结果不能与旧位置相加。
                if not reset:
                    self.slots.clear()
                    self.missing.clear()
                    self.threats=()
        if reset:
            if self.slots:
                self.history.append(tuple(self.slots.values()))
            self.round+=1
            self.players=players
            self.reference=sig
            self.first=first
            self.slots={}
            self.missing.clear()
            self.threats=()
        else:
            self.reference=(*self.reference[:3],sig[3])
            self.first=self.first or first
        self.threats=tuple(dict.fromkeys((*self.threats,*threats)))
        self.uncertain=False
        later=set()
        holes=set()
        for key in reversed(self.slots):
            if key[0] in later:
                holes.add(key)
            if key in now:
                later.add(key[0])
        for key,old in self.slots.items():
            if key in now:
                self.missing.pop(key,None)
                continue
            # 后续牌仍在或牌面仍在闪光时保留原记录。末尾彻底消失可能被鸣走，短暂过渡后移除。
            misses=self.missing.get(key,0)+1
            self.missing[key]=misses
            x,y,r,b=old.box
            core=rgb[y+4:b-4,x+5:r-5]
            paper=(core.min(2)>184).mean()>.23
            if misses<=3 or key in holes or paper:
                now[key]=old
                self.uncertain=True
            else:
                self.missing.pop(key,None)
        def order(mark):
            x,y,r,b=mark.box
            if players==3 and b<290:
                return list(SEATS).index(mark.seat),(-y,-x)
            return (list(SEATS).index(mark.seat),{'own':(y,x),'across':(-y,-x),
                    'left':(-round((x+.12*y)/65),y),'right':(round((x-.12*y)/65),-y)}[mark.seat])
        merged=consistent(sorted(now.values(),key=order),list(hand)+indicators,players,allow_white=True)
        self.slots={(m.seat,m.box):m for m in merged}
        return merged

