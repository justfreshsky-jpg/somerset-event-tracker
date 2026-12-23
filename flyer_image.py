"""Optional, offline GNU Ocrad reader for compact text-only PNG announcements."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore

_SLOTS = BoundedSemaphore(2)


def document(raw):
    from flyer_pdf import card
    binary=os.environ.get('EVENT_OCRAD','')
    if not binary or not os.path.isabs(binary):
        raise OSError('Local flyer reader unavailable')
    if (not 33 <= len(raw) <= 2_000_000 or raw[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'
            or b'acTL' in raw):
        raise OSError('Unreadable announcement page')
    w,h=struct.unpack('>II',raw[16:24])
    if not (50 <= w <= 3000 and 50 <= h <= 3000 and w*h <= 4000000):
        raise OSError('Unreadable announcement page')
    with _SLOTS, tempfile.TemporaryDirectory() as tmp:
        try:
            result=subprocess.run([sys.executable,'-IS',str(Path(__file__).resolve()),binary],
                                  input=raw,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                  cwd=tmp,env={'LC_ALL':'C'},timeout=4,check=True)
            lines = [v.strip() for v in result.stdout.decode('utf8').splitlines() if v.strip()]
        except (OSError,UnicodeError,subprocess.SubprocessError):
            raise OSError('Unreadable announcement page') from None
    return card(lines)


if __name__=='__main__':
    import resource
    resource.setrlimit(resource.RLIMIT_CPU,(2,2))
    resource.setrlimit(resource.RLIMIT_AS,(256<<20,256<<20))
    resource.setrlimit(resource.RLIMIT_FSIZE,(0,0))
    os.execv(sys.argv[1],[sys.argv[1],'-F','utf8','-'])
