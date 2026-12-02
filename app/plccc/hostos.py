"""What this host can do (v2.4): keeps macOS-only features (iMessage, sysctl) out of the core."""
import os
import shutil
import sys
import time

import plccc_settings as settings

IS_MAC = sys.platform == 'darwin'
IS_WINDOWS = os.name == 'nt'
OS_LABEL = 'macOS' if IS_MAC else ('Windows' if IS_WINDOWS else ('Linux' if sys.platform.startswith('linux') else sys.platform))


def imessage_support():
    """-> (available: bool, reason: str). iMessage sending/acks need macOS, osascript and Messages."""
    mode = settings.IMESSAGE_MODE
    if mode in ('0', 'off', 'false', 'no'):
        return False, 'iMessage is turned off for this install (PLCCC_IMESSAGE=off in .env).'
    if mode in ('1', 'on', 'true', 'yes'):
        return True, ''
    if not IS_MAC:
        return False, ('iMessage only works on a Mac signed in to Messages. This server runs %s, '
                       'so use Web Push and/or Telegram instead.' % OS_LABEL)
    if not (shutil.which('osascript') or os.path.exists('/usr/bin/osascript')):
        return False, 'osascript was not found on this Mac.'
    return True, ''


def boot_time():
    """Host boot time (epoch seconds) or None."""
    try:
        if IS_MAC or sys.platform.startswith('freebsd'):
            import re
            import subprocess
            out = subprocess.run(['/usr/sbin/sysctl', '-n', 'kern.boottime'], capture_output=True,
                                 text=True, timeout=3).stdout
            m = re.search(r'sec\s*=\s*(\d+)', out)
            return float(m.group(1)) if m else None
        if IS_WINDOWS:
            import ctypes
            f = ctypes.windll.kernel32.GetTickCount64
            f.restype = ctypes.c_ulonglong
            ms = f()
            return time.time() - ms / 1000.0 if ms else None
        with open('/proc/uptime') as f:
            return time.time() - float(f.read().split()[0])
    except Exception:
        return None
