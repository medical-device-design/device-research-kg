"""Storage guard, atomic file helpers, rate-limited HTTP client, logging."""
import hashlib
import json
import logging
import math
import os
import shutil
import threading
import time
from pathlib import Path


log = logging.getLogger('mdkg')
GIB = 2 ** 30


def setup_logging(level='INFO', logfile=None):
    handlers = [logging.StreamHandler()]
    if logfile:
        Path(logfile).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(logfile))
    logging.basicConfig(level=level, format='%(asctime)s %(levelname)s %(name)s: %(message)s', handlers=handlers, force=True)


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def dir_bytes(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


class StorageGuard:
    """Refuse to start work that would breach the free-space reserve or the data cap."""

    def __init__(self, data_dir, reserve_free_gib, max_data_gib):
        self.data_dir = Path(data_dir)
        self.reserve = reserve_free_gib * GIB
        self.cap = max_data_gib * GIB
        self._used = None
        self._checked = 0.0

    def used(self, refresh=False):
        if refresh or self._used is None or time.monotonic() - self._checked > 30:
            self._used = dir_bytes(self.data_dir) if self.data_dir.exists() else 0
            self._checked = time.monotonic()
        return self._used

    def free(self):
        return shutil.disk_usage(self.data_dir if self.data_dir.exists() else self.data_dir.parent).free

    def check(self, needed_bytes=0, what='next step'):
        free, used = self.free(), self.used()
        if free - needed_bytes < self.reserve:
            raise StorageLimit(f'{what}: free {free / GIB:.1f} GiB minus {needed_bytes / GIB:.2f} GiB needed '
                               f'would breach reserve {self.reserve / GIB:.1f} GiB')
        if used + needed_bytes > self.cap:
            raise StorageLimit(f'{what}: data dir {used / GIB:.2f} GiB + {needed_bytes / GIB:.2f} GiB '
                               f'exceeds max_data_gib {self.cap / GIB:.1f}')
        return dict(free_gib=round(free / GIB, 2), used_gib=round(used / GIB, 3))


class StorageLimit(RuntimeError):
    pass


def atomic_write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text)
    os.replace(tmp, path)


def atomic_json(path, value):
    atomic_write_text(path, json.dumps(value, indent=2, default=str) + '\n')


def file_md5(path):
    h = hashlib.md5()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def replace_dir(tmp_dir, final_dir):
    """Swap a completed temporary directory into place (crash leaves old or new, never half)."""
    final_dir = Path(final_dir)
    old = final_dir.with_name(final_dir.name + '.old')
    if old.exists():
        shutil.rmtree(old)
    if final_dir.exists():
        os.replace(final_dir, old)
    os.replace(tmp_dir, final_dir)
    if old.exists():
        shutil.rmtree(old)


class RateLimiter:
    def __init__(self, per_second):
        self.interval = 1.0 / per_second
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self):
        with self.lock:
            t = time.monotonic()
            delay = self.next - t
            self.next = max(t, self.next) + self.interval
        if delay > 0:
            time.sleep(delay)


class Http:
    """Polite client: shared rate limit, bounded retries with backoff, Retry-After, resumable downloads."""

    def __init__(self, per_second=3.0, attempts=5, timeout=(15, 180), user_agent='mdkg-pubmed/1.0'):
        import requests  # network client only; offline modules (scraperkg) do not need it
        self._exc = requests.RequestException
        self.session = requests.Session()
        self.session.headers['User-Agent'] = user_agent
        self.limiter = RateLimiter(per_second)
        self.attempts = attempts
        self.timeout = timeout

    def request(self, method, url, **kw):
        last = None
        for attempt in range(self.attempts):
            self.limiter.wait()
            try:
                r = self.session.request(method, url, timeout=self.timeout, **kw)
                if r.status_code == 429 or r.status_code >= 500:
                    wait = float(r.headers.get('Retry-After') or min(60, 2 ** (attempt + 1)))
                    last = f'HTTP {r.status_code}'
                    r.close()
                    time.sleep(wait)
                    continue
                r.raise_for_status()
                return r
            except self._exc as exc:
                last = type(exc).__name__
                time.sleep(min(60, 2 ** (attempt + 1)))
        raise RuntimeError(f'request failed after {self.attempts} attempts ({last}): {url.split("?")[0]}')

    def get(self, url, **kw):
        return self.request('GET', url, **kw)

    def download(self, url, target, md5=None):
        """Resume a .part file with HTTP Range; verify MD5 when supplied."""
        target = Path(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + '.part')
        for attempt in range(self.attempts):
            have = part.stat().st_size if part.exists() else 0
            headers = {'Range': f'bytes={have}-'} if have else {}
            try:
                with self.get(url, headers=headers, stream=True) as r:
                    mode = 'ab' if have and r.status_code == 206 else 'wb'
                    with part.open(mode) as f:
                        for block in r.raw.stream(1 << 20, decode_content=False):
                            f.write(block)
                if md5 and file_md5(part) != md5:
                    part.unlink()
                    raise ValueError('md5 mismatch')
                os.replace(part, target)
                return target
            except (self._exc, ValueError, RuntimeError) as exc:
                log.warning('download retry %d for %s: %s', attempt + 1, target.name, exc)
                time.sleep(min(60, 2 ** (attempt + 1)))
        raise RuntimeError('download failed: ' + target.name)


def wilson(k, n, z=1.96):
    """Proportion k/n with its Wilson 95% interval: (p, low, high)."""
    if not n:
        return None, None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(p, 4), round(max(0.0, c - m), 4), round(min(1.0, c + m), 4)
