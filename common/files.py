"""
Test files for upload tests, built in memory: valid files of a given kind and size, using only the standard library
(the Locust image has no extra packages).

    stl   binary STL: a wavy surface mesh, opens in a 3D viewer           size exact up to 50 bytes (one triangle)
    pdf   one-page PDF with a line of text, padded with a filler stream   size exact
    png   PNG of noise pixels, stored uncompressed                        size exact
    bin   random bytes                                                     size exact

How a run uses them (common/upload.py):
  - at Start, each kind and size the ticked tests need is built once (prepare), before any user starts, so building
    doesn't slow the first users or show in their timings;
  - every upload gets the file with a unique id stamped in (file_body): the STL header, the PDF's /ID, a PNG text
    chunk. Same size, different hash, so nothing on the server can skip a file it has "already seen". The stamp
    only replaces a few bytes at a fixed place, so an upload doesn't copy the file: it reads the shared base file
    and swaps in its stamp while sending (FileBody). Before, each upload in flight held its own copy, and case C
    (18 uploads of 15 MB at once) took Locust to about 1.1 GB;
  - at Stop the built files are dropped (clear). Nothing is written to disk.

The content is hard to compress (random filler, noise pixels, varied vertices), like real files on the wire.
"""

import math
import os
import random
import struct
import uuid
import zlib

MB = 1024 * 1024

_built = {}  # (kind, size in bytes) -> base file


def size_bytes(size_mb):
    return max(1, int(size_mb * MB))


# ---------------------------------------------------------------------------------------------------- STL

_STL_TRIANGLE = struct.Struct("<12fH")  # normal (3 floats), 3 vertices (9 floats), attribute byte count


def _build_stl(size):
    """Binary STL: 80-byte header, triangle count, 50 bytes per triangle. A height field of triangles."""
    count = max(1, (size - 84) // 50)
    width = 600  # quads per row; each quad is 2 triangles
    rng = random.Random(7)
    heights = {}

    def z(x, y):
        key = (x, y)
        if key not in heights:
            heights[key] = 5 * math.sin(x * 0.05) * math.cos(y * 0.05) + rng.random() * 0.2
        return heights[key]

    pack = _STL_TRIANGLE.pack
    parts = [b"\0" * 80, struct.pack("<I", count)]
    made = 0
    y = 0
    while made < count:
        for x in range(width):
            a = (float(x), float(y), z(x, y))
            b = (x + 1.0, float(y), z(x + 1, y))
            c = (float(x), y + 1.0, z(x, y + 1))
            d = (x + 1.0, y + 1.0, z(x + 1, y + 1))
            for tri in ((a, b, c), (b, d, c)):
                if made == count:
                    break
                parts.append(pack(0.0, 0.0, 1.0, *tri[0], *tri[1], *tri[2], 0))
                made += 1
            if made == count:
                break
        # Only the next row's heights are needed again.
        heights = {k: v for k, v in heights.items() if k[1] > y}
        y += 1
    return b"".join(parts)


# A stamp is (offset, bytes): the bytes that replace the same number of bytes of the base file at that offset.

def _stamp_stl(base, file_id):
    return 0, f"Rata load test {file_id}".encode()[:80].ljust(80, b" ")


# ---------------------------------------------------------------------------------------------------- PDF

_PDF_ID_PLACEHOLDER = b"0" * 32
_PDF_ID = b"<%s> <%s>" % (_PDF_ID_PLACEHOLDER, _PDF_ID_PLACEHOLDER)


def _pdf(filler_len, filler):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        None,  # 4: page text
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        None,  # 6: filler stream, not referenced by any page
    ]
    text = b"BT /F1 24 Tf 72 760 Td (Rata load test file) Tj ET"
    objects[3] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(text), text)
    objects[5] = b"<< /Length %d >>\nstream\n%s\nendstream" % (filler_len, filler)
    out = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    offsets = []
    pos = len(out[0])
    for number, body in enumerate(objects, start=1):
        chunk = b"%d 0 obj\n%s\nendobj\n" % (number, body)
        offsets.append(pos)
        out.append(chunk)
        pos += len(chunk)
    xref = [b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)]
    xref += [b"%010d 00000 n \n" % o for o in offsets]
    out.append(b"".join(xref))
    out.append(b"trailer\n<< /Size %d /Root 1 0 R /ID [<%s> <%s>] >>\nstartxref\n%d\n%%%%EOF\n"
               % (len(objects) + 1, _PDF_ID_PLACEHOLDER, _PDF_ID_PLACEHOLDER, pos))
    return b"".join(out)


def _build_pdf(size):
    overhead = len(_pdf(0, b""))
    filler_len = max(0, size - overhead)
    # The filler's length is written in the file, so its digits change the size: settle in a couple of rounds.
    for _ in range(3):
        doc_len = len(_pdf(filler_len, b"\0" * filler_len))
        filler_len = max(0, filler_len + size - doc_len)
    return _pdf(filler_len, os.urandom(filler_len))


def _stamp_pdf(base, file_id):
    # The /ID placeholder has a fixed length, so replacing it keeps every offset in the xref table right.
    # The /ID is in the trailer, at the end of the file: search from there.
    stamp = file_id.encode()[:32].ljust(32, b"0")
    return base.rfind(_PDF_ID), b"<%s> <%s>" % (stamp, stamp)


# ---------------------------------------------------------------------------------------------------- PNG

_PNG_ID_KEY = b"loadtest-id"
_PNG_WIDTH = 1024


def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png_id_chunk(file_id):
    return _chunk(b"tEXt", _PNG_ID_KEY + b"\0" + file_id.encode()[:32].ljust(32, b"0"))


def _build_png(size):
    row = 1 + _PNG_WIDTH * 3  # filter byte + RGB pixels
    signature = b"\x89PNG\r\n\x1a\n"
    fixed = len(signature) + 25 + len(_png_id_chunk("")) + 12 + 12  # IHDR, id, IDAT and IEND framing
    height = 1
    while True:  # zlib's stored blocks add 5 bytes per 64 KB; find the tallest image that fits
        raw_len = (height + 1) * row
        if fixed + raw_len + 5 * (raw_len // 65535 + 1) + 6 + 12 > size:  # +12: room for the padding chunk
            break
        height += 1
    noise = os.urandom(height * (row - 1))
    raw = b"".join(b"\0" + noise[i * (row - 1):(i + 1) * (row - 1)] for i in range(height))
    ihdr = _chunk(b"IHDR", struct.pack(">IIBBBBB", _PNG_WIDTH, height, 8, 2, 0, 0, 0))
    idat = _chunk(b"IDAT", zlib.compress(raw, 0))
    head = signature + ihdr + _png_id_chunk("")
    end = _chunk(b"IEND", b"")
    pad = size - len(head) - len(idat) - len(end) - 12
    # A private, ancillary chunk ("rlTp") that viewers skip, to reach the exact size.
    padding = _chunk(b"rlTp", os.urandom(pad)) if pad >= 0 else b""
    return head + idat + padding + end


def _stamp_png(base, file_id):
    return 8 + 25, _png_id_chunk(file_id)  # after the signature and IHDR; the id is padded, so same length


# ---------------------------------------------------------------------------------------------------- bin

def _build_bin(size):
    return os.urandom(size)


def _stamp_bin(base, file_id):
    return 0, file_id.encode()[:len(base)]


KINDS = {
    "stl": (_build_stl, _stamp_stl),
    "pdf": (_build_pdf, _stamp_pdf),
    "png": (_build_png, _stamp_png),
    "bin": (_build_bin, _stamp_bin),
}


def prepare(kind, size_mb):
    """Build the base file for this kind and size, if not built yet (call before users start)."""
    if kind not in KINDS:
        raise ValueError(f"unknown file kind {kind!r}; known: {', '.join(KINDS)}")
    key = (kind, size_bytes(size_mb))
    if key not in _built:
        _built[key] = KINDS[kind][0](key[1])
    return _built[key]


class FileBody:
    """One upload's file: the shared base file with this upload's stamp, read in pieces as it is sent.

    It holds no copy of the file. requests sends it with Content-Length (it has a length), in pieces of a few KB,
    so an upload in flight only adds those pieces to memory, whatever the file size.
    """

    def __init__(self, base, offset, stamp):
        if offset < 0 or offset + len(stamp) > len(base):
            raise ValueError("the stamp doesn't fit in the file")
        self._base, self._offset, self._stamp, self._position = memoryview(base), offset, stamp, 0

    def __len__(self):
        return len(self._base)

    def tell(self):
        return self._position

    def seek(self, position, whence=0):
        start = {0: 0, 1: self._position, 2: len(self)}[whence]
        self._position = min(max(0, start + position), len(self))
        return self._position

    def read(self, size=-1):
        start = self._position
        end = len(self) if size is None or size < 0 else min(len(self), start + size)
        self._position = end
        piece = bytearray(self._base[start:end])
        # Put in the part of the stamp that falls in this piece.
        low, high = max(start, self._offset), min(end, self._offset + len(self._stamp))
        if low < high:
            piece[low - start:high - start] = self._stamp[low - self._offset:high - self._offset]
        return bytes(piece)


def file_body(kind, size_mb):
    """One file to upload, with a unique id stamped in, as a FileBody (built now if Start didn't)."""
    base = prepare(kind, size_mb)
    return FileBody(base, *KINDS[kind][1](base, uuid.uuid4().hex))


def file_bytes(kind, size_mb):
    """The same as bytes (a full copy: for checks, not for uploads)."""
    return file_body(kind, size_mb).read()


def clear():
    _built.clear()
