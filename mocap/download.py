"""Fetch a single YouTube video or a direct MP4 URL into an isolated desktop job."""
import json
from pathlib import Path
import re
import shutil
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

YOUTUBE_HOSTS = {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com',
                 'youtu.be', 'www.youtu.be', 'youtube-nocookie.com', 'www.youtube-nocookie.com'}


def validate_url(value):
    """Return (canonical URL, kind), keeping signed direct-file query strings intact."""
    value = value.strip()
    if value.startswith(('www.youtube.com/', 'youtube.com/', 'youtu.be/')):
        value = 'https://' + value
    try:
        parts = urlsplit(value)
        if (parts.scheme.lower() not in ('http', 'https') or not parts.hostname
                or parts.username is not None or parts.password is not None
                or any(c.isspace() or ord(c) < 32 for c in value)):
            raise ValueError()
        _ = parts.port
    except ValueError:
        raise ValueError('Enter a video URL that starts with http or https.') from None
    if parts.hostname.lower() in YOUTUBE_HOSTS:
        path = parts.path.strip('/').split('/')
        if parts.hostname.lower() in ('youtu.be', 'www.youtu.be'):
            video_id = path[0]
        elif path[0] == 'watch':
            video_id = parse_qs(parts.query).get('v', [''])[0]
        elif path[0] in ('shorts', 'embed', 'live') and len(path) == 2:
            video_id = path[1]
        else:
            video_id = ''
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', video_id):
            raise ValueError("Enter a link to a single YouTube video. Channel and playlist links aren't supported.")
        # Strip playlist/start-time parameters: the app analyzes the complete selected video.
        return 'https://www.youtube.com/watch?v=' + video_id, 'youtube'
    return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path, parts.query, '')), 'direct'


def suggested_name(title):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title).strip(' .')[:90].rstrip(' .')
    if not name or Path(name).is_reserved():
        return 'video-motion'
    return name + '-motion'


class HttpRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def direct_download(url, target, emit):
    request = Request(url, headers={'User-Agent': 'MocapDesktop/1.0', 'Accept': 'video/mp4,video/*;q=0.9,*/*;q=0.5',
                                    'Accept-Encoding': 'identity'})
    opener = build_opener(HttpRedirects())
    try:
        with opener.open(request, timeout=20) as response:
            validate_url(response.url)
            if response.headers.get_content_type().startswith('text/'):
                raise ValueError('Got a web page instead of a video file. Enter a YouTube link or a direct MP4 URL.')
            size = response.headers.get('Content-Length', '')
            total = int(size) if size.isdecimal() else 0
            downloaded, last_event = 0, 0.0
            with target.open('wb') as output:
                while chunk := response.read(256 * 1024):
                    output.write(chunk)
                    downloaded += len(chunk)
                    if time.monotonic() - last_event > .15:
                        emit('download_progress', downloaded=downloaded, total=total)
                        last_event = time.monotonic()
            if total and downloaded != total:
                raise ValueError('The download was interrupted. Try again.')
            emit('download_progress', downloaded=downloaded, total=total)
            return unquote(Path(urlsplit(url).path).stem) or 'video'
    except HTTPError as error:
        if error.code in (401, 403):
            raise ValueError("Can't access the video. It may require a sign-in, or the link may have expired.") from error
        if error.code == 404:
            raise ValueError("Couldn't find a video at this address. Check the URL.") from error
        raise ValueError(f'The download server returned an error (HTTP {error.code}).') from error
    except (URLError, TimeoutError) as error:
        raise ValueError("Couldn't reach the video server. Check the address and your internet connection.") from error


def youtube_download(url, target, emit):
    import yt_dlp
    node = shutil.which('node')
    deno = shutil.which('deno')
    if not node and not deno:
        raise ValueError('To download YouTube videos, install Node.js 22 or later, or Deno, then reopen the app.')
    last_event = 0.0

    def progress(data):
        nonlocal last_event
        if data['status'] == 'downloading' and time.monotonic() - last_event > .15:
            emit('download_progress', downloaded=data.get('downloaded_bytes', 0),
                 total=data.get('total_bytes') or data.get('total_bytes_estimate') or 0)
            last_event = time.monotonic()
        elif data['status'] == 'finished':
            emit('status', text='Checking the downloaded video.')

    def single_video(info, *, incomplete=False):
        if info.get('is_live') or info.get('live_status') in ('is_live', 'is_upcoming'):
            return "Live and upcoming streams aren't supported. Choose a published video."
        return None

    options = {
        'quiet': True, 'noprogress': True, 'noplaylist': True, 'socket_timeout': 20,
        'retries': 2, 'extractor_retries': 2, 'windowsfilenames': True,
        'js_runtimes': {'node': {'path': node}} if node else {'deno': {'path': deno}},
        # A single video stream requires neither audio merging nor a separate FFmpeg process.
        'format': 'bestvideo[ext=mp4][protocol=https]/best[ext=mp4][protocol=https]/'
                  'bestvideo[ext=mp4][protocol=http]/best[ext=mp4][protocol=http]',
        'outtmpl': str(target), 'progress_hooks': [progress], 'match_filter': single_video,
        'overwrites': True, 'continuedl': False,
    }
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)
        if not info or info.get('_type') in ('playlist', 'multi_video'):
            raise ValueError('Enter a link to a single downloadable video.')
        rejection = single_video(info)
        if rejection:
            raise ValueError(rejection)
        if not target.is_file():
            raise ValueError("Couldn't finish downloading the YouTube video.")
        return info.get('title') or info.get('id') or 'youtube-video'
    except yt_dlp.utils.DownloadError as error:
        detail = str(error).lower()
        if any(word in detail for word in ('sign in', 'login', 'private', 'age', 'not a bot', 'members-only')):
            message = 'YouTube requires a sign-in or verification for this video. Save it as an MP4 file and open that instead.'
        elif 'unavailable' in detail or 'not available' in detail or 'removed' in detail:
            message = "This YouTube video isn't available. Check that it's public and not region-restricted."
        elif 'requested format' in detail:
            message = "Couldn't find a downloadable MP4 format for this YouTube video. Use an MP4 file instead."
        else:
            message = 'YouTube download failed. Check the link and your internet connection, then try again.'
        raise ValueError(message) from error


def download_video(value, job, emit):
    import av
    url, kind = validate_url(value)
    job.mkdir(parents=True, exist_ok=True)
    temporary = job / 'download.partial.mp4'
    video = job / 'download.mp4'
    emit('status', text='Getting YouTube video info.' if kind == 'youtube' else 'Connecting to the video server.')
    title = youtube_download(url, temporary, emit) if kind == 'youtube' else direct_download(url, temporary, emit)
    emit('status', text='Checking the downloaded video.')
    try:
        with av.open(str(temporary)) as container:
            if not container.streams.video or not {'mov', 'mp4'}.intersection(container.format.name.split(',')):
                raise ValueError("Couldn't get an MP4 video from this address. Check that the URL links directly to an MP4 file.")
            frames = container.decode(video=0)
            if next(frames, None) is None or next(frames, None) is None:
                raise ValueError('The video needs at least two frames.')
    except av.FFmpegError as error:
        raise ValueError("Couldn't read the downloaded file as a video. Check the YouTube link or direct MP4 URL.") from error
    temporary.replace(video)
    # Store the source address as data; filenames and output paths never come from the server.
    metadata = {'url': url, 'kind': kind, 'title': title, 'video': str(video.resolve()),
                'suggested_name': suggested_name(title)}
    (job / 'download.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
    emit('complete', stage='download')
    return video
