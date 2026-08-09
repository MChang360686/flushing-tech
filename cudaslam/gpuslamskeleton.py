"""
gpu_slam_skeleton.py

Visual odometry / SLAM front-end skeleton. Uses CUDA when available and
falls back to CPU-only otherwise, for both feature processing (OpenCV
cv2.cuda) and point cloud math (CuPy).

FEATURES:
  - Loads real camera intrinsics from calibration.npz if present (see
    calibrate_camera.py), otherwise falls back to a placeholder KITTI
    matrix with a warning
  - Undistorts every frame using calibration distortion coefficients
  - Switchable feature detector: ORB (GPU or CPU) or SIFT (CPU only)
  - Outlier rejection using the inlier mask from cv2.recoverPose, plus a
    minimum-inlier-ratio check before trusting a motion estimate
  - Matches against a small window of recent keyframes (not just the
    immediately previous frame), for more robust motion estimation
  - Basic loop closure DETECTION: periodically compares the current
    frame's descriptors against early keyframes; if a strong match is
    found, it's flagged on the live map and printed to the console.
    NOTE: detection only - does not yet correct drift (see backend_hook)
  - Persistent 3D point cloud map: triangulates matched keypoints into
    3D landmark positions and accumulates them across the whole run.
    Depth-based outlier filtering runs on GPU via CuPy if installed and
    a CUDA device is available, otherwise on CPU via NumPy - same
    result either way, just faster with CuPy on larger point counts.
  - Live camera window with keypoints, live top-down trajectory map,
    final matplotlib trajectory plot, final 3D point cloud plot, and a
    .ply export of the point cloud for viewing in MeshLab/Open3D/etc.

REQUIREMENTS:
  - Standard `pip install opencv-python` works for the CPU path.
  - For GPU feature detection: OpenCV built from source WITH CUDA
    support, plus an NVIDIA GPU + CUDA toolkit + matching driver.
  - For GPU point-cloud filtering: `pip install cupy-cudaXXx` (matching
    your installed CUDA version). Entirely optional - the point cloud
    code runs fine on plain NumPy if CuPy isn't installed.
  - numpy, matplotlib

This is a structural skeleton, not a drop-in production SLAM system.
Full systems like ORB-SLAM3 add many more safeguards (relocalization,
map culling, proper pose-graph bundle adjustment, scale drift
correction for monocular, etc).
"""

import os
import collections

import cv2
import numpy as np
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d import Axes3D  # noqa: F401 (registers 3D projection)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
CALIBRATION_FILE = "calibration.npz"   # produced by calibrate_camera.py
KEYFRAME_WINDOW_SIZE = 5               # how many recent keyframes to try matching against
MIN_INLIER_RATIO = 0.5                 # reject a motion estimate below this inlier fraction
LOOP_CLOSURE_CHECK_EVERY = 20          # frames between loop-closure checks
LOOP_CLOSURE_MIN_MATCHES = 40          # good matches required to call it a loop closure
LOOP_CLOSURE_MIN_GAP = 60              # ignore candidate keyframes newer than this many frames ago
MAP_MAX_DEPTH = 50.0                   # discard triangulated points farther than this (in whatever
                                        # arbitrary scale monocular VO is working in)


# ---------------------------------------------------------------------------
# GPU detection
# ---------------------------------------------------------------------------
def cuda_available():
    """OpenCV CUDA (used for ORB feature detection/matching)."""
    try:
        count = cv2.cuda.getCudaEnabledDeviceCount()
        return count > 0
    except AttributeError:
        return False


def cupy_available():
    """CuPy CUDA (used for point cloud filtering math)."""
    try:
        import cupy as cp
        return cp.cuda.runtime.getDeviceCount() > 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Calibration loading
# ---------------------------------------------------------------------------
def load_calibration(path=CALIBRATION_FILE):
    if os.path.exists(path):
        data = np.load(path)
        print(f"[calibration] Loaded real camera intrinsics from {path}")
        return data["K"], data["dist_coeffs"]

    print(f"[calibration] WARNING: no {path} found - using placeholder "
          f"KITTI intrinsics. Run calibrate_camera.py first for accurate "
          f"results with your actual webcam.")
    K = np.array([
        [718.856, 0.0,     607.1928],
        [0.0,     718.856, 185.2157],
        [0.0,     0.0,     1.0],
    ])
    dist_coeffs = np.zeros(5)
    return K, dist_coeffs


# ---------------------------------------------------------------------------
# Map visualization (2D live top-down view)
# ---------------------------------------------------------------------------
class MapVisualizer:
    """
    Live top-down (bird's-eye) view of the estimated trajectory using
    camera X/Z coordinates (Y is "up" and is ignored). Rescales every
    frame to fit the trajectory's extent so far - this is expected to
    visibly "zoom" as the path grows since monocular VO has no fixed
    real-world scale.
    """

    def __init__(self, canvas_size=600, margin=40):
        self.canvas_size = canvas_size
        self.margin = margin
        self.window_name = "Top-Down Map (current position = red, loop closure = purple ring)"
        self.loop_closure_points = []

    def _world_to_canvas(self, xz_points):
        xz = np.array(xz_points)
        x_min, x_max = xz[:, 0].min(), xz[:, 0].max()
        z_min, z_max = xz[:, 1].min(), xz[:, 1].max()

        x_range = max(x_max - x_min, 1e-3)
        z_range = max(z_max - z_min, 1e-3)
        scale = (self.canvas_size - 2 * self.margin) / max(x_range, z_range)

        px = (xz[:, 0] - x_min) * scale + self.margin
        pz = (xz[:, 1] - z_min) * scale + self.margin
        return np.stack([px, pz], axis=1).astype(int)

    def draw(self, trajectory, loop_closure_fired=False):
        canvas = np.full((self.canvas_size, self.canvas_size, 3), 255, dtype=np.uint8)

        if len(trajectory) < 2:
            cv2.imshow(self.window_name, canvas)
            return canvas

        xz_points = [(p[0], p[2]) for p in trajectory]
        canvas_pts = self._world_to_canvas(xz_points)

        for i in range(1, len(canvas_pts)):
            cv2.line(canvas, tuple(canvas_pts[i - 1]), tuple(canvas_pts[i]), (0, 180, 0), 2)

        current = tuple(canvas_pts[-1])
        if loop_closure_fired:
            self.loop_closure_points.append(current)
        for pt in self.loop_closure_points:
            cv2.circle(canvas, pt, 10, (200, 0, 200), 2)

        cv2.circle(canvas, current, 6, (0, 0, 255), -1)

        cv2.imshow(self.window_name, canvas)
        return canvas


# ---------------------------------------------------------------------------
# Persistent 3D point cloud map
# ---------------------------------------------------------------------------
class MapPointCloud:
    """
    Accumulates triangulated 3D landmark points across the whole run.

    Triangulation itself (cv2.triangulatePoints) always runs on CPU -
    it's a small, non-parallel OpenCV call per frame pair, not worth
    moving to GPU. What DOES benefit from GPU is the depth-based outlier
    filtering step once point counts get large over a long run - that's
    done with CuPy (elementwise array math) if available, otherwise
    plain NumPy. Both paths produce identical results, just at
    different speeds.
    """

    def __init__(self, use_gpu=False, max_depth=MAP_MAX_DEPTH):
        self.use_gpu = use_gpu
        self.max_depth = max_depth
        self.points = np.empty((0, 3), dtype=np.float32)

        if self.use_gpu:
            import cupy as cp
            self.cp = cp
            print("[MapPointCloud] CuPy + CUDA device found -> using GPU filtering path")
        else:
            print("[MapPointCloud] Using CPU (NumPy) filtering path")

    def triangulate_and_add(self, K, pose1, pose2, kp1, kp2, matches):
        """
        pose1, pose2: 4x4 camera-to-world matrices (as tracked by
        VisualOdometry.pose) at the time each keyframe/frame was
        captured. kp1/kp2/matches: keypoints + matches used for the
        motion estimate between them (same correspondences, reused
        here rather than re-matching).
        """
        if len(matches) < 8:
            return

        pts1 = np.float32([kp1[m.queryIdx].pt for m in matches])
        pts2 = np.float32([kp2[m.trainIdx].pt for m in matches])

        # world-to-camera extrinsics are the inverse of the camera-to-world pose
        ext1 = np.linalg.inv(pose1)[:3, :]
        ext2 = np.linalg.inv(pose2)[:3, :]
        P1 = K @ ext1
        P2 = K @ ext2

        pts_4d = cv2.triangulatePoints(P1, P2, pts1.T, pts2.T)
        pts_3d = (pts_4d[:3] / pts_4d[3]).T  # Nx3, in world coordinates

        valid_pts = self._filter_by_depth(pts_3d, ext1, ext2)
        if len(valid_pts) > 0:
            self.points = np.vstack([self.points, valid_pts.astype(np.float32)])

    def _filter_by_depth(self, pts_3d, ext1, ext2):
        """
        Keep only points that are in FRONT of both cameras (positive
        depth) and within max_depth of both - rejects points triangulated
        from noisy/incorrect matches that end up implausibly far away or
        behind the camera. Runs on GPU via CuPy if enabled, else NumPy;
        the math is identical either way.
        """
        xp = self.cp if self.use_gpu else np

        pts = xp.asarray(pts_3d)
        e1 = xp.asarray(ext1)
        e2 = xp.asarray(ext2)

        ones = xp.ones((pts.shape[0], 1))
        homo = xp.concatenate([pts, ones], axis=1)

        cam1_pts = homo @ e1.T
        cam2_pts = homo @ e2.T
        depth1 = cam1_pts[:, 2]
        depth2 = cam2_pts[:, 2]

        mask = (depth1 > 0) & (depth2 > 0) & (depth1 < self.max_depth) & (depth2 < self.max_depth)
        valid = pts[mask]

        if self.use_gpu:
            return xp.asnumpy(valid)
        return valid

    def export_ply(self, path):
        """Simple ASCII .ply export, viewable in MeshLab, Open3D, CloudCompare, etc."""
        with open(path, "w") as f:
            f.write("ply\nformat ascii 1.0\n")
            f.write(f"element vertex {len(self.points)}\n")
            f.write("property float x\nproperty float y\nproperty float z\n")
            f.write("end_header\n")
            for p in self.points:
                f.write(f"{p[0]} {p[1]} {p[2]}\n")
        print(f"[MapPointCloud] Exported {len(self.points)} points to {path}")


# ---------------------------------------------------------------------------
# Feature extraction + matching
# ---------------------------------------------------------------------------
class FeatureFrontend:
    """
    Feature extraction + matching. Automatically uses cv2.cuda.* if
    available (ORB only), otherwise plain cv2.* on CPU. SIFT always
    runs on CPU since OpenCV has no cv2.cuda SIFT implementation.
    """

    def __init__(self, detector="orb", n_features=2000, force_cpu=False):
        self.detector_name = detector.lower()
        self.use_gpu = cuda_available() and not force_cpu and self.detector_name == "orb"

        if self.detector_name == "sift":
            if not force_cpu and cuda_available():
                print("[FeatureFrontend] SIFT requested - no GPU SIFT in OpenCV, running on CPU")
            self.orb = None
            self.sift = cv2.SIFT_create(nfeatures=n_features)
            self.matcher = cv2.BFMatcher(cv2.NORM_L2)
        elif self.use_gpu:
            print("[FeatureFrontend] CUDA device found -> using GPU ORB path")
            self.orb = cv2.cuda_ORB.create(nfeatures=n_features)
            self.matcher = cv2.cuda_DescriptorMatcher.createBFMatcher(cv2.NORM_HAMMING)
        else:
            print("[FeatureFrontend] Using CPU ORB path")
            self.orb = cv2.ORB_create(nfeatures=n_features)
            self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

    def process_frame(self, frame_bgr):
        if self.detector_name == "sift":
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            keypoints, descriptors = self.sift.detectAndCompute(gray, None)
            return keypoints, descriptors

        if self.use_gpu:
            gpu_frame = cv2.cuda_GpuMat()
            gpu_frame.upload(frame_bgr)
            gpu_gray = cv2.cuda.cvtColor(gpu_frame, cv2.COLOR_BGR2GRAY)
            kp_gpu, desc_gpu = self.orb.detectAndComputeAsync(gpu_gray, None)
            keypoints = self.orb.convert(kp_gpu)
            return keypoints, desc_gpu
        else:
            gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
            keypoints, descriptors = self.orb.detectAndCompute(gray, None)
            return keypoints, descriptors

    def match(self, desc_a, desc_b, ratio=0.75):
        if desc_a is None or desc_b is None:
            return []

        if self.use_gpu:
            knn_matches = self.matcher.knnMatch(desc_a, desc_b, k=2)
        else:
            if len(desc_a) < 2 or len(desc_b) < 2:
                return []
            knn_matches = self.matcher.knnMatch(desc_a, desc_b, k=2)

        good = []
        for m_n in knn_matches:
            if len(m_n) < 2:
                continue
            m, n = m_n
            if m.distance < ratio * n.distance:
                good.append(m)
        return good

    @staticmethod
    def draw_keypoints(frame_bgr, keypoints):
        return cv2.drawKeypoints(
            frame_bgr, keypoints, None, color=(0, 255, 0),
            flags=cv2.DRAW_MATCHES_FLAGS_DRAW_RICH_KEYPOINTS
        )


# ---------------------------------------------------------------------------
# Keyframe management (multi-frame matching + loop closure detection)
# ---------------------------------------------------------------------------
Keyframe = collections.namedtuple("Keyframe", ["frame_idx", "keypoints", "descriptors", "pose"])


class KeyframeManager:
    """
    Holds a rolling window of recent keyframes (for robust frame-to-frame
    matching) plus full history at coarser granularity (for loop closure
    detection against much older frames). Stores the full 4x4 pose per
    keyframe so the point cloud module can triangulate against it later.
    """

    def __init__(self, window_size=KEYFRAME_WINDOW_SIZE):
        self.recent = collections.deque(maxlen=window_size)
        self.history = []

    def add(self, frame_idx, keypoints, descriptors, pose):
        kf = Keyframe(frame_idx, keypoints, descriptors, pose.copy())
        self.recent.append(kf)
        self.history.append(kf)

    def best_match_in_window(self, frontend, keypoints, descriptors):
        best = None
        best_matches = []
        for kf in reversed(self.recent):
            matches = frontend.match(kf.descriptors, descriptors)
            if len(matches) > len(best_matches):
                best = kf
                best_matches = matches
        return best, best_matches

    def check_loop_closure(self, frontend, current_frame_idx, keypoints, descriptors):
        for kf in self.history:
            if current_frame_idx - kf.frame_idx < LOOP_CLOSURE_MIN_GAP:
                continue
            matches = frontend.match(kf.descriptors, descriptors)
            if len(matches) >= LOOP_CLOSURE_MIN_MATCHES:
                return True, kf
        return False, None


# ---------------------------------------------------------------------------
# Pose estimation
# ---------------------------------------------------------------------------
class VisualOdometry:
    """CPU-side pose estimation with outlier-rejected motion estimates."""

    def __init__(self, camera_matrix):
        self.K = camera_matrix
        self.pose = np.eye(4)
        self.trajectory = [self.pose[:3, 3].copy()]

    def estimate_motion(self, kp1, kp2, matches):
        if len(matches) < 8:
            return None

        pts1 = np.float32([kp1[m.queryIdx].pt for m in matches])
        pts2 = np.float32([kp2[m.trainIdx].pt for m in matches])

        E, mask_essential = cv2.findEssentialMat(
            pts2, pts1, self.K, method=cv2.RANSAC, prob=0.999, threshold=1.0
        )
        if E is None:
            return None

        inliers, R, t, mask_pose = cv2.recoverPose(E, pts2, pts1, self.K, mask=mask_essential)

        inlier_ratio = inliers / len(matches) if len(matches) > 0 else 0.0
        if inlier_ratio < MIN_INLIER_RATIO:
            return None

        return R, t, inlier_ratio

    def update(self, R, t):
        T_rel = np.eye(4)
        T_rel[:3, :3] = R
        T_rel[:3, 3] = t[:, 0]

        self.pose = self.pose @ np.linalg.inv(T_rel)
        self.trajectory.append(self.pose[:3, 3].copy())


def backend_hook(trajectory, loop_closure_event):
    """
    Placeholder for full drift correction via pose-graph optimization
    (g2o / GTSAM). Loop closure DETECTION happens in
    KeyframeManager.check_loop_closure() and is visualized on the map,
    but actually adjusting the trajectory and point cloud to be
    consistent with a newly-found loop constraint is a substantial
    addition left as a hook here.
    """
    pass


# ---------------------------------------------------------------------------
# Final plots
# ---------------------------------------------------------------------------
def plot_final_trajectory(trajectory):
    traj = np.array(trajectory)
    if len(traj) < 2:
        print("Not enough trajectory points to plot.")
        return

    x = traj[:, 0]
    z = traj[:, 2]

    plt.figure(figsize=(7, 7))
    plt.plot(x, z, "-g", linewidth=2, label="Path")
    plt.scatter(x[0], z[0], c="blue", s=80, label="Start", zorder=5)
    plt.scatter(x[-1], z[-1], c="red", s=80, label="End (final position)", zorder=5)
    plt.xlabel("X")
    plt.ylabel("Z")
    plt.title("Estimated Camera Trajectory (top-down)")
    plt.legend()
    plt.axis("equal")
    plt.grid(True)
    plt.show()


def plot_final_map(trajectory, points):
    """3D scatter of the accumulated point cloud with the camera trajectory overlaid."""
    if len(points) == 0:
        print("No map points were triangulated - nothing to plot.")
        return

    traj = np.array(trajectory)

    fig = plt.figure(figsize=(9, 8))
    ax = fig.add_subplot(111, projection="3d")

    ax.scatter(points[:, 0], points[:, 1], points[:, 2],
               s=1, c="gray", alpha=0.5, label="Map points")
    ax.plot(traj[:, 0], traj[:, 1], traj[:, 2], "-g", linewidth=2, label="Camera path")
    ax.scatter(*traj[0], c="blue", s=80, label="Start")
    ax.scatter(*traj[-1], c="red", s=80, label="End")

    ax.set_xlabel("X")
    ax.set_ylabel("Y")
    ax.set_zlabel("Z")
    ax.set_title("Finished 3D Map")
    ax.legend()
    plt.show()


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
def main(video_source=0, force_cpu=False, detector="orb"):
    K, dist_coeffs = load_calibration()

    cap = cv2.VideoCapture(video_source)
    frontend = FeatureFrontend(detector=detector, force_cpu=force_cpu)
    vo = VisualOdometry(K)
    map_viz = MapVisualizer()
    keyframes = KeyframeManager()
    point_cloud = MapPointCloud(use_gpu=cupy_available() and not force_cpu)

    frame_idx = 0
    print("Running... press 'q' in either window to stop.")

    while True:
        ok, frame = cap.read()
        if not ok:
            break

        frame = cv2.undistort(frame, K, dist_coeffs)
        kp, desc = frontend.process_frame(frame)

        loop_closure_fired = False

        if len(keyframes.recent) > 0:
            best_kf, matches = keyframes.best_match_in_window(frontend, kp, desc)

            if best_kf is not None:
                pose_before = vo.pose.copy()
                result = vo.estimate_motion(best_kf.keypoints, kp, matches)
                if result is not None:
                    R, t, inlier_ratio = result
                    vo.update(R, t)
                    # triangulate using the pose the keyframe was captured at,
                    # and the just-updated current pose
                    point_cloud.triangulate_and_add(
                        K, best_kf.pose, vo.pose, best_kf.keypoints, kp, matches
                    )

            if frame_idx % LOOP_CLOSURE_CHECK_EVERY == 0:
                found, matched_kf = keyframes.check_loop_closure(frontend, frame_idx, kp, desc)
                if found:
                    loop_closure_fired = True
                    print(f"[loop closure] Frame {frame_idx} matches keyframe "
                          f"{matched_kf.frame_idx} - revisited a known location.")
                    backend_hook(vo.trajectory, (frame_idx, matched_kf.frame_idx))

        keyframes.add(frame_idx, kp, desc, vo.pose)

        debug_frame = frontend.draw_keypoints(frame, kp)
        cv2.imshow("Camera Feed (keypoints in green)", debug_frame)
        map_viz.draw(vo.trajectory, loop_closure_fired=loop_closure_fired)

        if cv2.waitKey(1) & 0xFF == ord('q'):
            print("Quit key pressed, stopping.")
            break

        frame_idx += 1

    cap.release()
    cv2.destroyAllWindows()
    return vo.trajectory, point_cloud


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Visual odometry / SLAM front-end (CUDA if available, CPU fallback otherwise)")
    parser.add_argument("video_source", nargs="?", default=0,
                         help="Path to video file, or camera index (default: 0)")
    parser.add_argument("--cpu", action="store_true",
                         help="Force CPU path even if CUDA/CuPy is available")
    parser.add_argument("--detector", choices=["orb", "sift"], default="orb",
                         help="Feature detector to use (default: orb)")
    parser.add_argument("--export-ply", default="map.ply",
                         help="Output path for the final point cloud export (default: map.ply)")
    args = parser.parse_args()

    source = int(args.video_source) if str(args.video_source).isdigit() else args.video_source

    traj, cloud = main(video_source=source, force_cpu=args.cpu, detector=args.detector)
    print(f"Estimated {len(traj)} pose points, {len(cloud.points)} map points.")

    cloud.export_ply(args.export_ply)
    plot_final_trajectory(traj)
    plot_final_map(traj, cloud.points)