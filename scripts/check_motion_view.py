"""3D view contracts: front-facing default, hips-following camera, orbit and reset, saved-space mesh. Offscreen."""
import os
from pathlib import Path
import sys
import tempfile

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])
from mocap import theme
from mocap.motion_view import HIPS, LEFT_THIGH, RIGHT_THIGH, MotionView, low_poly, skinned
from mocap.preview import SIDES


def walker(frames=40):
    """Stick figure facing +Z (its left on +X), walking 2 m along +X."""
    joints = np.zeros((frames, 77, 3))
    left, right = SIDES['soma']
    for j in range(77):
        side = 1 if j in left else -1 if j in right else 0
        joints[:, j] = (.15 * side, 1.6 if 11 <= j <= 14 or 39 <= j <= 42 else .9 - .2 * (j in left or j in right), 0)
    joints[:, 1:8, 1] = np.linspace(1., 1.75, 7)  # spine to head
    joints[:, [71, 76], 1] = 0  # toes on the floor
    joints[:, :, 0] += np.linspace(0, 2, frames)[:, None]
    return joints


view = MotionView()
view.resize(800, 450)
motion = walker()
view.load({'global': motion, 'camera': motion - (0, 0, 4)}, (1280, 720))
area = theme.fit(view.rect(), 1280, 720)
screen, depth = view.project(motion[0], area)
assert (depth > 0).all()
assert screen[LEFT_THIGH, 0] > screen[RIGHT_THIGH, 0], 'default view must face the person: their left on our right'
assert screen[7, 1] < screen[HIPS, 1], 'head above hips'
for index in (0, 39):
    view.set_frame(index)
    hips = view.project(motion[index, HIPS], area)[0]
    assert abs(hips[0] - area.center().x()) < 1e-6, 'view follows the hips'
for space in ('global', 'camera'):
    view.set_space(space)
    image = view.grab().toImage()
    colours = {image.pixelColor(x, y).name() for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)}
    assert QColor(theme.LEFT).name() in colours and QColor(theme.RIGHT).name() in colours, space

yaw = view.yaw
QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=QPoint(300, 200))
QTest.mouseMove(view, QPoint(350, 200))
QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=QPoint(350, 200))
assert abs(view.yaw - (yaw - .5)) < 1e-6, view.yaw
QTest.mouseDClick(view, Qt.MouseButton.LeftButton, pos=QPoint(350, 200))
assert abs(view.yaw - yaw) < 1e-6 and view.distance == 3.3

# Saved spaces: a box skinned to the hips stands in for the SOMA mesh of an export's soma-rig.npz.
world = np.tile(np.eye(4), (len(motion), 78, 1, 1))
world[:, 1:, :3, 3] = motion
corners = np.array([(x, y, z) for x in (-.15, .15) for y in (-.25, .25) for z in (-.1, .1)]) + motion[0, HIPS]
box = np.array([(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1),
                (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)])
weights = np.zeros((8, 78))
weights[:, 1] = 1
points, merged, faces = low_poly(corners, box, weights)
assert len(points) == 8 and len(faces) == 12 and np.allclose(merged.sum(1), 1)
transforms = (world @ np.linalg.inv(world[0]))[..., :3, :]
assert np.allclose(skinned(points, merged, transforms[39]) - points, motion[39, HIPS] - motion[0, HIPS])
folder = Path(tempfile.mkdtemp(prefix='motion-view-'))
rig = dict(vertices=corners, faces=box, weights=weights, rest_world=world[0])
np.savez(folder / 'saved.npz', world=world, **rig)
view.load({'global': motion, 'camera': motion - (0, 0, 4)}, (1280, 720))
view.set_mesh('global', folder / 'saved.npz')
view.set_mesh('camera', folder / 'saved.npz')  # this rig's joints are 4 m from the camera-space motion
view.set_mesh('camera', folder / 'missing.npz')
assert set(view.meshes) == {'global'}
view.set_space('global')
image = view.grab().toImage()
colours = {image.pixelColor(x, y).name() for x in range(0, image.width(), 2) for y in range(0, image.height(), 2)}
assert colours & {shade.name() for shade in view.shades}, 'saved space draws the mesh'
assert QColor(theme.LEFT).name() not in colours, 'mesh replaces the skeleton'

view.load({}, (16, 9))  # results analysed before the 3D preview existed
view.grab()
print('MOTION_VIEW_PASS')
