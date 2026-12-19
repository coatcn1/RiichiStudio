import json
import random
import pytest
from engine import Game,TILES,code,action_id,visible,Act
from analysis_board import efficiency,parse,scan
from board import rivers
from demo import fixture,SAMPLE

def test_numbering():
    assert {code(i) for i in range(136)}==set(TILES)
    assert [code(i) for i in (16,52,88)]==['0m','0p','0s']

def test_efficiency():
    assert efficiency(parse('123m567m234p789s11z'))==[]
    assert efficiency(parse('123m567m234p789s1z'))==[(None,0,3,[('1z',3)])]
    assert efficiency(parse('123m567m234p789s15z'),['5z']*3)[0][0]=='5z'
    for bad in ['','000m1p','1234z88z','5m5m5m5m0m','x1234m','123m']:
        with pytest.raises(ValueError):
            parse(bad)

def test_visibility():
    g=Game(0)
    for i in range(4):
        public=visible(g.log[1],i)
        assert sum(t!='?' for h in public['tehais'] for t in h)==13
        assert (visible(g.log[2],i)['pai']=='?')==(i!=0)

@pytest.mark.parametrize('mode,seed,casual',[(0,0,0),(0,6,.25),(1,1,0),(2,2,0),(1,47,.10)])
def test_complete(tmp_path,mode,seed,casual):
    g=Game(seed,mode)
    rng=random.Random(2)
    while not g.env.done():
        assert g.choices and len(g.history)<3500
        for seat,choices in g.choices.items():
            assert choices
            assert all(0<=action_id(a)<46 for a,q in choices)
        if len(g.history)==21:
            path=tmp_path/'test.riichi'
            g.save(path)
            replay=Game.load(path)
            assert g.log==replay.log
            assert replay.env.hands==g.env.hands
            assert replay.env.scores()==g.env.scores()
            assert [a[0][0].to_mjai() for a in g.choices.values()]==[a[0][0].to_mjai() for a in replay.choices.values()]
        rivers(g.log)
        g.play(casual=casual,rng=rng)
    assert g.log[-1]['type']=='end_game'

def test_manual(tmp_path):
    g=Game(9)
    a=next(a for a,q in reversed(g.choices[0]) if a.action_type==Act.Discard)
    g.play(a)
    assert g.log[3]['pai']==json.loads(a.to_mjai())['pai']
    p=tmp_path/'invalid.riichi'
    p.write_text(json.dumps(dict(seed=9,mode=0,history=[{'0':'bad'}])))
    with pytest.raises(ValueError):
        Game.load(p)

@pytest.mark.parametrize('width,color',[(1280,'#354874'),(1920,'#215244'),(2560,'#493b52'),(1920,'#f2c9d5')])
def test_scan(tmp_path,width,color):
    path=tmp_path/'练习.png'
    fixture(path,width,color)
    _,result=scan(path)
    assert [t['name'] for t in result['hand']['tiles']]==SAMPLE
    assert [t['vit'] for t in result['hand']['tiles']]==SAMPLE


def test_bad_table_not_deducted():
    from analysis_board import validate_table,confirmed_marks
    for group in (['2z','1z','1z','3z'],['5z']*5,['8m','9m','1p'],[None,'5p','5p']):
        seat={'groups':[[{'name':t} for t in group]]}
        result={'hand':{'tiles':[]},'seats':{},'melds':{'left':seat},'dora':{'dora_rects':[]}}
        validate_table(result)
        with pytest.raises(ValueError):
            confirmed_marks(result)
    result={'hand':{'tiles':[{'name':'0m'}]},'seats':{'own':{'tiles':[{'name':'5m'} for _ in range(4)]}},'melds':{},'dora':{'dora_rects':[]}}
    validate_table(result)
    assert result['unreliable_table']

def test_valid_table():
    from analysis_board import validate_table,confirmed_marks
    group=[{'name':t} for t in ('4m','0m','6m')]
    result={'hand':{'tiles':[]},'seats':{},'melds':{'own':{'groups':[group]}},'dora':{'dora_rects':[]}}
    validate_table(result)
    assert confirmed_marks(result)==['4m','0m','6m']

def test_overscan():
    import meld,numpy as np
    blank=np.zeros((100,100,3),dtype=np.uint8)
    for rect in [(-15,-2,50,30),(55,10,115,40),(105,10,125,40)]:
        assert meld._recognize_roi(blank,*rect,{},'x',False,15,20)==[]

def test_dora_ignores_unrelated_back(monkeypatch):
    import hand,numpy as np
    a=np.zeros((1080,1920,3),dtype=np.uint8)
    for x in (85,141,197,253):
        a[64:128,x:x+52]=[32,144,243]
    a[282:345,265:313]=[32,144,243]
    monkeypatch.setattr(hand,'recognize_tile',lambda tile:('5s',.88))
    d=hand.read_dora(a,93)
    assert len(d['green_slots'])==4
    assert d['indicators']==['5s']

def test_illustrated_backs(monkeypatch):
    import analysis_board as ab
    from PIL import Image,ImageDraw
    image=Image.new('RGB',(1920,1080),'#223344')
    draw=ImageDraw.Draw(image)
    for x in (29,85,141,197,253):
        draw.rectangle((x,49,x+51,127),'navy')
        draw.ellipse((x+6,62,x+44,103),'gold')
    d={}
    ab.infer_indicators(image,(0,0,1920,1080),d)
    assert d=={}
    draw.rectangle((29,49,80,127),'white')
    monkeypatch.setattr(ab,'classify',lambda crops:[('5z',.65)])
    ab.infer_indicators(image,(0,0,1920,1080),d)
    assert d=={}
    monkeypatch.setattr(ab,'classify',lambda crops:[('5z',.96)])
    ab.infer_indicators(image,(0,0,1920,1080),d)
    assert d['indicators']==['5z'] and d['dora']==['6z'] and d['dora_rects'][0]['low']

def test_red_indicator():
    from hand import dora_of
    for suit in 'mps':
        assert dora_of('0'+suit)==dora_of('5'+suit)=='6'+suit

def test_cat_face():
    from PIL import Image,ImageDraw
    from analysis_board import check_face
    tile=Image.new('RGB',(100,154),'white')
    draw=ImageDraw.Draw(tile)
    for x in (10,40,70):
        for y in (20,82):
            draw.ellipse((x,y,x+19,y+49),'green')
    assert check_face(tile,'7s','6s',.4,.4)=='6s'
    assert check_face(tile,'7s','8s',.4,.4) is None
    tile=Image.new('RGB',(100,154),'white')
    draw=ImageDraw.Draw(tile)
    for x,y in [(14,32),(56,32),(35,65),(14,98),(56,98)]:
        draw.ellipse((x,y,x+29,y+29),'red')
    assert check_face(tile,'0p','5p',.95,.5)=='0p'
    draw.ellipse((14,32,43,61),'black')
    assert check_face(tile,'0p','5p',.95,.5) is None
    for x,y in [(56,32),(35,65),(14,98),(56,98)]:
        draw.ellipse((x,y,x+29,y+29),'black')
    assert check_face(tile,'5p','0p',.95,.5)=='5p'
    assert check_face(tile,'5p','0p',.35,.5) is None

def test_illustrated_four_and_five():
    from PIL import Image,ImageDraw
    from analysis_board import check_face
    tile=Image.new('RGB',(100,154),'white')
    draw=ImageDraw.Draw(tile)
    draw.rectangle((20,80,80,118),'red')
    draw.rectangle((20,33,25,64),'black')
    draw.rectangle((70,28,75,66),'black')
    assert check_face(tile,'5m','4m',.15,.21)=='4m'
    assert check_face(tile,'5m','4m',.9,.21) is None
    assert check_face(tile.transpose(Image.Transpose.FLIP_LEFT_RIGHT),'5m','4m',.15,.21) is None

def test_blue_sou_and_short_stroke():
    from PIL import Image,ImageDraw
    from analysis_board import fish_sou,check_face
    tile=Image.new('RGB',(100,154),'white')
    draw=ImageDraw.Draw(tile)
    for y in (24,84):
        draw.ellipse((40,y,60,y+49),'#1548ab')
    assert fish_sou(tile)=='2s'
    draw.rectangle((40,30,60,110),'#1548ab')
    assert fish_sou(tile) is None
    tile=Image.new('RGB',(100,154),'white')
    draw=ImageDraw.Draw(tile)
    draw.ellipse((10,80,90,130),'red')
    draw.rectangle((14,54,84,64),'black')
    assert check_face(tile,'1m','2z',.2,.2) is None
    draw.rectangle((38,28,62,39),'black')
    assert check_face(tile,'1m','2z',.2,.2)=='2m'

def test_raised_tile():
    import hand,numpy as np
    image=np.empty((1080,1920,3),np.uint8)
    image[:]=[77,124,55]
    for i in range(13):
        x=220+i*94
        y=930-(50 if i==6 else 0)
        image[y:y+146,x:x+91]=220
    boxes=hand.split(image)['concealed']
    assert len(boxes)==13
    assert 44<=boxes[5][1]-boxes[6][1]<=55
    assert boxes[5][1]==boxes[7][1]

def test_gray_seam_keeps_full_tiles_apart():
    import hand,numpy as np,split
    image=np.full((1080,1920,3),[77,124,55],np.uint8)
    for i in range(13):
        x=220+i*94
        image[930:1076,x:x+91]=220
    image[930:1076,499:502]=150
    split._FRAME_CACHE.clear()
    result=hand.split(image)
    assert len(result['concealed'])==13 and result['meld'] is None

def test_pin_outer_rings():
    from PIL import Image,ImageDraw
    from analysis_board import check_face
    for columns,expected in [([30],'2p'),([9,54],None)]:
        tile=Image.new('RGB',(100,154),'white')
        draw=ImageDraw.Draw(tile)
        for x in columns:
            for y in (30,86):
                draw.ellipse((x,y,x+36,y+36),outline='black',width=3)
                draw.ellipse((x+9,y+9,x+27,y+27),fill='black')
        assert check_face(tile,'4p','2p',.32,.52)==expected

def test_wide_with_melds(tmp_path):
    from PIL import Image
    from engine import ROOT
    import hand,numpy as np
    im=Image.new('RGB',(1920,886),'#263451')
    for i,c in enumerate('8m 8m 8s 8s 1z 1z 1z'.split()):
        im.paste(Image.open(ROOT/'third_party'/'vision'/'templates'/(c+'.png')).resize((72,118)),(358+78*i,760))
    for i in range(6):
        im.paste(Image.open(ROOT/'third_party'/'vision'/'templates'/'6s.png').resize((64,100)),(1270+70*i,778))
    sp=hand.split(np.asarray(im)[:,:,::-1].copy())
    assert len(sp['concealed'])==7 and sp['meld'] is not None
