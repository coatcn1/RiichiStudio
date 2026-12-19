"""仅在用户启用视觉兜底时核对混排的赤五和普通五，不改变模型选牌。"""
from collections import Counter
from dataclasses import replace
from engine import normal
from call_switch import sample_points


def probes(card):
    # 普通五万下半部、五索与五筒中心也有红色，取边缘图案或万字上半部。
    suit=card['name'][1]
    xs={'s':(.17,.22,.27,.77,.82),'p':(.2,.26,.32,.68,.74,.8),'m':(.39,.45,.52,.58,.63)}[suit]
    l,t,r,b=card['quad']
    return [(l+(r-l)*x,t+(b-t)*y) for x in xs for y in (.26,.30,.34,.38,.42)]


def face(suit,pixels):
    red=ink=white=0
    for r,g,b in pixels:
        if min(r,g,b)>155 and max(r,g,b)-min(r,g,b)<45:
            white+=1
        elif r>g+45 and r>b+40 and r>105:
            red+=1
        elif ((g>r+20 and g>b+8) if suit=='s' else max(r,g,b)<122 and max(r,g,b)-min(r,g,b)<42):
            ink+=1
    if white>=3:
        if red>=5 and not ink:
            return '0'+suit
        if ink>=5 and not red:
            return '5'+suit


def resolve(obs,step,faces):
    indices=[i for i,c in enumerate(obs.cards) if (not step or not c['drawn'])
             and normal(c['name'])==normal(obs.plan.tile)]
    if not indices or Counter(faces)!=Counter(obs.cards[i]['name'] for i in indices):
        return obs
    cards=list(obs.cards)
    risks=list(obs.risks)
    for i,name in zip(indices,faces):
        cards[i]=dict(cards[i],name=name)
        if len(risks)==len(cards):
            risks[i]=obs.risks[next(j for j in indices if obs.cards[j]['name']==name)]
    selected=max(i for i in indices if cards[i]['name']==obs.plan.tile)
    return replace(obs,cards=cards,risks=tuple(risks),target=selected,blocked='')


class FiveSlots:
    def __init__(self):
        self.key=self.previous=self.confirmed=None
        self.next_at=0

    def check(self,obs,target,geometry,now):
        if not target.active() or target.has_split():
            return obs
        page=target.renderer()
        if not page or page[:2]!=geometry:
            return obs
        step=obs.netid[2]
        key=(obs.netid,page,obs.plan.tile,tuple(c['name'] for c in obs.cards))
        if key!=self.key:
            self.key=key
            self.previous=self.confirmed=None
            self.next_at=0
        if self.confirmed:
            return resolve(obs,step,self.confirmed)
        if now<self.next_at:
            return obs
        self.next_at=now+.18
        faces=[]
        for c in obs.cards:
            if step and c['drawn'] or normal(c['name'])!=normal(obs.plan.tile):
                continue
            pixels=sample_points(target,page,obs.view,probes(c))
            faces.append(face(c['name'][1],pixels) if pixels else None)
        # 两次观测一致、数量与网络完全相符才放行。立直菜单弹出后沿用本步已核验的位置。
        if faces and None not in faces and faces==self.previous and target.renderer()==page and target.active():
            checked=resolve(obs,step,faces)
            if not checked.blocked:
                self.confirmed=faces
                return checked
        self.previous=faces
        return obs
