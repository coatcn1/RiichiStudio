"""窗口助手使用按下事件切换会话，按住时不重复触发。"""
import ctypes as ct
from ctypes import wintypes as wt
from PySide6.QtCore import Qt,QAbstractNativeEventFilter,QSettings,Signal
from PySide6.QtGui import QKeySequence,QShortcut
from studio_ui import Check
from PySide6.QtWidgets import (QApplication,QLabel,QWidget,QHBoxLayout,QVBoxLayout,
                               QDialog,QFormLayout,QKeySequenceEdit,QPushButton)
import window_input as win

START,TOGGLE=0x5301,0x5302
DEFAULTS=('F8','F9')
NO_REPEAT=0x4000
MODIFIERS={'Alt':1,'Ctrl':2,'Shift':4}
FUNCTIONS={'F'+str(i):0x6f+i for i in range(1,12)}


def binding(text):
    parts=text.split('+')
    if any(m not in MODIFIERS for m in parts[:-1]) or len(set(parts))!=len(parts):
        return None
    mods=sum(MODIFIERS[m] for m in parts[:-1])
    key=parts[-1]
    if key in FUNCTIONS:
        return mods,FUNCTIONS[key]
    if mods&3 and len(key)==1 and key in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789':
        return mods,ord(key)
    return None


def valid_pair(pair):
    a,b=map(binding,pair)
    return bool(a and b and a!=b)


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self,callback):
        super().__init__()
        self.callback=callback
        self.bound={}

    def release(self):
        for key in self.bound:
            win.u.UnregisterHotKey(None,key)
        self.bound.clear()

    def sync(self,pair,running):
        # 开始和停止共用同一注册，避免重绑时长按被当成第二次按下。
        desired={START:binding(pair[0])}
        if running:
            desired[TOGGLE]=binding(pair[1])
        for key,old in list(self.bound.items()):
            if desired.get(key)!=old:
                win.u.UnregisterHotKey(None,key)
                del self.bound[key]
        for key,(mods,code) in desired.items():
            if key not in self.bound and win.u.RegisterHotKey(None,key,mods|NO_REPEAT,code):
                self.bound[key]=(mods,code)

    def nativeEventFilter(self,kind,message):
        if self.bound and bytes(kind) in (b'windows_generic_MSG',b'windows_dispatcher_MSG'):
            msg=wt.MSG.from_address(int(message))
            if (msg.message==0x0312 and not msg.hWnd and
                    self.bound.get(msg.wParam)==(msg.lParam&0xffff,msg.lParam>>16)):
                if not QApplication.activeModalWidget() and not QApplication.activePopupWidget():
                    self.callback(msg.wParam)
                return True,0
        return False,0


class KeyDialog(QDialog):
    def __init__(self,parent,pair,global_keys):
        super().__init__(parent)
        self.setWindowTitle('快捷键设置')
        layout=QVBoxLayout(self)
        layout.setContentsMargins(24,22,24,22)
        layout.setSpacing(16)
        layout.addWidget(QLabel('点选输入框，再按下想用的快捷键。'))
        form=QFormLayout()
        self.fields=[]
        for name,value in zip(('开始 / 停止识别','隐藏 / 恢复标注'),pair):
            field=QKeySequenceEdit(QKeySequence(value))
            field.setMaximumSequenceLength(1)
            form.addRow(name,field)
            self.fields.append(field)
        layout.addLayout(form)
        self.global_keys=Check('在其他窗口也能使用')
        self.global_keys.setChecked(global_keys)
        layout.addWidget(self.global_keys)
        hint=QLabel('支持 F1–F11，可加修饰键。字母和数字需搭配 Ctrl 或 Alt。\n全局键会占用浏览器同名快捷键。显隐键只在识别时占用。')
        hint.setObjectName('muted')
        layout.addWidget(hint)
        self.error=QLabel()
        self.error.setObjectName('gold')
        layout.addWidget(self.error)
        row=QHBoxLayout()
        layout.addLayout(row)
        for name,slot in [('恢复默认',self.reset),('取消',self.reject),('保存',self.save)]:
            btn=QPushButton(name)
            if name=='保存':
                btn.setObjectName('main')
            btn.clicked.connect(slot)
            row.addWidget(btn)

    def reset(self):
        for field,value in zip(self.fields,DEFAULTS):
            field.setKeySequence(QKeySequence(value))
        self.global_keys.setChecked(True)
        self.error.clear()

    def save(self):
        self.pair=tuple(f.keySequence().toString(QKeySequence.PortableText) for f in self.fields)
        if not valid_pair(self.pair):
            self.error.setText('请使用两组不同的有效按键。')
            return
        self.accept()


class ShortcutBar(QWidget):
    updated=Signal()
    saved=Signal()

    def __init__(self,callback,owner,settings=None):
        super().__init__(owner)
        self.settings=settings if settings is not None else QSettings('RiichiStudio','WindowAssistant')
        self.keys=Hotkeys(callback)
        saved=tuple(self.settings.value('keys/'+k,'',type=str) for k in ('run','marks'))
        if not valid_pair(saved):
            # 保留旧版手工改过的字母。旧默认组合统一迁移为 F8 和 F9。
            old=tuple(self.settings.value('keys/'+k,d,type=str) for k,d in [('start','J'),('toggle','H')])
            saved=tuple(d if v==prev else 'Ctrl+Alt+Shift+'+v for v,prev,d in zip(old,'JH',DEFAULTS))
        self.pair=saved if valid_pair(saved) else DEFAULTS
        self.global_keys=self.settings.value('keys/global',True,type=bool)
        self.running=self.installed=False
        self.edit=QPushButton('快捷键设置')
        self.edit.clicked.connect(self.configure)
        self.status=QLabel()
        self.status.setObjectName('muted')
        self.status.setWordWrap(True)
        self.local={}
        for key in (START,TOGGLE):
            shortcut=QShortcut(owner)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.setAutoRepeat(False)
            shortcut.setEnabled(False)
            shortcut.activated.connect(lambda k=key:callback(k))
            self.local[key]=shortcut
        row=QHBoxLayout(self)
        row.setContentsMargins(0,0,0,0)
        row.addWidget(self.status,1)
        row.addWidget(self.edit)

    def configure(self):
        if self.running:
            return
        self.keys.release()
        dialog=KeyDialog(self,self.pair,self.global_keys)
        if dialog.exec():
            self.pair=dialog.pair
            self.global_keys=dialog.global_keys.isChecked()
            for k,v in zip(('run','marks','global'),(*self.pair,self.global_keys)):
                self.settings.setValue('keys/'+k,v)
            self.saved.emit()
        dialog.deleteLater()
        self.apply()

    def set_running(self,running):
        self.running=running
        self.edit.setEnabled(not running)
        self.edit.setToolTip('停止识别后可以改键' if running else '自定义按键与作用范围')
        self.apply()

    def pending(self):
        # 鼠标悬停核对期间界面线程还没处理热键，先拦住这一次点击。
        return bool(self.keys.bound and win.u.GetQueueStatus(0x0080)&0x00800000)

    def apply(self):
        if self.installed and self.global_keys:
            self.keys.sync(self.pair,self.running)
        else:
            self.keys.release()
        failed=[]
        for key,name in zip((START,TOGGLE),self.pair):
            local=(key==START or self.running) and key not in self.keys.bound
            self.local[key].setKey(QKeySequence(name))
            self.local[key].setEnabled(local and self.isVisible())
            if local and self.installed and self.global_keys:
                failed.append(name)
        if failed:
            self.status.setText('、'.join(failed)+' 注册失败，仅助手内有效')
        else:
            self.status.setText('全局快捷键' if self.global_keys else '仅助手内有效')
        self.updated.emit()

    def showEvent(self,event):
        super().showEvent(event)
        if not self.installed and QApplication.platformName()=='windows':
            QApplication.instance().installNativeEventFilter(self.keys)
            self.installed=True
        self.apply()

    def release(self):
        self.keys.release()
        for shortcut in self.local.values():
            shortcut.setEnabled(False)
        if self.installed:
            QApplication.instance().removeNativeEventFilter(self.keys)
            self.installed=False

    def hideEvent(self,event):
        # 主窗口最小化时仍允许从浏览器控制。切换功能页则必须释放。
        if not event.spontaneous():
            self.release()
        super().hideEvent(event)
