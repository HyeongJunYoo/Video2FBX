"""Launch the native desktop app with the project Python environment."""
import sys
import os
from pathlib import Path
import traceback


def report_error(error_type, error, tb):
    details = ''.join(traceback.format_exception(error_type, error, tb))
    folder = Path(os.environ.get('MOCAP_DATA_DIR', str(Path(__file__).resolve().parent / 'output'))) / 'desktop'
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'app-error.log').write_text(details, encoding='utf-8')
    except OSError:
        pass
    if sys.stderr is not None:
        sys.stderr.write(details)
    # pythonw has no console, so startup errors must still be visible.
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None,
            f"Video2FBX couldn't start.\n{error}\n\n"
            'Run the launcher again to check the app setup.\n'
            f'Error log: {folder / "app-error.log"}', 'Video2FBX', 0x10)

if __name__ == '__main__':
    sys.excepthook = report_error
    from mocap.desktop import main
    sys.exit(main())
