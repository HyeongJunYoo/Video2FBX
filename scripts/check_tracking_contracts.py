"""No-model checks for missing intervals, source changes and legacy partial-job migration."""
from pathlib import Path
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
from PySide6.QtWidgets import QApplication
from mocap.desktop import MocapWindow
from mocap.history import content_hash, read_record, source_identity, write_json
from mocap.person_tracking import select_candidate, valid_intervals, validate_target
from mocap.tracking_geometry import box_iou, mask_bbox


def main():
    folder=ROOT/'output/tracking-contract-check';folder.mkdir(parents=True,exist_ok=True)
    root=Path(tempfile.mkdtemp(prefix='case-',dir=folder));job=root/'geometry';job.mkdir()
    source=ROOT/'samples/prototype.mp4';identity=source_identity(source);identity['sha256']=content_hash(source)
    write_json(job/'source.json',identity)
    write_json(job/'person-candidates.json',dict(source_sha256=identity['sha256'],frame_index=45,timestamp=1.5,
        video_start_time=0.,width=700,height=760,source_fps=30.,candidates=[{'bbox':[10,20,200,700]}]))
    target=select_candidate(job,0)
    np.savez_compressed(job/'person-tracking.npz',source_indices=np.arange(45,52),timestamps=np.arange(7)/30+1.5,
        boxes=np.tile([10,20,200,700],(7,1)),states=np.array(['observed','observed','missing','observed','observed','uncertain','observed']))
    write_json(job/'person-tracking.json',dict(target_id=target['target_id'],status='needs_review',
        data_sha256=content_hash(job/'person-tracking.npz')))
    ranges=valid_intervals(job)
    assert [(r['start'],r['end']) for r in ranges]==[(45,47),(48,50)]
    assert np.isclose(box_iou([0,0,10,10],[5,5,15,15]),1/7)
    mask=np.zeros((8,10),np.uint8);mask[2:5,3:7]=1
    assert np.array_equal(mask_bbox(mask),[3,2,7,5]) and mask_bbox(np.zeros_like(mask)) is None
    changed=target.copy();changed['bbox']=[0,0,1,1];write_json(job/'person-target.json',changed)
    try:validate_target(job)
    except ValueError:pass
    else:raise AssertionError('Changed selection was accepted')

    app=QApplication([]);window=MocapWindow(root/'library',restore_selection=False)
    try:
        old=root/'library/legacy-partial';old.mkdir();(old/'gem').mkdir()
        window.history.register(old,source=source)
        write_json(old/'source.json',identity)
        (old/'gem/input.npz').write_bytes(b'old untracked GEM input')
        window.history.update(old,state='failed',stage='gem_features')
        window.select_job(old)
        launches=[];window._prepare_source_range=lambda:launches.append(window.job)
        window.retry_job()
        assert window.job!=old and launches==[window.job]
        assert read_record(window.job)['reanalyzed_from']==str(old)
        assert (old/'gem/input.npz').read_bytes()==b'old untracked GEM input'
    finally:window.close()
    write_json(folder/'verification.json',dict(passed=True,checks=['gap-safe intervals','coordinate geometry',
        'target change rejected','legacy partial features preserved in separate job']))
    print('TRACKING_CONTRACTS_PASS')


if __name__=='__main__':main()
