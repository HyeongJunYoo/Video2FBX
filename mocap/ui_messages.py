"""Short action-oriented error summaries; technical details stay available separately."""
import re


def error_summary(message, stage=None):
    message = str(message)
    lower = message.lower()
    if 'another process is working on this job' in lower or 'job_busy' in lower:
        return 'This analysis is running in another window or program. Try again when it finishes.'
    if 'cuda out of memory' in lower:
        return 'The GPU ran out of memory. Close other GPU programs and try again.'
    # Korean OS messages stay listed: Windows reports these in the system language.
    if any(term in lower for term in ('winerror 5', 'winerror 32', 'winerror 33', 'permissionerror', 'access is denied',
                                      '액세스가 거부', 'windows error')):
        if "couldn't save the analysis result" in lower:
            return "Couldn't save the analysis result. Try again in a moment."
        return "Couldn't access a file. Check which program is using it and try again in a moment."
    if any(term in lower for term in ('no space left', 'not enough space on the disk', '디스크 공간')):
        return 'The disk is full. Free up some space and try again.'
    if 'no person detected' in lower:
        return 'No person found. Choose a frame or video where the person is clearly visible.'
    if 'need at least two decoded frames' in lower:
        return 'The video is too short. Choose a video with at least two frames.'
    if any(term in lower for term in ('setup-gem', 'setup-tracking', 'nvidia cuda', 'cuda environment', 'cuda gpu')):
        return 'The analysis environment is unavailable. Check the setup in Error details.'
    # Our own validation messages are short sentences; pass them through unless they carry raw paths,
    # tracebacks, signed URLs or serialized diagnostic records.
    # ponytail: shape heuristic (capitalised, ends with a period); a UserError class if library errors leak through.
    technical = bool(re.search(r'[A-Za-z]:[\\/]|https?://|Traceback|File "|\{["\']|\.py[,":]|\b(?:ValueError|OSError|RuntimeError)\b', message))
    text = message.strip()
    if not technical and len(text) <= 240 and text[:1].isupper() and text.endswith('.'):
        return text
    if stage == 'download':
        return "Couldn't load the video. Check that the link is right and the video is public, then try again."
    if stage in ('fbx', 'gem_rig'):
        return "Couldn't save the animation. Check the folder and free space, then try again."
    if stage == 'gem_postprocess':
        return "GEM-X refinement didn't finish. The unrefined result is still usable. See Error details and try again."
    return "The job didn't finish. See Error details and try again."
