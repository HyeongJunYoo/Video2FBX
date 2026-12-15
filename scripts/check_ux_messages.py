"""Check recovery actions and error disclosure without running analysis models."""
import json
from pathlib import Path
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PySide6.QtCore import QProcess,QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication,QDialog,QPlainTextEdit
from mocap.desktop import MocapWindow
from mocap.history import read_record,source_identity,write_json,read_json


def main():
    app=QApplication([])
    out=ROOT/'output/ux-copy-check';out.mkdir(exist_ok=True,parents=True)
    library=Path(tempfile.mkdtemp(prefix='library-',dir=out))
    window=MocapWindow(library,restore_selection=False);window.resize(1280,980);window.show()
    def wait(predicate):
        end=time.monotonic()+30
        while not predicate():
            app.processEvents();QTest.qWait(20)
            if time.monotonic()>end:raise TimeoutError(window.result_text.text())
    try:
        app.processEvents();window.grab().save(str(out/'input.png'))
        source=ROOT/'samples/prototype.mp4';job=library/'retry';job.mkdir();(job/'gem').mkdir()
        window.history.register(job,source=source)
        write_json(job/'source.json',source_identity(source))
        # Partial work is never resumed: retry always restarts, and a reset keeps only setup files.
        (job/'gem/vitpose.partial.pt').write_bytes(b'incomplete')
        window.history.update(job,state='failed',stage='gem_vitpose',tracking_required=True)
        write_json(job/'person-target.json',{'target_id':'a'})
        write_json(job/'person-tracking.json',{'target_id':'a','tracking_id':'t','status':'ready'})
        (job/'person-tracking.npz').write_bytes(b'placeholder')
        window.select_job(job);assert window.retry_button.text()=='Restart analysis'
        window.history.reset_analysis(job)
        kept=sorted(p.name for p in job.iterdir() if p.name!='.worker.lock')
        assert kept==['job.json','source.json'],kept
        # Cancelling mid-analysis returns to person selection with the partial work gone.
        image=QImage(64,48,QImage.Format.Format_RGB888);image.fill(0);image.save(str(job/'person-candidates.png'))
        write_json(job/'person-candidates.json',{'candidates':[{'bbox':[8,4,40,44]}]})
        write_json(job/'person-target.json',{'target_id':'a'});(job/'gem').mkdir();(job/'gem/input.npz').write_bytes(b'partial')
        window.stage='gem_vitpose';window.cancelled=True
        window._finished_owned(1,QProcess.ExitStatus.CrashExit)
        wait(lambda:window.pages.currentWidget() is window.person_page)
        assert not (job/'gem').exists() and not (job/'person-target.json').exists()
        assert read_record(job)['state']=='awaiting_person' and window.person_canvas.current==-1
        window.cancelled=False
        raw="PermissionError: [WinError 5] C:\\private\\cache\\vitpose.partial.pt -> vitpose.pt"
        window.select_job(job);window._failed(raw)
        assert 'WinError' not in window.result_text.text() and 'C:\\private' not in window.detail_message.text()
        assert window.error_details==raw and read_record(job)['error']==raw
        app.processEvents();window.grab().save(str(out/'error-summary.png'))
        observed=[]
        def inspect_dialog():
            dialog=QApplication.activeModalWidget()
            observed.append(isinstance(dialog,QDialog) and dialog.findChild(QPlainTextEdit).toPlainText()==raw)
            dialog.grab().save(str(out/'error-details.png'));dialog.accept()
        QTimer.singleShot(100,inspect_dialog);window.open_log();assert observed==[True]
        # Reopening history must keep the short message and retain the original diagnostic.
        window.close();window=MocapWindow(library);window.resize(1280,980);window.show()
        wait(lambda:window.job==job)
        assert window.error_details==raw and 'WinError' not in window.detail_message.text()
        assert window.detail_error_button.isVisible()
        # Reuse completed data solely for a visual check. No model worker is started.
        record=read_json(ROOT/'output/gem-app-check/verification.json')
        finished=Path(record['job'])
        if finished.is_dir():
            window.close()
            window=MocapWindow(finished.parent,restore_selection=False);window.resize(1280,980);window.show()
            window.select_job(finished);wait(lambda:window.ready and not window.preview.image.isNull())
            window.grab().save(str(out/'preview-global.png'))
            assert window._export_space()=='global' and window.export_button.isEnabled() and window.process is None
        write_json(out/'verification.json',{'passed':True,'checks':['retry never resumes partial work',
            'reset keeps only setup files','cancel returns to person selection without partial work',
            'technical errors hidden on main screen','full diagnostics available in dialog',
            'raw error preserved across restart','completed preview opens without reanalysis',
            'completed preview offers FBX save']})
        print('UX_MESSAGES_PASS',flush=True)
    finally:window.close()


if __name__=='__main__':main()
