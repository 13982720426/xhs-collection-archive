"""跨平台共享锁与小红书链接校验。"""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit

SHARE_HOSTS = {'xhslink.cn', 'xhslink.com', 'www.xiaohongshu.com', 'www.rednote.com'}


def share_url(value):
    parts = urlsplit(value)
    if (parts.scheme != 'https' or parts.netloc.lower() not in SHARE_HOSTS
            or not parts.path.strip('/') or any(char.isspace() for char in value)):
        raise ValueError('需要有效的 HTTPS 小红书分享链接')
    return value


def lock_path(kind, key):
    digest = hashlib.sha256(key.encode()).hexdigest()
    suffix = f'-{os.getuid()}' if hasattr(os, 'getuid') else ''
    return Path(tempfile.gettempdir()) / f'xhs{suffix}' / f'{kind}-{digest}.lock'


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        if handle.tell() == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BlockingIOError(f'资源正被其他任务使用 {path.name}') from exc
            try:
                yield
            finally:
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)
