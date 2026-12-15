"""3D view of the analysed motion in either export space: the joints the FBX will carry, and its mesh once saved."""
import math
import zipfile

import numpy as np
from PySide6.QtCore import QLineF, QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from . import theme
from .preview import SIDES, SOMA_LINKS, side_color

HIPS, LEFT_THIGH, RIGHT_THIGH = 0, 67, 72  # SOMA preview indices (rig joint - 1)
JOINTS = sorted({index for pair in SOMA_LINKS for index in pair})
NEAR, GRID, REACH = .05, .5, 3.  # near plane, grid step and grid half-size in metres
UP = np.array([0., 1., 0.])
MESH_CELL = .035  # metres; ~4.9k of SOMA's 36k triangles
MESH_RGB = (.95, .44, .15)  # the FBX's GEM orange
MESH_SHADES = 24


def low_poly(vertices, faces, weights, cell=MESH_CELL):
    """Merge vertices sharing a grid cell and main bone; average positions and weights, keep face winding.

    ponytail: vertex clustering, so fingers blur into mitts; a real decimator only if the preview needs hands.
    """
    key = np.c_[np.floor(vertices / cell).astype(np.int64), weights.argmax(1)]
    cluster = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    count = np.bincount(cluster)
    points = np.stack([np.bincount(cluster, vertices[:, a]) for a in range(3)], 1) / count[:, None]
    skin = np.stack([np.bincount(cluster, weights[:, j], len(count)) for j in range(weights.shape[1])], 1)
    tri = cluster[faces]
    tri = tri[(tri[:, 0] != tri[:, 1]) & (tri[:, 1] != tri[:, 2]) & (tri[:, 0] != tri[:, 2])]
    first = np.unique(np.sort(tri, 1), axis=0, return_index=True)[1]
    return points, skin / skin.sum(1, keepdims=True), tri[np.sort(first)]


def skinned(points, weights, transforms):
    """Linear blend skinning; `transforms` are one frame's (joints, 3, 4) world @ inverse bind."""
    blended = (weights @ transforms.reshape(len(transforms), 12)).reshape(-1, 3, 4)
    return np.einsum('kab,kb->ka', blended[..., :3], points) + blended[..., 3]


def load_mesh(path, motion):
    """Low-poly SOMA skin from an export's soma-rig.npz, or None when missing or from another analysis."""
    try:
        with np.load(path, allow_pickle=False) as rig:
            world = rig['world']
            # Rig joint 0 is the dummy Root; the rest must be the joints this preview shows.
            if world.shape[0] != len(motion) or np.abs(world[:, 1:, :3, 3] - motion).max() > 1e-3:
                return None
            transforms = (world @ np.linalg.inv(rig['rest_world']))[..., :3, :].astype(np.float32)
            return (*low_poly(rig['vertices'].astype(np.float64), rig['faces'], rig['weights'].astype(np.float64)),
                    transforms)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None


class MotionView(QWidget):
    """Drag to orbit, scroll to zoom, double-click to reset. The view follows the hips over a floor grid.

    ponytail: QPainter only, no OpenGL: a stick figure, or a flat-shaded low-poly mesh for saved spaces.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(480, 280)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip('Drag to orbit · scroll to zoom · double-click to reset the view')
        self.motions, self.floors, self.space, self.index, self.size = {}, {}, 'global', 0, (16, 9)
        self.meshes = {}
        self.shades = [QColor.fromRgbF(*(c * level for c in MESH_RGB)) for level in np.linspace(.3, 1, MESH_SHADES)]
        self.yaw, self.pitch, self.distance = 0., .2, 3.3
        self._drag = None

    def load(self, motions, size):
        """`motions` maps 'global'/'camera' to (frames, 77, 3) Y-up metres; empty for results without 3D."""
        self.motions, self.size, self.index, self.meshes = motions, size, 0, {}
        self.floors = {space: float(motion[..., 1].min()) for space, motion in motions.items()}
        self.reset_view()

    def set_mesh(self, space, path):
        """Show the saved FBX's mesh for `space` when its rig matches this motion; otherwise the skeleton."""
        mesh = load_mesh(path, self.motions[space]) if space in self.motions else None
        if mesh is None:
            self.meshes.pop(space, None)
        else:
            self.meshes[space] = mesh
        self.update()

    def set_space(self, space):
        self.space = space
        self.reset_view()

    def set_frame(self, index):
        self.index = index
        self.update()

    def reset_view(self):
        """Three-quarter front view of the first frame."""
        self.pitch, self.distance = .2, 3.3
        motion = self.motions.get(self.space)
        if motion is not None:
            forward = np.cross(motion[0, LEFT_THIGH] - motion[0, RIGHT_THIGH], UP)
            self.yaw = math.atan2(forward[0], forward[2]) + .6
        self.update()

    def camera(self):
        """Eye position and the rows of the world-to-view rotation (right, up, forward)."""
        hips = self.motions[self.space][self.index, HIPS]
        target = np.array([hips[0], self.floors[self.space] + .9, hips[2]])
        offset = np.array([math.sin(self.yaw) * math.cos(self.pitch), math.sin(self.pitch),
                           math.cos(self.yaw) * math.cos(self.pitch)])
        right = np.cross(-offset, UP)
        right /= np.linalg.norm(right)
        return target + self.distance * offset, np.stack([right, np.cross(right, -offset), -offset])

    def project(self, points, area):
        """World points to screen (x, y) and view depth; depth <= NEAR is behind the eye."""
        eye, basis = self.camera()
        view = (np.asarray(points, dtype=np.float64) - eye) @ basis.T
        depth = np.maximum(view[..., 2], 1e-9)
        focal = area.height() * 1.1
        screen = np.stack([area.center().x() + focal * view[..., 0] / depth,
                           area.center().y() - focal * view[..., 1] / depth], axis=-1)
        return screen, view[..., 2]

    def lines(self, starts, ends, area):
        """Segments clipped to the near plane, as QLineF."""
        eye, basis = self.camera()
        a, b = (np.asarray(starts, dtype=np.float64) - eye) @ basis.T, (np.asarray(ends, dtype=np.float64) - eye) @ basis.T
        keep = (a[:, 2] > NEAR) | (b[:, 2] > NEAR)
        a, b = a[keep], b[keep]
        t = ((NEAR - a[:, 2]) / (b[:, 2] - a[:, 2] + 1e-12))[:, None]
        a, b = np.where(a[:, 2:] < NEAR, a + (b - a) * t, a), np.where(b[:, 2:] < NEAR, a + (b - a) * t, b)
        focal = area.height() * 1.1
        to_screen = lambda v: np.stack([area.center().x() + focal * v[:, 0] / v[:, 2],
                                        area.center().y() - focal * v[:, 1] / v[:, 2]], axis=-1)
        return [QLineF(*p, *q) for p, q in zip(to_screen(a).tolist(), to_screen(b).tolist())]

    def paintEvent(self, event):
        painter = QPainter(self)
        area = theme.fit(self.rect(), *self.size)
        theme.card(painter, area)
        painter.fillRect(area, QColor('#18181b'))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.space not in self.motions:
            painter.setPen(QColor(theme.TEXT_3))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, 'Analyze again to see the 3D view.')
            return
        motion, floor = self.motions[self.space], self.floors[self.space]
        self.index = min(self.index, len(motion) - 1)
        hips = motion[self.index, HIPS]
        # Floor grid snapped to world metres, so it slides past as the person travels.
        cx, cz = (round(v / GRID) * GRID for v in (hips[0], hips[2]))
        steps = np.arange(-REACH, REACH + 1e-6, GRID)
        starts = [(cx + s, floor, cz - REACH) for s in steps] + [(cx - REACH, floor, cz + s) for s in steps]
        ends = [(cx + s, floor, cz + REACH) for s in steps] + [(cx + REACH, floor, cz + s) for s in steps]
        painter.setPen(QPen(theme.color(theme.TEXT, 28), 1))
        painter.drawLines(self.lines(starts, ends, area))
        if self.space == 'camera':  # where the camera stood: the origin, looking down -Z
            corners = [(x, y, -.3) for x, y in ((-.2, -.12), (.2, -.12), (.2, .12), (-.2, .12))]
            painter.setPen(QPen(theme.color(theme.TEXT_2, 160), 1.2))
            painter.drawLines(self.lines([(0, 0, 0)] * 4 + corners, corners + corners[1:] + corners[:1], area))
        # Hip path on the floor: travelled part in the accent, the rest faint.
        path = np.column_stack((motion[:, HIPS, 0], np.full(len(motion), floor), motion[:, HIPS, 2]))
        step = max(1, len(path) // 600)  # ponytail: thin long clips; per-frame segments past ~600 cost paint time
        path = path[::step]
        split = self.index // step + 1
        for segment, colour in ((path[split - 1:], theme.color(theme.TEXT_3, 200)), (path[:split + 1], theme.color(theme.ACCENT, 220))):
            if len(segment) > 1:
                painter.setPen(QPen(colour, 2))
                painter.drawLines(self.lines(segment[:-1], segment[1:], area))
        # Contact shadow under the hips.
        ring = [(hips[0] + .3 * math.cos(a), floor, hips[2] + .3 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 24)]
        shadow, depth = self.project(ring, area)
        if (depth > NEAR).all():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 110))
            painter.drawPolygon(QPolygonF([QPointF(*p) for p in shadow.tolist()]))
        if self.space in self.meshes:
            self.draw_mesh(painter, area)
        else:
            self.draw_skeleton(painter, motion, area)
        painter.setPen(QColor(theme.TEXT_2))
        painter.drawText(area.adjusted(14, 0, 0, -10), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom,
                         f"{self.space.title()} · {'saved FBX mesh' if self.space in self.meshes else 'skeleton'} · grid {GRID:g} m")

    def draw_skeleton(self, painter, motion, area):
        # Bones far to near, with the same side colours as the video overlay.
        screen, depth = self.project(motion[self.index], area)
        halo, bone = QPen(QColor(0, 0, 0, 170), 5), QPen(QColor(theme.TEXT), 2.5)
        halo.setCapStyle(Qt.PenCapStyle.RoundCap)
        bone.setCapStyle(Qt.PenCapStyle.RoundCap)
        for a, b in sorted(SOMA_LINKS, key=lambda link: -depth[list(link)].mean()):
            if min(depth[a], depth[b]) <= NEAR:
                continue
            line = QLineF(*screen[a], *screen[b])
            painter.setPen(halo)
            painter.drawLine(line)
            bone.setColor(QColor(side_color(a, b, SIDES['soma'])))
            painter.setPen(bone)
            painter.drawLine(line)
        left, right = SIDES['soma']
        painter.setBrush(QColor(theme.VIEW))
        for i in JOINTS:
            if depth[i] > NEAR:
                painter.setPen(QPen(QColor(theme.LEFT if i in left else theme.RIGHT if i in right else theme.TEXT), 1.5))
                painter.drawEllipse(QPointF(*screen[i]), 3, 3)

    def draw_mesh(self, painter, area):
        """Back faces culled, far to near, flat-shaded by a key light from the upper left."""
        points, weights, faces, transforms = self.meshes[self.space]
        posed = skinned(points, weights, transforms[self.index])
        eye, basis = self.camera()
        a, b, c = (posed[faces[:, i]] for i in range(3))
        normal = np.cross(b - a, c - a)
        normal /= np.linalg.norm(normal, axis=1, keepdims=True) + 1e-12
        screen, depth = self.project(posed, area)
        keep = (np.einsum('ij,ij->i', normal, eye - (a + b + c) / 3) > 0) & (depth[faces] > NEAR).all(1)
        light = basis.T @ np.array([-.4, .7, -.6]) / math.sqrt(1.01)
        level = (np.clip(normal[keep] @ light, 0, 1) * (MESH_SHADES - 1)).round().astype(int)
        order = np.argsort(-depth[faces[keep]].mean(1))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)  # no hairline seams between faces
        painter.setPen(Qt.PenStyle.NoPen)
        # One QPointF per vertex shared by its faces: building points per face cost more than filling them.
        corners, brush = [QPointF(x, y) for x, y in screen.tolist()], None
        for (i, j, k), shade in zip(faces[keep][order].tolist(), level[order].tolist()):
            if shade != brush:
                painter.setBrush(self.shades[shade])
                brush = shade
            painter.drawConvexPolygon([corners[i], corners[j], corners[k]])
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    def mousePressEvent(self, event):
        self._drag = event.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            delta, self._drag = event.position() - self._drag, event.position()
            self.yaw -= delta.x() * .01
            self.pitch = min(1.45, max(-.1, self.pitch + delta.y() * .01))
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, event):
        self.distance = min(30., max(1., self.distance * .85 ** (event.angleDelta().y() / 120)))
        self.update()

    def mouseDoubleClickEvent(self, event):
        self.reset_view()
