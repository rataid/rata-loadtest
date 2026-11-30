"""common/files.py: the test files are valid files of their kind, of the size asked for, and never the same twice."""

import re
import struct
import zlib

import pytest

from common import files

MB = 1024 * 1024
# Below these sizes a file can't be made that small: it is then the smallest valid file of its kind.
SMALLEST = {"stl": 134, "pdf": 700, "png": 3300, "bin": 1}


def is_valid(kind, data):
    if kind == "stl":
        # Binary STL: 80-byte header, triangle count, 50 bytes per triangle.
        return len(data) == 84 + 50 * struct.unpack("<I", data[80:84])[0]
    if kind == "pdf":
        # Header, end marker, and every offset in the xref table points at its object.
        xref = int(re.search(rb"startxref\n(\d+)", data).group(1))
        offsets = [int(offset) for offset in re.findall(rb"(\d{10}) 00000 n ", data)]
        return (data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF") and data[xref:].startswith(b"xref")
                and all(data[offset:].startswith(b"%d 0 obj" % (number + 1)) for number, offset in enumerate(offsets)))
    if kind == "png":
        # Every chunk's CRC is right, and the pixels decompress to width x height.
        position, pixels, width, height = 8, b"", 0, 0
        while position < len(data):
            length, tag = struct.unpack(">I", data[position:position + 4])[0], data[position + 4:position + 8]
            chunk = data[position + 8:position + 8 + length]
            crc = struct.unpack(">I", data[position + 8 + length:position + 12 + length])[0]
            if zlib.crc32(tag + chunk) & 0xFFFFFFFF != crc:
                return False
            if tag == b"IHDR":
                width, height = struct.unpack(">II", chunk[:8])
            pixels += chunk if tag == b"IDAT" else b""
            position += 12 + length
        return position == len(data) and len(zlib.decompress(pixels)) == height * (1 + width * 3)
    return True


@pytest.mark.parametrize("kind", ["stl", "pdf", "png", "bin"])
@pytest.mark.parametrize("size_mb", [0.000001, 0.0001, 0.001, 0.004, 0.01, 0.0625, 0.2, 65535 * 3 / MB, 1 / 3, 1.0, 2.5])
def test_file(kind, size_mb):
    files.clear()
    wanted = files.size_bytes(size_mb)
    one, two = files.file_bytes(kind, size_mb), files.file_bytes(kind, size_mb)

    assert is_valid(kind, one) and is_valid(kind, two)
    assert len(one) == len(two)          # the unique id doesn't change the size
    assert one != two                    # two uploads are never the same bytes
    if wanted >= SMALLEST[kind]:
        slack = 50 if kind == "stl" else 1   # an STL grows by whole triangles of 50 bytes
        assert 0 <= wanted - len(one) < slack


def test_stl_has_its_id_in_the_header():
    one, two = files.file_bytes("stl", 0.01), files.file_bytes("stl", 0.01)
    assert one[:80].startswith(b"Rata load test ") and one[:80] != two[:80] and one[80:] == two[80:]


def test_built_once_per_kind_and_size():
    files.clear()
    assert files.prepare("stl", 0.01) is files.prepare("stl", 0.01)
    assert files.prepare("stl", 0.01) is not files.prepare("stl", 0.02)
    files.clear()
    assert files._built == {}


def test_unknown_kind():
    with pytest.raises(ValueError, match="unknown file kind 'docx'"):
        files.prepare("docx", 1)


def read_in_pieces(body, size):
    pieces = []
    while piece := body.read(size):
        pieces.append(piece)
    return b"".join(pieces)


@pytest.mark.parametrize("kind", ["stl", "pdf", "png", "bin"])
@pytest.mark.parametrize("piece", [1, 7, 79, 80, 81, 16384, 10 ** 9])
def test_read_in_pieces_gives_the_same_file(kind, piece):
    # The stamp can fall across two pieces; the file must come out the same however it is read.
    body = files.file_body(kind, 0.01)
    whole = body.read()
    body.seek(0)
    assert read_in_pieces(body, piece) == whole and is_valid(kind, whole)
    assert body.read(10) == b"" and body.tell() == len(body) == len(whole)


def test_an_upload_shares_the_built_file_instead_of_copying_it():
    files.clear()
    body = files.file_body("stl", 0.01)
    assert body._base.obj is files.prepare("stl", 0.01)


def test_seek_and_tell():
    body = files.FileBody(b"abcdefghij", 2, b"XY")
    assert body.read(3) == b"abX" and body.tell() == 3
    assert body.seek(-2, 2) == 8 and body.read() == b"ij"
    assert body.seek(1) == 1 and body.read(3) == b"bXY"
    assert body.seek(-100, 1) == 0 and body.seek(100) == 10


def test_a_stamp_that_does_not_fit_is_refused():
    with pytest.raises(ValueError):
        files.FileBody(b"abc", 2, b"XY")


def test_requests_sends_it_with_its_length():
    # A presigned PUT needs Content-Length: a body sent in chunks (Transfer-Encoding: chunked) is refused by storage.
    import requests

    body = files.file_body("stl", 0.01)
    sent = requests.Request("PUT", "http://127.0.0.1:9/x", data=body).prepare()
    assert sent.headers["Content-Length"] == str(len(body)) and "Transfer-Encoding" not in sent.headers
