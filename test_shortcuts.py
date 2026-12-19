"""在内存中模拟系统注册、按键冲突和切换，不注册真实快捷键。"""
import ctypes as ct
from types import SimpleNamespace
import pytest
import live_shortcuts as shortcuts
from live_shortcuts import START,TOGGLE,DEFAULTS


@pytest.mark.parametrize('pair',[
    ('F8','F8'),('F8','F12'),('F9','J'),('Ctrl+J','J'),('Ctrl+J','Ctrl+J'),
    ('Alt+Ctrl+K','Ctrl+Alt+K'),('Shift+A','F1'),('Ctrl+','F9'),('Ctrl+F7, F2','F1')])
def test_bad_shortcuts(pair):
    assert not shortcuts.valid_pair(pair)


def test_shortcuts_registration(monkeypatch):
    calls=[]
    removed=[]
    events=[]
    fake=SimpleNamespace(RegisterHotKey=lambda wnd,key,mods,code: calls.append((key,mods,code)) or code!=ord('X'),
                         UnregisterHotKey=lambda wnd,key:removed.append(key))
    monkeypatch.setattr(shortcuts.win,'u',fake)
    monkeypatch.setattr(shortcuts,'QApplication',SimpleNamespace(activeModalWidget=lambda:None,
                                                                  activePopupWidget=lambda:None))
    hotkeys=shortcuts.Hotkeys(events.append)
    def emit(k,mods,code):
        msg=shortcuts.wt.MSG()
        msg.wParam=k
        msg.lParam=(code<<16)|mods
        msg.message=0x0312
        return hotkeys.nativeEventFilter(b'windows_generic_MSG',ct.addressof(msg))[0]
    hotkeys.sync(DEFAULTS,False)
    assert calls==[(START,0x4000,0x77)]
    assert not emit(TOGGLE,0,0x78)
    assert emit(START,0,0x77)
    hotkeys.sync(DEFAULTS,True)
    assert calls==[(START,0x4000,0x77),(TOGGLE,0x4000,0x78)]
    assert emit(TOGGLE,0,0x78)
    hotkeys.sync(DEFAULTS,False)
    assert removed==[TOGGLE]
    assert not emit(TOGGLE,0,0x78)
    hotkeys.sync(('F8','Alt+X'),True)
    assert hotkeys.bound=={START:(0,0x77)}
    hotkeys.sync(('Ctrl+Shift+J','Alt+F7'),True)
    assert calls[-2:]==[(START,0x4006,ord('J')),(TOGGLE,0x4001,0x76)]
    assert not emit(START,0,0x77)
    assert not emit(START,0,ord('J'))
    assert emit(START,6,ord('J'))
    assert events==[START,TOGGLE,START]
    hotkeys.release()
    assert not hotkeys.bound
    assert removed==[TOGGLE,START,START,TOGGLE]


def test_pending_shortcut_defers_click(monkeypatch):
    obj=SimpleNamespace(keys=SimpleNamespace(bound={START:(0,0x77)}))
    fake=SimpleNamespace(GetQueueStatus=lambda kind:0x00800000)
    monkeypatch.setattr(shortcuts.win,'u',fake)
    assert shortcuts.ShortcutBar.pending(obj)
    fake.GetQueueStatus=lambda kind:0x0080
    assert not shortcuts.ShortcutBar.pending(obj)
