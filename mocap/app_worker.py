"""Isolated desktop jobs. stdout contains prefixed JSON events plus diagnostic logs."""
import argparse
import json
from pathlib import Path
import sys
import traceback
from .events import EVENT_PREFIX, event
from .history import (content_hash, has_analysis, read_json, read_record, source_identity,
                      validate_source, write_json)

ROOT = Path(__file__).resolve().parents[1]
def inspect(job):
    import av
    identity = validate_source(job)
    if not identity.get('sha256'):
        identity['sha256'] = content_hash(identity['path'])
        validate_source(job)
        write_json(job / 'source.json', identity)
    metadata = read_json(job / 'inference.json')
    if 'width' not in metadata or 'height' not in metadata:
        with av.open(identity['path']) as container:
            frame = next(container.decode(video=0))
            metadata.update(width=frame.width, height=frame.height, source_start_time=float(frame.time or 0))
        write_json(job / 'inference.json', metadata)
    validate_source(job)
    event('complete', stage='inspect')


def relink(job, video):
    record = read_record(job)
    original = read_json(job / 'source.json')
    current = source_identity(video)
    if video.suffix.lower() != '.mp4':
        raise ValueError('Choose the source MP4 file.')
    current['sha256'] = content_hash(video)
    if has_analysis(record):
        expected = original.get('sha256')
        if not expected:
            try:
                validate_source(job)
                expected = content_hash(original['path'])
                validate_source(job)
            except ValueError:
                pass
        if not expected:
            raise ValueError("The old record has no file fingerprint, so the match can't be verified. Add it as a new video and analyze it.")
        if current['sha256'] != expected:
            raise ValueError('This file is different from the analyzed source video. Add it as a new video and analyze it.')
    if any(source_identity(video)[key] != current[key] for key in ('path', 'size', 'mtime_ns')):
        raise ValueError('The video changed while it was being reconnected. Try again.')
    write_json(job / 'source.json', current)
    event('complete', stage='relink')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    download = commands.add_parser('download')
    download.add_argument('url')
    download.add_argument('job', type=Path)
    inspection = commands.add_parser('inspect')
    inspection.add_argument('job', type=Path)
    linking = commands.add_parser('relink')
    linking.add_argument('job', type=Path)
    linking.add_argument('video', type=Path)
    indexing = commands.add_parser('index')
    indexing.add_argument('job', type=Path)
    indexing.add_argument('video', type=Path)
    args = parser.parse_args()
    def execute():
        try:
            if args.command == 'download':
                from .download import download_video
                download_video(args.url, args.job.resolve(), event)
            elif args.command == 'inspect':
                inspect(args.job.resolve())
            elif args.command == 'relink':
                relink(args.job.resolve(), args.video.resolve())
            elif args.command == 'index':
                from .video_range import index_video
                index_video(args.video.resolve(), args.job.resolve(), event)
                event('complete', stage='video_index')
        except Exception as error:
            traceback.print_exc()
            event('error', message=str(error))
            return 1
        return 0
    from .worker_runtime import run_worker
    return run_worker(args.job.resolve(), 'video_index' if args.command == 'index' else args.command, execute)


if __name__ == '__main__':
    sys.exit(main())
