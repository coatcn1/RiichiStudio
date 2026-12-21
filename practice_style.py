"""个人牌风仅供本地练习使用。只保存汇总数据和已导入牌谱的摘要。"""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from engine import Act,code
from style_events import Decision,NAMES,vector,practice_context,prefer_actions


TRAITS=('摸切','字牌','幺九数牌','中张','拆对子','赤五','万子','筒子','索子')


def traits(obs,tile):
    return vector([code(t) for t in obs.hand],code(tile),tile==obs.drawn_tile)


def example(obs,action,ranking):
    if action is None or action.action_type!=Act.Discard:
        return None
    tiles={a.tile for a in obs.legal_actions() if a.action_type==Act.Discard}
    if action.tile not in tiles or len({code(t) for t in tiles})<2:
        return None
    top=list(dict.fromkeys(code(a.tile) for a,_ in ranking if a.action_type==Act.Discard))
    rank=top.index(code(action.tile)) if code(action.tile) in top else len(top)
    return traits(obs,action.tile),[traits(obs,t) for t in sorted(tiles)],rank in (1,2)


def score(w,x):
    return sum(a*b for a,b in zip(w,x))


def read_counts(item):
    n,stats=item['samples'],item['stats']
    if (type(n)!=int or n<0 or not isinstance(stats,dict)
        or any(k not in NAMES or not isinstance(v,list) or len(v)!=2
               or any(type(x)!=int for x in v) or not 0<=v[0]<=v[1] for k,v in stats.items())):
        raise ValueError()
    return n,stats


def read_model(item):
    n,stats=read_counts(item)
    w,s,ranked=item['weights'],item['secondary'],item['ranked']
    if (type(s)!=int or type(ranked)!=int or not 0<=s<=ranked<=n
            or not isinstance(w,list) or len(w)!=len(TRAITS)
            or not all(type(v) in (int,float) and abs(v)<=3 for v in w)):
        raise ValueError()
    return n,w,s,ranked,stats


class Profile:
    def __init__(self,path):
        self.path=Path(path)
        self._reset()
        self._read()

    def _reset(self):
        self.count=0
        self.secondary=0
        self.ranked=0
        self.stats={}
        self.imported=[]
        self.assisted={'samples':0,'stats':{}}
        self.replay={'samples':0,'stats':{}}
        self.legacy=None
        self.weights=[0.0]*len(TRAITS)
        self.error=''

    def _read(self):
        try:
            item=json.loads(self.path.read_text(encoding='utf8'))
            version=item['version']
            if type(version)!=int or version not in (1,2,3):
                raise ValueError()
            if version==1:
                item.update(ranked=item['samples'],stats={},imported=[])
            imported=item['imported']
            if not isinstance(imported,list) or any(not isinstance(x,str) or len(x)!=64 for x in imported):
                raise ValueError()
            # 旧权重已混合练习与牌谱，无法逐手逆推。读取时隔离，首次保存时一起原子写回。
            if version<3:
                read_model(item)
                self.legacy={k:item[k] for k in ('samples','weights','secondary','ranked','stats')}
            else:
                read_counts(item['assisted'])
                read_counts(item['replay'])
                if item['legacy'] is not None:
                    read_model(item['legacy'])
                self.count,self.weights,self.secondary,self.ranked,self.stats=read_model(item['independent'])
                self.assisted,self.replay,self.legacy=item['assisted'],item['replay'],item['legacy']
            self.imported=imported
        except FileNotFoundError:
            pass
        except (OSError,KeyError,ValueError,TypeError,OverflowError,RecursionError):
            self.error='偏好文件异常，请先清空'

    def sources(self):
        return ((self.count,self.stats),read_counts(self.assisted),read_counts(self.replay),
                read_counts(self.legacy) if self.legacy else (0,{}))

    def has_records(self):
        return bool(self.error or self.imported or any(n or stats for n,stats in self.sources()))

    def clear(self):
        empty=deepcopy(self)
        empty._reset()
        self._commit(empty)

    def _commit(self,next_profile):
        p=next_profile
        self.path.parent.mkdir(parents=True,exist_ok=True)
        tmp=None
        try:
            with NamedTemporaryFile('w',dir=self.path.parent,delete=False,encoding='utf8') as f:
                tmp=Path(f.name)
                model=dict(samples=p.count,weights=p.weights,secondary=p.secondary,ranked=p.ranked,stats=p.stats)
                json.dump(dict(version=3,independent=model,assisted=p.assisted,replay=p.replay,
                               legacy=p.legacy,imported=p.imported),f)
            os.replace(tmp,self.path)
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)
        self.__dict__.update(vars(p))

    def learn(self,sample,*,source=None):
        return self.add([Decision(sample)],source=source) if sample else False

    def add(self,decisions,digest=None,*,source=None):
        if self.error or digest in self.imported:
            return False
        if digest is not None:
            if not isinstance(digest,str) or len(digest)!=64:
                raise ValueError('牌谱摘要无效')
            source='replay'
        elif source not in ('independent','assisted'):
            return False
        other=deepcopy(self)
        bucket=None if source=='independent' else getattr(other,source)
        stats=other.stats if bucket is None else bucket['stats']
        changed=False
        for d in decisions:
            if d.sample:
                if bucket is None:
                    other._discard(d.sample)
                else:
                    bucket['samples']+=1
                changed=True
            for k,accepted in d.events.items():
                changed=True
                values=stats.setdefault(k,[0,0])
                values[0]+=int(accepted)
                values[1]+=1
        if not changed:
            return False
        if digest:
            other.imported.append(digest)
        self._commit(other)
        return True

    def _discard(self,sample):
        chosen,available,secondary=sample
        # 条件选择模型。按实际能打出的牌校正机会差异，避免把花色出现多误记成喜欢打这门。
        p=[math.exp(score(self.weights,x)) for x in available]
        expected=[sum(a*b for a,b in zip(p,column))/sum(p) for column in zip(*available)]
        w=[max(-3,min(3,.995*v+.16*(a-b))) for v,a,b in zip(self.weights,chosen,expected)]
        self.count+=1
        self.weights=w
        if secondary is not None:
            self.ranked+=1
            self.secondary+=int(secondary)

    def rate(self):
        return self.secondary/self.ranked if self.ranked>=5 else 0.

    def summary(self):
        if self.error:
            return self.error
        if self.count<5:
            return f'自主弃牌 {self.count} 次 · 满 5 次启用弃牌偏好'
        i=max(range(len(TRAITS)),key=lambda j:abs(self.weights[j]))
        positive=self.weights[i]>0
        if i in (0,4):
            bias=('常' if positive else '较少')+TRAITS[i]
        else:
            bias=('偏向打' if positive else '偏向留')+TRAITS[i]
        rate=f' · 次选 {self.rate():.0%}' if self.ranked>=5 else ''
        return f'已学 {self.count} 次弃牌{rate} · '+(bias if abs(self.weights[i])>.1 else '暂无明显偏好')

    def order(self,obs,ranking):
        ranking=prefer_actions(ranking,self.stats)
        if (self.count<5 or not ranking or ranking[0][0].action_type!=Act.Discard):
            return ranking
        # 只重排模型首选的三种合法弃牌。其他动作和和牌优先级保持不变。
        ranks={}
        rules=practice_context(obs)
        def value(pair):
            a=pair[0]
            if a.action_type!=Act.Discard:
                return -math.inf
            rank=ranks.setdefault(code(a.tile),len(ranks))
            if rank>=3:
                return -math.inf
            context=0
            for k,rule in rules.items():
                yes,total=self.stats.get(k,(0,0))
                if total>=5 and rule(code(a.tile)):
                    context+=(yes*2-total)/(total+4)
            return score(self.weights,traits(obs,a.tile))-.35*rank+context
        return sorted(ranking,key=value,reverse=True)
