"""Read-only Windows Restart Manager queries; never shuts down another process."""
import ctypes as ct
from ctypes import wintypes as wt
import os


def file_users(paths):
    if os.name != 'nt':
        return {'status': 'unsupported', 'processes': []}
    class UniqueProcess(ct.Structure):
        _fields_ = [('pid', wt.DWORD), ('start', wt.FILETIME)]
    class ProcessInfo(ct.Structure):
        _fields_ = [('process', UniqueProcess), ('app', wt.WCHAR * 256), ('service', wt.WCHAR * 64),
                    ('kind', ct.c_int), ('status', wt.ULONG), ('session', wt.DWORD), ('restartable', wt.BOOL)]
    rm = ct.WinDLL('rstrtmgr')
    rm.RmStartSession.argtypes = [ct.POINTER(wt.DWORD), wt.DWORD, wt.LPWSTR]
    rm.RmRegisterResources.argtypes = [wt.DWORD, wt.UINT, ct.POINTER(wt.LPCWSTR), wt.UINT, ct.c_void_p, wt.UINT, ct.c_void_p]
    rm.RmGetList.argtypes = [wt.DWORD, ct.POINTER(wt.UINT), ct.POINTER(wt.UINT), ct.POINTER(ProcessInfo), ct.POINTER(wt.DWORD)]
    rm.RmEndSession.argtypes = [wt.DWORD]
    session, key = wt.DWORD(), ct.create_unicode_buffer(33)
    code = rm.RmStartSession(ct.byref(session), 0, key)
    if code:
        return {'status': 'unknown', 'error': code}
    try:
        files = (wt.LPCWSTR * len(paths))(*paths)
        code = rm.RmRegisterResources(session, len(paths), files, 0, None, 0, None)
        if code:
            return {'status': 'unknown', 'error': code}
        needed, count, reason = wt.UINT(), wt.UINT(), wt.DWORD()
        code = rm.RmGetList(session, ct.byref(needed), ct.byref(count), None, ct.byref(reason))
        if code == 0:
            return {'status': 'unidentified', 'processes': []}
        if code != 234 or needed.value > 1024:
            return {'status': 'unknown', 'error': code}
        count.value = needed.value
        processes = (ProcessInfo * count.value)()
        code = rm.RmGetList(session, ct.byref(needed), ct.byref(count), processes, ct.byref(reason))
        if code:
            return {'status': 'unknown', 'error': code}
        return {'status': 'identified' if count.value else 'unidentified', 'processes': [
            dict(pid=p.process.pid, name=p.app, start_time=(p.process.start.dwHighDateTime << 32) | p.process.start.dwLowDateTime)
            for p in processes[:count.value]]}
    finally:
        rm.RmEndSession(session)
