"""牌局记忆、鸣牌和后台显示的离线回归。"""
from types import SimpleNamespace
import numpy as np
import pytest
from analysis_board import parse,efficiency
from live_logic import Reading,TurnGate,same_hand
from river import RiverTile
from round_memory import RoundMemory
from table_read import call_prompt,sticks
from table_advice import rank_discards,offered_tile,call_advice


def blank():
    return np.zeros((1080,1920,3),np.uint8)


def river(n=3):
    return tuple(RiverTile('left',f'{i+1}p',(700,290+40*i,770,326+40*i)) for i in range(n))


def test_memory_repeated_and_missing():
    mem=RoundMemory()
    rgb=blank()
    for _ in range(5):
        assert mem.update(rgb,4,[],river(),['2m'],())==river()
    for _ in range(6):
        assert mem.update(rgb,4,[],river()[::2],['2m'],())==river()
        assert mem.uncertain
    assert mem.update(rgb,4,[],river(),['2m'],())==river()
    assert not mem.uncertain and mem.round==1
    for _ in range(6):
        new=mem.update(rgb,4,[],river(2),['2m'],())
    assert new==river(2)


def test_memory_flash_and_new_round():
    mem=RoundMemory()
    rgb=blank()
    mem.update(rgb,4,[],river(),['2m'],('left',))
    rgb[370:406,700:770]=210
    for _ in range(10):
        assert mem.update(rgb,4,[],river(2),['2m'],())==river()
    assert mem.threats==('left',)
    assert mem.update(rgb,4,[],(),['3m'],())==()
    assert mem.round==2 and not mem.threats
    mem.update(rgb,4,[],river(),['3m'],())
    rgb[139:175,252:282]=255
    assert mem.update(rgb,4,[],(),['3m'],())==()
    assert mem.round==3


def test_seek_and_repeat():
    mem=RoundMemory()
    rgb=blank()
    mem.update(rgb,4,[],river(5),[],('left',))
    rgb[430:456,944:998]=(0,155,155)
    assert mem.update(rgb,4,[],river(2),[],())==river(2)
    assert mem.round==1 and not mem.threats
    assert mem.update(rgb,3,[],(),[],())==() and mem.round==2


@pytest.mark.parametrize('color,expected',[((35,134,85),'吃'),((16,120,187),'碰')])
def test_prompt_requires_skip(color,expected):
    rgb=blank()
    rgb[792:851,913:1087]=color
    rgb[801:816,946:1032]=219
    assert not call_prompt(rgb)
    rgb[780:855,1180:1280]=230
    assert call_prompt(rgb)==expected


def test_threat_and_call():
    rgb=blank()
    rgb[372:452,812:828]=233
    assert not sticks(rgb)
    rgb[408:416,816:824]=(220,0,0)
    assert sticks(rgb)==('left',)
    hand=parse('334556m344p1134s')
    mark=RiverTile('right','4p',(1200,400,1270,450))
    rgb[400:450,1200:1270]=(210,100,246)
    assert offered_tile(rgb,'碰',hand,(mark,))=='4p'
    assert offered_tile(rgb,'吃',hand,(mark,)) is None
    text,skip=call_advice('碰','4p',hand,efficiency(hand),4,sticks(rgb))
    assert skip and '立直' in text


def test_dead_honor_and_dora():
    hand=parse('135m4589p446s6z')
    marks=tuple(RiverTile(s,'6z',()) for s in ('own','left','right'))
    moves=efficiency(hand,['6z']*3)
    ranked,reason=rank_discards(moves,hand,marks,[],4,())
    assert ranked[0][0]=='6z' and '三张' in reason
    hand=parse('4688m45p123568s15z')
    ranked,reason=rank_discards(efficiency(hand),hand,(),['7s'],4,())
    assert ranked[0][0] in ('1z','5z') and '8索' in reason


def test_red_and_ordinary_count_and_gate():
    obs=Reading((0,0,1920,1080),(1920,1080),[dict(name='1p',quad=(220,923,315,1076))],
                0,'','',None,4,round_id=1)
    gate=TurnGate(0,0)
    assert not gate.advance(obs,0)
    obs.round_id=2
    assert not gate.advance(obs,1)
    assert gate.advance(obs,2)


def test_animation_outside_hand_does_not_mask_real_change():
    stamp=np.zeros((40,320,3),np.uint8)
    obs=SimpleNamespace(stamp=stamp,cards=[dict(quad=(220,923,315,1076))])
    fresh=stamp.copy()
    fresh[:7,225:248]=255
    assert same_hand(obs,fresh)
    fresh[16:27,40:48]=220
    assert not same_hand(obs,fresh)

