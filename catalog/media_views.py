"""Serves uploaded media with HTTP Range support (local / DEBUG only).

Django's built-in static serve always sends the whole file. Browsers play
videos with Range requests (they jump to the part they need), so without
this a large product video can sit at 0:00 until it is fully downloaded.
"""
import mimetypes
import os
import re

from django.http import Http404, HttpResponse, StreamingHttpResponse
from django.utils._os import safe_join
from django.views.static import serve

RANGE_RE = re.compile(r'bytes=(\d*)-(\d*)$')
CHUNK = 512 * 1024


def _chunks(path, start, length):
    with open(path, 'rb') as fh:
        fh.seek(start)
        left = length
        while left > 0:
            data = fh.read(min(CHUNK, left))
            if not data:
                break
            left -= len(data)
            yield data


def serve_media(request, path, document_root=None):
    range_header = request.headers.get('Range', '')
    match = RANGE_RE.match(range_header.strip())
    if not match:
        response = serve(request, path, document_root=document_root)
        response['Accept-Ranges'] = 'bytes'
        return response

    try:
        full_path = safe_join(document_root, path)
    except Exception:
        raise Http404('Not found')
    if not os.path.isfile(full_path):
        raise Http404('Not found')

    size = os.path.getsize(full_path)
    first, last = match.groups()
    if first == '':  # "bytes=-500" -> last 500 bytes
        start = max(0, size - int(last or 0))
        end = size - 1
    else:
        start = int(first)
        end = min(int(last), size - 1) if last else size - 1
    if start >= size or start > end:
        response = HttpResponse(status=416)
        response['Content-Range'] = f'bytes */{size}'
        return response

    length = end - start + 1
    content_type = mimetypes.guess_type(full_path)[0] or 'application/octet-stream'
    response = StreamingHttpResponse(_chunks(full_path, start, length), status=206, content_type=content_type)
    response['Content-Length'] = str(length)
    response['Content-Range'] = f'bytes {start}-{end}/{size}'
    response['Accept-Ranges'] = 'bytes'
    return response


__all__ = ["serve_media"]
