# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

from gc import mem_free, mem_alloc
from logging import getLogger
from os import remove, stat, statvfs

from mpy_blox.contextlib import suppress


logger = getLogger('system')


def uname():
    # os.uname() where available (ESP32, full UNIX port); minimal UNIX
    # builds (e.g. OpenWrt) lack it, fall back to static values
    try:
        from os import uname as _uname
        return _uname()
    except ImportError:
        class _FallbackUname:
            sysname = 'unix'
            nodename = 'micropython'
            machine = 'unknown'
            version = ''
        return _FallbackUname()


def unique_id():
    # machine.unique_id() on ESP32; uname + hostname on the full UNIX
    # port; first NIC MAC (or per-boot id as last resort) on minimal
    # UNIX builds like OpenWrt
    try:
        from machine import unique_id as _machine_unique_id
        return _machine_unique_id()
    except ImportError:
        pass

    try:
        from os import uname as _uname
        u = _uname()
        return (u.sysname + u.nodename).encode()
    except ImportError:
        pass

    import os
    try:
        for iface in os.listdir('/sys/class/net'):
            try:
                with open('/sys/class/net/{}/address'.format(iface)) as f:
                    mac = f.read().strip()
            except OSError:
                continue
            if mac and mac != '00:00:00:00:00:00':
                return mac.encode()
    except OSError:
        pass

    with open('/proc/sys/kernel/random/boot_id') as f:
        return f.read().strip().encode()


def rewrite_file(file_path: str, new_content: bytes):
    # Temporary till truncate supported: https://github.com/micropython/micropython/issues/4775
    with suppress(OSError):
        if stat(file_path)[6] > len(new_content):
            remove(file_path)

    with open(file_path, 'wb') as f:
        f.write(new_content)


def log_vfs_state(path: str):
    f_bsize, _,f_blocks, f_bfree  = statvfs(path)[:4]
    total_kb = (f_blocks * f_bsize) / 1000
    free_kb = (f_bfree * f_bsize) / 1000
    used_kb =  total_kb - free_kb

    logger.info("VFS state %s: %s/%s, free %s (kB), blocksize %s",
                path, used_kb, total_kb, free_kb, f_bsize)


def log_mem_state():
    free_kb = mem_free() / 1000
    used_kb = mem_alloc() / 1000
    total_kb = free_kb + used_kb
    logger.info("Memory heap state: %s/%s, free %s (kB)",
                used_kb, total_kb, free_kb)
