"""Extract a small, single-page public announcement. No images or page retention."""
import html
import io
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import BoundedSemaphore

_PDF_SLOTS = BoundedSemaphore(2)


def document(raw):
    """An unsupported file is an unavailable source, never an empty calendar."""
    library = os.environ.get('EVENT_PDF_LIB')
    failure = 'Unreadable announcement page'
    if not library:
        raise OSError('Local flyer reader unavailable')
    if not raw.startswith(b'%PDF-') or len(raw) > 2_000_000:
        raise OSError(failure)
    try:
        with _PDF_SLOTS, tempfile.TemporaryDirectory() as folder:
            result = subprocess.run(
                [sys.executable, '-IS', str(Path(__file__).resolve()), library],
                input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=4, cwd=folder, env={'LC_ALL': 'C'}, check=True)
        lines = [line.strip() for line in result.stdout.decode('utf-8').splitlines() if line.strip()]
    except subprocess.CalledProcessError as error:
        if error.returncode == 65:
            raise OSError(failure) from None
        raise OSError('Local flyer reader unavailable') from None
    except (OSError, UnicodeError, subprocess.SubprocessError):
        raise OSError('Local flyer reader unavailable') from None
    return card(lines)


def card(lines):
    failure = "Unreadable announcement page"
    # The complete document must describe one explicit card. Do not infer a
    # date from a footer, mix programs, or export contact lines as titles.
    if (len(lines) != 3 or not 5 <= len(lines[0]) <= 120
            or re.search(r'@|https?://|\d{3}[-. ()]*\d{3}', lines[0], re.I)
            or not re.fullmatch(r'[a-zA-Z ,.\d]{9,45}', lines[1])
            or not re.match(r'^(location|venue|address)\s*:\s*\d', lines[2], re.I)):
        raise OSError(failure)
    title, day, address = map(html.escape, lines)
    return f'<article><h3>{title}</h3><p>{day}</p><p>{address}</p></article>'


if __name__ == '__main__':
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    if sys.platform == 'linux':
        resource.setrlimit(resource.RLIMIT_AS, (384 << 20, 384 << 20))
    sys.path.insert(0, sys.argv[1])
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
    try:
        reader = PdfReader(io.BytesIO(sys.stdin.buffer.read(2_000_001)), strict=True)
        if reader.is_encrypted or len(reader.pages) != 1:
            sys.exit(65)
        page = reader.pages[0]
        if '/Annots' in page or '/XObject' in page.get('/Resources', {}):
            sys.exit(65)
        text = page.extract_text()
    except PdfReadError:
        sys.exit(65)
    if 0 < len(text) <= 1500:
        sys.stdout.buffer.write(text.encode('utf-8'))
