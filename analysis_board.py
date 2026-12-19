"""本地静态图识别与牌效计算。"""
import json
import re
import sys
from collections import Counter
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageOps, ImageEnhance
from mahjong.shanten import Shanten

from engine import ROOT, TILES, index, normal, session
from table_mode import detect_mode,viewport
sys.path.insert(0,str(ROOT/'third_party'/'vision'))
import recognize
import split
from hand import dora_of

def allowed(tile,players):
    if players not in (3,4):
        raise ValueError('请先确认三麻或四麻。')
    return players==4 or not tile.endswith('m') or tile[0] in '19'

def parse(text,players=4):
    raw=re.sub(r'[\s,，]+','',text.lower())
    groups=re.findall(r'([0-9]+)([mpsz])',raw)
    tiles=[n+s for digits,s in groups for n in digits]
    if ''.join(a+b for a,b in groups)!=raw or any(t not in TILES for t in tiles):
        raise ValueError('格式示例 123456m 234p 789s 11z，赤五写 0m、0p、0s')
    if len(tiles) not in (1,2,4,5,7,8,10,11,13,14):
        raise ValueError('请核对手牌张数，只填写手里的暗牌和摸牌。')
    if max(Counter(map(normal,tiles)).values())>4 or any(tiles.count(t)>1 for t in TILES[34:]):
        raise ValueError('同一种牌超过四张或赤五重复，请核对。')
    if not all(allowed(t,players) for t in tiles):
        raise ValueError('三麻没有二至八万或赤五万，请核对人数和手牌。')
    return tiles

@lru_cache(maxsize=24000)
def depth(counts,players=4,kokushi=True):
    return Shanten.calculate_shanten(list(counts),use_chiitoitsu=sum(counts)>=13,
                                      use_kokushi=kokushi and sum(counts)>=13,is_three_player=players==3)


ORPHANS=(0,8,9,17,18,26,*range(27,34))


def exhausted_orphans(tiles,extra=()):
    """四张都已知的幺九牌仍可能在手里。只在最后一张也离手后关闭国士。"""
    seen=Counter(normal(t) for group in (tiles,extra) for t in group)
    return tuple(i for i in ORPHANS if seen[TILES[i]]>=4)

def efficiency(tiles,extra=(),players=4):
    counts=[0]*34
    for t in tiles:
        if not allowed(t,players):
            raise ValueError('三麻手牌出现二至八万，请核对。')
        counts[index(t)]+=1
    seen=counts.copy()
    reds=Counter(t for t in tiles if t.startswith('0'))
    for t in extra:
        if t in TILES:
            if not allowed(t,players):
                raise ValueError('三麻明牌出现二至八万，请取消扣除或核对。')
            seen[index(t)]+=1
            if t.startswith('0'):
                reds[t]+=1
    if max(seen)>4 or any(n>1 for n in reds.values()):
        raise ValueError('可见牌数量异常，请只按手牌重算。')
    exhausted=tuple(i for i in ORPHANS if seen[i]==4)
    if depth(tuple(counts),players,all(counts[i] for i in exhausted))==-1:
        return []
    choices=[]
    for discard in (dict.fromkeys(tiles) if len(tiles)%3==2 else [None]):
        if discard:
            counts[index(discard)]-=1
        kokushi=all(counts[i] for i in exhausted)
        base=depth(tuple(counts),players,kokushi)
        draws=[]
        for i,n in enumerate(seen):
            if n>=4 or not allowed(TILES[i],players):
                continue
            counts[i]+=1
            if depth(tuple(counts),players,kokushi)<base:
                draws.append((TILES[i],4-n))
            counts[i]-=1
        choices.append((discard,base,sum(n for _,n in draws),draws))
        if discard:
            counts[index(discard)]+=1
    return sorted(choices,key=lambda c:(c[1],-c[2],bool(c[0] and c[0][0]=='0')))

def suggest_kita(tiles,moves,visible=()):
    # 只在拔北后不损失向听时建议拔北，国士无双的孤北和成牌优先保留。
    if not moves or '4z' not in tiles or len(tiles)%3!=2:
        return False
    terminals={t for t in tiles if t.endswith('z') or t[0] in '19'}
    possible=all(TILES[i] in tiles for i in exhausted_orphans(tiles,visible))
    if possible and len(terminals)>=9 and tiles.count('4z')==1:
        return False
    return any(tile=='4z' and distance==moves[0][1] and n>0 for tile,distance,n,_ in moves)

def classify(crops):
    folder='mahjong_soul_vision-onnx'
    labels=json.loads((ROOT/'assets'/folder/'config.json').read_text())['id2label']
    honor=dict(ew='1z',sw='2z',ww='3z',nw='4z',wd='5z',gd='6z',rd='7z')
    for start in range(0,len(crops),4):
        batch=np.stack([np.asarray(c.resize((224,224),Image.Resampling.BILINEAR),np.float32)
                        for c in crops[start:start+4]])
        logits=session(folder).run(None,{'pixel_values':(batch.transpose(0,3,1,2)/127.5-1)})[0]
        for pixels,row in zip(batch,logits):
            prob=np.exp(row-row.max())
            raw=labels[str(row.argmax())]
            name=honor.get(raw,raw.replace('b','s').replace('n','m'))
            if name[0]=='5' and name[1]!='z':
                r,g,b=pixels[42:202,26:198].transpose(2,0,1)
                ink=(np.minimum(r,np.minimum(g,b))<135)
                if ((r>g+45)&(r>b+45)&ink).sum()>0.75*max(1,ink.sum()):
                    name='0'+name[1]
            yield name,float(prob.max()/prob.sum())

def fish_sou(tile):
    """飞鸟与鱼的蓝色索子。单独识别大幅插画，其余仅接受大小一致的独立图案。"""
    r,g,b=np.asarray(tile.resize((100,154)),dtype=np.int16)[18:144,6:94].transpose(2,0,1)
    blue=(b>r+55)&(b>g+30)
    if blue.sum()<900:
        return None
    red=(r>g+35)&(r>b+35)
    dark=(r<100)&(g<110)&(b<110)
    if blue[65:].sum()>.85*blue.sum() and dark[:60].sum()>850 and red.sum()>600:
        return '1s'
    ink=blue|red
    stats=cv2.connectedComponentsWithStats(ink.astype(np.uint8),connectivity=8)[2]
    parts=np.array([(w,h,a) for x,y,w,h,a in stats[1:] if a>150 and h>w*1.3])
    if 2<=len(parts)<=9 and np.all(parts.min(0)>.7*parts.max(0)) and parts[:,2].sum()>.85*ink.sum():
        return str(len(parts))+'s'
    return None

def check_face(tile, name, template, prob, score):
    """仅在两种识别结果能用图案或颜色区分时仲裁，保留原有待核对标记。"""
    if prob<.5:
        fish=fish_sou(tile)
        if fish and (fish=='1s' or fish in (name,template) or
                     (prob<.25 and name.endswith('s') and template and template.endswith('s'))):
            return fish
    if template not in TILES or (name==template and name not in ('7z','1m')):
        return None
    winds=('1z','2z','3z','4z')
    if name in winds and template in winds and prob<.35 and score>=.42:
        return template
    r,g,b=np.asarray(tile.resize((100,154)),dtype=np.int16)[18:144,6:94].transpose(2,0,1)
    red=(r>g+35)&(r>b+35)
    green=(g>r+20)&(g>b+10)
    dark=(r<100)&(g<110)&(b<110)
    if template=='2p' and name=='4p' and prob<.5:
        # 小图的爪印可能被识别成多个筒纹，只数同一列上互不包含的外圈。
        contours,_=cv2.findContours(dark.astype(np.uint8),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        circles=sorted((y,x,w,h) for x,y,w,h in map(cv2.boundingRect,contours)
                       if w>=32 and h>=32 and .8<w/h<1.25)
        if len(circles)==2:
            (y,x,w,h),(yy,xx,ww,hh)=circles
            if abs((x+w/2)-(xx+ww/2))<8 and y+h<yy and abs(w-ww)<8:
                return template
    if template=='4m' and name in ('9m','5m') and prob<.25 and red[55:].sum()>1100:
        # 「四」的左右边缘都有长竖笔。与「五」混淆时，额外核对右侧竖笔是否更长。
        upper=dark[:55]
        left,right=upper[:,:26].sum(axis=0).max(),upper[:,62:].sum(axis=0).max()
        if min(left,right)>24 and (name=='9m' or right>left+3):
            return template
    if name=='1m' and prob<.5 and red[55:].sum()>1100:
        # 异体「二」的上横很短，但与下横分离。排除带竖笔或额外笔画的数字。
        strokes=cv2.connectedComponentsWithStats(dark[:58].astype(np.uint8),connectivity=8)[2]
        bars=[(x,y,w,h) for x,y,w,h,a in strokes[1:] if a>80]
        if len(bars)==2:
            (x,y,w,h),(xx,yy,ww,hh)=bars
            if w>=1.6*h and ww>3*hh and ww>=55 and y+h<yy and xx<x<xx+ww-w:
                return '2m'
    if name=='7z' and prob<.5 and dark.sum()<100 and red.sum()>3000:
        # 闪光会让赤五万看似红中，必须同时看到左上角爱心和下半部宽猫脸。
        parts=cv2.connectedComponentsWithStats(red.astype(np.uint8),connectivity=8)[2][1:]
        heart=any(x<10 and 15<y<40 and 9<=w<=20 and 8<=h<=18 for x,y,w,h,a in parts)
        face=any(y>=50 and w>=75 and 40<=h<=65 and a>1700 for x,y,w,h,a in parts)
        if heart and face:
            return '0m'
    if normal(name)==normal(template)=='5p' and red.sum()>1500 and dark.sum()<.09*red.sum():
        return '0p'
    if name=='5p' and template=='0p' and prob>.8 and dark.sum()>1500 and red.sum()<.3*dark.sum():
        # 普通五筒的黑色外圈有时被缩放后的模板误当成赤五，仍保留橙框。
        return '5p'
    if name.endswith('s') and template.endswith('s') and green.sum()>1500:
        # 鱼形索子由若干等大的竖向图案组成。若有连笔、反光或大块杂色则不猜。
        ink=green|red
        stats=cv2.connectedComponentsWithStats(ink.astype(np.uint8),connectivity=8)[2]
        areas=np.array([(w,h,a) for x,y,w,h,a in stats[1:] if a>100 and h>w*1.25])
        if 2<=len(areas)<=9 and np.all(areas.min(0)>.70*areas.max(0)) and areas[:,2].sum()>.83*ink.sum():
            candidate=str(len(areas))+'s'
            if candidate in (name,template):
                return candidate
    return None

def infer_indicators(image,canvas,dora):
    """花纹牌背未能按颜色定位时，检查标准牌桌右侧连续的未翻牌位。"""
    x,y,r,b=canvas
    scale=(r-x)/1920
    if scale<.5 or not 1.64<(r-x)/max(1,b-y)<1.91:
        return
    boxes=[(round(x+(29+56*i)*scale),round(y+49*scale),
            round(x+(81+56*i)*scale),round(y+128*scale)) for i in range(5)]
    patches=[image.crop(box) for box in boxes]
    sample=np.stack([np.asarray(p.resize((52,79)),np.float32)[11:-6,5:-5] for p in patches])
    differences=np.abs(sample-sample[-1]).mean(axis=(1,2,3))
    n=4
    while n>0 and differences[n-1]<18:
        n-=1
    # 至少两张重复牌背，前方有浅色牌纸。白板本身没有笔画。
    if not 1<=n<=3 or min(differences[:n])<27 or sample[-1].std()<15:
        return
    for tile in sample[:n]:
        if ((np.ptp(tile,axis=2)<30)&(tile.mean(axis=2)>155)).mean()<.35:
            return
    preds=list(classify(patches[:n]))
    if any(name not in TILES or (p<.80 and (p<.5 or fish_sou(tile)!=name))
           for tile,(name,p) in zip(patches,preds)):
        return
    dora.update(indicators=[name for name,p in preds],dora=[dora_of(name) for name,p in preds],
                dora_rects=[dict(quad=list(box),name=name,score=p,low=True)
                            for box,(name,p) in zip(boxes,preds)],note='按重复牌背推定，请核对指示牌')

def scan(path):
    with Image.open(path) as f:
        if f.width*f.height>36000000 or min(f.size)<160:
            raise ValueError('请选择完整的牌桌截图，短边至少 160 像素，总像素不超过 3600 万。')
        image=ImageOps.exif_transpose(f).convert('RGB')
    players=None
    clear=False
    if image.width>=800 and image.height>=450:
        try:
            view=viewport(cv2.cvtColor(np.asarray(image),cv2.COLOR_RGB2BGR))
        except ValueError:
            view=None
        if view:
            table=image.crop(view).resize((1920,1080),Image.Resampling.LANCZOS)
            players,clear=detect_mode(np.asarray(table))
            if players:
                image=table
    # 统一长边尺度，小窗口与高分屏共享切分规则。
    image=image.resize((1920,round(image.height*1920/image.width)),Image.Resampling.LANCZOS) if 1.25<image.width/image.height<2.4 else image
    split._FRAME_CACHE.clear()
    result=recognize.read(np.asarray(image)[:,:,::-1].copy())
    result.update(players=players,clear_table=clear)
    if players==3:
        # 三麻无对家，顶端桌布及他家副露不能记作第四家的牌河。
        result['seats'].pop('across',None)
        result['melds'].pop('across',None)
    hand=result['hand']['tiles']
    read_faces(image,hand)
    if len(hand) in (7,8,10,11,13,14) and not result['dora']['indicators']:
        infer_indicators(image,result['canvas'],result['dora'])
    if players==3:
        result['dora']['dora']=[dora_of(t,3) for t in result['dora']['indicators']]
    validate_table(result)
    return image,result

def read_faces(image,hand,predict=classify):
    """截图与连续识别共用相同的牌面核对规则。"""
    if len(hand)>14:
        raise ValueError('切分出了超过 14 张手牌，请裁掉画面周围的无关区域。')
    crops=[image.crop(tuple(t['quad'])) for t in hand]
    # 仅在整手被遮罩均匀压暗时恢复牌纸亮度，不改变单张禁打牌或显示用原图。
    if len(crops)>=7:
        white=[np.percentile(np.asarray(c),85) for c in crops]
        if min(white)>100 and max(white)<180 and np.ptp(white)<20:
            gain=220/np.median(white)
            crops=[ImageEnhance.Brightness(c).enhance(gain) for c in crops]
    for t,crop,(name,p) in zip(hand,crops,predict(crops)):
        template=t['name']
        agree=template in TILES and normal(template)==normal(name)
        t['low']=not agree or (p<0.50 and t['score']<0.65) or (agree and template!=name)
        t['name']=template if agree or (template in TILES and t['score']>=0.7 and p<0.85) else name
        resolved=check_face(crop,name,template,p,t['score'])
        if resolved and resolved!=t['name']:
            t['name']=resolved
            t['low']=True
        t['vit']=name
        t['prob']=p

def validate_table(result):
    # 牌河和副露的误报不能当成可信明牌扣除。保留原始位置，供人工核对。
    marks=list(table_marks(result))
    counts=Counter(normal(t['name']) for t in result['hand']['tiles']+marks if t.get('name') in TILES)
    for t in marks:
        name=t.get('name')
        if name not in TILES or counts[normal(name)]>4 or not allowed(name,result.get('players') or 4):
            t['low']=True
    for seat in result['melds'].values():
        for group in seat['groups']:
            values=sorted(index(t['name']) for t in group if t.get('name') in TILES)
            # 连在一起的两组副露可能被合并为一组，无法验证时按不确定处理。
            valid=len(values)==len(group) and (
                (len(values) in (3,4) and len(set(values))==1)
                or (len(values)==2 and len(set(values))==1 and all(t.get('kan') for t in group))
                or (len(values)==3 and values[-1]<27 and values[0]//9==values[-1]//9
                    and values==list(range(values[0],values[0]+3))))
            if not valid:
                for t in group:
                    t['low']=True
    result['unreliable_table']=any(t.get('low') for t in marks)

def confirmed_marks(result):
    if result.get('unreliable_table'):
        raise ValueError('桌面有待核对的明牌，请取消扣除明牌后再分析。')
    return [t['name'] for t in table_marks(result)]


def table_marks(result):
    for seat in result['seats'].values():
        yield from seat['tiles']
    for seat in result['melds'].values():
        for group in seat['groups']:
            yield from group
    yield from result['dora']['dora_rects']
