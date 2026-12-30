"""User-approved GVC extension setup integration for the Windows installer."""
import ctypes as c
from ctypes import wintypes as w
import os, sys, subprocess, time, threading, uuid, json, csv, hashlib, base64, traceback, tempfile
from pathlib import Path
u=c.WinDLL('user32',use_last_error=True); k=c.WinDLL('kernel32',use_last_error=True)
CB=c.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
def api(d,n,args,ret):
    f=getattr(d,n); f.argtypes=args; f.restype=ret; return f
create=api(u,'CreateDesktopW',[w.LPCWSTR,w.LPCWSTR,c.c_void_p,w.DWORD,w.DWORD,c.c_void_p],w.HANDLE)
close=api(u,'CloseDesktop',[w.HANDLE],w.BOOL)
attach=api(u,'SetThreadDesktop',[w.HANDLE],w.BOOL)
enum=api(u,'EnumDesktopWindows',[w.HANDLE,CB,w.LPARAM],w.BOOL)
fg=api(u,'GetForegroundWindow',[],w.HWND)
owner=api(u,'GetWindow',[w.HWND,w.UINT],w.HWND)
post=api(u,'PostMessageW',[w.HWND,w.UINT,w.WPARAM,w.LPARAM],w.BOOL)
getpid=api(u,'GetWindowThreadProcessId',[w.HWND,c.POINTER(w.DWORD)],w.DWORD)
get_dialog_item=api(u,'GetDlgItem',[w.HWND,c.c_int],w.HWND)
is_child=api(u,'IsChild',[w.HWND,w.HWND],w.BOOL)
api(u,'GetWindowTextW',[w.HWND,w.LPWSTR,c.c_int],c.c_int)
api(u,'GetClassNameW',[w.HWND,w.LPWSTR,c.c_int],c.c_int)
class SI(c.Structure):
    _fields_=[('cb',w.DWORD),('lpReserved',w.LPWSTR),('lpDesktop',w.LPWSTR),('lpTitle',w.LPWSTR)]+[(x,w.DWORD) for x in ('dwX','dwY','dwXSize','dwYSize','dwXCountChars','dwYCountChars','dwFillAttribute','dwFlags')]+[('wShowWindow',w.WORD),('cbReserved2',w.WORD),('lpReserved2',c.c_void_p),('hStdInput',w.HANDLE),('hStdOutput',w.HANDLE),('hStdError',w.HANDLE)]
class PI(c.Structure):
    _fields_=[('hProcess',w.HANDLE),('hThread',w.HANDLE),('dwProcessId',w.DWORD),('dwThreadId',w.DWORD)]
launch=api(k,'CreateProcessW',[w.LPCWSTR,w.LPWSTR,c.c_void_p,c.c_void_p,w.BOOL,w.DWORD,c.c_void_p,w.LPCWSTR,c.POINTER(SI),c.POINTER(PI)],w.BOOL)
wait=api(k,'WaitForSingleObject',[w.HANDLE,w.DWORD],w.DWORD)
release=api(k,'CloseHandle',[w.HANDLE],w.BOOL)
EID=''
_report = lambda message: None
def log(*x):
    _report(' '.join(map(str,x)))
def windows(d):
    out=[]
    @CB
    def visit(h,_):
        t=c.create_unicode_buffer(1024); cl=c.create_unicode_buffer(256); p=w.DWORD()
        u.GetWindowTextW(h,t,len(t)); u.GetClassNameW(h,cl,len(cl)); getpid(h,c.byref(p)); out.append((h,cl.value,t.value,p.value)); return True
    enum(d,visit,0); return out

def chrome_running():
    from process_snapshot import process_ids
    return bool(process_ids("chrome.exe"))
def registered(profile,path):
    for name in ('Secure Preferences','Preferences'):
        try:
            entries=json.loads((profile/name).read_text(encoding='utf-8')).get('extensions',{}).get('settings',{})
            for e in entries.values():
                if isinstance(e,dict) and e.get('path') and Path(e['path']).resolve()==path and e.get('location')==4: return True
        except (OSError,ValueError,TypeError): pass
    return False

def owned(h,root):
    seen=set()
    while h and h not in seen:
        if h==root:return True
        seen.add(h); h=owner(h,4)
    return False

def folder_timing(label, started):
    # Append to the manager's existing timing log; failures are nonfatal.
    try:
        with (Path(tempfile.gettempdir()) / "GVC-install-timing.log").open("a", encoding="utf-8") as stream:
            stream.write(time.strftime("%H:%M:%S ") + f"資料夾：{label} | {time.perf_counter() - started:.3f}s\n")
    except OSError:
        pass


def folder_control(ci, hwnd, control_id, control_type):
    """Resolve a verified native child when possible; otherwise use tested UIA search."""
    handle = get_dialog_item(hwnd, control_id)
    expected = str(control_id)
    if handle and is_child(hwnd, handle):
        try:
            from pywinauto.uia_element_info import UIAElementInfo
            from pywinauto.controls.uiawrapper import UIAWrapper
            control = UIAWrapper(UIAElementInfo(handle))
            required = ("set_edit_text", "get_value") if control_type == "Edit" else ("invoke",)
            if (control.element_info.control_type == control_type
                    and control.element_info.automation_id == expected
                    and control.is_enabled()
                    and all(callable(getattr(control, name, None)) for name in required)):
                return control, "直接定位"
        except Exception:
            pass
    dialog = ci.Desktop(backend="uia").window(handle=hwnd)
    spec = dialog.child_window(auto_id=expected, control_type=control_type)
    spec.wait("exists enabled", timeout=5)
    return spec.wrapper_object(), "相容搜尋"


def operate(d,pid,path,profile,result):
    if not attach(d): result['error']=str(c.WinError(c.get_last_error())); return
    import chrome_install as ci
    ci.comtypes.CoInitialize()
    try:
        # Navigate using the browser address bar without global keyboard input.
        deadline=time.monotonic()+25
        navigated=False
        while time.monotonic()<deadline and not navigated:
            for h,cl,title,p in windows(d):
                if cl!='Chrome_WidgetWin_1' or p!=pid or not title: continue
                try:
                    edits=ci.Desktop(backend='uia').window(handle=h).descendants(control_type='Edit')
                    names=[(e.window_text(),e.element_info.automation_id) for e in edits]
                    log('Address candidates:',names)
                    matches=[e for e in edits if any(x in e.window_text().lower() for x in ('address and search','網址','地址列','address bar'))]
                    if len(matches)!=1: continue
                    edit=matches[0]
                    edit.iface_value.SetValue('chrome://extensions/')
                    if edit.iface_value.CurrentValue!='chrome://extensions/': continue
                    # Targeted window message, never SendInput or SwitchDesktop.
                    target=edit.handle or h
                    post(target,0x100,13,0x001c0001)
                    post(target,0x101,13,0xc01c0001)
                    log('Address navigation requested:',target)
                    navigated=True; break
                except Exception as e: log('Address navigation:',repr(e))
            if not navigated: time.sleep(.15)
        deadline=time.monotonic()+35; hwnd=None; dev=None
        while time.monotonic()<deadline:
            for h,cl,t,p in windows(d):
                if cl=='Chrome_WidgetWin_1' and p==pid and t:
                    dev=ci.wait_control(h,ci.DEVELOPER_NAMES,ci.ROLE_CHECKBOX,timeout=1)
                    if dev: hwnd=h; break
            if hwnd:break
            time.sleep(.15)
        if not hwnd: raise RuntimeError('Extensions controls not found; windows='+repr(windows(d)))
        log('Independent desktop extensions controls: PASS')
        if not int(dev[0].accState(dev[1])) & ci.STATE_CHECKED: dev[0].accDoDefaultAction(dev[1])
        end=time.monotonic()+12
        while time.monotonic()<end:
            dev=ci.wait_control(hwnd,ci.DEVELOPER_NAMES,ci.ROLE_CHECKBOX,timeout=1)
            if dev and int(dev[0].accState(dev[1])) & ci.STATE_CHECKED:break
        else:raise RuntimeError('Developer mode not enabled')
        log('Developer mode: PASS')
        folder_started = time.perf_counter()
        button=ci.wait_control(hwnd,ci.LOAD_NAMES,ci.ROLE_BUTTON,timeout=10)
        if not button:raise RuntimeError('Load unpacked not found')
        folder_timing('載入未封裝按鈕就緒', folder_started)
        stop=threading.Event(); ready=threading.Event(); outcome={}
        old_handles={h for h,cl,t,p in windows(d)}
        dialog_titles = {x.rstrip('。 .') for x in ci.DIALOG_TITLES} | {'選取擴充功能目錄', 'Select extension directory'}
        def valid_dialog(item):
            h,cl,t,p = item
            return h not in old_handles and cl == '#32770' and t.rstrip('。 .') in dialog_titles and owned(h,hwnd)
        def monitor():
            if not attach(d): outcome['error']='Dialog thread desktop attach failed'; ready.set(); return
            ci.comtypes.CoInitialize()
            try:
                ready.set(); end=time.monotonic()+25
                while not stop.is_set() and time.monotonic()<end:
                    snapshot=windows(d)
                    matches=[h for h,cl,t,p in snapshot if valid_dialog((h,cl,t,p))]
                    if len(matches)==1:
                        h=matches[0]; outcome['dialog']=h
                        folder_timing("選取視窗出現", folder_started)
                        edit,method=folder_control(ci,h,1152,"Edit")
                        folder_timing("路徑輸入框就緒（"+method+"）", folder_started)
                        if stop.is_set() or not any(x[0]==h and valid_dialog(x) for x in windows(d)):
                            raise RuntimeError("Dialog validation failed before input")
                        edit.set_edit_text(str(path))
                        folder_timing("路徑填入", folder_started)
                        b,method=folder_control(ci,h,1,"Button")
                        folder_timing("選取按鈕就緒（"+method+"）", folder_started)
                        if stop.is_set() or not any(x[0]==h and valid_dialog(x) for x in windows(d)) or edit.get_value()!=str(path):
                            raise RuntimeError("Dialog validation failed")
                        b.invoke()
                        outcome['ok']=True
                        folder_timing("資料夾選取完成", folder_started)
                        return
                    if stop.wait(.075):
                        break
                outcome['error']='Folder dialog not found; isolated windows='+repr(windows(d))
            except Exception as e:outcome['error']=repr(e)
            finally:
                if not outcome.get('ok') and outcome.get('dialog') and owned(outcome['dialog'],hwnd):post(outcome['dialog'],0x10,0,0)
                ci.comtypes.CoUninitialize()
        t=threading.Thread(target=monitor,daemon=True);t.start()
        try:
            if not ready.wait(5) or outcome.get('error'):
                raise RuntimeError(outcome.get('error','Dialog monitor not ready'))
            button[0].accDoDefaultAction(button[1])
            t.join(30)
        finally:stop.set()
        if not outcome.get('ok'):raise RuntimeError(outcome.get('error','Dialog timeout'))
        log('Independent desktop folder selection: PASS')
        end=time.monotonic()+35
        while time.monotonic()<end:
            if registered(profile,path):result['ok']=True;log('Profile registration: PASS');return
            time.sleep(.15)
        raise RuntimeError('Profile registration not confirmed')
    except Exception as e:result['error']=repr(e)
    finally:ci.comtypes.CoUninitialize()


def same_path(a,b):
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))

def check_extension(root, profile, eid, diagnostics=False):
    """Read only the chosen profile; verify the exact ID and unpacked path.

    Return True if found, False if absent. Fail on ambiguous or conflicting
    registrations, rather than falsely treating them as installed.
    """
    if not profile.is_dir():
        raise FileNotFoundError(f"Chrome 個人設定檔不存在：{profile}")
    entries = []
    readable = 0
    for name in ("Secure Preferences", "Preferences"):
        path = profile / name
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            continue
        settings = data.get("extensions", {}).get("settings", {})
        if not isinstance(settings, dict):
            raise RuntimeError(f"Chrome 登記格式異常：{path}")
        readable += 1
        if eid in settings:
            entries.append((name, settings[eid]))
    if not readable:
        raise RuntimeError("未能讀取任何 Chrome 設定檔。")
    if not entries:
        return False
    target = root / "ChromeExtension"
    found = False
    for name, entry in entries:
        # Chromium's GetInstalledInfoHelper requires an integer location
        # and a string path. An ID alone is not an installed extension.
        if not isinstance(entry, dict):
            if diagnostics:
                log(f"[INFO] {name}: 非安裝紀錄，略過。")
            continue
        location = entry.get("location")
        path = entry.get("path")
        if type(location) is not int or not isinstance(path, str) or not path.strip():
            if diagnostics:
                log(f"[INFO] {name}: ID 殘留資料，不視為已安裝。")
            continue
        source = Path(path)
        # Preferences can store paths relative to the Extensions directory.
        if not source.is_absolute():
            source = profile / "Extensions" / source
        source = source.resolve()
        if location == 4:
            # Chrome can retain an unpacked installation record after its
            # source directory has disappeared. Do not interpret an access
            # error as a missing directory, or delete anything to repair it.
            try:
                source.stat()
            except FileNotFoundError:
                if diagnostics:
                    log(f"[INFO] {name}: 舊未封裝來源已不存在：{source}")
                continue
        if location == 4 and same_path(source, target):
            found = True
            if diagnostics:
                log(f"[OK] {name}: 找到正確的未封裝來源。")
            continue
        # A complete record with a conflicting source can still represent a
        # real installation. Keep blocking it, and show just GVC diagnostics.
        raise RuntimeError(
            f"相同 ID 仍有有效格式的不同來源紀錄：{name}\n"
            f"location={location}; path={source}\n"
            f"預期來源：{target}\n"
            "請確認目前 Chrome 使用的是 Default 設定檔，或確認舊來源已正常移除。"
        )
    return found

 
def install_extension(path, eid, *, approved=False, report=None):
    """Run the already validated setup only after explicit user permission."""
    global _report
    if approved is not True:
        return "cancelled"
    _report = report or (lambda message: None)
    path = Path(path).resolve()
    profile = Path(os.environ["LOCALAPPDATA"]) / "Google/Chrome/User Data/Default"
    manifest = json.loads((path/"manifest.json").read_text(encoding="utf-8-sig"))
    public = base64.b64decode(manifest["key"], validate=True)
    actual = hashlib.sha256(public).hexdigest()[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    if actual != eid or not public or "nativeMessaging" not in manifest.get("permissions", []):
        raise ValueError("擴充功能 ID 或權限與安裝版本不符。")
    if chrome_running():
        raise RuntimeError("Chrome 尚未完全關閉；請先關閉再重試。")
    if check_extension(path.parent, profile, eid):
        return "existing"
    chrome = next((p for p in [Path(os.environ.get(x,""))/"Google/Chrome/Application/chrome.exe" for x in ("PROGRAMFILES","PROGRAMFILES(X86)","LOCALAPPDATA")] if p.is_file()),None)
    if not chrome:
        raise RuntimeError("找不到 Chrome。")
    name = "GVC_Install_" + uuid.uuid4().hex[:10]
    if chrome_running():
        raise RuntimeError("Chrome 又被開啟，請先關閉。")
    d = create(name,None,None,0,0x1ff,None)
    if not d:
        raise c.WinError(c.get_last_error())
    pi=PI()
    result={}
    worker=None
    exited=False
    before=fg()
    try:
        si=SI(); si.cb=c.sizeof(si); si.lpDesktop="WinSta0\\"+name
        cmd=c.create_unicode_buffer(subprocess.list2cmdline([str(chrome),"--profile-directory=Default","--new-window","--no-first-run","--no-default-browser-check","--disable-background-mode","--force-renderer-accessibility","chrome://extensions/"]))
        if not launch(str(chrome),cmd,None,None,False,0,None,None,c.byref(si),c.byref(pi)):
            raise c.WinError(c.get_last_error())
        log("正在載入已確認的 GVC 擴充功能…")
        worker=threading.Thread(target=operate,args=(d,pi.dwProcessId,path,profile,result),daemon=True)
        worker.start()
        worker.join(125)
        if worker.is_alive():
            raise RuntimeError("Chrome 安裝逾時。")
        if not result.get("ok"):
            raise RuntimeError(result.get("error","Chrome 未確認載入。"))
    finally:
        if pi.hProcess:
            for h,cl,t,p in windows(d):
                if cl=="#32770" and any(owned(h,r[0]) for r in windows(d) if r[1]=="Chrome_WidgetWin_1" and r[3]==pi.dwProcessId):
                    post(h,0x10,0,0)
            for h,cl,t,p in windows(d):
                if p==pi.dwProcessId and cl=="Chrome_WidgetWin_1":
                    post(h,0x10,0,0)
            exited=wait(pi.hProcess,20000)==0
            release(pi.hThread)
            release(pi.hProcess)
        close(d)
    if not exited:
        raise RuntimeError("Chrome 輔助安裝視窗尚未正常結束。")
    if not check_extension(path.parent,profile,eid):
        raise RuntimeError("Chrome 尚未確認指定 ID 與來源路徑。")
    return "loaded"
